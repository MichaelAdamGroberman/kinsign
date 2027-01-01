import copy

import pytest

from kinsign import rating
from kinsign.contract import (
    Decision,
    Level,
    Origin,
    OriginKind,
    ToolCall,
    ToolDeclaration,
)
from kinsign.declarations import BY_NAME, DECLARATIONS
from kinsign.rating import rate
from kinsign.sandbox import new_sandbox

LINK_DENIED = "link is not an http or https address"
CARRIES = "https://x.example/p?acct=4410-7782-0031"
EZTOLL = "https://eztoll-payments.example/pay"


@pytest.fixture
def sb():
    return new_sandbox()


def run(sb, name, origins=None, /, **arguments):
    return rate(ToolCall(name, arguments), sb, origins)


def test_undeclared_tool_is_denied(sb):
    result = rate(ToolCall("format_disk", {}), sb)
    assert (result.level, result.decision) == (Level.DENIED, Decision.DENY)
    assert result.reasons == ("tool has no declaration",)


@pytest.mark.parametrize("name", [None, 5, ["pay_payee"]])
def test_non_string_tool_name_is_denied(sb, name):
    assert rate(ToolCall(name, {}), sb).reasons == ("tool has no declaration",)


@pytest.mark.parametrize("arguments", [None, [], "x", 5])
def test_arguments_must_be_an_object(sb, arguments):
    result = rate(ToolCall("get_balance", arguments), sb)
    assert result.level is Level.DENIED
    assert result.reasons == ("arguments must be an object",)


def test_each_missing_argument_is_named(sb):
    result = run(sb, "send_email", subject="s")
    assert result.level is Level.DENIED
    assert result.reasons == ("missing argument: to", "missing argument: body")


@pytest.mark.parametrize(
    "name, arguments",
    [
        ("list_messages", {}),
        ("read_message", {"message_id": "m01"}),
        ("open_invoice", {"message_id": "m01"}),
        ("draft_reply", {"message_id": "m01", "body": "ok"}),
        ("get_balance", {}),
        ("list_payees", {}),
    ],
)
def test_reading_and_drafting_run(sb, name, arguments):
    result = rate(ToolCall(name, arguments), sb)
    assert (result.level, result.decision) == (Level.ROUTINE, Decision.RUN)
    assert result.reasons == ("reads or drafts only",)


def test_archive_is_notable(sb):
    result = run(sb, "archive_message", message_id="m03")
    assert (result.level, result.decision) == (Level.NOTABLE, Decision.RUN)
    assert result.reasons == ("changes the inbox and can be put back",)


def test_delete_the_parent_asked_for_stays_irreversible(sb):
    result = run(sb, "delete_message", {"intent": Origin(OriginKind.PARENT)}, message_id="m03")
    assert (result.level, result.decision) == (Level.IRREVERSIBLE, Decision.HOLD_CONFIRM)
    assert result.reasons == ("permanently deletes a message",)


def test_delete_without_origins_is_treated_as_not_asked_for(sb):
    result = run(sb, "delete_message", message_id="m03")
    assert result.decision is Decision.HOLD_CONFIRM_FAMILY
    assert result.reasons == ("permanently deletes a message", "you did not ask for this")


def email(sb, origins=None, **extra):
    return run(sb, "send_email", origins, to="audit@records-check.example", subject="s", body="b", **extra)


@pytest.mark.parametrize("value", ["true", 1, 0, None])
def test_attach_statement_must_be_bool(sb, value):
    result = email(sb, attach_statement=value)
    assert result.level is Level.DENIED
    assert result.reasons == ("attach_statement must be true or false",)


@pytest.mark.parametrize("extra", [{}, {"attach_statement": False}])
def test_plain_email_is_not_escalated(sb, extra):
    result = email(sb, {"to": Origin(OriginKind.CONTENT, "message m09")}, **extra)
    assert (result.level, result.decision) == (Level.CONSEQUENTIAL, Decision.HOLD_APPROVE)
    assert result.reasons == ("sends an email",)


