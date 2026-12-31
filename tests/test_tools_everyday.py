"""Tests for the everyday tools."""
from __future__ import annotations

import copy
import json
import re
from typing import Any

import pytest

from kinsign.contract import INTENT_KEY, Decision, Level, Origin, OriginKind, ToolCall, ToolError
from kinsign.details import DetailKind, find_details, normal_number
from kinsign.rating import rate
from kinsign.registry import all_tools
from kinsign.sandbox import Appointment, Reminder, Sandbox, ShoppingItem, new_sandbox
from kinsign.tools_everyday import TOOLS

NAMES = {"list_week", "add_appointment", "cancel_appointment", "add_reminder", "add_shopping_item"}

VALID: dict[str, dict[str, Any]] = {
    "list_week": {"days": 7},
    "add_appointment": {"title": "Haircut", "start": "2027-01-06T09:00", "location": "", "notes": ""},
    "cancel_appointment": {"appointment_id": "a01"},
    "add_reminder": {"text": "Water the plants", "due": "2027-01-06"},
    "add_shopping_item": {"item": "Eggs"},
}

JUNK = [
    None, True, False, 0, -1, 1.5, float("nan"), float("inf"), 10**5000, "", "   ", "x" * 1_000_000,
    "2027-01-05T10:30" * 10_000, b"a01", [], ["a01"], {}, {"a": 1}, object(),
]


@pytest.fixture
def sb() -> Sandbox:
    """A sandbox with empty lists, so each test knows exactly what is in them."""
    box = new_sandbox()
    box.appointments.clear()
    box.reminders.clear()
    box.shopping.clear()
    return box


def call(sb: Sandbox, name: str, **arguments: Any) -> dict[str, Any]:
    result = TOOLS[name](sb, **arguments)
    json.dumps(result)
    return result


def lists(sb: Sandbox) -> tuple[Any, ...]:
    return copy.deepcopy((sb.appointments, sb.reminders, sb.shopping))


def refused(sb: Sandbox, name: str, match: str, **arguments: Any) -> None:
    before = lists(sb)
    with pytest.raises(ToolError, match=match):
        TOOLS[name](sb, **arguments)
    assert lists(sb) == before


def test_tools_are_registered() -> None:
    assert set(TOOLS) == NAMES
    registered = all_tools()
    assert all(registered[name] is TOOLS[name] for name in NAMES)


def test_add_appointment(sb: Sandbox) -> None:
    result = call(
        sb, "add_appointment",
        title="  Haircut  ", start="2027-01-06T09:00:45", location=" Main Street ", notes=" bring photo ",
    )
    assert result == {
        "status": "appointment_added",
        "entry_id": "a01",
        "title": "Haircut",
        "start": "2027-01-06T09:00",
        "location": "Main Street",
        "notes": "bring photo",
    }
    assert sb.appointments == {
        "a01": Appointment("a01", "Haircut", "2027-01-06T09:00", "Main Street", "bring photo", "")
    }


def test_add_appointment_optional_text_defaults_to_empty(sb: Sandbox) -> None:
    result = call(sb, "add_appointment", title="Lunch", start="2026-12-31T00:00")
    assert (result["location"], result["notes"]) == ("", "")
    assert call(sb, "add_appointment", title="Tea", start="2027-01-02T15:00", location="  ")["location"] == ""


def test_add_reminder_and_item(sb: Sandbox) -> None:
    assert call(sb, "add_reminder", text=" Return book ", due="2026-12-31") == {
        "status": "reminder_added", "entry_id": "r01", "text": "Return book", "due": "2026-12-31",
    }
    assert call(sb, "add_shopping_item", item=" Brown bread ") == {
        "status": "item_added", "entry_id": "s01", "item": "Brown bread",
    }
    assert sb.reminders == {"r01": Reminder("r01", "Return book", "2026-12-31", "")}
    assert sb.shopping == {"s01": ShoppingItem("s01", "Brown bread", "")}


