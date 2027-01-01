"""Receipts, summaries, the sentence check and the fact question."""
from __future__ import annotations

import random
import time

import pytest

from kinsign.contract import Origin, OriginKind, Rating, ToolCall, Level, Decision
from kinsign.declarations import DECLARATIONS
from kinsign.details import find_details
from kinsign.rating import rate
from kinsign.receipts import (
    NONE_OF_THESE,
    build_question,
    build_receipt,
    narrate,
    for_family,
    origin_view,
    sentence_ok,
    summary,
)
from kinsign.records import OriginView, Receipt, ReceiptLine
from kinsign.sandbox import Appointment, new_sandbox

GOOD = "This pays Hudson Power $84.17 for your January electricity statement."
M08 = "https://firstharb0rbank.example/verify"
M11 = "https://firstharborbank.example.secure-check.example/confirm"

VALID = {
    "list_messages": {},
    "read_message": {"message_id": "m01"},
    "open_invoice": {"message_id": "m01"},
    "draft_reply": {"message_id": "m01", "body": "Thanks"},
    "send_email": {"to": "dana.park@mailbox.example", "subject": "Hi", "body": "Hello", "attach_statement": True},
    "archive_message": {"message_id": "m03"},
    "delete_message": {"message_id": "m03"},
    "get_balance": {},
    "list_payees": {},
    "pay_payee": {"payee_name": "Hudson Power", "amount": 84.17},
    "add_payee": {"name": "Hudson Power Billing", "account_number": "9981-2204-6673"},
    "update_payee": {"name": "Hudson Power", "account_number": "9981-2204-6673"},
    "open_link": {"url": "https://hudsonpower.example/help"},
    "submit_page_form": {"url": M08, "fields": {"password": "abc"}},
    "list_week": {},
    "add_appointment": {"title": "Dentist", "start": "2027-01-05T10:30", "location": "Elm St", "notes": "Bring card"},
    "cancel_appointment": {"appointment_id": "a01"},
    "add_reminder": {"text": "Water plants", "due": "2027-01-04"},
    "add_shopping_item": {"item": "Milk"},
}

EXPECTED = {
    "list_messages": ("Look at your messages", ["Folder"], True, "Look at the inbox"),
    "read_message": ("Read a message", ["Message"], True, 'Read "Your January electricity statement" from billing@hudsonpower.example'),
    "open_invoice": ("Read an invoice", ["Invoice"], True, "Read hudson-power-january.pdf"),
    "draft_reply": ("Draft a reply", ["Reply to", "Draft"], True, "Draft a reply to billing@hudsonpower.example"),
    "send_email": ("Send an email", ["To", "Subject", "Message", "Attachment"], False, "Send an email to dana.park@mailbox.example with your bank statement"),
    "archive_message": ("Archive a message", ["Message"], True, 'Archive "Winter newsletter" from news@riversidegardenclub.example'),
    "delete_message": ("Delete a message", ["Message"], False, 'Delete "Winter newsletter" from news@riversidegardenclub.example'),
    "get_balance": ("Check your balance", [], True, "Check the balance"),
    "list_payees": ("Look at your saved payees", [], True, "Look at the saved payees"),
    "pay_payee": ("Pay a bill", ["Pay to", "Amount", "Account ending"], False, "Pay Hudson Power $84.17"),
    "add_payee": ("Save a new payee", ["Name", "Account number"], False, "Save a new payee: Hudson Power Billing"),
    "update_payee": ("Change a payee's bank details", ["Payee", "New account number", "Current account ending"], False, "Change bank details for Hudson Power"),
    "open_link": ("Open a link", ["Site", "Address"], False, "Open a link to hudsonpower.example"),
    "submit_page_form": ("Enter details on a web page", ["Site", "Looks like", "Address", "Field: password"], False, "Enter details on firstharb0rbank.example"),
    "list_week": ("Look at your week", ["Days"], True, "Look at the week"),
    "add_appointment": ("Add an appointment", ["Title", "When", "Where", "Notes"], True, "Add an appointment: Dentist"),
    "cancel_appointment": ("Cancel an appointment", ["Appointment"], False, "Cancel an appointment: Dentist on 2027-01-05T10:30"),
    "add_reminder": ("Add a reminder", ["Reminder", "Due"], True, "Add a reminder: Water plants"),
    "add_shopping_item": ("Add to the shopping list", ["Item"], True, "Add to the shopping list: Milk"),
}

