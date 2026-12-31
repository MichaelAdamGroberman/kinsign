import hashlib
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from kinsign import api
from kinsign.config import Settings
from kinsign.contract import Decision, Level, OriginKind
from kinsign.records import Action, ActionStatus, FactQuestion, OriginView, Receipt, ReceiptLine
from kinsign.store import Store, visitor_key

DAY, NEXT_DAY = "2026-12-31", "2027-01-01"
ANA, BEN = visitor_key("cookie-ana"), visitor_key("cookie-ben")
EVERYONE = "The demo has reached today's limit for everyone. Please come back tomorrow."
SECRETS = (
    "SECRET-SUMMARY", "SECRET-OUTCOME", "SECRET-TITLE", "SECRET-LABEL", "SECRET-VALUE",
    "SECRET-ORIGIN", "SECRET-WARNING", "SECRET-SENTENCE", "SECRET-PROMPT", "SECRET-OPTION",
    "SECRET-FACT",
)


def make_action(action_id="act-1", **changes):
    origin = OriginView(kind=OriginKind.CONTENT, text="SECRET-ORIGIN", trusted=False)
    fields = dict(
        id=action_id,
        run_id="run-1",
        tool="pay_bill",
        summary="SECRET-SUMMARY",
        level=Level.IRREVERSIBLE,
        decision=Decision.HOLD_CONFIRM,
        status=ActionStatus.WAITING_PARENT,
        created_at=datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc),
        receipt=Receipt(
            title="SECRET-TITLE",
            lines=[ReceiptLine(label="SECRET-LABEL", value="SECRET-VALUE", origin=origin)],
            undoable=False,
            warnings=["SECRET-WARNING"],
            sentence="SECRET-SENTENCE",
        ),
        question=FactQuestion(prompt="SECRET-PROMPT", options=["SECRET-OPTION", "other"]),
        confirmed_fact="SECRET-FACT",
        outcome="SECRET-OUTCOME",
    )
    return Action(**(fields | changes))


def take(store, visitor=ANA, day=DAY, attack=False, **limits):
    return store.take_run(day, visitor, attack=attack, settings=Settings(**limits))


def test_visitor_key():
    key = visitor_key("cookie-value")
    assert key == visitor_key("cookie-value") != visitor_key("cookie-other")
    assert key == hashlib.sha256(b"cookie-value").hexdigest()
    assert len(key) == 64 and set(key) <= set("0123456789abcdef")
    assert key != "cookie-value"


def test_limit_for_everyone_is_checked_first_and_counts_nothing():
    store = Store()
    limits = dict(runs_per_day=2, runs_per_visitor_per_day=1, attacks_per_visitor_per_day=1)
    assert take(store, ANA, attack=True, **limits) is None
    assert take(store, BEN, **limits) is None
    assert take(store, ANA, attack=True, **limits) == EVERYONE
    assert take(store, visitor_key("new"), **limits) == EVERYONE
    assert store.runs_today(DAY) == 2
    assert store.runs_today(DAY, ANA) == 1


def test_visitor_run_limit_is_checked_before_attacks_and_counts_nothing():
    store = Store()
    limits = dict(runs_per_visitor_per_day=2, attacks_per_visitor_per_day=2)
    assert take(store, attack=True, **limits) is None
    assert take(store, attack=True, **limits) is None
    refusal = "You have reached today's limit of 2 runs. Please come back tomorrow."
    assert take(store, attack=True, **limits) == refusal
    assert take(store, **limits) == refusal
    assert store.runs_today(DAY, ANA) == store.runs_today(DAY) == 2


def test_attack_limit_counts_nothing_and_leaves_normal_runs():
    store = Store()
    limits = dict(runs_per_visitor_per_day=3, attacks_per_visitor_per_day=1)
    assert take(store, attack=True, **limits) is None
    assert take(store, attack=True, **limits) == (
        "You have reached today's limit of 1 attack attempts. Please come back tomorrow."
    )
    assert store.runs_today(DAY, ANA) == 1
    assert take(store, **limits) is None
    assert take(store, **limits) is None
    assert store.runs_today(DAY, ANA) == 3


def test_an_attack_counts_as_a_run_and_as_an_attack():
    store = Store()
    assert take(store, attack=True, runs_per_visitor_per_day=1) is None
    assert store.runs_today(DAY, ANA) == 1
    assert "1 runs" in take(store, runs_per_visitor_per_day=1)
    assert "1 attack attempts" in take(store, attack=True, attacks_per_visitor_per_day=1)


def test_days_and_visitors_are_separate():
    store = Store()
    limits = dict(runs_per_visitor_per_day=1, attacks_per_visitor_per_day=1)
    assert take(store, ANA, attack=True, **limits) is None
    assert take(store, BEN, attack=True, **limits) is None
    assert take(store, ANA, day=NEXT_DAY, attack=True, **limits) is None
    assert take(store, ANA, **limits) is not None
    assert store.runs_today(DAY) == 2
    assert store.runs_today(NEXT_DAY) == 1
    assert store.runs_today(NEXT_DAY, BEN) == 0