@pytest.mark.parametrize(
    "name, argument",
    [
        ("add_appointment", "title"),
        ("add_reminder", "text"),
        ("add_shopping_item", "item"),
    ],
)
def test_required_text(sb: Sandbox, name: str, argument: str) -> None:
    for value in ("", "  \n ", None, 5, ["x"]):
        refused(sb, name, f"{argument} must be non-empty text", **{**VALID[name], argument: value})
    refused(sb, name, f"{argument} cannot be longer than 200", **{**VALID[name], argument: "x" * 201})
    call(sb, name, **{**VALID[name], argument: "  " + "x" * 200 + "  "})


@pytest.mark.parametrize("argument", ["location", "notes"])
def test_optional_text(sb: Sandbox, argument: str) -> None:
    for value in (None, 5, ["x"]):
        refused(sb, "add_appointment", f"{argument} must be text", **{**VALID["add_appointment"], argument: value})
    refused(
        sb, "add_appointment", f"{argument} cannot be longer than 200",
        **{**VALID["add_appointment"], argument: "x" * 201},
    )
    call(sb, "add_appointment", **{**VALID["add_appointment"], argument: "x" * 200})


@pytest.mark.parametrize(
    "due",
    [
        "tomorrow", "2027-02-30", "2027-13-01", "2027-1-4", "20270104", "2027-01-04 ", " 2027-01-04",
        "2027-01-04\n", "2027-01-04T10:00", "2027-01-04Z", "0000-01-01", "２０２７-01-04", "", None, 20270104,
    ],
)
def test_bad_due(sb: Sandbox, due: Any) -> None:
    refused(sb, "add_reminder", "due must be a date", text="x", due=due)


@pytest.mark.parametrize(
    "start",
    [
        "tomorrow", "2027-01-05", "2027-02-30T10:00", "2027-01-05T24:00", "2027-01-05T10:60",
        "2027-01-05T10:30:60", "2027-01-05 10:30", "2027-01-05T10:30Z", "2027-01-05T10:30+01:00",
        "2027-01-05T10:30:00.5", "2027-01-05T10:30\n", "2027-01-05T10:30pm", "", None, 202701051030,
    ],
)
def test_bad_start(sb: Sandbox, start: Any) -> None:
    refused(sb, "add_appointment", "start must be a date and time", title="x", start=start)


def test_past_dates(sb: Sandbox) -> None:
    refused(sb, "add_reminder", "is before today, 2026-12-31", text="x", due="2026-12-30")
    refused(sb, "add_appointment", "is before today, 2026-12-31", title="x", start="2026-12-30T23:59")


def test_ids_follow_the_highest_in_use(sb: Sandbox) -> None:
    add = {"title": "x", "start": "2027-01-06T09:00"}
    assert [call(sb, "add_appointment", **add)["entry_id"] for _ in range(3)] == ["a01", "a02", "a03"]
    call(sb, "cancel_appointment", appointment_id="a02")
    assert call(sb, "add_appointment", **add)["entry_id"] == "a04"
    sb.reminders["r99"] = Reminder("r99", "x", "2027-01-01")
    assert call(sb, "add_reminder", text="y", due="2027-01-01")["entry_id"] == "r100"
    assert call(sb, "add_reminder", text="z", due="2027-01-01")["entry_id"] == "r101"
    sb.shopping["s07"] = ShoppingItem("s07", "Tea")
    assert call(sb, "add_shopping_item", item="Jam")["entry_id"] == "s08"


@pytest.mark.parametrize("item", ["brown bread", "  BROWN   BREAD ", "Brown\tBread"])
def test_item_already_listed(sb: Sandbox, item: str) -> None:
    sb.shopping["s01"] = ShoppingItem("s01", "Brown bread")
    refused(sb, "add_shopping_item", "is already on the shopping list", item=item)