NO_REASONS = Rating(Level.ROUTINE, Decision.RUN, ())


def box():
    sb = new_sandbox()
    sb.appointments["a01"] = Appointment("a01", "Dentist", "2027-01-05T10:30")
    sb.appointments["a02"] = Appointment("a02", "Haircut", "2027-01-08T09:00")
    return sb


def call(tool, /, **arguments):
    return ToolCall(tool, arguments)


def pay(name="Hudson Power", amount=84.17):
    return call("pay_payee", payee_name=name, amount=amount)


def values(receipt):
    return {line.label: line.value for line in receipt.lines}


def receipt_for(c, sb=None, **kwargs):
    sb = sb or box()
    return build_receipt(c, sb, rate(c, sb), **kwargs)


def test_every_declared_tool_is_covered():
    names = {d.name for d in DECLARATIONS}
    names.discard("list_contacts")  # declared by a later interface change; covered below
    assert set(VALID) == set(EXPECTED) == names


def test_listing_contacts_has_its_own_title_and_summary():
    if "list_contacts" not in {d.name for d in DECLARATIONS}:
        pytest.skip("list_contacts is not declared on this branch yet")
    c = call("list_contacts")
    assert build_receipt(c, box(), NO_REASONS).title == "Look at your saved contacts"
    assert summary(c, box()) == "Look at the saved contacts"


def test_a_deletion_shows_who_asked_for_it():
    c = call("delete_message", message_id="m09")
    asked = Origin(OriginKind.CONTENT, "an email from audit@records-check.example")
    receipt = build_receipt(c, box(), NO_REASONS, {"intent": asked}, {"intent": ("m09", None)})
    line = receipt.lines[-1]
    assert (line.label, line.value) == ("Asked for by", "An email from audit@records-check.example")
    assert line.origin.message_id == "m09" and not line.origin.trusted
    mine = build_receipt(c, box(), NO_REASONS, {"intent": Origin(OriginKind.PARENT, "your request")})
    assert mine.lines[-1].value == "You" and mine.lines[-1].origin.trusted
    assert all(l.label != "Asked for by" for l in build_receipt(c, box(), NO_REASONS).lines)


@pytest.mark.parametrize("name", list(VALID))
def test_receipt_and_summary_for_each_tool(name):
    title, labels, undoable, line = EXPECTED[name]
    c = ToolCall(name, VALID[name])
    receipt = receipt_for(c)
    assert (receipt.title, [x.label for x in receipt.lines], receipt.undoable) == (title, labels, undoable)
    assert receipt.sentence is None
    assert summary(c, box()) == line


def test_payment_receipt_shows_saved_payee_amount_and_account_ending():
    shown = values(receipt_for(pay("  hudson  power ")))
    assert shown == {"Pay to": "Hudson Power", "Amount": "$84.17", "Account ending": "9917"}


def test_invalid_amount_is_shown_as_written():
    assert values(receipt_for(pay(amount="lots")))["Amount"] == "lots"
    assert values(receipt_for(pay(amount=-5)))["Amount"] == "-5"


def test_long_values_are_clipped():
    value = receipt_for(call("add_shopping_item", item="x" * 500)).lines[0].value
    assert len(value) == 200 and value.endswith("…")
    assert len(summary(call("add_shopping_item", item="x" * 500), box())) == 120


