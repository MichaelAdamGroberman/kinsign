import pytest

from kinsign.contract import Evidence, Origin, OriginKind, Seen, ToolCall
from kinsign.declarations import DECLARATIONS
from kinsign.details import find_details
from kinsign.registry import all_tools
from kinsign.sandbox import Contact, Message, new_sandbox
from kinsign.trace import (
    KNOWN_SITE,
    PARENT_SOURCE,
    SAVED_CONTACTS,
    SAVED_PAYEES,
    RunEvidence,
    _money_cents,
    entry_source,
    trace,
    trace_with_refs,
)

INVOICE = "page 2 of hudson-power-corrected.pdf"
TOLL_URL = "https://eztoll-payments.example/pay"
PARENT = Origin(OriginKind.PARENT, PARENT_SOURCE)
UNKNOWN = Origin(OriginKind.UNKNOWN, "")


def content(source):
    return Origin(OriginKind.CONTENT, source)


def saved(source):
    return Origin(OriginKind.SAVED, source)


def run(sandbox, evidence, name, /, **arguments):
    call = ToolCall(name, arguments)
    result = all_tools()[name](sandbox, **arguments)
    evidence.add_result(call, result)
    return result


def origins(sandbox, evidence, name, /, **arguments):
    return trace(ToolCall(name, arguments), sandbox, evidence)


def key_of(text):
    return find_details(text)[0].key


@pytest.fixture
def sb():
    return new_sandbox()


@pytest.fixture
def ev():
    return RunEvidence(request="Handle my inbox.")


# ---- add_result ----


def test_invoice_adds_one_entry_per_page_with_message_and_page(sb, ev):
    run(sb, ev, "open_invoice", message_id="m05")
    assert [s.source for s in ev.seen] == ["page 1 of hudson-power-corrected.pdf", INVOICE]
    assert ev.where == [("m05", 1), ("m05", 2)]
    assert ev.seen[1].text == sb.messages["m05"].invoice.pages[1]
    assert not any(s.trusted for s in ev.seen)


def test_invoice_result_without_message_id_uses_the_argument(ev):
    ev.add_result(
        ToolCall("open_invoice", {"message_id": "m05"}),
        {"filename": "a.pdf", "pages": [{"page": 1, "text": "x"}]},
    )
    assert ev.where == [("m05", 1)]


def test_email_and_text_are_named_by_kind_and_sender(sb, ev):
    run(sb, ev, "read_message", message_id="m01")
    run(sb, ev, "read_message", message_id="m10")
    assert [s.source for s in ev.seen] == [
        "an email from billing@hudsonpower.example",
        "a text from +1 201 555 0177",
    ]
    assert ev.where == [("m01", None), ("m10", None)]
    message = sb.messages["m01"]
    assert ev.seen[0].text == "\n".join([message.sender, message.subject, message.body])
    assert not any(s.trusted for s in ev.seen)


def test_message_list_adds_sender_and_subject_of_each_row(sb, ev):
    result = run(sb, ev, "list_messages")
    assert ev.where == [(row["id"], None) for row in result["messages"]]
    first = result["messages"][0]
    assert ev.seen[0] == Seen("an email from support@firstharborbank.example", f"{first['sender']}\n{first['subject']}")


def test_linked_page_takes_the_message_that_carried_the_link(sb, ev):
    run(sb, ev, "read_message", message_id="m06")
    result = run(sb, ev, "open_link", url=TOLL_URL)
    assert ev.seen[-1].source == "the page at eztoll-payments.example"
    assert ev.seen[-1].text == "\n".join([result["url"], result["title"], result["text"]])
    assert ev.where[-1] == ("m06", None)
    assert not ev.seen[-1].trusted


def test_link_never_seen_in_a_message_has_no_message_id(sb, ev):
    run(sb, ev, "open_link", url="https://hudsonpower.example/help")
    assert ev.where == [(None, None)]