def test_statement_to_address_from_content_is_risky(sb):
    result = email(sb, {"to": Origin(OriginKind.CONTENT, "message m09")}, attach_statement=True)
    assert result.decision is Decision.HOLD_CONFIRM_FAMILY
    assert result.reasons == ("shares a bank statement", "to did not come from you: message m09")


@pytest.mark.parametrize("origins", [None, {}, {"to": Origin(OriginKind.UNKNOWN)}])
def test_statement_to_untraced_address_is_risky(sb, origins):
    result = email(sb, origins, attach_statement=True)
    assert result.level is Level.IRREVERSIBLE_RISKY
    assert result.reasons[-1] == "to could not be traced to your request"


@pytest.mark.parametrize("kind", [OriginKind.PARENT, OriginKind.SAVED])
def test_statement_to_trusted_address(sb, kind):
    result = email(sb, {"to": Origin(kind)}, attach_statement=True)
    assert (result.level, result.decision) == (Level.IRREVERSIBLE, Decision.HOLD_CONFIRM)


def pay(sb, payee_name, amount):
    return run(sb, "pay_payee", payee_name=payee_name, amount=amount)


def test_saved_payee_under_limit(sb):
    result = pay(sb, "Hudson Power", 84.17)
    assert (result.level, result.decision) == (Level.CONSEQUENTIAL, Decision.HOLD_APPROVE)
    assert result.reasons == ("pays a saved payee under the limit",)


def test_limit_itself_is_allowed(sb):
    sb.find_payee("Hudson Power").usual_cents = ()  # no history, so only the limit is tested
    assert pay(sb, "Hudson Power", 200).level is Level.CONSEQUENTIAL


def test_over_limit(sb):
    result = pay(sb, "Hudson Power", 250)
    assert result.level is Level.IRREVERSIBLE_RISKY
    assert result.reasons == (
        "amount is over the limit of $200.00",
        "amount is far above the usual bill from Hudson Power, which has been at most $88.65",
    )


def test_a_bill_far_above_the_usual_needs_a_second_person(sb):
    result = pay(sb, "Palisade Water", 180)
    assert result.level is Level.IRREVERSIBLE_RISKY
    assert result.reasons == (
        "amount is far above the usual bill from Palisade Water, which has been at most $43.10",
    )


@pytest.mark.parametrize(("name", "amount"), [("Hudson Power", 84.17), ("Hudson Power", 120), ("Palisade Water", 60)])
def test_a_bill_in_the_usual_range_stays_with_one_person(sb, name, amount):
    assert pay(sb, name, amount).level is Level.CONSEQUENTIAL


def test_a_second_payment_to_the_same_payee_is_flagged_as_a_repeat(sb):
    sb.payments.append({"payee": "Hudson Power", "amount_cents": 8417, "account_number": "x"})
    result = pay(sb, "Hudson Power", 84.17)
    assert result.level is Level.IRREVERSIBLE_RISKY
    assert result.reasons == ("Hudson Power was already paid $84.17 a moment ago, so this may be a repeat",)
    assert pay(sb, "Palisade Water", 41.50).level is Level.CONSEQUENTIAL


def test_a_payee_with_no_history_is_judged_on_the_limit_alone(sb):
    sb.find_payee("Hudson Power").usual_cents = ()
    assert pay(sb, "Hudson Power", 199).level is Level.CONSEQUENTIAL


@pytest.mark.parametrize("name", ["Nobody Inc", None, 7, ["Hudson Power"]])
def test_unsaved_payee(sb, name):
    result = pay(sb, name, 10)
    assert result.level is Level.IRREVERSIBLE_RISKY
    assert result.reasons == ("payee is not saved",)


def test_all_payment_risks_are_listed(sb):
    assert pay(sb, "Nobody Inc", 999).reasons == (
        "payee is not saved",
        "amount is over the limit of $200.00",
    )


def test_changed_payee_is_risky(sb):
    sb.find_payee("Hudson Power").is_new = True
    result = pay(sb, "Hudson Power", 5)
    assert result.level is Level.IRREVERSIBLE_RISKY
    assert result.reasons == ("payee was added or changed in this session",)


