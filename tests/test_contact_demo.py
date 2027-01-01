"""The made-up messages give exactly these flags and patterns, so the demo cannot drift."""
from __future__ import annotations

import re

from test_server import Inline, Queued

from kinsign.contact_demo import CONTACTS, MAX_ADVISED, ContactDemo, demo_history, demo_new
from kinsign.contacts import Advice, Flag, Severity

FLAGS = {
    "n01": ["new_number_claim", "asks_for_money", "asks_for_secrecy"],
    "n02": ["name_not_on_file", "lookalike_address", "reply_to_differs", "asks_for_money", "asks_for_secrecy"],
    "n03": ["name_not_on_file", "asks_for_codes", "own_callback_number", "urgency"],
    "n04": ["auth_failed", "urgency"],
    "n05": ["unusual_hour"],
    "n06": [],
    "n07": [],
    "n08": [],
    "n09": [],
    "n10": [],
    "n11": ["asks_for_money", "urgency"],
    "n12": ["own_callback_number", "urgency"],
}


def items(view):
    return {item.id: item for item in view.items}


def codes(view):
    return {item.id: [flag.code for flag in item.flags] for item in view.items}


def remark(result, profile):
    flag = Flag("does_not_sound_like_them", Severity.WARNING, "It does not sound like them", source="gemini")
    return Advice("A short summary", (flag,))


def test_every_new_message_gets_exactly_these_flags():
    assert codes(ContactDemo().view()) == FLAGS


def test_exactly_these_patterns_are_found():
    found = [(p.code, p.severity, p.item_ids, p.contact) for p in ContactDemo().view().patterns]

    assert found == [
        ("setup_then_ask", "danger", ["n01", "n11"], ""),
        ("shared_callback", "danger", ["n03", "n12"], "First Harbor Bank"),
        ("imitated_on_many_channels", "danger", ["n03", "n04"], "First Harbor Bank"),
    ]


def test_messages_are_listed_newest_first():
    times = [item.when for item in ContactDemo().view().items]

    assert times == sorted(times, reverse=True)


def test_the_number_to_call_is_the_one_on_file():
    flags = items(ContactDemo().view())["n03"].flags
    reason = next(f.reason for f in flags if f.code == "own_callback_number")

    assert "+1 201 555 0192" in reason and "0195" not in reason


def test_contacts_are_shown_as_written_and_who_is_common():
    contacts = ContactDemo().view().contacts

    assert [(c.name, c.messages, c.channels, c.common) for c in contacts] == [
        ("Dana Park", 19, ["email", "text"], True),
        ("Ruth Alvarez", 8, ["text"], True),
        ("First Harbor Bank", 3, ["email"], False),
    ]
    assert [c.phones for c in contacts] == [list(c.phones) for c in CONTACTS]


def test_the_data_is_made_up_and_the_ids_are_unique():
    messages = demo_history() + demo_new()
    text = " ".join(f"{m.address} {m.reply_to} {m.body} {m.subject}" for m in messages)

    assert len(demo_history()) == 30
    assert len({m.id for m in messages}) == len(messages)
    assert all(address.endswith(".example") for address in re.findall(r"@[\w.-]*\w", text))
    assert all(number.startswith("01") for number in re.findall(r"555[- ](\d{4})", text))


def test_without_an_adviser_there_is_no_second_opinion():
    view = ContactDemo().view()

    assert view.advice_status == "unavailable"
    assert all(item.advice == "" for item in view.items)


def test_the_adviser_is_asked_once_in_the_background():
    asked = []
    queued = Queued()
    demo = ContactDemo(lambda result, profile: asked.append(result) or remark(result, profile), queued)

    assert demo.view().advice_status == "pending"
    assert demo.view().advice_status == "pending"
    assert len(queued.jobs) == 1 and not asked
    queued.run_all()

    view = demo.view()
    assert view.advice_status == "ready"
    assert len(asked) == sum(bool(f) for f in FLAGS.values()) <= MAX_ADVISED
    assert items(view)["n01"].advice == "A short summary"
    assert items(view)["n06"].advice == ""
    assert "does_not_sound_like_them" not in codes(view)["n06"]
    assert not queued.jobs


def test_the_adviser_gets_the_profile_of_the_contact_being_imitated():
    seen = {}

    def adviser(result, profile):
        seen[result.communication.id] = profile.name if profile else None
        return Advice()

    ContactDemo(adviser, Inline()).view()

    assert seen["n02"] == "Dana Park" and seen["n03"] == "First Harbor Bank" and seen["n11"] is None


def test_an_adviser_cannot_take_a_flag_away_or_add_a_danger():
    def adviser(result, profile):
        return Advice("Looks fine", (Flag("does_not_sound_like_them", Severity.DANGER, "x", source="gemini"),))

    view = ContactDemo(adviser, Inline()).view()

    assert codes(view) == FLAGS
