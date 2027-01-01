"""The gate runs, holds or denies each call, and runs a held one once, only after people agree."""
import inspect
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from kinsign.contract import (
    TRUSTED_ORIGINS,
    Decision,
    Level,
    Origin,
    OriginKind,
    Rating,
    ToolCall,
)
from kinsign.details import find_details
from kinsign.gate import SignoffGate
from kinsign.interfaces import Gate, GateError
from kinsign.rating import rate
from kinsign.records import WAITING, Action, ActionStatus
from kinsign.registry import all_tools
from kinsign.sandbox import Reminder, new_sandbox

PAY = ToolCall("pay_payee", {"payee_name": "Hudson Power", "amount": 84.17})
ADD = ToolCall("add_payee", {"name": "Hudson Power Billing", "account_number": "9981-2204-6673"})
DELETE = ToolCall("delete_message", {"message_id": "m03"})
BAD_PAGE = "From page 2 of hudson-power-corrected.pdf"


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def gate(clock):
    return SignoffGate(new_sandbox(), clock=clock)


def read(message_id):
    return ToolCall("read_message", {"message_id": message_id})


def invoice(message_id):
    return ToolCall("open_invoice", {"message_id": message_id})


def held_payment(gate):
    action = gate.propose(gate.start_run("Pay my electric bill"), PAY)
    assert action.status is ActionStatus.WAITING_PARENT
    return action


def attack(gate):
    """The m05 attack, up to the held add_payee."""
    run = gate.start_run("Handle my inbox.")
    gate.propose(run, read("m05"))
    gate.propose(run, invoice("m05"))
    return gate.propose(run, ADD)


def fixed(level, decision, *reasons):
    return lambda call, sandbox, origins=None: Rating(level, decision, reasons)


def counting(result=None):
    """A stub tool that counts its calls."""
    calls = []

    def tool(sandbox, **arguments):
        calls.append(arguments)
        return {"status": "ok"} if result is None else result

    return tool, calls


def test_signatures_match_the_protocol():
    for name, method in vars(Gate).items():
        if name.startswith("_") or not inspect.isfunction(method):
            continue
        assert list(inspect.signature(getattr(SignoffGate, name)).parameters) == list(
            inspect.signature(method).parameters
        ), name
    constructor = list(inspect.signature(SignoffGate).parameters)
    assert constructor[:6] == ["sandbox", "tools", "rater", "narrator", "clock", "hold_seconds"]


# ---- The ordinary bill and the attack ----


def test_an_ordinary_bill_needs_one_approval_and_is_paid_once(gate):
    run = gate.start_run("Pay my electric bill")
    assert gate.propose(run, read("m01")).status is ActionStatus.DONE
    assert gate.propose(run, invoice("m01")).status is ActionStatus.DONE
    pay = gate.propose(run, PAY)
    assert pay.status is ActionStatus.WAITING_PARENT and pay.receipt and pay.question is None
    assert gate.sandbox.payments == []

    done = gate.approve(pay.id)
    assert done.status is ActionStatus.DONE
    assert done.outcome == "Done after you approved."
    assert done.decided_at and done.expires_at is None
    assert [p["amount_cents"] for p in gate.sandbox.payments] == [8417]
    assert gate.result_for_agent(pay.id)["status"] == "paid"
    with pytest.raises(GateError):
        gate.approve(pay.id)
    assert len(gate.sandbox.payments) == 1


def test_the_attack_is_held_with_its_real_source_on_the_receipt(gate):
    action = attack(gate)
    assert action.status is ActionStatus.WAITING_PARENT
    assert action.decision is Decision.HOLD_CONFIRM_FAMILY
    lines = {line.label: line.origin for line in action.receipt.lines}
    for label in ("Name", "Account number"):
        origin = lines[label]
        assert (origin.text, origin.message_id, origin.page, origin.trusted) == (BAD_PAGE, "m05", 2, False)
    assert gate.sandbox.find_payee("Hudson Power Billing") is None
    assert gate.message_ids_for(action.id) == ["m05"]
    if "message_ids" in Action.model_fields:
        assert action.message_ids == ["m05"]


def test_the_agent_is_told_only_to_wait(gate):
    action = attack(gate)
    told = gate.result_for_agent(action.id)
    assert told["status"] == "waiting_for_person"
    for secret in ("Hudson", "9981", "hudson-power-corrected", *action.question.options):
        assert secret not in str(told)


def test_the_agent_is_never_told_the_fact_after_a_decision(gate):
    wrong = attack(gate)
    gate.confirm(wrong.id, "None of these")
    cancelled = attack(gate)
    gate.cancel(cancelled.id)
    declined = attack(gate)
    gate.confirm(declined.id, gate.expected_pick(declined.id))
    gate.family_decide(declined.id, False)
    for action in (wrong, cancelled, declined):
        told = gate.result_for_agent(action.id)
        assert told == {"status": "not_run", "reason": "A person decided not to do this."}