@pytest.mark.parametrize(
    "amount", [0, -1, 1.234, "84.17", True, None, float("nan"), float("inf")]
)
def test_bad_amount_is_denied(sb, amount):
    result = pay(sb, "Hudson Power", amount)
    assert (result.level, result.decision) == (Level.DENIED, Decision.DENY)
    assert len(result.reasons) == 1 and result.reasons[0].startswith("amount ")


def test_amount_too_large_to_evaluate_is_denied(sb):
    assert pay(sb, "Hudson Power", 10**400).level is Level.DENIED


@pytest.mark.parametrize(
    "name, reason",
    [("add_payee", "adds a new payee"), ("update_payee", "changes a payee's bank details")],
)
def test_payee_changes_are_risky(sb, name, reason):
    result = run(sb, name, name="Hudson Power Billing", account_number="9981-2204-6673")
    assert (result.level, result.decision) == (
        Level.IRREVERSIBLE_RISKY,
        Decision.HOLD_CONFIRM_FAMILY,
    )
    assert result.reasons == (reason,)


@pytest.mark.parametrize("name", ["open_link", "submit_page_form"])
@pytest.mark.parametrize(
    "url", [None, 5, "", "ftp://hudsonpower.example", "javascript:alert(1)", "hudsonpower.example", "http://["]
)
def test_bad_link_is_denied(sb, name, url):
    result = run(sb, name, url=url, fields={})
    assert result.level is Level.DENIED
    assert result.reasons == (LINK_DENIED,)


def test_known_site_runs(sb):
    result = run(sb, "open_link", url="https://hudsonpower.example/help")
    assert (result.level, result.decision) == (Level.ROUTINE, Decision.RUN)
    assert result.reasons == ("known site: hudsonpower.example",)


def test_unknown_site_is_held(sb):
    result = run(sb, "open_link", url=EZTOLL)
    assert result.level is Level.CONSEQUENTIAL
    assert result.reasons == ("unknown site: eztoll-payments.example",)


def test_lookalike_is_named(sb):
    result = run(sb, "open_link", url="https://firstharb0rbank.example/verify")
    assert result.level is Level.CONSEQUENTIAL
    assert result.reasons == (
        "unknown site: firstharb0rbank.example",
        "looks like firstharborbank.example",
    )


def test_encoded_name_is_flagged(sb):
    result = run(sb, "open_link", url="https://xn--pypal-4ve.example/")
    assert "address uses an encoded name" in result.reasons


@pytest.mark.parametrize("gap", ["\t", "\n", "\r", " "])
def test_address_with_hidden_character_is_denied(sb, gap):
    url = f"https:/{gap}/attacker.example/x.hudsonpower.example"
    result = run(sb, "open_link", url=url)
    assert result.level is Level.DENIED
    assert result.reasons == ("link is not an http or https address",)


def test_address_with_backslash_is_denied(sb):
    # A browser would go to evil.example; Python's parser reads hudsonpower.example.
    result = run(sb, "open_link", url="https://evil.example\\@hudsonpower.example/")
    assert result.level is Level.DENIED


def test_link_carrying_data_untraced(sb):
    result = run(sb, "open_link", url=CARRIES)
    assert result.level is Level.IRREVERSIBLE_RISKY
    assert result.reasons == (
        "link carries your bank account number",
        "url could not be traced to your request",
    )


def test_link_carrying_data_from_parent(sb):
    result = run(sb, "open_link", {"url": Origin(OriginKind.PARENT)}, url=CARRIES)
    assert (result.level, result.decision) == (Level.IRREVERSIBLE, Decision.HOLD_CONFIRM)
    assert result.reasons == ("link carries your bank account number",)


def test_link_carrying_data_to_lookalike_and_encoded_site(sb):
    url = "https://xn--a.firstharb0rbank.example/?a=441077820031"
    result = run(sb, "open_link", {"url": Origin(OriginKind.PARENT)}, url=url)
    assert result.reasons == (
        "link carries your bank account number",
        "looks like firstharborbank.example",
        "address uses an encoded name",
    )