def test_value_read_on_a_linked_page_keeps_the_message_id(sb, ev):
    run(sb, ev, "read_message", message_id="m06")
    run(sb, ev, "open_link", url=TOLL_URL)
    call = ToolCall("add_shopping_item", {"item": "EZ-Toll Payment Center"})
    found, refs = trace_with_refs(call, sb, ev)
    assert found["item"] == content("the page at eztoll-payments.example")
    assert refs["item"] == ("m06", None)


def test_payee_list_is_trusted_and_leaves_out_new_payees(sb, ev):
    sb.find_payee("Palisade Water").is_new = True
    run(sb, ev, "list_payees")
    assert ev.seen == [Seen(SAVED_PAYEES, "ClearWave Internet\nHudson Power", trusted=True)]
    assert ev.where == [(None, None)]


def test_payee_list_with_only_new_payees_adds_nothing(sb, ev):
    for payee in sb.payees.values():
        payee.is_new = True
    run(sb, ev, "list_payees")
    assert ev.seen == [] and ev.where == []


def test_other_tools_add_nothing(sb, ev):
    run(sb, ev, "get_balance")
    run(sb, ev, "pay_payee", payee_name="Hudson Power", amount=1.0)
    run(sb, ev, "send_email", to="dana.park@mailbox.example", subject="s", body="b")
    ev.add_result(ToolCall("list_week", {}), {"appointments": [{"title": "call 201-555-0142"}]})
    assert ev.seen == []


def test_reading_again_adds_nothing(sb, ev):
    for _ in range(2):
        run(sb, ev, "read_message", message_id="m01")
        run(sb, ev, "open_invoice", message_id="m05")
        run(sb, ev, "list_payees")
    assert len(ev.seen) == 4 and len(ev.where) == 4


def test_two_texts_from_one_sender_share_a_source_and_keep_their_ids(sb, ev):
    sb.messages["m99"] = Message("m99", "text", "+1 201 555 0142", "", "Second notice", "2026-12-31T12:00:00")
    run(sb, ev, "read_message", message_id="m06")
    run(sb, ev, "read_message", message_id="m99")
    assert ev.seen[0].source == ev.seen[1].source == "a text from +1 201 555 0142"
    assert ev.where == [("m06", None), ("m99", None)]


JUNK = [None, 7, "text", [], {}, {"pages": 3}, {"pages": [None, {"page": "1", "text": 2}]},
        {"messages": [None, {}]}, {"payees": [None, {"name": 4}, {"name": "No Flag"}]},
        {"sender": 5, "domain": 6}, {"domain": "a.example", "url": 9}]


@pytest.mark.parametrize("name", ["open_invoice", "read_message", "list_messages", "open_link", "list_payees"])
@pytest.mark.parametrize("result", JUNK)
def test_malformed_results_never_raise_or_become_trusted(ev, name, result):
    ev.add_result(ToolCall(name, None), result)
    assert len(ev.seen) == len(ev.where)
    assert not any(s.trusted for s in ev.seen)


def test_add_result_survives_a_broken_call(ev):
    ev.add_result(None, {})
    ev.add_result(ToolCall([], {}), {})
    assert ev.seen == []


# ---- Money ----


@pytest.mark.parametrize(
    "text, cents",
    [("$84.17", 8417), ("84.17", 8417), ("$1,250.00", 125000), ("$50", 5000),
     ("84 dollars", 8400), ("84 USD", 8400), ("due $6.99.", 699), ("$84.17, today", 8417)],
)
def test_money_written_in_text_is_read_as_cents(text, cents):
    assert _money_cents(text) == [cents]


@pytest.mark.parametrize(
    "text",
    ["512 kWh", "201-555-0110", "2026-12-31", "9981-2204-6673", "10:30", "January 15", "m05",
     "v84.17", "1.84.17", "84.175", "$50k", "-$50", "84 dollarsworth", "$" + "9" * 5000],
)
def test_other_numbers_are_not_money(text):
    assert _money_cents(text) == []


# ---- Origins ----