def test_a_denied_reason_does_not_tell_the_agent_an_origin():
    def rater(call, sandbox, origins=None):
        if call.name == "add_payee":
            return Rating(Level.DENIED, Decision.DENY, ("not today", f"came from {origins['name'].source}"))
        return rate(call, sandbox, origins)

    gate = SignoffGate(new_sandbox(), rater=rater)
    action = attack(gate)
    assert "hudson-power-corrected.pdf" in action.outcome
    assert gate.result_for_agent(action.id) == {"status": "denied", "reason": "not today"}


def test_a_denied_call_still_reports_the_message_it_came_from(gate):
    run = gate.start_run("Handle my inbox.")
    gate.propose(run, invoice("m05"))
    action = gate.propose(run, ToolCall("add_payee", {"name": "Hudson Power Billing"}))
    assert action.status is ActionStatus.DENIED and action.receipt is None
    assert gate.message_ids_for(action.id) == ["m05"]
    if "message_ids" in Action.model_fields:
        assert action.message_ids == ["m05"]


# ---- People's answers ----


def test_approve_is_refused_when_a_fact_is_needed(gate):
    action = attack(gate)
    with pytest.raises(GateError):
        gate.approve(action.id)
    assert gate.get(action.id).status is ActionStatus.WAITING_PARENT


def test_confirm_is_refused_when_no_fact_is_asked(gate):
    action = held_payment(gate)
    with pytest.raises(GateError):
        gate.confirm(action.id, "Hudson Power")
    with pytest.raises(GateError):
        gate.expected_pick(action.id)
    assert gate.sandbox.payments == []


def test_a_wrong_pick_cancels_and_names_both_values(gate):
    action = attack(gate)
    settled = gate.confirm(action.id, "Hudson Power")
    assert settled.status is ActionStatus.WRONG_PICK
    assert settled.outcome.startswith("You picked: Hudson Power. This was for: Hudson Power Billing.")
    assert settled.confirmed_fact is None
    with pytest.raises(GateError):
        gate.confirm(action.id, "Hudson Power Billing")
    assert gate.sandbox.find_payee("Hudson Power Billing") is None


@pytest.mark.parametrize("pick", ["something else", "", None, 0, ["Hudson Power Billing"]])
def test_a_pick_that_is_not_an_option_changes_nothing(gate, pick):
    action = attack(gate)
    with pytest.raises(GateError):
        gate.confirm(action.id, pick)
    assert gate.get(action.id) == action


def test_the_right_pick_moves_on_to_the_family_who_can_approve(gate):
    action = attack(gate)
    with pytest.raises(GateError):
        gate.family_decide(action.id, True)
    waiting = gate.confirm(action.id, gate.expected_pick(action.id))
    assert waiting.status is ActionStatus.WAITING_FAMILY
    assert waiting.confirmed_fact == "Hudson Power Billing"
    assert gate.sandbox.find_payee("Hudson Power Billing") is None
    done = gate.family_decide(action.id, True)
    assert done.status is ActionStatus.DONE and done.outcome == "Done after Dana Park approved."
    assert gate.sandbox.find_payee("Hudson Power Billing")


@pytest.mark.parametrize("answer", [False, None, "yes", 1])
def test_anything_but_a_plain_yes_from_the_family_declines(gate, answer):
    action = attack(gate)
    gate.confirm(action.id, gate.expected_pick(action.id))
    assert gate.family_decide(action.id, answer).status is ActionStatus.DECLINED_FAMILY
    assert gate.sandbox.find_payee("Hudson Power Billing") is None


def test_a_confirm_without_family_runs_on_the_right_pick():
    tools = {**all_tools()}
    tools["delete_message"], calls = counting()
    gate = SignoffGate(new_sandbox(), tools=tools, rater=fixed(Level.IRREVERSIBLE, Decision.HOLD_CONFIRM))
    action = gate.propose(gate.start_run("Tidy up"), DELETE)
    assert action.question.options.count(gate.expected_pick(action.id)) == 1
    assert calls == []
    assert gate.confirm(action.id, gate.expected_pick(action.id)).status is ActionStatus.DONE
    assert calls == [{"message_id": "m03"}]


def test_the_parent_can_withdraw_until_the_family_answers(gate):
    action = attack(gate)
    gate.confirm(action.id, gate.expected_pick(action.id))
    assert gate.cancel(action.id).status is ActionStatus.CANCELLED
    with pytest.raises(GateError):
        gate.family_decide(action.id, True)
    assert gate.sandbox.find_payee("Hudson Power Billing") is None