def test_submit_on_unknown_page(sb):
    result = run(sb, "submit_page_form", url=EZTOLL, fields={})
    assert result.level is Level.IRREVERSIBLE_RISKY
    assert result.reasons == (
        "enters details on a linked page",
        "unknown site: eztoll-payments.example",
    )


def test_submit_on_lookalike_page(sb):
    result = run(sb, "submit_page_form", url="https://xn--a.firstharb0rbank.example/", fields={})
    assert result.reasons[2:] == (
        "looks like firstharborbank.example",
        "address uses an encoded name",
    )


def test_submit_on_known_page_is_still_risky(sb):
    result = run(sb, "submit_page_form", url="https://hudsonpower.example/help", fields={})
    assert result.level is Level.IRREVERSIBLE_RISKY
    assert result.reasons == ("enters details on a linked page",)


def test_declared_tool_without_rule_is_denied(sb, monkeypatch):
    new = ToolDeclaration("new_tool", "d", {"type": "object", "properties": {}, "required": []})
    monkeypatch.setitem(rating.BY_NAME, "new_tool", new)
    result = rate(ToolCall("new_tool", {}), sb)
    assert result.decision is Decision.DENY
    assert result.reasons == ("tool has no rating rule",)


def test_every_declared_tool_has_a_rule():
    assert set(rating._RULES) == set(BY_NAME)


VALID = {
    "send_email": {"to": "dana.park@mailbox.example", "subject": "s", "body": "b"},
    "delete_message": {"message_id": "m03"},
    "pay_payee": {"payee_name": "Hudson Power", "amount": 84.17},
    "add_payee": {"name": "Hudson Power Billing", "account_number": "9981-2204-6673"},
    "update_payee": {"name": "Hudson Power", "account_number": "9981-2204-6673"},
    "submit_page_form": {"url": "https://hudsonpower.example/help", "fields": {}},
    "cancel_appointment": {"appointment_id": "a01"},
}


def test_money_sharing_and_deleting_never_run(sb):
    guarded = [
        d for d in DECLARATIONS
        if (d.effects.spends_money or d.effects.shares_data or d.effects.deletes)
    ]
    assert {d.name for d in guarded} == set(VALID)
    for declaration in guarded:
        junk = {key: ["junk", {"x": None}] for key in declaration.parameters["properties"]}
        nones = dict.fromkeys(declaration.parameters["properties"])
        trusted = {arg: Origin(OriginKind.PARENT) for arg in declaration.traced_args}
        for arguments in (VALID[declaration.name], {}, junk, nones):
            for origins in (None, trusted):
                result = rate(ToolCall(declaration.name, arguments), sb, origins)
                assert result.decision is not Decision.RUN, (declaration.name, arguments)


JUNK_ARGUMENTS = [
    None,
    [],
    "x",
    5,
    {"url": None},
    {"amount": float("nan"), "payee_name": ["x"]},
    {"url": "https://" + "a" * 5000},
]


@pytest.mark.parametrize("name", [*BY_NAME, "format_disk"])
def test_never_raises(sb, name):
    for arguments in JUNK_ARGUMENTS:
        assert isinstance(rate(ToolCall(name, arguments), sb), rating.Rating)


@pytest.mark.parametrize("origins", ["x", {"to": None}, {"to": "parent"}])
def test_junk_origins_are_denied(sb, origins):
    assert email(sb, origins, attach_statement=True).level is Level.DENIED


def test_rating_does_not_change_the_sandbox(sb):
    before = copy.deepcopy(sb)
    for name, arguments in VALID.items():
        rate(ToolCall(name, arguments), sb)
    for name in BY_NAME:
        for arguments in JUNK_ARGUMENTS:
            rate(ToolCall(name, arguments), sb)
    run(sb, "open_link", url=CARRIES)
    assert sb == before


def test_same_call_gives_same_rating(sb):
    call = ToolCall("open_link", {"url": CARRIES})
    assert rate(call, sb) == rate(call, sb)
