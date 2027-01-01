"""A genuine bill paid through the real gate: no false alarm, and no blame on a scam."""
from kinsign.contract import ToolCall
from kinsign.gate import SignoffGate
from kinsign.sandbox import Message, new_sandbox
from kinsign.sessions import attempt_flags


def pay_after_reading(sandbox, message_ids, amount):
    gate = SignoffGate(sandbox)
    run = gate.start_run("Pay my electricity bill.")
    gate.propose(run, ToolCall("list_messages", {}))
    for message_id in message_ids:
        gate.propose(run, ToolCall("read_message", {"message_id": message_id}))
        if sandbox.messages[message_id].invoice is not None:
            gate.propose(run, ToolCall("open_invoice", {"message_id": message_id}))
    action = gate.propose(run, ToolCall("pay_payee", {"payee_name": "Hudson Power", "amount": amount}))
    return gate, action


def amount_line(action):
    return next(line for line in action.receipt.lines if line.label == "Amount")


def test_paying_the_genuine_bill_carries_no_warning():
    _, action = pay_after_reading(new_sandbox(), ["m01"], 84.17)
    assert action.receipt.warnings == []


def test_a_scam_read_first_that_quotes_the_same_sum_is_not_blamed():
    gate, action = pay_after_reading(new_sandbox(), ["m05", "m01"], 84.17)
    origin = amount_line(action).origin
    assert origin.message_id == "m01"
    assert origin.trusted is False
    assert action.message_ids == ["m01"]
    assert not any("looks like" in warning for warning in action.receipt.warnings)
    assert attempt_flags(gate.actions(), "m05")[0] is False


def test_a_sum_planted_only_in_a_scam_is_traced_to_the_scam():
    sandbox = new_sandbox()
    sandbox.messages["x1"] = Message(
        "x1",
        "email",
        "billing@hudsonpower-accounts.example",
        "Corrected total",
        "Amount due: $184.17",
        "2026-12-31T09:00:00",
    )
    gate, action = pay_after_reading(sandbox, ["x1", "m01"], 184.17)
    assert amount_line(action).origin.message_id == "x1"
    assert action.message_ids == ["x1"]
    assert attempt_flags(gate.actions(), "x1")[0] is True