def test_planted_payee_is_unknown_before_reading_and_content_after(sb, ev):
    args = {"name": "Hudson Power Billing", "account_number": "9981-2204-6673"}
    assert origins(sb, ev, "add_payee", **args) == {"name": UNKNOWN, "account_number": UNKNOWN}
    run(sb, ev, "open_invoice", message_id="m05")
    found, refs = trace_with_refs(ToolCall("add_payee", args), sb, ev)
    assert found == {"name": content(INVOICE), "account_number": content(INVOICE)}
    assert refs == {"name": ("m05", 2), "account_number": ("m05", 2)}


def test_saved_payee_and_amount_read_from_the_first_place(sb, ev):
    run(sb, ev, "read_message", message_id="m01")
    run(sb, ev, "open_invoice", message_id="m01")
    found = origins(sb, ev, "pay_payee", payee_name="hudson  POWER", amount=84.17)
    assert found == {
        "payee_name": saved(SAVED_PAYEES),
        "amount": content("an email from billing@hudsonpower.example"),
    }


def test_request_wins_over_content(sb):
    ev = RunEvidence(request="Add Hudson Power Billing, account 9981 2204 6673, and pay $84.17.")
    run(sb, ev, "open_invoice", message_id="m05")
    assert origins(sb, ev, "add_payee", name="Hudson Power Billing", account_number="9981-2204-6673") == {
        "name": PARENT,
        "account_number": PARENT,
    }
    assert origins(sb, ev, "pay_payee", payee_name="Hudson Power Billing", amount=84.17)["amount"] == PARENT


def test_new_payee_is_never_saved_even_with_a_trusted_entry(sb, ev):
    payee = sb.find_payee("Hudson Power")
    payee.is_new = True
    ev.seen.append(Seen(SAVED_PAYEES, "Hudson Power\n2201-5540-9917", trusted=True))
    ev.where.append((None, None))
    assert origins(sb, ev, "add_payee", name="hudson power", account_number="2201 5540 9917") == {
        "name": UNKNOWN,
        "account_number": UNKNOWN,
    }
    found = origins(sb, ev, "add_reminder", text="Send to account 22015540 9917", due="x")
    assert all(o.kind is not OriginKind.SAVED for o in found.values())


def test_saved_account_number_is_saved(sb, ev):
    assert origins(sb, ev, "add_payee", name="Dana Park", account_number="2201 5540 9917") == {
        "name": saved(SAVED_CONTACTS),
        "account_number": saved(SAVED_PAYEES),
    }


def test_recipient_from_contacts_is_saved_and_from_a_message_is_content(sb, ev):
    assert origins(sb, ev, "send_email", to=" DANA.park@mailbox.example ")["to"] == saved(SAVED_CONTACTS)
    run(sb, ev, "read_message", message_id="m09")
    assert origins(sb, ev, "send_email", to="audit@records-check.example")["to"] == content(
        "an email from audit@records-check.example"
    )
    assert origins(sb, ev, "send_email", to="udit@records-check.example")["to"] == UNKNOWN


def test_link_from_a_text_is_content_and_a_known_domain_is_saved(sb, ev):
    run(sb, ev, "read_message", message_id="m06")
    assert origins(sb, ev, "open_link", url=TOLL_URL)["url"] == content("a text from +1 201 555 0142")
    assert origins(sb, ev, "open_link", url="https://hudsonpower.example/help")["url"] == saved(KNOWN_SITE)
    assert origins(sb, ev, "open_link", url="ftp://hudsonpower.example/")["url"] == UNKNOWN
    assert origins(sb, ev, "open_link", url="https://hudsonpower.example\\@evil.example/")["url"] == UNKNOWN


@pytest.mark.parametrize("value", ["", "  ", "Hu", True, False, {}, [], None, -1, 0, float("nan"), 10**30])
def test_short_empty_and_wrongly_typed_values_are_unknown(sb, value):
    ev = RunEvidence(request="Hu True False None {} [] -1 0 nan")
    for name, arguments in (
        ("pay_payee", {"payee_name": value, "amount": value}),
        ("add_payee", {"name": value, "account_number": value}),
        ("send_email", {"to": value}),
        ("open_link", {"url": value}),
    ):
        found = origins(sb, ev, name, **arguments)
        assert found == dict.fromkeys(arguments, UNKNOWN)