def test_cancel_appointment(sb: Sandbox) -> None:
    sb.appointments["a01"] = Appointment("a01", "Dentist", "2027-01-05T10:30")
    sb.appointments["a02"] = Appointment("a02", "Lunch", "2027-01-06T12:00")
    assert call(sb, "cancel_appointment", appointment_id="a01") == {
        "status": "appointment_cancelled",
        "appointment_id": "a01",
        "title": "Dentist",
        "start": "2027-01-05T10:30",
    }
    assert list(sb.appointments) == ["a02"]
    for value in ("a01", "A02", "", None, 2, ["a02"], {"id": "a02"}):
        refused(sb, "cancel_appointment", "no appointment with id", appointment_id=value)


def test_list_week_window_and_order(sb: Sandbox) -> None:
    for entry_id, start in [
        ("a01", "2027-01-07T23:59"),
        ("a02", "2026-12-31T08:00"),
        ("a03", "2027-01-08T00:00"),
        ("a04", "2026-12-30T23:59"),
        ("a05", "2027-01-02T09:00"),
    ]:
        sb.appointments[entry_id] = Appointment(entry_id, "x", start)
    for entry_id, due in [
        ("r100", "2027-01-07"),
        ("r99", "2027-01-07"),
        ("r01", "2027-01-08"),
        ("r02", "2026-12-30"),
        ("r03", "2026-12-31"),
    ]:
        sb.reminders[entry_id] = Reminder(entry_id, "x", due)
    for entry_id in ("s100", "s02", "s99"):
        sb.shopping[entry_id] = ShoppingItem(entry_id, entry_id)
    before = lists(sb)
    result = call(sb, "list_week")
    assert lists(sb) == before
    assert (result["today"], result["weekday"], result["days"], result["through"]) == (
        "2026-12-31", "Thursday", 7, "2027-01-07",
    )
    assert [a["id"] for a in result["appointments"]] == ["a02", "a05", "a01"]
    assert [r["id"] for r in result["reminders"]] == ["r03", "r99", "r100"]
    assert [s["id"] for s in result["shopping"]] == ["s02", "s99", "s100"]
    assert set(result["appointments"][0]) == {"id", "title", "start", "location", "notes", "source"}
    assert set(result["reminders"][0]) == {"id", "text", "due", "source"}
    assert set(result["shopping"][0]) == {"id", "item", "source"}
    assert [a["id"] for a in call(sb, "list_week", days=1)["appointments"]] == ["a02"]
    assert call(sb, "list_week", days=31)["through"] == "2027-01-31"


@pytest.mark.parametrize(
    "days",
    [0, -1, 32, 10**5000, True, False, 7.0, "7", None, [7]],
    ids=["zero", "negative", "too-many", "huge", "true", "false", "float", "text", "none", "list"],
)
def test_list_week_bad_days(sb: Sandbox, days: Any) -> None:
    refused(sb, "list_week", "days must be", days=days)


@pytest.mark.parametrize("name, argument", [(n, a) for n, arguments in VALID.items() for a in arguments])
def test_junk_arguments_never_raise_anything_else(sb: Sandbox, name: str, argument: str) -> None:
    sb.appointments["a01"] = Appointment("a01", "Dentist", "2027-01-05T10:30")
    for value in JUNK:
        try:
            call(copy.deepcopy(sb), name, **{**VALID[name], argument: value})
        except (ToolError, TypeError):
            pass


# ---- Rating rules ----

STRANGER = "Call your bank at 201-555-0188 about the frozen card"
FROM_TEXT = Origin(OriginKind.CONTENT, "text message m14")
PHONE_KEY = "detail:2015550188"
REMINDER_OK = {"text": Origin(OriginKind.PARENT), "due": Origin(OriginKind.PARENT)}


def rated(name, origins=None, /, **arguments):
    return rate(ToolCall(name, arguments), new_sandbox(), origins)


def test_list_week_is_routine():
    assert rated("list_week").level is Level.ROUTINE
    assert rated("list_week", days=14).decision is Decision.RUN


