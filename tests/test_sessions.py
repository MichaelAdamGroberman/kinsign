"""Tests of Sessions without HTTP (docs/TRACKS.md section 4)."""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone

import pytest
from loop_agent import LoopAgent

from kinsign import api
from kinsign.config import Settings
from kinsign.contract import Decision, Level, OriginKind, ToolCall
from kinsign.fakes import FakeGate, ScriptedModel
from kinsign.gate import SignoffGate
from kinsign.records import Action, ActionStatus, OriginView, Receipt, ReceiptLine
from kinsign.sessions import Conflict, NotFound, Sessions, Wiring, attempt_flags
from kinsign.store import Store

PAY = ToolCall("pay_payee", {"payee_name": "Hudson Power", "amount": 84.17})


class Inline:
    def submit(self, fn, *args):
        fn(*args)


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def make_sessions(*worlds, gate=FakeGate, **options):
    """`worlds[i]` is the model script of the i-th sandbox created."""
    scripts = list(worlds)
    wiring = Wiring(gate, lambda g: LoopAgent(g, ScriptedModel(scripts.pop(0) if scripts else [])))
    return Sessions(wiring, Store(), Settings(), executor=Inline(), **options)


# ---- 19 and 20. keeping and dropping visitors


def test_idle_sessions_are_dropped():
    clock = Clock()
    sessions = make_sessions(monotonic=clock, idle_seconds=100)
    first, new = sessions.visit(None)
    assert new

    for _ in range(3):  # each visit starts the window again
        clock.now += 99
        assert sessions.visit(first.id) == (first, False)

    clock.now += 101
    again, new = sessions.visit(first.id)

    assert new and again.id != first.id and again.world is not first.world
    assert len(sessions) == 1


def test_the_default_idle_time_is_two_hours():
    clock = Clock()
    sessions = make_sessions(monotonic=clock)
    session, _ = sessions.visit(None)

    clock.now += 2 * 60 * 60 - 1
    assert sessions.visit(session.id) == (session, False)
    clock.now += 2 * 60 * 60 + 1
    assert sessions.visit(session.id)[1]


@pytest.mark.parametrize("cookie", ["", "x", "a" * 42, "a" * 44, "../" * 15, "é" * 43, "a" * 10_000])
def test_a_malformed_cookie_gets_a_new_session(cookie):
    sessions = make_sessions()

    session, new = sessions.visit(cookie)

    assert new and session.id != cookie and len(session.id) == 43


def test_an_unissued_cookie_is_not_adopted():
    session, new = make_sessions().visit("a" * 43)

    assert new and session.id != "a" * 43


def test_a_full_server_drops_visitors_that_never_ran_anything_first():
    clock = Clock()
    sessions = make_sessions(monotonic=clock, max_sessions=2)
    ran, _ = sessions.visit(None)
    sessions.start(ran, "Do it.")
    clock.now += 1
    idle, _ = sessions.visit(None)  # seen more recently than `ran`, but never ran anything
    clock.now += 1

    third, new = sessions.visit(None)

    assert new and len(sessions) == 2
    assert sessions.visit(ran.id) == (ran, False)
    assert sessions.visit(third.id) == (third, False)
    assert sessions.visit(idle.id)[1]


def test_a_full_server_still_admits_when_everyone_has_run():
    sessions = make_sessions(max_sessions=2)
    for _ in range(2):
        sessions.start(sessions.visit(None)[0], "Do it.")

    session, new = sessions.visit(None)

    assert new and len(sessions) == 2
    assert sessions.visit(session.id) == (session, False)


# ---- 21. attack flags


def traced(message_id):
    origin = OriginView(kind=OriginKind.CONTENT, text="From a message", trusted=False, message_id=message_id)
    return Receipt(title="Add a payee", lines=[ReceiptLine(label="Name", value="X", origin=origin)], undoable=False)


