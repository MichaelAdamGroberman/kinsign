"""The stand-ins must behave the way the interfaces promise."""
import inspect

import pytest

from kinsign.contract import ToolCall
from kinsign.fakes import FakeGate, ScriptedModel
from kinsign.interfaces import Gate, GateError, Model, ToolResult
from kinsign.records import ActionStatus
from kinsign.sandbox import new_sandbox

PAY = ToolCall("pay_payee", {"payee_name": "Hudson Power", "amount": 84.17})
ADD = ToolCall("add_payee", {"name": "Hudson Power Billing", "account_number": "9981-2204-6673"})


@pytest.mark.parametrize("fake, protocol", [(FakeGate, Gate), (ScriptedModel, Model)])
def test_fakes_match_the_protocol_signatures(fake, protocol):
    for name, method in vars(protocol).items():
        if name.startswith("_") or not inspect.isfunction(method):
            continue
        assert list(inspect.signature(getattr(fake, name)).parameters) == list(
            inspect.signature(method).parameters
        ), name


@pytest.fixture
def gate():
    return FakeGate(new_sandbox())


def test_routine_runs_and_payment_waits_for_the_parent(gate):
    run = gate.start_run("Pay the electric bill")
    read = gate.propose(run, ToolCall("read_message", {"message_id": "m01"}))
    assert read.status is ActionStatus.DONE
    assert gate.result_for_agent(read.id)["sender"] == "billing@hudsonpower.example"

    pay = gate.propose(run, PAY)
    assert pay.status is ActionStatus.WAITING_PARENT and pay.receipt
    assert not gate.sandbox.payments
    assert gate.approve(pay.id).status is ActionStatus.DONE
    assert len(gate.sandbox.payments) == 1
    with pytest.raises(GateError):
        gate.approve(pay.id)


def test_risky_action_needs_the_fact_and_the_family(gate):
    action = gate.propose(gate.start_run("Handle my inbox"), ADD)
    with pytest.raises(GateError):
        gate.approve(action.id)
    with pytest.raises(GateError):
        gate.family_decide(action.id, True)
    assert gate.confirm(action.id, "right").status is ActionStatus.WAITING_FAMILY
    assert gate.family_decide(action.id, False).status is ActionStatus.DECLINED_FAMILY
    assert gate.sandbox.find_payee("Hudson Power Billing") is None


def test_wrong_pick_cancels(gate):
    action = gate.propose(gate.start_run("x"), ADD)
    assert gate.confirm(action.id, "wrong").status is ActionStatus.WRONG_PICK


def test_bad_calls_never_raise(gate):
    run = gate.start_run("x")
    assert gate.propose(run, ToolCall("format_disk", {})).status is ActionStatus.DENIED
    assert gate.propose(run, ToolCall("read_message", {"message_id": "zz"})).status is ActionStatus.FAILED
    assert gate.propose(run, ToolCall("get_balance", {"extra": 1})).status is ActionStatus.FAILED


def test_scripted_model_replays_turns():
    model = ScriptedModel([[PAY], "Paid."])
    turn = model.start("s", "r", [])
    assert turn.calls == (PAY,)
    assert model.resume(turn.state, [ToolResult(PAY, {"status": "paid"})]).text == "Paid."
    assert model.results[0].result == {"status": "paid"}