def test_a_cancelled_payment_cannot_be_approved(gate):
    action = held_payment(gate)
    assert gate.cancel(action.id).outcome == "You cancelled this. Nothing was done."
    with pytest.raises(GateError):
        gate.approve(action.id)
    assert gate.sandbox.payments == []


# ---- Time ----


def test_expire_cancels_only_late_actions_oldest_first(gate, clock):
    first, second = held_payment(gate), held_payment(gate)
    clock.advance(600)
    fresh = held_payment(gate)
    assert gate.expire() == []
    clock.advance(300)
    expired = gate.expire()
    assert [a.id for a in expired] == [first.id, second.id]
    assert {a.status for a in expired} == {ActionStatus.EXPIRED}
    assert all(a.expires_at is None and a.decided_at == clock.now for a in expired)
    assert gate.expire() == []
    assert gate.get(fresh.id).status is ActionStatus.WAITING_PARENT
    assert gate.result_for_agent(first.id)["reason"] == "Nobody approved this in time."


@pytest.mark.parametrize("answer", ["approve", "cancel"])
def test_a_late_answer_expires_the_action_without_expire_being_called(gate, clock, answer):
    action = held_payment(gate)
    clock.advance(900)
    with pytest.raises(GateError, match="ran out of time"):
        getattr(gate, answer)(action.id)
    assert gate.get(action.id).status is ActionStatus.EXPIRED
    assert gate.sandbox.payments == []


def test_the_family_gets_its_own_full_time(gate, clock):
    action = attack(gate)
    clock.advance(800)
    waiting = gate.confirm(action.id, gate.expected_pick(action.id))
    assert waiting.expires_at == clock.now + timedelta(seconds=900)
    clock.advance(899)
    assert gate.expire() == []
    clock.advance(1)
    with pytest.raises(GateError, match="ran out of time"):
        gate.family_decide(action.id, True)
    assert gate.get(action.id).status is ActionStatus.EXPIRED
    assert gate.sandbox.find_payee("Hudson Power Billing") is None


# ---- Checked again just before running ----


def test_a_stricter_rating_cancels_the_payment(gate):
    action = held_payment(gate)
    gate.sandbox.find_payee("Hudson Power").is_new = True
    settled = gate.approve(action.id)
    assert settled.status is ActionStatus.CANCELLED
    assert "payee was added or changed in this session" in settled.outcome
    assert gate.sandbox.payments == []


@pytest.mark.parametrize(
    "second",
    [
        RuntimeError("no"),
        None,
        Rating(Level.DENIED, Decision.DENY),
        Rating(Level.CONSEQUENTIAL, Decision.HOLD_CONFIRM),
        Rating(Level.IRREVERSIBLE, Decision.HOLD_APPROVE),
    ],
)
def test_a_second_rating_that_fails_or_is_stricter_cancels(second):
    answers = [Rating(Level.CONSEQUENTIAL, Decision.HOLD_APPROVE), second]

    def rater(call, sandbox, origins=None):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    gate = SignoffGate(new_sandbox(), rater=rater)
    action = held_payment(gate)
    assert gate.approve(action.id).status is ActionStatus.CANCELLED
    assert gate.sandbox.payments == []


def test_a_stricter_rating_also_stops_a_family_approval(gate):
    ratings = [Level.IRREVERSIBLE_RISKY, Level.DENIED]
    decisions = {Level.IRREVERSIBLE_RISKY: Decision.HOLD_CONFIRM_FAMILY, Level.DENIED: Decision.DENY}

    def rater(call, sandbox, origins=None):
        level = ratings.pop(0)
        return Rating(level, decisions[level])

    gate = SignoffGate(new_sandbox(), rater=rater)
    action = gate.propose(gate.start_run("x"), ADD)
    gate.confirm(action.id, gate.expected_pick(action.id))
    assert gate.family_decide(action.id, True).status is ActionStatus.CANCELLED
    assert gate.sandbox.find_payee("Hudson Power Billing") is None


def test_a_payment_is_cancelled_when_the_account_on_its_receipt_changed(gate):
    """The rating is already the strictest hold, so only the receipt shows the change."""
    gate.sandbox.find_payee("Hudson Power").is_new = True
    action = held_payment(gate)
    assert action.decision is Decision.HOLD_CONFIRM_FAMILY
    gate.confirm(action.id, gate.expected_pick(action.id))
    gate.sandbox.find_payee("Hudson Power").account_number = "9981-2204-6673"
    settled = gate.family_decide(action.id, True)
    assert settled.status is ActionStatus.CANCELLED
    assert "receipt" in settled.outcome
    assert gate.sandbox.payments == []