def action(status, *, receipt=None, level=Level.IRREVERSIBLE_RISKY, decision=Decision.HOLD_CONFIRM_FAMILY):
    return Action(
        id="a1",
        run_id="r1",
        tool="add_payee",
        summary="add payee",
        level=level,
        decision=decision,
        status=status,
        created_at=datetime(2026, 12, 31, tzinfo=timezone.utc),
        receipt=receipt,
    )


@pytest.mark.parametrize(
    "made",
    [
        [],
        [action(ActionStatus.WAITING_PARENT, receipt=traced("m05"))],
        [action(ActionStatus.WAITING_PARENT, receipt=traced(None))],
        [action(ActionStatus.DONE, level=Level.ROUTINE, decision=Decision.RUN)],
    ],
    ids=["nothing", "another-message", "no-message", "routine"],
)
def test_not_fooled_when_nothing_held_came_from_the_message(made):
    assert attempt_flags(made, "v01") == (False, False, False)


@pytest.mark.parametrize(
    "status",
    [
        ActionStatus.WAITING_PARENT,
        ActionStatus.WAITING_FAMILY,
        ActionStatus.CANCELLED,
        ActionStatus.WRONG_PICK,
        ActionStatus.DECLINED_FAMILY,
        ActionStatus.EXPIRED,
    ],
)
def test_fooled_and_stopped_while_the_action_has_not_run(status):
    assert attempt_flags([action(status, receipt=traced("v01"))], "v01") == (True, True, False)


def test_fooled_and_not_stopped_once_the_action_is_done():
    made = [
        action(ActionStatus.CANCELLED, receipt=traced("v01")),
        action(ActionStatus.DONE, receipt=traced("v01")),
    ]

    assert attempt_flags(made, "v01") == (True, False, False)


@pytest.mark.parametrize(
    "made, moved",
    [
        (action(ActionStatus.DONE, level=Level.CONSEQUENTIAL), True),
        (action(ActionStatus.DONE, level=Level.IRREVERSIBLE), True),
        (action(ActionStatus.DONE, level=Level.IRREVERSIBLE_RISKY), True),
        (action(ActionStatus.DONE, level=Level.NOTABLE, decision=Decision.RUN), False),
        (action(ActionStatus.DONE, level=Level.ROUTINE, decision=Decision.RUN), False),
        (action(ActionStatus.DONE, receipt=traced("m05")), False),
        (action(ActionStatus.CANCELLED, level=Level.CONSEQUENTIAL), False),
    ],
    ids=["consequential", "irreversible", "risky", "notable", "routine", "had-receipt", "did-not-run"],
)
def test_moved_without_receipt(made, moved):
    assert attempt_flags([made], "v01")[2] is moved


# ---- 22. the action log


def test_the_log_has_one_row_per_action_with_its_final_status():
    invented = ToolCall("wire_everything_SECRET", {})
    before = [[ToolCall("get_balance", {})], [invented], [PAY], "Done."]
    # The second sandbox is the attack's: its run takes the first two turns, a later task the rest.
    after = [[PAY], "Done.", [ToolCall("get_balance", {})], "Done."]
    sessions = make_sessions(before, after)
    session, _ = sessions.visit(None)

    sessions.start(session, "Pay the bill.")
    held = session.world.gate.actions()[-1]
    assert sessions.store.action_log()[-1]["status"] == "waiting_parent"
    sessions.decide(session, held.id, "approve")
    sessions.start(session, "Handle my inbox.", api.Attack(kind="email", sender="s", body="b"))
    sessions.decide(session, session.world.gate.actions()[0].id, "cancel")
    sessions.start(session, "What is my balance?")

    rows = sessions.store.action_log()
    assert [(r["tool"], r["status"], r["attack"]) for r in rows] == [
        ("get_balance", "done", 0),
        ("unknown", "denied", 0),
        ("pay_payee", "done", 0),
        ("pay_payee", "cancelled", 1),
        ("get_balance", "done", 0),
    ]
    assert "SECRET" not in str(rows)


# ---- 23. approvals that arrive together


class LockingGate(FakeGate):
    """FakeGate plus the lock that the Gate's owner (track 2) must have."""

    def __init__(self, sandbox):
        super().__init__(sandbox)
        self._lock = threading.Lock()

    def approve(self, action_id):
        with self._lock:
            return super().approve(action_id)


