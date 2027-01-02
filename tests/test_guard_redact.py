"""What is taken out before anything is sent to Gemini, and what is known to stay."""
import time

import pytest

from kinsign.guard_redact import MODEL_TEXT, redact, would_send
from kinsign.guard_rules import PageFacts


@pytest.mark.parametrize("text, expected", [
    ("Write to marker.person@private.example.", "Write to [email]"),
    ("MARKER+1@sub.private.example", "[email]"),
    ("Call (201) 555-0142 now", "Call [phone] now"),
    ("Call 555-0199 now", "Call [phone] now"),
    ("Call +44 20 7946 0958", "Call [phone]"),
    ("Call 1 (800) 555-0100. 2 new messages", "Call [phone]. 2 new messages"),
    ("201.555.0142", "[phone]"),
    ("Card 4111 1111 1111 1111 ok", "Card [number] ok"),
    ("4111-1111-1111-1111", "[number]"),
    ("SSN 123-45-6789", "SSN [number]"),
    ("account 000123456789", "account [number]"),
    ("code 482913", "code [number]"),
    ("4\u200b111 1111\u00ad 1111 1111", "[number]"),  # hidden characters cannot split it
    ("\uff14\uff11\uff11\uff11\uff11\uff11\uff11\uff11", "[number]"),  # wide digits
    ("IBAN GB29NWBK60161331926819", "IBAN GB29NWBK[number]"),
    ("at 1420 North Maple Avenue, Apt 4B, Springfield, IL 62704 today", "at [address] today"),
    ("12 main st", "[address]"),
    ("10 Downing Street, London SW1A 2AA", "[address]"),
    ("P.O. Box 991", "[address]"),
])
def test_details_are_replaced(text, expected):
    assert redact(text) == expected


@pytest.mark.parametrize("text, expected", [
    ("https://user:pw@bank.example/reset?token=abc123#x", "bank.example"),
    ("see paypal.com/u/jsmith?email=a@b.example", "see paypal.com"),
    ("shop.example:8080/orders/jsmith", "shop.example"),
    ("HTTPS://Bank.Example/a/b", "bank.example"),
])
def test_a_link_keeps_only_its_host(text, expected):
    assert redact(text) == expected


def test_names_after_a_greeting_are_replaced_everywhere():
    out = redact("Dear Zelphina Quockle, Zelphina, your parcel waits. QUOCKLE, reply.")
    assert out == "Dear [name], [name], your parcel waits. [name], reply."
    assert redact("Hi Bo, are you there?") == "Hi [name], are you there?"
    assert redact("Hello Mr. Quockle.") == "Hello [name]."


def test_names_passed_in_are_replaced_however_they_are_written():
    assert redact("ask zelphina quockle today", ["Zelphina Quockle"]) == "ask [name] today"


@pytest.mark.parametrize("text", [
    "Dear Customer, your account is locked.",
    "Hi, Your account is locked. Check your account.",
    "Buy two gift cards within 24 hours for $500.",
    "You have 2 hours to drive here.",
    "Your Apple ID will close. Pay by wire to keep it.",
])
def test_the_words_a_scam_check_needs_stay(text):
    assert redact(text) == text


@pytest.mark.parametrize("text", [
    "ask zelphina about it",  # a name in running text
    "the PIN is 4821",  # five digits or fewer
    "dana at mailbox dot example",
])
def test_known_limits_are_still_limits(text):
    """Stated in the module and in docs/GUARD.md. If one starts working, update both."""
    assert redact(text) == text


def facts(**values):
    return PageFacts(**{"trigger": "load", "url": "https://shop.example/", **values})


def test_would_send_has_only_these_parts_and_only_the_host():
    sent = would_send(facts(
        url="http://jsmith:pw@Shop.Example/users/jsmith?id=1", title="Order for marker@private.example",
        mail=True, fields=["card", "Dear Zelphina"], field="password", sender="someone@private.example",
        copied="copied words", trusted=["private.example"], links=[{"href": "https://a.example/x", "text": "t"}],
    ))
    assert sent == {
        "address": "http://shop.example", "title": "Order for [email]", "is_email_message": True,
        "private_fields": ["password", "card"], "visible_words": "",
    }
    assert would_send(facts(url="file:///home/jsmith/a.html"))["address"] == ""


def test_text_is_redacted_before_it_is_cut():
    text = "a " * ((MODEL_TEXT - 10) // 2) + "marker.person@private.example"
    assert "marker" not in would_send(facts(text=text))["visible_words"]


def test_a_number_cut_in_half_by_the_size_limit_is_dropped():
    text = "x" * 19_900 + " " * 95 + "4111 1111 1111 1111"
    sent = would_send(facts(text=" ".join(["word"] * 3)))["visible_words"]
    assert sent == "word word word"
    assert "4111" not in would_send(facts(text=text))["visible_words"]


@pytest.mark.parametrize("piece", [
    "1 ", "12345 ", "a", "a.", "http://", "Hi Abc. ", "1 a ", "1a", "1-", "Dear Aa ", "(", "@", "www.",
])
def test_long_built_to_be_slow_text_is_quick(piece):
    text = (piece * 20_000)[:20_000]
    start = time.perf_counter()
    redact(text)
    assert time.perf_counter() - start < 1.0