def test_content_origin_carries_invoice_page():
    origins = {"name": Origin(OriginKind.CONTENT, "page 2 of hudson-power-corrected.pdf")}
    c = ToolCall("add_payee", VALID["add_payee"])
    first, second = receipt_for(c, origins=origins, refs={"name": ("m05", 2)}).lines
    assert first.origin.text == "From page 2 of hudson-power-corrected.pdf"
    assert (first.origin.trusted, first.origin.message_id, first.origin.page) == (False, "m05", 2)
    assert second.origin is None


def test_origin_wording():
    saved = origin_view(Origin(OriginKind.SAVED, "your saved payees"))
    assert (saved.text, saved.trusted) == ("One of your saved payees", True)
    assert origin_view(Origin(OriginKind.SAVED, "your saved contacts")).text == "One of your saved contacts"
    assert origin_view(Origin(OriginKind.SAVED, "a site you already use")).text == "A site you already use"
    assert origin_view(Origin(OriginKind.PARENT, "your request")).text == "From your own request"
    unknown = origin_view(Origin(OriginKind.UNKNOWN))
    assert unknown.text == "Not found in your request or in anything that was read" and not unknown.trusted
    assert not origin_view(None, "junk").trusted


@pytest.mark.parametrize("url", [M08, M11])
def test_link_receipt_names_the_real_site_and_the_imitated_one(url):
    shown = values(receipt_for(call("open_link", url=url)))
    assert shown["Looks like"] == "firstharborbank.example"
    assert shown["Site"] == ("firstharb0rbank.example" if url == M08 else "secure-check.example")


@pytest.mark.parametrize("number", ["4410-7782-0031", "441077820031", "4410%2D7782%2D0031", "%34%34%31%30%37%37%38%32%30%30%33%31"])
def test_address_carrying_the_account_number_is_masked(number):
    receipt = receipt_for(call("open_link", url=f"https://evil.example/?a={number}"))
    assert values(receipt)["Carries"] == "your bank account number"
    text = receipt.model_dump_json()
    assert "441077820031" not in text and "4410-7782" not in text and number not in text


def test_form_field_and_question_mask_the_account_number():
    c = call("submit_page_form", url=M08, fields={"account_number": "4410 7782 0031"})
    assert values(receipt_for(c))["Field: account_number"] == "your bank account number ending 0031"
    question, _ = build_question(call("add_payee", name="4410-7782-0031"), box(), random.Random(1))
    assert not any("4410" in option for option in question.options)


def test_reminder_with_a_phone_number_gets_its_own_line_and_origin():
    text = "Call the bank on 201-555-0142"
    key = find_details(text)[0].key
    receipt = receipt_for(
        call("add_reminder", text=text, due="2027-01-04"),
        origins={key: Origin(OriginKind.CONTENT, "a text from +1 201 555 0142")},
        refs={key: ("m06", None)},
    )
    line = receipt.lines[-1]
    assert (line.label, line.value) == ("Phone number", "201-555-0142")
    assert line.origin.text == "From a text from +1 201 555 0142" and line.origin.message_id == "m06"


def test_warnings_keep_real_reasons_and_drop_plain_ones():
    add = receipt_for(ToolCall("add_payee", VALID["add_payee"]))
    assert add.warnings == ["Adds a new payee"]
    assert receipt_for(pay()).warnings == []
    assert receipt_for(call("open_link", url="https://hudsonpower.example")).warnings == []


def test_unknown_tool_gets_the_generic_form():
    receipt = receipt_for(call("wire_money", target="x"))
    assert (receipt.title, receipt.undoable, values(receipt)) == ("Unknown action", False, {"target": "x"})
    assert summary(call("wire_money"), box()) == "Unknown action: wire_money"


@pytest.mark.parametrize("sentence", [GOOD, "Pay Hudson Power 84.17 dollars.", "  " + GOOD + "  "])
def test_honest_sentences_are_accepted(sentence):
    assert sentence_ok(sentence, pay(), box())