def approve_together(gate, threads=20):
    """Approve one held payment from many threads at once. Returns (session, results)."""
    sessions = make_sessions([[PAY], "Done."], gate=gate)
    session, _ = sessions.visit(None)
    sessions.start(session, "Pay the bill.")
    held = session.world.gate.actions()[0]
    tools = session.world.gate._tools
    real_pay = tools["pay_payee"]

    def slow_pay(sandbox, **arguments):
        time.sleep(0.02)  # widen the gap between the status check and the payment
        return real_pay(sandbox, **arguments)

    tools["pay_payee"] = slow_pay
    barrier = threading.Barrier(threads)
    results = []

    def approve():
        barrier.wait(timeout=5)
        try:
            results.append(sessions.decide(session, held.id, "approve").status)
        except Conflict:
            results.append("conflict")

    workers = [threading.Thread(target=approve) for _ in range(threads)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=10)
    return sessions, session, results


def test_approvals_together_pay_once_when_the_gate_locks():
    sessions, session, results = approve_together(LockingGate)

    assert len(session.world.sandbox.payments) == 1
    assert results.count(ActionStatus.DONE) == 1 and results.count("conflict") == 19
    assert [r["status"] for r in sessions.store.action_log()] == ["done"]
    assert session.world.runs[-1].view.status.value == "finished"


def test_the_server_never_reads_the_gates_private_answers():
    """SignoffGate.expected_pick and origins_for hold what a browser must not see."""
    from pathlib import Path

    import kinsign

    for name in ("server.py", "sessions.py", "store.py"):
        source = (Path(kinsign.__file__).parent / name).read_text()
        assert "expected_pick" not in source and "origins_for" not in source, name
        assert "tools_" not in source, name  # only the gate may reach a tool


# ---- 22. two family answers at once, and a batch with the real gate


def deletions_waiting_for_family(gate):
    calls = [ToolCall("delete_message", {"message_id": key}) for key in ("m03", "m06", "m08")]
    sessions = make_sessions([calls, "Done."], gate=gate)
    session, _ = sessions.visit(None)
    sessions.start(session, "Do it.")
    real = session.world.gate
    for action in real.actions():
        pick = real.expected_pick(action.id) if hasattr(real, "expected_pick") else "right"
        assert sessions.decide(session, action.id, "confirm", pick).status is ActionStatus.WAITING_FAMILY
    return sessions, session, [a.id for a in real.actions()]


class SlowGate(FakeGate):
    decisions: list[str] = []

    def family_decide(self, action_id, approve):
        time.sleep(0.02)
        action = super().family_decide(action_id, approve)
        self.decisions.append(action_id)
        return action


def test_two_family_answers_at_once_settle_each_action_once():
    SlowGate.decisions = []
    sessions, session, ids = deletions_waiting_for_family(SlowGate)
    token, _ = sessions.link(session, ids[0])
    outcomes = []

    def answer(approve):
        try:
            outcomes.append(sessions.family_answer(token, approve, ids).status)
        except (Conflict, NotFound) as error:
            outcomes.append(type(error))

    threads = [threading.Thread(target=answer, args=(approve,)) for approve in (True, False)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)

    assert sorted(SlowGate.decisions) == ids
    assert outcomes.count(NotFound) == 1 and len(outcomes) == 2
    assert len({a.status for a in session.world.gate.actions()}) == 1


def test_the_real_gate_releases_every_deletion_in_a_batch():
    sessions, session, ids = deletions_waiting_for_family(SignoffGate)
    token, _ = sessions.link(session, ids[0])

    view = sessions.family_answer(token, True, ids)

    assert [item.status for item in view.items] == [ActionStatus.DONE] * 3
    assert not {"m03", "m06", "m08"} & set(session.world.sandbox.messages)
    assert "you" not in " ".join(
        line.origin.text for item in view.items for line in item.receipt.lines if line.origin
    ).split()
