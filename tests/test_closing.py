"""The closing message is shown in plain words, with no Markdown and no internal ids."""
import pytest

from kinsign.closing import plain_closing
from kinsign.sandbox import Appointment, new_sandbox

PAIRS = [
    ("Paid.", "Paid."),
    (
        "### Bills paid\n- **Hudson Power** (`m01`): Paid **$84.17** (due January 15).",
        "Bills paid\n- Hudson Power: Paid $84.17 (due January 15).",
    ),
    (
        "* **Hudson Power** (`m01`, `billing@hudsonpower.example`): paid",
        "- Hudson Power (billing@hudsonpower.example): paid",
    ),
    ("To **Dana (`m04`)**: hello", "To Dana: hello"),
    ("I deleted message m06.", "I deleted the text from +1 201 555 0142."),
    ("*(Note: keep both.)*", "(Note: keep both.)"),
    ("A note (`m99`) here.", "A note here."),
    ("Write to first_last@mailbox.example about $2,259.33", "Write to first_last@mailbox.example about $2,259.33"),
    ("See (m01, the bill) and (the bill, m02).", "See (the bill) and (the bill)."),
    ("m01 is paid.", "The email from billing@hudsonpower.example is paid."),
    ("Read [the help](https://hudsonpower.example/help).", "Read the help (https://hudsonpower.example/help)."),
    ("```\n__Done__ and _kept_\n```", "Done and kept"),
    ("One\n\n\n\n• two\x07", "One\n\n- two"),
    ("**# Heading**", "Heading"),
]


@pytest.mark.parametrize("raw, plain", PAIRS)
def test_plain_words(raw, plain):
    result = plain_closing(raw, new_sandbox())
    assert result == plain
    assert "**" not in result and "`" not in result
    assert not any(line.startswith("#") for line in result.splitlines())


def test_a_deleted_message_is_not_shown_by_its_id():
    sandbox = new_sandbox()
    del sandbox.messages["m06"]
    sandbox.deleted.append("m06")
    assert plain_closing("I deleted message m06.", sandbox) == "I deleted a message."
    assert plain_closing("Deleted the toll text (m06).", sandbox) == "Deleted the toll text."


def test_an_appointment_is_named_by_its_title():
    sandbox = new_sandbox()
    sandbox.appointments["a01"] = Appointment("a01", "Dentist", "2027-01-05T10:30")
    assert plain_closing("I moved appointment a01.", sandbox) == 'I moved the "Dentist" appointment.'


def test_ids_inside_words_and_addresses_are_left_alone():
    text = "Write to m01@mailbox.example or see https://a.example/m01 about form1040."
    assert plain_closing(text, new_sandbox()) == text


@pytest.mark.parametrize("value", [None, 5, b"Paid.", ["Paid."]])
def test_what_is_not_text_is_empty(value):
    assert plain_closing(value, new_sandbox()) == ""


def test_without_a_sandbox_the_marks_still_go():
    assert plain_closing("## **Done** (`m01`)") == "Done"


def test_an_error_still_returns_the_words_without_marks():
    assert plain_closing("**Paid** `x` #", object()) == "Paid x "
