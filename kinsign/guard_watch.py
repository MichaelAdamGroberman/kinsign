"""Watches the Mac Messages database and shows one notification for a dangerous new message.

It reads through IMessageConnector, which opens the database read-only, and judges with the
contact check's own rules. No network, no model, and nothing of its own written to disk. The
mark of what has been seen is kept in memory only.

Limits worth knowing:
- Not tried on a real Mac. Reading needs Full Disk Access.
- A message that arrived while the watcher was not running is never announced.
- Only what the contact check calls danger is announced, so milder warnings stay silent.
- The notification shows the sender's address and the reason on screen, and the address is
  briefly visible in the process list of this computer. The message's words are never in it.
- If the database cannot be read, that is said once on `out`. Started at login, nobody sees
  `out`; the helper's status then says the Messages watcher is not running.
"""
from __future__ import annotations

import subprocess
import sys
import threading
import unicodedata
from datetime import datetime, timedelta
from typing import Any, Callable, Iterable, TextIO

from .contact_check import _IMESSAGE_LIMIT, _IMESSAGE_PATH, _is_new
from .contact_imessage import IMessageConnector
from .contact_patterns import find_patterns
from .contacts import (
    Communication, Connector, ConnectorError, KnownContact, Severity, build_profiles, check_all,
)

DEFAULT_SECONDS = 30.0
MESSAGES_PATH = _IMESSAGE_PATH
_WINDOW_DAYS = 14
_LATE = timedelta(days=1)  # a message delayed on its way still counts; one synced from long ago does not
_ADDRESS_LIMIT = 80
_TEXT_LIMIT = 300
_TITLE = "Kinsign Guard"

Notifier = Callable[[str], Any]


def _one_line(text: str, limit: int) -> str:
    """No line breaks, control characters or invisible ones, and cut to size."""
    kept = "".join(
        " " if c.isspace() else c for c in text
        if c.isspace() or not unicodedata.category(c).startswith("C")
    )
    return " ".join(kept.split())[:limit]


def _quoted(text: str) -> str:
    """An AppleScript string. Only a backslash or a quote can end or change it."""
    return '"' + _one_line(text, _TEXT_LIMIT).replace("\\", "\\\\").replace('"', '\\"') + '"'


def notify(text: str, run: Callable[..., Any] = subprocess.run) -> None:
    """One Mac notification. No shell is used, so the text is never read as a command."""
    script = f"display notification {_quoted(text)} with title {_quoted(_TITLE)}"
    run(
        ["osascript", "-e", script], check=True, timeout=10,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def _row(item: Communication) -> int:
    """The database row, which only grows as messages arrive."""
    tail = item.id.rpartition(":")[2]
    return int(tail) if tail.isdigit() else 0


class MessageWatcher:
    """Reads every so often and announces new dangerous messages. Gemini is never used."""

    def __init__(
        self, connector: Connector | None = None, contacts: Iterable[KnownContact] = (),
        notifier: Notifier = notify, seconds: float = DEFAULT_SECONDS, out: TextIO = sys.stdout,
    ) -> None:
        self._connector = connector or IMessageConnector(MESSAGES_PATH, limit=_IMESSAGE_LIMIT)
        self._contacts = list(contacts)
        self._notifier = notifier
        self._seconds = seconds
        self._out = out
        self._mark: tuple[int, str] | None = None  # newest row and time seen
        self._readable = False
        self._said: set[str] = set()
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def watching(self) -> bool:
        """True while the thread runs and its last read worked."""
        return self._readable and self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="kinsign-messages", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stopping.set()
        if self._thread is not None:
            self._thread.join(15)

    def _loop(self) -> None:
        while not self._stopping.is_set():
            self.poll()
            self._stopping.wait(self._seconds)

    def _say_once(self, line: str) -> None:
        if line in self._said:
            return
        self._said.add(line)
        try:
            self._out.write(line + "\n")
            self._out.flush()
        except (OSError, ValueError):
            pass

    def poll(self) -> int:
        """One read. Gives back the number of notifications shown. Never raises."""
        try:
            alerts = self._look()
        except ConnectorError as error:  # its words are safe to show
            self._readable = False
            self._say_once(f"Messages: {error}")
            return 0
        except Exception:  # its text could quote a message, so it is not shown
            self._readable = False
            self._say_once("Messages: the check failed")
            return 0
        self._readable = True
        shown = 0
        for alert in alerts:
            try:
                self._notifier(alert)
                shown += 1
            except Exception:  # the error could repeat the address
                self._say_once("Messages: a notification could not be shown")
        return shown

    def _look(self) -> list[str]:
        items = list(self._connector.read())
        if self._mark is None:  # the first read only sets the mark
            self._mark = (
                max((_row(i) for i in items), default=0),
                max((i.when for i in items), default=""),
            )
            return []
        row, when = self._mark
        try:
            oldest = (datetime.fromisoformat(when) - _LATE).isoformat(timespec="seconds")
        except (ValueError, OverflowError):
            oldest = ""
        fresh = [i for i in items if _row(i) > row]
        new = {i.id for i in fresh if i.direction == "in" and (not i.when or i.when >= oldest)}
        alerts = self._judge(items, new) if new else []
        if fresh:  # moved only after judging, so a failed check is tried again
            self._mark = (max(map(_row, fresh)), max(when, *(i.when for i in fresh)))
        return alerts

    def _judge(self, items: list[Communication], new: set[str]) -> list[str]:
        """The words for each new message that is dangerous, alone or as part of a pattern."""
        cutoff = datetime.now() - timedelta(days=_WINDOW_DAYS)
        recent = [i for i in items if i.id in new or _is_new(i, cutoff)]
        chosen = {i.id for i in recent}
        profiles = build_profiles([i for i in items if i.id not in chosen], self._contacts)
        results = check_all(recent, profiles)
        patterns = [p for p in find_patterns(results, profiles) if p.severity is Severity.DANGER]

        alerts = []
        for result in reversed(results):  # oldest first
            message = result.communication
            if message.id not in new:
                continue
            reason = next((p.reason for p in patterns if message.id in p.item_ids), "")
            if result.severity is Severity.DANGER:
                reason = result.flags[0].reason
            if reason:
                sender = _one_line(message.address, _ADDRESS_LIMIT) or "an unknown sender"
                alerts.append(_one_line(f"Message from {sender}. {reason}", _TEXT_LIMIT))
        return alerts