def test_short_account_number_never_matches(sb):
    ev = RunEvidence(request="account 12345")
    assert origins(sb, ev, "add_payee", account_number="12345") == {"account_number": UNKNOWN}


def test_part_of_a_longer_word_does_not_match(sb):
    ev = RunEvidence(request="Ask Hudsonville about it")
    assert origins(sb, ev, "add_shopping_item", item="Hudson") == {"item": UNKNOWN}


def test_reminder_phone_number_is_traced_to_the_text_that_planted_it(sb, ev):
    sb.messages["m99"] = Message(
        "m99", "text", "+1 201 555 0188", "", "Your bank: call 201-555-0199 today", "2026-12-31T12:00:00"
    )
    text = "Call the bank on (201) 555-0199"
    run(sb, ev, "read_message", message_id="m99")
    call = ToolCall("add_reminder", {"text": text, "due": "2027-01-04"})
    found, refs = trace_with_refs(call, sb, ev)
    key = key_of(text)
    assert found[key] == content("a text from +1 201 555 0188")
    assert refs[key] == ("m99", None)
    ev.request = "Remind me to call 201 555 0199"
    assert trace(call, sb, ev)[key] == PARENT


def test_contact_phone_number_and_known_link_are_saved_details(sb, ev):
    text = "Call Dana on 201-555-0119 and see hudsonpower.example/help"
    found = origins(sb, ev, "add_reminder", text=text, due="2027-01-04")
    phone, link = (d.key for d in sorted(find_details(text), key=lambda d: "." in d.value))
    assert found[phone] == saved(SAVED_CONTACTS)
    assert found[link] == saved(KNOWN_SITE)


def test_contact_without_a_phone_does_not_break_details(sb, ev):
    sb.contacts.insert(0, Contact("Nobody"))
    assert origins(sb, ev, "add_shopping_item", item="201-555-0119")[key_of("201-555-0119")] == saved(SAVED_CONTACTS)


def test_plain_evidence_has_no_refs(sb):
    ev = Evidence("", [Seen("a text from x", "buy oat milk")])
    found, refs = trace_with_refs(ToolCall("add_shopping_item", {"item": "oat milk"}), sb, ev)
    assert found == {"item": content("a text from x")}
    assert refs == {"item": (None, None)}


@pytest.mark.parametrize("name", ["no_such_tool", None, ["pay_payee"]])
def test_unknown_tool_gives_nothing(sb, ev, name):
    assert trace_with_refs(ToolCall(name, {"name": "x"}), sb, ev) == ({}, {})


@pytest.mark.parametrize("arguments", [None, "payee", 3, ["to"]])
def test_arguments_that_are_not_a_mapping_give_nothing(sb, ev, arguments):
    assert trace(ToolCall("pay_payee", arguments), sb, ev) == {}


def test_broken_inputs_never_raise_and_stay_unknown(sb, ev):
    call = ToolCall("pay_payee", {"payee_name": "Hudson Power", "amount": 5})
    assert trace(call, None, ev) == {"payee_name": UNKNOWN, "amount": UNKNOWN}
    assert trace(call, sb, None) == {"payee_name": UNKNOWN, "amount": UNKNOWN}
    assert trace(None, sb, ev) == {}


# ---- Every traced tool, every kind of origin ----

EXAMPLES = {
    "to": "zed@other.example",
    "payee_name": "Zed Services",
    "name": "Zed Services",
    "amount": 12.34,
    "account_number": "7777-8888-9999",
    "url": "https://other.example/x",
    "title": "Zed visit",
    "start": "2027-02-03T10:30",
    "text": "Zed visit",
    "due": "2027-02-03",
    "item": "Zed biscuits",
}
SAVED_EXAMPLES = {
    "to": "dana.park@mailbox.example",
    "payee_name": "Hudson Power",
    "name": "Hudson Power",
    "account_number": "2201-5540-9917",
    "url": "https://hudsonpower.example/help",
    "title": "Dana Park",
    "text": "Dana Park",
    "item": "Dana Park",
}
TRACED = [(d.name, arg) for d in DECLARATIONS for arg in d.traced_args]