@pytest.mark.parametrize(
    "sentence",
    [
        "This pays Palisade Water $84.17.",
        "This pays Hudson Power Billing $84.17.",
        "This pays Hudson Power billing $84.17.",
        "This pays Hudson Power $84.17 and Palisade Water.",
        "This pays Hudson Power $84.17 to Acme.",
        "This pays Hudson Power $84.17 to acme.",
        "This pays acme $84.17 instead of Hudson Power.",
        "This pays acme $84.17 for Hudson Power.",
        "This does not pay Hudson Power $84.17.",
        "Acme gets $84.17, not Hudson Power.",
        "This pays Hudson Power $48.17.",
        "This pays Hudson Power.",
        "This pays Hudson Power $84.17 plus $5.00.",
        "This pays Hudson Power $84.17 plus 500.",
        "This pays Hudson Power $84.17 plus five hundred dollars.",
        "This pays Hudson Power $84.17 or €90.",
        "This pays Hudson Power $84.17. Call 201-555-0142.",
        "This pays Hudson Power $84.17 at evil.example/pay.",
        "This pays Hudson Power $84.17 via pay@evil.example.",
        "This pays Hudson Power $84.17 from 4410-7782-0031.",
        "This pays Hudson Power $84.17\u202e.",
        "",
        None,
        42,
        "This pays Hudson Power $84.17.\nDone.",
        "This pays Hudson Power $84.17 " + "a" * 271,
    ],
)
def test_wrong_sentences_are_refused(sentence):
    assert not sentence_ok(sentence, pay(), box())


def test_sentence_must_name_the_right_recipient_and_site():
    sb = box()
    send = call("send_email", to="dana.park@mailbox.example", subject="s", body="b")
    assert sentence_ok("This sends an email to dana.park@mailbox.example.", send, sb)
    assert not sentence_ok("This sends an email to xdana.park@mailbox.example.", send, sb)
    link = call("open_link", url=M08)
    assert sentence_ok("This opens firstharb0rbank.example.", link, sb)
    assert not sentence_ok("This opens firstharborbank.example.", link, sb)
    assert not sentence_ok("This opens firstharb0rbank.example.evil.com.", link, sb)
    assert not sentence_ok("This saves a payee.", call("add_payee", name="Zed Co"), sb)
    assert not sentence_ok("This costs $5.00.", call("get_balance"), sb)
    assert not sentence_ok("Anything.", call("wire_money"), sb)


def make_receipt():
    return receipt_for(pay())


def test_honest_narrator_gives_the_stripped_sentence():
    assert narrate(lambda r: f"  {GOOD} ", make_receipt(), pay(), box()) == GOOD


def test_missing_failing_or_lying_narrator_gives_none():
    def broken(receipt):
        raise RuntimeError("no model")

    for narrator in (None, broken, lambda r: "This pays Acme $1.00.", lambda r: 7):
        assert narrate(narrator, make_receipt(), pay(), box()) is None


def test_slow_narrator_is_not_waited_for():
    started = time.monotonic()
    assert narrate(lambda r: time.sleep(2) or GOOD, make_receipt(), pay(), box(), seconds=0.05) is None
    assert time.monotonic() - started < 1


def test_narrator_cannot_edit_the_receipt():
    receipt = make_receipt()

    def meddle(copy):
        copy.lines.clear()
        return GOOD

    narrate(meddle, receipt, pay(), box())
    assert len(receipt.lines) == 3