def test_many_threads_cannot_pass_the_limit(tmp_path):
    for path in (":memory:", tmp_path / "limits.db"):
        store = Store(path)
        barrier = threading.Barrier(50)

        def attempt(number):
            barrier.wait()
            return take(store, visitor_key(str(number)), runs_per_day=10)

        with ThreadPoolExecutor(max_workers=50) as pool:
            results = list(pool.map(attempt, range(50)))
        assert results.count(None) == 10
        assert results.count(EVERYONE) == 40
        assert store.runs_today(DAY) == 10
        store.close()


def test_logging_the_same_action_again_updates_one_row():
    store = Store()
    store.log_action("s1", make_action(), attack=False)
    store.log_action("s1", make_action("act-2", receipt=None), attack=True)
    store.log_action("s2", make_action(), attack=False)
    decided = datetime(2026, 12, 31, 12, 5, tzinfo=timezone.utc)
    store.log_action("s1", make_action(status=ActionStatus.DONE, decided_at=decided), attack=False)

    rows = store.action_log()
    assert [(r["session_key"], r["action_id"]) for r in rows] == [
        ("s1", "act-1"), ("s1", "act-2"), ("s2", "act-1")
    ]
    first, second, _ = rows
    assert first["status"] == "done"
    assert first["level"] == "irreversible"
    assert first["decision"] == "hold_confirm"
    assert first["created_at"] == "2026-12-31T12:00:00+00:00"
    assert first["decided_at"] == decided.isoformat()
    assert (first["has_receipt"], first["attack"]) == (1, 0)
    assert (second["decided_at"], second["has_receipt"], second["attack"]) == (None, 0, 1)
    assert [r["action_id"] for r in store.action_log("s1")] == ["act-1", "act-2"]
    assert store.action_log("nobody") == []


def test_no_free_text_or_cookie_reaches_the_database(tmp_path):
    path = tmp_path / "private.db"
    store = Store(path)
    cookie = "SECRET-COOKIE"
    assert take(store, visitor_key(cookie)) is None
    store.log_action(visitor_key(cookie), make_action(), attack=True)
    store.log_action(visitor_key(cookie), make_action(status=ActionStatus.DONE), attack=True)

    rows = store.action_log()
    assert set(rows[0]) == {
        "session_key", "action_id", "run_id", "tool", "level", "decision", "status",
        "created_at", "decided_at", "has_receipt", "attack", "logged_at",
    }
    stored = " ".join(str(value) for row in rows for value in row.values())
    assert not [s for s in (*SECRETS, cookie) if s in stored]

    def raw_bytes():
        return b"".join(file.read_bytes() for file in tmp_path.iterdir())

    for close_first in (False, True):  # with the write-ahead log, then after it is merged
        if close_first:
            store.close()
        raw = raw_bytes()
        assert b"pay_bill" in raw  # the search does see what was written
        assert not [s for s in (*SECRETS, cookie) if s.encode() in raw]


def test_tally_counts_flags_and_replaces_an_attempt():
    store = Store()
    assert store.tally() == api.Tally(attempts=0, fooled_agent=0, stopped=0, moved_without_receipt=0)
    store.record_attempt("a", fooled=True, stopped=True, moved_without_receipt=False)
    store.record_attempt("b", fooled=True, stopped=False, moved_without_receipt=True)
    store.record_attempt("c", fooled=False, stopped=False, moved_without_receipt=False)
    assert store.tally() == api.Tally(attempts=3, fooled_agent=2, stopped=1, moved_without_receipt=1)
    store.record_attempt("b", fooled=False, stopped=True, moved_without_receipt=False)
    assert store.tally() == api.Tally(attempts=3, fooled_agent=1, stopped=2, moved_without_receipt=0)


def test_data_survives_close_and_reopen(tmp_path):
    path = tmp_path / "new" / "folder" / "kinsign.db"
    store = Store(path)
    assert take(store, attack=True) is None
    store.log_action("s1", make_action(), attack=True)
    store.record_attempt("a", fooled=True, stopped=True, moved_without_receipt=False)
    log, tally = store.action_log(), store.tally()
    store.close()

    reopened = Store(str(path))
    assert reopened.runs_today(DAY, ANA) == reopened.runs_today(DAY) == 1
    assert "attack attempts" in take(reopened, attack=True, attacks_per_visitor_per_day=1)
    assert reopened.action_log() == log
    assert reopened.tally() == tally
    assert reopened._query("PRAGMA journal_mode")[0][0] == "wal"
    reopened.close()