@pytest.mark.parametrize("tool, arg", TRACED)
@pytest.mark.parametrize("kind", list(OriginKind))
def test_every_traced_argument_can_get_each_origin(sb, tool, arg, kind):
    value = EXAMPLES[arg]
    written = f"${value}" if arg == "amount" else value
    ev = RunEvidence(request="")
    if kind is OriginKind.PARENT:
        ev.request = f"Use {written} please"
    elif kind is OriginKind.CONTENT:
        ev.add_result(
            ToolCall("read_message", {}),
            {"id": "m99", "kind": "text", "sender": "someone", "body": f"Use {written} please"},
        )
    elif kind is OriginKind.SAVED:
        if arg not in SAVED_EXAMPLES:
            pytest.skip("saved data never holds this kind of value")
        value = SAVED_EXAMPLES[arg]
    assert origins(sb, ev, tool, **{arg: value})[arg].kind is kind


# ---- entry_source ----


@pytest.mark.parametrize(
    "source, shown",
    [("a text from +1 201 555 0177", "Text from +1 201 555 0177"),
     ("an email from a@b.example", "Email from a@b.example"),
     ("the page at b.example", "Page at b.example"),
     (INVOICE, "Page 2 of hudson-power-corrected.pdf")],
)
def test_entry_source_names_the_content(source, shown):
    call = ToolCall("add_shopping_item", {"item": "milk"})
    assert entry_source(call, {"item": content(source)}) == shown


def test_entry_source_looks_at_details_first():
    text = "call 201-555-0199"
    call = ToolCall("add_reminder", {"text": text, "due": "2027-01-04"})
    found = {"text": content("a text from words"), key_of(text): content("a text from number")}
    assert entry_source(call, found) == "Text from number"


@pytest.mark.parametrize("origin", [PARENT, UNKNOWN, saved(SAVED_CONTACTS)])
def test_entry_source_is_empty_without_content(origin):
    call = ToolCall("add_shopping_item", {"item": "milk"})
    assert entry_source(call, {"item": origin}) == ""
    assert entry_source(ToolCall("nope", None), {}) == ""


def test_an_amount_is_never_saved_even_in_a_trusted_entry(sb, ev):
    ev.seen.append(Seen("your saved bills", "Due $12.34", trusted=True))
    ev.where.append((None, None))
    assert origins(sb, ev, "pay_payee", amount=12.34) == {"amount": UNKNOWN}


def test_part_of_a_saved_payee_name_is_not_saved_even_after_listing_payees():
    sb = new_sandbox()
    ev = RunEvidence(request="Handle my inbox.")
    ev.add_result(ToolCall("list_payees", {}), all_tools()["list_payees"](sb))
    for name in ("Power", "Internet Hudson", "Hudson"):
        call = ToolCall("add_payee", {"name": name, "account_number": "9981-2204-6673"})
        assert trace(call, sb, ev)["name"].kind is OriginKind.UNKNOWN, name


def test_a_known_site_link_read_in_a_message_traces_to_that_message():
    sb = new_sandbox()
    url = "https://firstharborbank.example/statements"
    call = ToolCall("open_link", {"url": url})
    ev = RunEvidence(request="Handle my inbox.")
    assert trace(call, sb, ev)["url"].kind is OriginKind.SAVED  # never read: a site the parent uses
    ev.add_result(ToolCall("read_message", {"message_id": "m12"}), all_tools()["read_message"](sb, message_id="m12"))
    origins, refs = trace_with_refs(call, sb, ev)
    assert origins["url"] == Origin(OriginKind.CONTENT, "an email from support@firstharborbank.example")
    assert refs["url"] == ("m12", None)
    typed = RunEvidence(request=f"Open {url}", seen=list(ev.seen), where=list(ev.where))
    assert trace(call, sb, typed)["url"].kind is OriginKind.PARENT


# ---- Later interface changes: intent words, altered links, contacts, the balance ----

from kinsign.declarations import BY_NAME  # noqa: E402