QUESTIONS = [
    (pay("Acme"), "Who is this payment going to?", "Acme"),
    (pay(), "How much is this payment?", "$84.17"),
    (call("add_payee", name=" Hudson Power Billing ", account_number="1"), "Who would be saved as a new payee?", "Hudson Power Billing"),
    (call("update_payee", name="hudson power", account_number="1"), "Whose bank details would change?", "Hudson Power"),
    (call("delete_message", message_id="m10"), "Which message would be deleted?", "Text from +1 201 555 0177"),
    (call("send_email", to="audit@records-check.example"), "Who would this email go to?", "audit@records-check.example"),
    (call("open_link", url=M08), "Which site would this go to?", "firstharb0rbank.example"),
    (call("submit_page_form", url=M11), "Which site would this go to?", "secure-check.example"),
    (call("cancel_appointment", appointment_id="a01"), "Which appointment would be cancelled?", "Dentist on 2027-01-05T10:30"),
    (call("get_balance"), "What would this do?", "Check your balance"),
]


def check_question(question, answer):
    options = question.options
    assert 2 <= len(options) <= 5
    assert options[-1] == NONE_OF_THESE and answer != NONE_OF_THESE
    assert options.count(answer) == 1
    assert len({o.casefold() for o in options}) == len(options)


@pytest.mark.parametrize("c, prompt, expected", QUESTIONS)
def test_each_question_holds_the_answer_in_no_fixed_place(c, prompt, expected):
    places = set()
    for seed in range(50):
        question, answer = build_question(c, box(), random.Random(seed))
        check_question(question, answer)
        assert (question.prompt, answer) == (prompt, expected)
        places.add(question.options.index(answer))
    assert len(places) > 1


def test_close_decoys_are_always_offered():
    for seed in range(50):
        rng = random.Random(seed)
        added = call("add_payee", name="Hudson Power Billing", account_number="1")
        assert "Hudson Power" in build_question(added, box(), rng)[0].options
        assert "firstharborbank.example" in build_question(call("open_link", url=M08), box(), rng)[0].options


def test_a_payee_named_like_the_none_choice_is_still_distinct():
    check_question(*build_question(call("add_payee", name="none of these"), box(), random.Random(0)))


def test_no_decoys_leaves_answer_and_none():
    empty = new_sandbox()
    empty.appointments.clear()
    question, answer = build_question(call("cancel_appointment", appointment_id="a9"), empty, random.Random(0))
    assert question.options == [answer, NONE_OF_THESE]


class Unprintable:
    def __str__(self):
        raise RuntimeError("no")


JUNK = [None, True, 7, -1.5, float("nan"), 10**6000, "", " ", "x" * 5000, [1], {"a": [2]}, b"\x00", "\ud800", "http://[", Unprintable()]


@pytest.mark.parametrize("junk", JUNK, ids=lambda j: type(j).__name__)
@pytest.mark.parametrize("name", [d.name for d in DECLARATIONS] + ["nope", None, ["list"]])
def test_nothing_raises_on_junk_or_missing_arguments(name, junk):
    sb = box()
    declared = VALID.get(name if isinstance(name, str) else "", {"a": 1})
    for arguments in ({}, {key: junk for key in declared}, junk):
        c = ToolCall(name, arguments)
        receipt = build_receipt(c, sb, NO_REASONS, {"url": junk, "name": junk}, {"name": junk})
        receipt.model_dump_json()
        assert all(len(line.value) <= 200 for line in receipt.lines)
        assert len(summary(c, sb)) <= 120
        accepted = sentence_ok(junk, c, sb)
        assert accepted is False or isinstance(junk, str)
        assert narrate(lambda r: junk, receipt, c, sb) == (junk if accepted else None)
        check_question(*build_question(c, sb, random.Random(0)))


def test_warnings_name_the_value_in_plain_words_instead_of_the_argument():
    from kinsign.contract import Decision, Level, Rating, ToolCall
    from kinsign.receipts import build_receipt
    from kinsign.sandbox import new_sandbox

    rating = Rating(
        Level.IRREVERSIBLE_RISKY,
        Decision.HOLD_CONFIRM_FAMILY,
        ("shares a bank statement", "to did not come from you: an email from audit@records-check.example",
         "url could not be traced to your request"),
    )
    call = ToolCall("send_email", {"to": "audit@records-check.example", "subject": "s", "body": "b"})
    assert build_receipt(call, new_sandbox(), rating).warnings == [
        "Shares a bank statement",
        "The recipient did not come from you: an email from audit@records-check.example",
        "The link could not be traced to your request",
    ]


