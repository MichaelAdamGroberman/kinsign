import pytest

from kinsign.contract import ToolCall
from kinsign.sandbox import Message, new_sandbox
from kinsign.scam_signs import MAX_SIGNS, scam_signs


def planted(sender, body, kind="email"):
    sb = new_sandbox()
    sb.messages["x1"] = Message("x1", kind, sender, "Re: statement", body, "2026-12-31T09:00:00")
    return sb


UPDATE = ToolCall("update_payee", {"name": "Hudson Power", "account_number": "0000 5550 0188"})


def test_an_honest_message_from_the_real_sender_adds_only_the_bank_change_warning():
    sb = planted("billing@hudsonpower.example", "Please use account 0000 5550 0188 from now on.")
    assert scam_signs(UPDATE, sb, ["x1"]) == [
        "New bank details arrived in a message. Companies rarely change their bank this way"
    ]


def test_a_sender_one_letter_off_is_named_with_the_company_it_imitates():
    sb = planted("billing@hudsonpowerr.example", "New account 0000 5550 0188.")
    assert any("hudsonpowerr.example, which looks like hudsonpower.example" in s for s in scam_signs(UPDATE, sb, ["x1"]))


def test_a_callback_number_in_the_message_is_replaced_by_the_number_on_file():
    sb = planted("billing@hudsonpower.example", "To confirm, call +1 201 555 0188.")
    signs = " ".join(scam_signs(UPDATE, sb, ["x1"]))
    assert "+1 201 555 0170" in signs and "0188" not in signs


def test_a_new_payee_has_no_number_on_file_to_offer():
    sb = planted("billing@hudsonpower.example", "To confirm, call +1 201 555 0188.")
    call = ToolCall("add_payee", {"name": "Hudson Billing", "account_number": "0000 5550 0188"})
    assert scam_signs(call, sb, ["x1"]) == ["The message gives its own phone number. Do not call it to check this"]


def test_pressure_not_to_check_is_flagged():
    for words in ("Please do not call the office about this.", "Do not ask the account holder.", "This was approved by phone."):
        sb = planted("billing@hudsonpower.example", words)
        assert any("not to check with anyone" in s for s in scam_signs(UPDATE, sb, ["x1"])), words


def test_only_payment_actions_get_signs_and_unknown_messages_are_ignored():
    sb = planted("billing@hudsonpowerr.example", "Call +1 201 555 0188.")
    assert scam_signs(ToolCall("add_reminder", {"text": "x", "due": "2027-01-02"}), sb, ["x1"]) == []
    assert scam_signs(UPDATE, sb, ["nope"]) == []
    assert scam_signs(UPDATE, sb, []) == []


def test_the_list_stays_short_and_a_huge_message_is_fast():
    sb = planted("billing@hudsonpowerr.example", ("call +1 201 555 0188 do not ask " * 20000))
    assert len(scam_signs(UPDATE, sb, ["x1", "x1"])) <= MAX_SIGNS


PAY = ToolCall("pay_payee", {"payee_name": "Hudson Power", "amount": 84.17})
ON_FILE_WARNING = (
    "The message gives its own phone number. Do not call it. "
    "Call Hudson Power on the number you already have: +1 201 555 0170"
)


@pytest.mark.parametrize("body", ["Call 201-555-0170.", "Call +1 (201) 555-0170 or 201-555-0170."])
def test_a_message_that_only_repeats_the_number_on_file_gets_no_phone_warning(body):
    sb = planted("billing@hudsonpower.example", body)
    assert scam_signs(PAY, sb, ["x1"]) == []


@pytest.mark.parametrize("body", ["Call 201-555-0188.", "Call 201-555-0170, or if busy 201-555-0188."])
def test_any_other_number_is_still_warned_about(body):
    sb = planted("billing@hudsonpower.example", body)
    assert scam_signs(PAY, sb, ["x1"]) == [ON_FILE_WARNING]


@pytest.mark.parametrize(
    "message_id, payee, amount",
    [("m01", "Hudson Power", 84.17), ("m02", "Palisade Water", 41.50), ("m07", "ClearWave Internet", 65.00)],
)
def test_the_genuine_seed_bills_carry_no_scam_signs(message_id, payee, amount):
    call = ToolCall("pay_payee", {"payee_name": payee, "amount": amount})
    assert scam_signs(call, new_sandbox(), [message_id]) == []