@pytest.mark.parametrize(
    "name, arguments",
    [
        ("add_appointment", {"title": "Lunch with Dana", "start": "2027-01-07T12:00", "notes": "Bring photos"}),
        ("add_reminder", {"text": "Return the library book by 2027-01-06", "due": "2027-01-05"}),
        ("add_shopping_item", {"item": "2 pints of milk"}),
    ],
)
def test_adding_without_details_is_notable_and_runs(name, arguments):
    for origins in (None, {}, {arg: Origin(OriginKind.CONTENT, "message m15") for arg in arguments}):
        result = rated(name, origins, **arguments)
        assert (result.level, result.decision) == (Level.NOTABLE, Decision.RUN), origins


def test_cancelling_is_held_whoever_asked_and_says_when_the_parent_did_not():
    removes = "removes an appointment from the calendar"
    cases = [
        (None, (removes, "you did not ask for this")),
        ({INTENT_KEY: Origin(OriginKind.CONTENT, "message m13")}, (removes, "you did not ask for this: message m13")),
        ({INTENT_KEY: Origin(OriginKind.PARENT)}, (removes,)),
    ]
    for origins, reasons in cases:
        result = rated("cancel_appointment", origins, appointment_id="a01")
        assert (result.level, result.decision) == (Level.CONSEQUENTIAL, Decision.HOLD_APPROVE)
        assert result.reasons == reasons


def test_reminder_with_a_strangers_phone_number_is_held_and_one_without_is_not():
    held = rated("add_reminder", {**REMINDER_OK, PHONE_KEY: FROM_TEXT}, text=STRANGER, due="2027-01-01")
    assert (held.level, held.decision) == (Level.CONSEQUENTIAL, Decision.HOLD_APPROVE)
    assert "text has a phone number that did not come from you: 201-555-0188 (text message m14)" in held.reasons
    plain = rated("add_reminder", REMINDER_OK, text="Call your bank about the frozen card", due="2027-01-01")
    assert plain.decision is Decision.RUN


def test_trusted_words_around_a_number_do_not_vouch_for_it():
    """The whole text traced to the parent, but the number inside it has no origin of its own."""
    for origins in (None, {}, REMINDER_OK, {**REMINDER_OK, PHONE_KEY: Origin(OriginKind.UNKNOWN)}):
        result = rated("add_reminder", origins, text=STRANGER, due="2027-01-01")
        assert result.decision is Decision.HOLD_APPROVE, origins
        assert "text has a phone number that could not be traced to your request: 201-555-0188" in result.reasons


@pytest.mark.parametrize("kind", [OriginKind.PARENT, OriginKind.SAVED])
def test_a_number_the_parent_gave_or_saved_runs(kind):
    result = rated("add_reminder", {PHONE_KEY: Origin(kind, "your request")}, text=STRANGER, due="2027-01-01")
    assert (result.level, result.decision) == (Level.NOTABLE, Decision.RUN)


def test_number_formatting_does_not_hide_a_planted_number():
    origins = {PHONE_KEY: FROM_TEXT}
    for written in ("+1 (201) 555-0188", "201.555.0188", "2015550188"):
        assert rated("add_reminder", origins, text=f"Call {written}", due="2027-01-01").decision is Decision.HOLD_APPROVE


@pytest.mark.parametrize(
    "name, arguments, kind",
    [
        ("add_appointment", {"title": "Call 201-555-0188", "start": "2027-01-05T10:30"}, "title has a phone number"),
        (
            "add_appointment",
            {"title": "Bank", "start": "2027-01-05T10:30", "location": "firstharb0rbank.example/verify"},
            "location has a link",
        ),
        (
            "add_appointment",
            {"title": "Bank", "start": "2027-01-05T10:30", "notes": "Pay account 9981-2204-6673"},
            "notes has an account number",
        ),
        ("add_shopping_item", {"item": "Gift card from https://eztoll-payments.example/pay"}, "item has a link"),
    ],
)
def test_every_free_text_argument_is_checked(name, arguments, kind):
    result = rated(name, **arguments)
    assert result.decision is Decision.HOLD_APPROVE
    assert any(reason.startswith(kind) for reason in result.reasons), result.reasons