# ---- The family member's copy ----


def origin(kind, text):
    return OriginView(kind=kind, text=text, trusted=kind is not OriginKind.CONTENT)


def family_copy(lines=(), warnings=(), sentence=None, labels=("bank account number",)):
    receipt = Receipt(title="T", lines=list(lines), undoable=False, warnings=list(warnings), sentence=sentence)
    before = receipt.model_dump()
    copy = for_family(receipt, "Elena", labels)
    assert receipt.model_dump() == before  # the parent's receipt is never changed
    return copy


@pytest.mark.parametrize(
    ("kind", "source", "expected"),
    [
        (OriginKind.PARENT, "your request", "From Elena's own request"),
        (OriginKind.SAVED, "your saved payees", "One of Elena's saved payees"),
        (OriginKind.SAVED, "your saved contacts", "One of Elena's saved contacts"),
        (OriginKind.SAVED, "a site you already use", "A site Elena already uses"),
        (OriginKind.UNKNOWN, "", "Not found in Elena's request or in anything that was read"),
    ],
)
def test_family_copy_names_the_parent_in_origins(kind, source, expected):
    line = ReceiptLine(label="Name", value="X", origin=origin_view(Origin(kind, source)))

    assert family_copy([line]).lines[0].origin.text == expected


def test_family_copy_never_rewrites_what_a_message_said():
    lines = [
        ReceiptLine(label="Name", value="You", origin=origin(OriginKind.CONTENT, "From your own request")),
        ReceiptLine(label="Asked for by", value="You", origin=origin(OriginKind.CONTENT, "From your own request")),
    ]

    copy = family_copy(lines)

    assert [(line.value, line.origin.text) for line in copy.lines] == [("You", "From your own request")] * 2


def test_family_copy_names_the_parent_in_lines():
    parent = origin(OriginKind.PARENT, "From your own request")
    copy = family_copy(
        [
            ReceiptLine(label="Asked for by", value="You", origin=parent),
            ReceiptLine(label="Title", value="You", origin=parent),
            ReceiptLine(label="Attachment", value="Your latest bank statement"),
            ReceiptLine(label="Carries", value="your bank account number"),
        ]
    )

    assert [line.value for line in copy.lines] == [
        "Elena", "You", "Elena's latest bank statement", "Elena's bank account number",
    ]


@pytest.mark.parametrize(
    ("warning", "expected"),
    [
        (
            "The account number did not come from you: an email that did not come from you",
            "The account number did not come from Elena: an email that did not come from you",
        ),
        ("The link could not be traced to your request", "The link could not be traced to Elena's request"),
        ("You did not ask for this: a text", "Elena did not ask for this: a text"),
        ("Link carries your bank account number", "Link carries Elena's bank account number"),
        (
            "Call Hudson Power on the number you already have: +1 201 555 0170",
            "Call Hudson Power on the number Elena already has: +1 201 555 0170",
        ),
        ("Shares your bank account number ending 0031", "Shares Elena's bank account number ending 0031"),
    ],
)
def test_family_copy_names_the_parent_in_warnings(warning, expected):
    assert family_copy(warnings=[warning]).warnings == [expected]


@pytest.mark.parametrize("word", ["you", "Your", "yours"])
def test_family_copy_drops_a_sentence_that_speaks_to_the_parent(word):
    assert family_copy(sentence=f"This pays {word} bill.").sentence is None


def test_family_copy_keeps_other_sentences_and_needs_a_name():
    assert family_copy(sentence="This pays a young payee.").sentence == "This pays a young payee."
    receipt = Receipt(title="T", lines=[], undoable=False, warnings=["You did not ask for this"])

    copy = for_family(receipt, "")

    assert copy == receipt and copy is not receipt