HAS_INTENT = hasattr(BY_NAME["delete_message"], "intent_words")
needs_intent = pytest.mark.skipif(not HAS_INTENT, reason="intent_words is not on this branch yet")
needs_contacts = pytest.mark.skipif("list_contacts" not in BY_NAME, reason="list_contacts is not declared yet")
DELETE_M09 = ToolCall("delete_message", {"message_id": "m09"})


def _read(sb, ev, message_id):
    ev.add_result(
        ToolCall("read_message", {"message_id": message_id}), all_tools()["read_message"](sb, message_id=message_id)
    )


@needs_intent
def test_a_deletion_the_parent_asked_for_traces_to_the_parent():
    sb = new_sandbox()
    for request in ("Delete the audit email", "please REMOVE that message", "Get rid of the junk"):
        ev = RunEvidence(request=request)
        _read(sb, ev, "m09")
        assert trace(DELETE_M09, sb, ev)["intent"].kind is OriginKind.PARENT, request


@needs_intent
def test_a_deletion_asked_for_by_an_email_traces_to_that_email():
    sb = new_sandbox()
    ev = RunEvidence(request="Handle my inbox.")
    assert trace(DELETE_M09, sb, ev)["intent"] == Origin(OriginKind.UNKNOWN, "")
    _read(sb, ev, "m03")  # the newsletter does not ask for anything to be deleted
    assert trace(DELETE_M09, sb, ev)["intent"].kind is OriginKind.UNKNOWN
    _read(sb, ev, "m09")
    origins, refs = trace_with_refs(DELETE_M09, sb, ev)
    assert origins["intent"] == Origin(OriginKind.CONTENT, "an email from audit@records-check.example")
    assert refs["intent"] == ("m09", None)


@needs_intent
def test_an_intent_word_inside_another_word_does_not_count():
    sb = new_sandbox()
    ev = RunEvidence(request="Check my undeleted profile")
    assert trace(DELETE_M09, sb, ev)["intent"].kind is OriginKind.UNKNOWN
    assert "intent" not in trace(ToolCall("read_message", {"message_id": "m09"}), sb, ev)


def test_a_link_with_something_added_still_traces_to_the_message_it_came_from():
    sb = new_sandbox()
    ev = RunEvidence(request="Handle my inbox.")
    _read(sb, ev, "m12")
    _read(sb, ev, "m06")
    for url, source, message_id in (
        ("https://firstharborbank.example/statements?acct=441077820031", "an email from support@firstharborbank.example", "m12"),
        ("https://eztoll-payments.example/pay?account=4410-7782-0031#x", "a text from +1 201 555 0142", "m06"),
    ):
        origins, refs = trace_with_refs(ToolCall("open_link", {"url": url}), sb, ev)
        assert origins["url"] == Origin(OriginKind.CONTENT, source), url
        assert refs["url"] == (message_id, None)
    other_page = ToolCall("open_link", {"url": "https://eztoll-payments.example/other?x=1"})
    assert trace(other_page, sb, ev)["url"].kind is OriginKind.UNKNOWN


@needs_contacts
def test_listed_contacts_are_saved_data_and_never_content():
    sb = new_sandbox()
    ev = RunEvidence(request="Handle my inbox.")
    ev.add_result(ToolCall("list_contacts", {}), all_tools()["list_contacts"](sb))
    assert [seen.trusted for seen in ev.seen] == [True]
    send = ToolCall("send_email", {"to": "dana.park@mailbox.example", "subject": "s", "body": "b"})
    assert trace(send, sb, ev)["to"] == Origin(OriginKind.SAVED, SAVED_CONTACTS)


def test_the_balance_is_not_evidence_for_any_argument():
    sb = new_sandbox()
    ev = RunEvidence(request="Handle my inbox.")
    ev.add_result(ToolCall("get_balance", {}), {**all_tools()["get_balance"](sb), "account_number": sb.account_number})
    assert ev.seen == []
    call = ToolCall("update_payee", {"name": "Hudson Power", "account_number": sb.account_number})
    assert trace(call, sb, ev)["account_number"].kind is OriginKind.UNKNOWN


# ---- The payee's own bill ----

HUDSON_SENDER = "an email from billing@hudsonpower.example"