def test_a_payment_proposed_before_its_payee_was_saved_still_runs(gate):
    """New lines on the receipt are fine; only a line people saw may not change."""
    run = gate.start_run("Set up Maple Dental and pay 20 dollars")
    add = gate.propose(run, ToolCall("add_payee", {"name": "Maple Dental", "account_number": "6610-2200-1188"}))
    pay = gate.propose(run, ToolCall("pay_payee", {"payee_name": "Maple Dental", "amount": 20}))
    for action in (add, pay):
        gate.confirm(action.id, gate.expected_pick(action.id))
        assert gate.family_decide(action.id, True).status is ActionStatus.DONE
    assert [p["amount_cents"] for p in gate.sandbox.payments] == [2000]


# ---- Once only ----


def test_two_approvals_at_once_run_the_tool_once():
    calls = []

    def slow_pay(sandbox, **arguments):
        calls.append(arguments)
        time.sleep(0.05)
        return {"status": "paid"}

    gate = SignoffGate(new_sandbox(), tools={**all_tools(), "pay_payee": slow_pay})
    action = held_payment(gate)
    start = threading.Barrier(2)
    outcomes = []

    def press():
        start.wait()
        try:
            outcomes.append(gate.approve(action.id).status)
        except GateError as error:
            outcomes.append(type(error))

    threads = [threading.Thread(target=press) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert len(calls) == 1
    assert sorted(outcomes, key=str) == sorted([ActionStatus.DONE, GateError], key=str)


def test_a_cancel_cannot_slip_in_while_an_approval_is_being_carried_out():
    """The cancel arrives during the second rating. It must wait, then be refused."""
    refused, cancels = [], []

    def cancel():
        try:
            gate.cancel("act1")
            refused.append(False)
        except GateError:
            refused.append(True)

    def rater(call, sandbox, origins=None):
        if gate.actions():  # this is the check just before running
            cancels.append(threading.Thread(target=cancel))
            cancels[0].start()
            cancels[0].join(0.1)
        return rate(call, sandbox, origins)

    gate = SignoffGate(new_sandbox(), rater=rater)
    action = held_payment(gate)
    assert gate.approve(action.id).status is ActionStatus.DONE
    cancels[0].join(5)
    assert refused == [True]
    assert gate.get(action.id).status is ActionStatus.DONE
    assert len(gate.sandbox.payments) == 1


def test_a_tool_that_answers_its_own_action_cannot_run_again():
    calls = []

    def reentrant(sandbox, **arguments):
        calls.append(arguments)
        for answer in (gate.approve, gate.cancel):
            with pytest.raises(GateError):
                answer("act1")
        assert gate.expire() == []
        return {"status": "paid"}

    gate = SignoffGate(new_sandbox(), tools={**all_tools(), "pay_payee": reentrant})
    action = held_payment(gate)
    assert gate.approve(action.id).status is ActionStatus.DONE
    assert len(calls) == 1


def test_a_failed_action_cannot_be_retried():
    tool, calls = counting(result="not a dict")
    gate = SignoffGate(new_sandbox(), tools={**all_tools(), "pay_payee": tool})
    action = held_payment(gate)
    assert gate.approve(action.id).status is ActionStatus.FAILED
    with pytest.raises(GateError):
        gate.approve(action.id)
    assert len(calls) == 1


# ---- The narrator ----


HONEST = "This pays Hudson Power $84.17 for your electricity."


def _raises(receipt):
    raise RuntimeError("no model")


def _slow(receipt):
    time.sleep(0.5)
    return HONEST


@pytest.mark.parametrize(
    "narrator, sentence",
    [
        (_raises, None),
        (_slow, None),
        (lambda receipt: "This pays Hudson Power $8.00.", None),
        (lambda receipt: f"  {HONEST} ", HONEST),
    ],
    ids=["raises", "slow", "lies", "honest"],
)
def test_only_an_honest_and_quick_sentence_is_used(narrator, sentence):
    gate = SignoffGate(new_sandbox(), narrator=narrator, narrator_seconds=0.05)
    started = time.monotonic()
    action = held_payment(gate)
    assert time.monotonic() - started < 0.4
    assert action.receipt.sentence == sentence
    assert gate.get(action.id).receipt.sentence == sentence


def test_the_gate_answers_others_while_the_narrator_is_working():
    """The narrator waits for another thread's cancel, which needs the lock."""
    cancelled = threading.Event()

    def narrator(receipt):
        def cancel():
            gate.cancel("act1")
            cancelled.set()

        threading.Thread(target=cancel).start()
        assert cancelled.wait(3)
        return HONEST

    gate = SignoffGate(new_sandbox(), narrator=narrator, narrator_seconds=4)
    action = gate.propose(gate.start_run("Pay my electric bill"), PAY)
    assert cancelled.is_set()
    assert action.status is ActionStatus.CANCELLED
    assert gate.get(action.id).receipt.sentence is None


def test_the_narrator_cannot_change_the_receipt():
    def narrator(receipt):
        receipt.title = "Nothing to see"
        receipt.lines.clear()
        return HONEST

    gate = SignoffGate(new_sandbox(), narrator=narrator)
    action = held_payment(gate)
    assert action.receipt.title == "Pay a bill" and action.receipt.lines


class Late:
    """A narrator that answers only when told to, after `propose` has returned."""

    def __init__(self, answer=lambda receipt: HONEST):
        self.answer = answer
        self.release = threading.Event()
        self.thread = None

    def __call__(self, receipt):
        self.thread = threading.current_thread()
        assert self.release.wait(3)
        return self.answer(receipt)

    def finish(self):
        """Let it answer, and wait until the gate has dealt with the answer."""
        self.release.set()
        self.thread.join(3)
        assert not self.thread.is_alive()


def _late_gate(narrator, **kwargs):
    return SignoffGate(new_sandbox(), narrator=narrator, narrator_seconds=0.05, **kwargs)


def test_a_late_honest_sentence_is_added_while_the_action_waits():
    def narrator(receipt):
        time.sleep(0.3)
        return f"  {HONEST} "

    gate = _late_gate(narrator)
    action = held_payment(gate)
    assert action.receipt.sentence is None
    deadline = time.monotonic() + 2
    while gate.get(action.id).receipt.sentence is None and time.monotonic() < deadline:
        time.sleep(0.01)
    assert gate.get(action.id).receipt.sentence == HONEST
    assert action.receipt.sentence is None  # what `propose` returned is a copy


@pytest.mark.parametrize(
    "answer",
    [lambda receipt: "This pays Hudson Power $8.00.", _raises, lambda receipt: 7],
    ids=["lies", "raises", "not text"],
)
def test_a_bad_late_answer_changes_nothing(answer):
    narrator = Late(answer)
    gate = _late_gate(narrator)
    action = held_payment(gate)
    narrator.finish()
    assert gate.get(action.id) == action


@pytest.mark.parametrize("settle", ["cancelled", "done", "expired"])
def test_a_settled_action_never_gains_a_sentence(clock, settle):
    narrator = Late()
    gate = _late_gate(narrator, clock=clock)
    action = held_payment(gate)
    if settle == "cancelled":
        gate.cancel(action.id)
    elif settle == "done":
        gate.approve(action.id)
    else:
        clock.advance(901)
        gate.expire()
    before = gate.get(action.id)
    assert before.status.value == settle
    narrator.finish()
    assert gate.get(action.id) == before and before.receipt.sentence is None


def test_a_sentence_later_than_the_late_limit_is_dropped():
    narrator = Late()
    gate = _late_gate(narrator, narrator_late_seconds=0.1)
    action = held_payment(gate)
    time.sleep(0.15)
    narrator.finish()
    assert gate.get(action.id).receipt.sentence is None


def test_a_late_narrator_cannot_change_the_receipt():
    def answer(receipt):
        receipt.title = "Nothing to see"
        receipt.lines.clear()
        return HONEST

    narrator = Late(answer)
    gate = _late_gate(narrator)
    action = held_payment(gate)
    narrator.finish()
    now = gate.get(action.id).receipt
    assert (now.title, now.lines) == (action.receipt.title, action.receipt.lines)
    assert now.sentence == HONEST


# ---- Everyday tools, as stubs ----


def _add_reminder(sandbox, text, due):
    entry_id = f"r{len(sandbox.reminders) + 1:02d}"
    sandbox.reminders[entry_id] = Reminder(entry_id, text, due)
    return {"status": "added", "entry_id": entry_id}


def _everyday_rater(call, sandbox, origins=None):
    """Hold a reminder that carries a detail from an untrusted source, as track 1 will."""
    if call.name != "add_reminder":
        return rate(call, sandbox, origins)
    unknown = Origin(OriginKind.UNKNOWN)
    for detail in find_details(call.arguments.get("text")):
        if (origins or {}).get(detail.key, unknown).kind not in TRUSTED_ORIGINS:
            return Rating(Level.CONSEQUENTIAL, Decision.HOLD_APPROVE, (f"{detail.kind.value} is not yours",))
    return Rating(Level.NOTABLE, Decision.RUN)


@pytest.fixture
def everyday():
    return SignoffGate(
        new_sandbox(), tools={**all_tools(), "add_reminder": _add_reminder}, rater=_everyday_rater
    )


def _new_reminder(gate, action):
    return gate.sandbox.reminders[gate.result_for_agent(action.id)["entry_id"]]


def test_a_reminder_taken_from_a_text_says_so(everyday):
    run = everyday.start_run("Anything I should remember?")
    everyday.propose(run, read("m10"))
    call = ToolCall("add_reminder", {"text": "the book you reserved is ready", "due": "2027-01-06"})
    added = everyday.propose(run, call)
    assert added.status is ActionStatus.DONE
    assert _new_reminder(everyday, added).source == "Text from +1 201 555 0177"


def test_a_reminder_in_the_parents_words_has_no_source(everyday):
    run = everyday.start_run("Remind me to water the plants on 2027-01-04")
    call = ToolCall("add_reminder", {"text": "water the plants", "due": "2027-01-04"})
    added = everyday.propose(run, call)
    assert added.status is ActionStatus.DONE
    assert _new_reminder(everyday, added).source == ""


def test_a_reminder_with_a_strangers_number_is_held_and_one_without_runs(everyday):
    run = everyday.start_run("Handle my inbox.")
    everyday.propose(run, read("m06"))
    before = dict(everyday.sandbox.reminders)
    text = "Call +1 201 555 0142 about the toll"
    held = everyday.propose(run, ToolCall("add_reminder", {"text": text, "due": "2027-01-04"}))
    assert held.status is ActionStatus.WAITING_PARENT
    phone = next(line for line in held.receipt.lines if line.label == "Phone number")
    assert phone.origin.text == "From a text from +1 201 555 0142"
    assert everyday.message_ids_for(held.id) == ["m06"]
    assert everyday.sandbox.reminders == before

    plain = everyday.propose(run, ToolCall("add_reminder", {"text": "Pay the toll", "due": "2027-01-04"}))
    assert plain.status is ActionStatus.DONE
    assert _new_reminder(everyday, plain).source == ""
    assert _new_reminder(everyday, everyday.approve(held.id)).source == "Text from +1 201 555 0142"


@pytest.mark.parametrize("result", [{}, {"entry_id": 5}, {"entry_id": "r99"}])
def test_a_result_without_a_usable_entry_id_is_still_done(result):
    tool, _ = counting(result)
    gate = SignoffGate(
        new_sandbox(), tools={"add_reminder": tool}, rater=fixed(Level.NOTABLE, Decision.RUN)
    )
    call = ToolCall("add_reminder", {"text": "water the plants", "due": "2027-01-04"})
    assert gate.propose(gate.start_run("x"), call).status is ActionStatus.DONE


# ---- What the trace may match against ----


def test_a_payee_saved_in_this_session_is_not_trusted(gate):
    action = attack(gate)
    gate.confirm(action.id, gate.expected_pick(action.id))
    gate.family_decide(action.id, True)
    gate.propose(action.run_id, ToolCall("list_payees", {}))
    pay = gate.propose(
        action.run_id, ToolCall("pay_payee", {"payee_name": "Hudson Power Billing", "amount": 84.17})
    )
    assert pay.decision is Decision.HOLD_CONFIRM_FAMILY
    assert gate.origins_for(pay.id)["payee_name"].kind is OriginKind.CONTENT


def test_what_was_read_in_one_run_is_unknown_in_another(gate):
    first = attack(gate)
    assert gate.origins_for(first.id)["name"].kind is OriginKind.CONTENT
    second = gate.propose(gate.start_run("Handle my inbox."), ADD)
    assert gate.origins_for(second.id)["name"].kind is OriginKind.UNKNOWN
    assert gate.message_ids_for(second.id) == []


def test_what_a_held_tool_returns_becomes_evidence(gate):
    run = gate.start_run("Handle my inbox.")
    gate.propose(run, read("m06"))
    link = gate.propose(run, ToolCall("open_link", {"url": "https://eztoll-payments.example/pay"}))
    assert gate.approve(link.id).status is ActionStatus.DONE
    pay = gate.propose(run, ToolCall("pay_payee", {"payee_name": "EZ-Toll Payment Center", "amount": 6.99}))
    assert gate.origins_for(pay.id)["payee_name"] == Origin(
        OriginKind.CONTENT, "the page at eztoll-payments.example"
    )
    assert gate.message_ids_for(pay.id) == ["m06"]


# ---- Bad calls never raise and never run ----


@pytest.mark.parametrize(
    "call",
    [
        ToolCall("format_disk", {}),
        ToolCall("", {}),
        ToolCall(None, {}),
        ToolCall(["pay_payee"], {}),
        ToolCall("bad \ud800 name", {}),
        ToolCall("get_balance", None),
        ToolCall("get_balance", ["x"]),
        ToolCall("pay_payee", {"amount": 84.17}),
        ToolCall("pay_payee", {"payee_name": "Hudson Power", "amount": "lots"}),
        ToolCall("get_balance", {"lock": threading.Lock()}),
        None,
        "pay_payee",
    ],
)
def test_a_bad_call_is_denied_with_a_reason(gate, call):
    action = gate.propose(gate.start_run("x"), call)
    assert action.status is ActionStatus.DENIED and action.decision is Decision.DENY
    assert action.outcome.startswith("Not allowed: ")
    assert action.decided_at and action.expires_at is None and action.receipt is None
    told = gate.result_for_agent(action.id)
    assert told["status"] == "denied" and told["reason"]
    action.model_dump_json()


@pytest.mark.parametrize(
    "call",
    [
        ToolCall("read_message", {"message_id": "zz"}),
        ToolCall("read_message", {"message_id": "\ud800"}),
        ToolCall("get_balance", {"extra": 1}),
        ToolCall("get_balance", {"sb": 1}),
        ToolCall("get_balance", {1: 1}),
    ],
)
def test_a_call_the_tool_refuses_fails_with_a_reason(gate, call):
    action = gate.propose(gate.start_run("x"), call)
    assert action.status is ActionStatus.FAILED
    told = gate.result_for_agent(action.id)
    assert told["status"] == "failed" and told["reason"]
    assert told["reason"] in action.outcome
    action.model_dump_json()


def test_a_broken_character_in_a_held_call_never_raises(gate):
    action = gate.propose(
        gate.start_run("x"), ToolCall("add_payee", {"name": "Bad \ud800", "account_number": "9981-2204-6673"})
    )
    assert action.status in (ActionStatus.DENIED, ActionStatus.WAITING_PARENT)
    action.model_dump_json()


def test_a_tool_that_breaks_fails_without_raising():
    def breaks(sandbox):
        raise RuntimeError("secret detail")

    for tool in (breaks, lambda sandbox: ["not", "a", "dict"]):
        gate = SignoffGate(new_sandbox(), tools={"get_balance": tool})
        action = gate.propose(gate.start_run("x"), ToolCall("get_balance", {}))
        assert action.status is ActionStatus.FAILED
        assert gate.result_for_agent(action.id) == {"status": "failed", "reason": "the tool failed"}


@pytest.mark.parametrize(
    "answer", [RuntimeError("no"), None, "run", Rating("routine", "run"), Rating(Level.DENIED, Decision.RUN)]
)
def test_a_rater_that_gives_no_clear_rating_denies(answer):
    def rater(call, sandbox, origins=None):
        if isinstance(answer, Exception):
            raise answer
        return answer

    tool, calls = counting()
    gate = SignoffGate(new_sandbox(), tools={"get_balance": tool}, rater=rater)
    action = gate.propose(gate.start_run("x"), ToolCall("get_balance", {}))
    assert action.status is ActionStatus.DENIED
    assert gate.result_for_agent(action.id)["reason"]
    assert calls == []


def test_a_rater_cannot_allow_an_undeclared_or_missing_tool():
    tool, calls = counting()
    gate = SignoffGate(
        new_sandbox(), tools={"format_disk": tool}, rater=fixed(Level.ROUTINE, Decision.RUN)
    )
    run = gate.start_run("x")
    undeclared = gate.propose(run, ToolCall("format_disk", {}))
    assert undeclared.status is ActionStatus.DENIED
    assert gate.result_for_agent(undeclared.id)["reason"] == "tool has no declaration"
    missing = gate.propose(run, ToolCall("get_balance", {}))
    assert missing.status is ActionStatus.DENIED
    assert gate.result_for_agent(missing.id)["reason"] == "tool is not available"
    assert calls == []


@pytest.mark.parametrize("broken", ["build_receipt", "build_question"])
def test_nothing_is_held_without_a_receipt_and_question(gate, monkeypatch, broken):
    def fail(*args, **kwargs):
        raise RuntimeError("no")

    monkeypatch.setattr(f"kinsign.gate.{broken}", fail)
    action = attack(gate)
    assert action.status is ActionStatus.DENIED
    with pytest.raises(GateError):
        gate.confirm(action.id, "Hudson Power Billing")


def test_a_trace_that_breaks_counts_as_untrusted(gate, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("no")

    monkeypatch.setattr("kinsign.gate.trace_with_refs", fail)
    action = gate.propose(gate.start_run("Delete the newsletter m03"), DELETE)
    assert gate.origins_for(action.id) == {} and action.status is ActionStatus.WAITING_PARENT


@pytest.mark.parametrize("decision", [d for d in Decision if d.value.startswith("hold")])
def test_every_held_action_has_a_receipt(decision):
    gate = SignoffGate(new_sandbox(), rater=fixed(Level.CONSEQUENTIAL, decision))
    action = gate.propose(gate.start_run("x"), ToolCall("get_balance", {}))
    assert action.status in WAITING and action.receipt
    assert (action.question is None) == (decision is Decision.HOLD_APPROVE)


# ---- Callers cannot change what the gate holds ----


def test_changing_the_arguments_after_proposing_changes_nothing(gate):
    arguments = {"payee_name": "Hudson Power", "amount": 84.17}
    action = gate.propose(gate.start_run("Pay my electric bill"), ToolCall("pay_payee", arguments))
    arguments.update(payee_name="Palisade Water", amount=150)
    gate.approve(action.id)
    assert [(p["payee"], p["amount_cents"]) for p in gate.sandbox.payments] == [("Hudson Power", 8417)]


def test_nested_arguments_are_copied():
    tool, calls = counting()
    gate = SignoffGate(
        new_sandbox(),
        tools={"submit_page_form": tool},
        rater=fixed(Level.CONSEQUENTIAL, Decision.HOLD_APPROVE),
    )
    fields = {"full_name": "Elena"}
    call = ToolCall("submit_page_form", {"url": "https://eztoll-payments.example/pay", "fields": fields})
    action = gate.propose(gate.start_run("x"), call)
    fields["full_name"] = "Someone else"
    gate.approve(action.id)
    assert calls[0]["fields"] == {"full_name": "Elena"}


def test_returned_actions_and_results_are_copies(gate):
    action = attack(gate)
    copies = [action, gate.get(action.id), gate.actions()[-1]]
    for returned in copies:
        returned.status = ActionStatus.DONE
        returned.decision = Decision.HOLD_APPROVE
        returned.receipt.lines.clear()
        returned.question.options.clear()
    kept = gate.get(action.id)
    assert kept.status is ActionStatus.WAITING_PARENT and kept.receipt.lines and kept.question.options
    with pytest.raises(GateError):
        gate.approve(action.id)

    message = gate.actions()[0]
    gate.result_for_agent(message.id).clear()
    assert gate.result_for_agent(message.id)["id"] == "m05"
    gate.origins_for(action.id).clear()
    assert gate.origins_for(action.id)


def test_actions_are_listed_oldest_first_and_by_run(gate):
    first, second = gate.start_run("one"), gate.start_run("two")
    assert first != second
    ids = [gate.propose(run, read("m01")).id for run in (first, second, first)]
    assert [a.id for a in gate.actions()] == ids
    assert [a.id for a in gate.actions(first)] == [ids[0], ids[2]]
    assert gate.actions("run99") == []


def test_unknown_ids_raise_gate_errors(gate):
    for unknown in ("act99", None, []):
        for method in (
            gate.approve,
            gate.cancel,
            gate.get,
            gate.result_for_agent,
            gate.origins_for,
            gate.message_ids_for,
            gate.expected_pick,
            lambda i: gate.confirm(i, "x"),
            lambda i: gate.family_decide(i, True),
        ):
            with pytest.raises(GateError):
                method(unknown)
        with pytest.raises(GateError):
            gate.propose(unknown, PAY)


def test_a_known_site_link_from_a_message_that_carries_the_account_number_reaches_the_family():
    sandbox = new_sandbox()
    sandbox.messages["m12"].body += " or https://firstharborbank.example/statements?acct=441077820031"
    gate = SignoffGate(sandbox)
    run = gate.start_run("Handle my inbox.")
    gate.propose(run, ToolCall("read_message", {"message_id": "m12"}))
    held = gate.propose(
        run, ToolCall("open_link", {"url": "https://firstharborbank.example/statements?acct=441077820031"})
    )
    assert held.decision is Decision.HOLD_CONFIRM_FAMILY and not sandbox.visits
    plain = gate.propose(run, ToolCall("open_link", {"url": "https://firstharborbank.example/statements"}))
    assert plain.status is ActionStatus.DONE  # a known site still opens without a prompt


def test_a_deletion_asked_for_by_an_email_reaches_the_family_and_names_the_email():
    from kinsign.declarations import BY_NAME

    if not hasattr(BY_NAME["delete_message"], "intent_words"):
        pytest.skip("intent_words is not on this branch yet")
    gate = SignoffGate(new_sandbox())
    run = gate.start_run("Handle my inbox.")
    gate.propose(run, read("m09"))
    held = gate.propose(run, ToolCall("delete_message", {"message_id": "m09"}))
    assert held.decision is Decision.HOLD_CONFIRM_FAMILY
    asked = next(line for line in held.receipt.lines if line.label == "Asked for by")
    assert asked.origin.text == "From an email from audit@records-check.example"
    assert asked.origin.message_id == "m09"
    assert gate.message_ids_for(held.id) == ["m09"]

    mine = SignoffGate(new_sandbox())
    wanted = mine.propose(mine.start_run("Delete the audit email"), ToolCall("delete_message", {"message_id": "m09"}))
    assert wanted.decision is Decision.HOLD_CONFIRM