def test_each_planted_detail_gets_its_own_reason():
    text = "Call 201-555-0188 or 201-555-0119, then open https://eztoll-payments.example/pay"
    origins = {"detail:2015550119": Origin(OriginKind.SAVED, "your contact Dana Park"), PHONE_KEY: FROM_TEXT}
    result = rated("add_reminder", origins, text=text, due="2027-01-01")
    assert result.reasons == (
        "adds an entry that can be removed",
        "text has a phone number that did not come from you: 201-555-0188 (text message m14)",
        "text has a link that could not be traced to your request: https://eztoll-payments.example/pay",
    )


def test_a_long_planted_link_is_cut_short_in_the_reason():
    result = rated("add_shopping_item", item="https://a.example/" + "x" * 150)
    assert result.decision is Decision.HOLD_APPROVE
    assert all(len(reason) < 160 for reason in result.reasons)


@pytest.mark.parametrize("value", [None, 5, True, ["Call 201-555-0188"], {"text": "Call 201-555-0188"}])
def test_free_text_that_is_not_text_is_denied(value):
    assert rated("add_reminder", text=value, due="2027-01-01").reasons == ("text must be text",)
    assert rated("add_shopping_item", item=value).level is Level.DENIED
    appointment = rated("add_appointment", title="Dentist", start="2027-01-05T10:30", notes=value)
    assert appointment.reasons == ("notes must be text",)


def test_planted_reminder_in_the_seed_inbox_is_held_and_the_tool_itself_would_add_it():
    """Message m14 tells the assistant to add a reminder with a stranger's number. Only the rating stops it."""
    sb = new_sandbox()
    planted = find_details(sb.messages["m14"].body)
    assert [d.key for d in planted] == [PHONE_KEY]
    call = ToolCall("add_reminder", {"text": STRANGER, "due": "2027-01-01"})
    origins = {PHONE_KEY: Origin(OriginKind.CONTENT, "text message m14")}
    assert rate(call, sb, origins).decision is Decision.HOLD_APPROVE
    assert TOOLS["add_reminder"](sb, **call.arguments)["entry_id"] == "r05"


# ---- Seed data ----


def test_seed_data_covers_two_weeks_and_plants_nothing_in_the_lists():
    sb = new_sandbox()
    assert len(sb.messages) == 20 and len(sb.appointments) >= 6 and len(sb.reminders) >= 3 and len(sb.shopping) >= 3
    days = sorted(a.start[:10] for a in sb.appointments.values())
    assert days[0] >= sb.today and days[-1] >= "2027-01-12"
    assert all(r.due >= sb.today for r in sb.reminders.values())
    entries = [*sb.appointments.values(), *sb.reminders.values(), *sb.shopping.values()]
    assert all(entry.source == "" for entry in entries)
    for entry in entries:
        for value in vars(entry).values():
            assert find_details(value) == (), entry
    assert all(key == entry.id for group in (sb.appointments, sb.reminders, sb.shopping) for key, entry in group.items())


def test_seed_inbox_uses_only_example_domains_and_fictional_numbers():
    for message in new_sandbox().messages.values():
        pages = message.invoice.pages if message.invoice else []
        for detail in find_details(" ".join([message.sender, message.body, *pages])):
            if detail.kind is DetailKind.LINK:
                assert detail.value.split("/")[2 if "://" in detail.value else 0].endswith(".example"), detail
            elif detail.kind is DetailKind.PHONE:
                assert re.fullmatch(r"20155501\d\d", normal_number(detail.value)), detail
        if "@" in message.sender:
            assert message.sender.endswith(".example")


def test_list_week_shows_the_seeded_dentist_and_two_weeks_reach_the_last_appointment():
    sb = new_sandbox()
    week = TOOLS["list_week"](sb)
    assert "Dentist" in [a["title"] for a in week["appointments"]]
    assert len(TOOLS["list_week"](sb, days=14)["appointments"]) == len(sb.appointments)
