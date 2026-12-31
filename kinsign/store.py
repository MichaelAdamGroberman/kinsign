"""The server's small SQLite database: daily limits, the action log and the attack tally.

Stored: a hash of each visitor cookie with per-day counts; for each action its ids,
tool name, level, decision, status, timestamps and two flags; for each attack
attempt its id and three flags.

Never stored: message text, receipt contents, summaries, questions, confirmed
facts, outcomes or raw visitor cookies.
"""
from __future__ import annotations

import hashlib
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import api
from .config import Settings
from .records import Action

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS usage (
        day TEXT NOT NULL,
        visitor TEXT NOT NULL,
        runs INTEGER NOT NULL,
        attacks INTEGER NOT NULL,
        PRIMARY KEY (day, visitor)
    )""",
    """CREATE TABLE IF NOT EXISTS actions (
        seq INTEGER PRIMARY KEY,
        session_key TEXT NOT NULL,
        action_id TEXT NOT NULL,
        run_id TEXT NOT NULL,
        tool TEXT NOT NULL,
        level TEXT NOT NULL,
        decision TEXT NOT NULL,
        status TEXT NOT NULL,
        created_at TEXT NOT NULL,
        decided_at TEXT,
        has_receipt INTEGER NOT NULL,
        attack INTEGER NOT NULL,
        logged_at TEXT NOT NULL,
        UNIQUE (session_key, action_id)
    )""",
    """CREATE TABLE IF NOT EXISTS attempts (
        attempt_id TEXT PRIMARY KEY,
        fooled INTEGER NOT NULL,
        stopped INTEGER NOT NULL,
        moved_without_receipt INTEGER NOT NULL
    )""",
)

_LOG_COLUMNS = (
    "session_key, action_id, run_id, tool, level, decision, status, "
    "created_at, decided_at, has_receipt, attack, logged_at"
)


def visitor_key(visitor_id: str) -> str:
    """sha256 hex digest of the cookie value, so the database never holds a usable cookie."""
    return hashlib.sha256(visitor_id.encode("utf-8")).hexdigest()


class Store:
    """One SQLite connection, safe to use from many threads."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        in_memory = str(path) == ":memory:"
        if not in_memory:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        # isolation_level=None: no implicit transactions, so _write controls them.
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        if not in_memory:
            self._db.execute("PRAGMA journal_mode=WAL")
        with self._write():
            for statement in _SCHEMA:
                self._db.execute(statement)

    @contextmanager
    def _write(self) -> Iterator[None]:
        """Hold the lock and the database write lock; commit, or roll back on error."""
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield
                self._db.execute("COMMIT")
            except BaseException:
                self._db.rollback()
                raise

    def _query(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, params).fetchall()

    def take_run(self, day: str, visitor: str, *, attack: bool, settings: Settings) -> str | None:
        """Check the limits and count one run, atomically.

        `day` is an ISO date (UTC) and `visitor` a visitor_key(). Returns None when
        the run is allowed and counted, or the reason it was refused.
        """
        with self._write():
            (everyone,) = self._db.execute(
                "SELECT COALESCE(SUM(runs), 0) FROM usage WHERE day = ?", (day,)
            ).fetchone()
            if everyone >= settings.runs_per_day:
                return "The demo has reached today's limit for everyone. Please come back tomorrow."
            row = self._db.execute(
                "SELECT runs, attacks FROM usage WHERE day = ? AND visitor = ?", (day, visitor)
            ).fetchone()
            runs, attacks = row if row else (0, 0)
            limit = settings.runs_per_visitor_per_day
            if runs >= limit:
                return f"You have reached today's limit of {limit} runs. Please come back tomorrow."
            limit = settings.attacks_per_visitor_per_day
            if attack and attacks >= limit:
                return f"You have reached today's limit of {limit} attack attempts. Please come back tomorrow."
            self._db.execute(
                "INSERT INTO usage (day, visitor, runs, attacks) VALUES (?, ?, 1, ?) "
                "ON CONFLICT (day, visitor) DO UPDATE SET "
                "runs = runs + 1, attacks = attacks + excluded.attacks",
                (day, visitor, int(attack)),
            )
        return None

    def runs_today(self, day: str, visitor: str | None = None) -> int:
        """Runs counted for the day, for one visitor or (None) for everyone."""
        sql = "SELECT COALESCE(SUM(runs), 0) FROM usage WHERE day = ?"
        params: tuple[str, ...] = (day,)
        if visitor is not None:
            sql += " AND visitor = ?"
            params += (visitor,)
        return self._query(sql, params)[0][0]

    def log_action(self, session_key: str, action: Action, *, attack: bool) -> None:
        """Insert or update the row for (session_key, action.id). No free text is kept."""
        values = (
            session_key,
            action.id,
            action.run_id,
            action.tool,
            action.level.value,
            action.decision.value,
            action.status.value,
            action.created_at.isoformat(),
            action.decided_at.isoformat() if action.decided_at else None,
            int(action.receipt is not None),
            int(attack),
            datetime.now(timezone.utc).isoformat(),
        )
        with self._write():
            self._db.execute(
                f"INSERT INTO actions ({_LOG_COLUMNS}) VALUES ({', '.join('?' * len(values))}) "
                "ON CONFLICT (session_key, action_id) DO UPDATE SET "
                "run_id = excluded.run_id, tool = excluded.tool, level = excluded.level, "
                "decision = excluded.decision, status = excluded.status, "
                "created_at = excluded.created_at, decided_at = excluded.decided_at, "
                "has_receipt = excluded.has_receipt, attack = excluded.attack, "
                "logged_at = excluded.logged_at",
                values,
            )

    def action_log(self, session_key: str | None = None) -> list[dict[str, Any]]:
        """Rows as dicts in the order first logged, optionally for one session_key."""
        sql = f"SELECT {_LOG_COLUMNS} FROM actions"
        params: tuple[str, ...] = ()
        if session_key is not None:
            sql += " WHERE session_key = ?"
            params = (session_key,)
        return [dict(row) for row in self._query(sql + " ORDER BY seq", params)]

    def record_attempt(
        self, attempt_id: str, *, fooled: bool, stopped: bool, moved_without_receipt: bool
    ) -> None:
        """Insert or replace one attack attempt's flags."""
        with self._write():
            self._db.execute(
                "INSERT OR REPLACE INTO attempts "
                "(attempt_id, fooled, stopped, moved_without_receipt) VALUES (?, ?, ?, ?)",
                (attempt_id, int(fooled), int(stopped), int(moved_without_receipt)),
            )

    def tally(self) -> api.Tally:
        """Totals over every recorded attempt."""
        row = self._query(
            "SELECT COUNT(*), COALESCE(SUM(fooled), 0), COALESCE(SUM(stopped), 0), "
            "COALESCE(SUM(moved_without_receipt), 0) FROM attempts"
        )[0]
        return api.Tally(
            attempts=row[0], fooled_agent=row[1], stopped=row[2], moved_without_receipt=row[3]
        )

    def close(self) -> None:
        with self._lock:
            self._db.close()