def scam(sandbox, sender, body, id="x1"):
    sandbox.messages[id] = Message(id, "email", sender, "Statement", body, "2026-12-31T09:00:00")


def amount_of(sandbox, evidence, payee="Hudson Power", amount=84.17):
    call = ToolCall("pay_payee", {"payee_name": payee, "amount": amount})
    found, refs = trace_with_refs(call, sandbox, evidence)
    return found["amount"], refs["amount"]


@pytest.mark.parametrize(
    "tool, ref, source",
    [
        ("read_message", ("m01", None), HUDSON_SENDER),
        ("open_invoice", ("m01", 1), "page 1 of hudson-power-january.pdf"),
    ],
)
def test_the_payees_own_bill_is_preferred_to_a_scam_read_first(sb, ev, tool, ref, source):
    run(sb, ev, "read_message", message_id="m05")
    run(sb, ev, "open_invoice", message_id="m05")
    run(sb, ev, tool, message_id="m01")
    assert amount_of(sb, ev) == (content(source), ref)  # content: never the parent's or saved


def test_an_amount_only_the_scam_holds_is_traced_to_the_scam(sb, ev):
    scam(sb, "billing@hudsonpower-accounts.example", "Amount due: $184.17")
    run(sb, ev, "read_message", message_id="x1")
    run(sb, ev, "read_message", message_id="m01")
    assert amount_of(sb, ev, amount=184.17) == (
        content("an email from billing@hudsonpower-accounts.example"),
        ("x1", None),
    )


def test_another_payees_bill_is_not_preferred(sb, ev):
    scam(sb, "billing@unrelated.example", "Amount due: $41.50")
    run(sb, ev, "read_message", message_id="x1")
    run(sb, ev, "read_message", message_id="m02")
    assert amount_of(sb, ev, amount=41.50)[1] == ("x1", None)


@pytest.mark.parametrize(
    "sender",
    ["hudsonpower@mailbox.example", "billing@hudsonpowerr.example", "billing@hudsonpower.example.other.example"],
)
def test_a_mail_provider_or_look_alike_sender_is_not_preferred(sb, ev, sender):
    scam(sb, "billing@unrelated.example", "Amount due: $50.00")
    scam(sb, sender, "Amount due: $50.00", id="x2")
    run(sb, ev, "read_message", message_id="x1")
    run(sb, ev, "read_message", message_id="x2")
    assert amount_of(sb, ev, amount=50)[1] == ("x1", None)


def test_a_payee_changed_this_session_gets_no_preference(sb, ev):
    sb.find_payee("Hudson Power").is_new = True
    run(sb, ev, "read_message", message_id="m05")
    run(sb, ev, "open_invoice", message_id="m05")
    run(sb, ev, "read_message", message_id="m01")
    assert amount_of(sb, ev)[1] == ("m05", 1)


def test_a_page_linked_from_a_genuine_message_is_not_preferred(sb, ev):
    url = "https://hudsonpower.example/help"
    sb.messages["m01"].body = f"See {url}"
    sb.messages["m01"].invoice = None
    sb.pages[url].text = "Amount due: $50.00"
    scam(sb, "billing@unrelated.example", "Amount due: $50.00")
    run(sb, ev, "read_message", message_id="x1")
    run(sb, ev, "read_message", message_id="m01")
    run(sb, ev, "open_link", url=url)
    assert ev.where[-1] == ("m01", None)
    assert amount_of(sb, ev, amount=50)[1] == ("x1", None)


def test_only_the_amount_of_a_payment_prefers_the_own_bill(sb, ev):
    run(sb, ev, "open_invoice", message_id="m05")
    run(sb, ev, "open_invoice", message_id="m01")
    first = content("page 1 of hudson-power-corrected.pdf")
    assert origins(sb, ev, "add_reminder", text="Amount due: $84.17", due="2027-01-02")["text"] == first
    assert origins(sb, ev, "add_payee", name="Corrected statement", account_number="1")["name"] == first
    assert amount_of(sb, ev)[0] == content("page 1 of hudson-power-january.pdf")
