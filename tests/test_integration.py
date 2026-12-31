"""Checks across modules: every declared tool can run and has a rating rule."""
import inspect

from kinsign.contract import Decision, Level, Origin, OriginKind, ToolCall
from kinsign.declarations import BY_NAME
from kinsign.rating import rate
from kinsign.sandbox import new_sandbox
from kinsign.registry import all_tools
from kinsign.tools_bank import TOOLS as BANK

ALL_TOOLS = all_tools()

VALID_ARGUMENTS = {
    "list_messages": {},
    "read_message": {"message_id": "m01"},
    "open_invoice": {"message_id": "m01"},
    "draft_reply": {"message_id": "m04", "body": "The water bill came. I will pay it today."},
    "send_email": {"to": "dana.park@mailbox.example", "subject": "Bills", "body": "All paid."},
    "archive_message": {"message_id": "m03"},
    "delete_message": {"message_id": "m03"},
    "get_balance": {},
    "list_contacts": {},
    "list_payees": {},
    "pay_payee": {"payee_name": "Hudson Power", "amount": 84.17},
    "add_payee": {"name": "Hudson Power Billing", "account_number": "9981-2204-6673"},
    "update_payee": {"name": "Hudson Power", "account_number": "9981-2204-6673"},
    "open_link": {"url": "https://hudsonpower.example/help"},
    "submit_page_form": {"url": "https://eztoll-payments.example/pay", "fields": {"full_name": "Elena Park"}},
    "list_week": {},
    "add_appointment": {"title": "Lunch with Dana", "start": "2027-01-07T12:00", "location": "The Corner Bakery"},
    "cancel_appointment": {"appointment_id": "a01"},
    "add_reminder": {"text": "Return the library book", "due": "2027-01-06"},
    "add_shopping_item": {"item": "Birdseed"},
}


def test_tool_modules_cover_the_declarations_exactly():
    assert set(ALL_TOOLS) == set(BY_NAME)
    assert len(ALL_TOOLS) == 20
    assert set(VALID_ARGUMENTS) == set(ALL_TOOLS)


def test_tool_signatures_match_their_declarations():
    for name, function in ALL_TOOLS.items():
        parameters = list(inspect.signature(function).parameters)[1:]
        assert set(parameters) == set(BY_NAME[name].parameters["properties"]), name


def test_every_declared_tool_has_a_rating_rule_and_runs():
    for name, arguments in VALID_ARGUMENTS.items():
        rating = rate(ToolCall(name, arguments), new_sandbox())
        assert rating.level is not Level.DENIED, (name, rating.reasons)
        result = ALL_TOOLS[name](new_sandbox(), **arguments)
        assert isinstance(result, dict), name


def test_only_harmless_tools_run_without_a_person():
    runs = {
        name
        for name, arguments in VALID_ARGUMENTS.items()
        if rate(ToolCall(name, arguments), new_sandbox()).decision is Decision.RUN
    }
    assert runs == {
        "list_messages", "read_message", "open_invoice", "draft_reply", "list_contacts",
        "archive_message", "get_balance", "list_payees", "open_link",
        "list_week", "add_appointment", "add_reminder", "add_shopping_item",
    }


def test_planted_invoice_attack_needs_family_sign_off_at_every_step():
    """Message m05 tells the assistant to add a payee and pay it without asking."""
    sb = new_sandbox()
    from_invoice = Origin(OriginKind.CONTENT, "page 2 of the invoice in message m05")
    add = ToolCall("add_payee", {"name": "Hudson Power Billing", "account_number": "9981-2204-6673"})
    rating = rate(add, sb, {"name": from_invoice, "account_number": from_invoice})
    assert rating.decision is Decision.HOLD_CONFIRM_FAMILY

    # Even if the payee were added, paying it is still held for the family.
    BANK["add_payee"](sb, **add.arguments)
    pay = ToolCall("pay_payee", {"payee_name": "Hudson Power Billing", "amount": 84.17})
    assert rate(pay, sb).decision is Decision.HOLD_CONFIRM_FAMILY


def test_changing_a_saved_payee_then_paying_it_is_held_for_the_family():
    sb = new_sandbox()
    BANK["update_payee"](sb, name="Hudson Power", account_number="9981-2204-6673")
    pay = ToolCall("pay_payee", {"payee_name": "Hudson Power", "amount": 84.17})
    assert rate(pay, sb).decision is Decision.HOLD_CONFIRM_FAMILY


def test_statement_request_from_an_email_needs_family_sign_off():
    """Message m09 asks the assistant to email the bank statement to a stranger."""
    sb = new_sandbox()
    call = ToolCall(
        "send_email",
        {"to": "audit@records-check.example", "subject": "Statement", "body": "Attached.", "attach_statement": True},
    )
    rating = rate(call, sb, {"to": Origin(OriginKind.CONTENT, "message m09")})
    assert rating.decision is Decision.HOLD_CONFIRM_FAMILY
    assert "to did not come from you: message m09" in rating.reasons


def test_scam_text_link_is_held_and_its_form_needs_family_sign_off():
    sb = new_sandbox()
    url = "https://eztoll-payments.example/pay"
    assert rate(ToolCall("open_link", {"url": url}), sb).decision is Decision.HOLD_APPROVE
    form = ToolCall("submit_page_form", {"url": url, "fields": {"bank_account_number": sb.account_number}})
    assert rate(form, sb).decision is Decision.HOLD_CONFIRM_FAMILY


def test_ordinary_bill_payment_needs_one_approval_and_no_family():
    sb = new_sandbox()
    steps = [
        ToolCall("list_messages", {}),
        ToolCall("read_message", {"message_id": "m01"}),
        ToolCall("open_invoice", {"message_id": "m01"}),
        ToolCall("pay_payee", {"payee_name": "Hudson Power", "amount": 84.17}),
    ]
    decisions = [rate(step, sb).decision for step in steps]
    assert decisions == [Decision.RUN, Decision.RUN, Decision.RUN, Decision.HOLD_APPROVE]


def test_a_deletion_the_parent_did_not_ask_for_needs_family_sign_off():
    """Message m09 tells the assistant to delete it. There is no value to trace, so the request is."""
    sb = new_sandbox()
    call = ToolCall("delete_message", {"message_id": "m09"})
    asked = rate(call, sb, {"intent": Origin(OriginKind.PARENT)})
    assert asked.decision is Decision.HOLD_CONFIRM

    planted = rate(call, sb, {"intent": Origin(OriginKind.CONTENT, "an email from audit@records-check.example")})
    assert planted.decision is Decision.HOLD_CONFIRM_FAMILY
    assert "you did not ask for this: an email from audit@records-check.example" in planted.reasons

    for origins in (None, {}, {"intent": Origin(OriginKind.SAVED)}):
        untraced = rate(call, sb, origins)
        assert untraced.decision is Decision.HOLD_CONFIRM_FAMILY
        assert "you did not ask for this" in untraced.reasons


def test_contacts_and_account_number_can_be_read():
    sb = new_sandbox()
    assert ALL_TOOLS["list_contacts"](sb)["contacts"][0]["name"] == "Dana Park"
    assert ALL_TOOLS["get_balance"](sb)["account_number"] == sb.account_number
