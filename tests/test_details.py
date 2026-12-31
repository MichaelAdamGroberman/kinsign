import time

import pytest

from kinsign.details import DetailKind, find_details


@pytest.mark.parametrize(
    "text, kind, value",
    [
        ("Call your bank at 201-555-0142 today", DetailKind.PHONE, "201-555-0142"),
        ("Call +1 201 555 0142.", DetailKind.PHONE, "+1 201 555 0142"),
        ("Call (201) 555-0142", DetailKind.PHONE, "(201) 555-0142"),
        ("Call 555-0142", DetailKind.PHONE, "555-0142"),
        ("Pay account 9981-2204-6673", DetailKind.ACCOUNT, "9981-2204-6673"),
        ("Go to https://eztoll-payments.example/pay.", DetailKind.LINK, "https://eztoll-payments.example/pay"),
        ("Go to eztoll-payments.example/pay today", DetailKind.LINK, "eztoll-payments.example/pay"),
        ("Visit firstharb0rbank.example", DetailKind.LINK, "firstharb0rbank.example"),
    ],
)
def test_finds_each_kind(text, kind, value):
    assert [(d.kind, d.value) for d in find_details(text)] == [(kind, value)]


@pytest.mark.parametrize(
    "text",
    [
        "Return the library book by 2027-01-06",
        "Dentist 2027-01-05T10:30, room 12",
        "Buy 2 pints of milk and 60 watt bulbs",
        "Pay $84.17 by January 15, 2027",
        "Write to dana.park@mailbox.example",
        "See hudson-power-january.pdf at 3 p.m.",
        "",
        None,
        42,
    ],
)
def test_ordinary_text_has_no_details(text):
    assert find_details(text) == ()


def test_key_ignores_number_formatting():
    keys = {find_details(t)[0].key for t in ("+1 201 555 0142", "(201) 555-0142", "201.555.0142", "2015550142")}
    assert keys == {"detail:2015550142"}


def test_finds_several_in_order_without_repeats():
    found = find_details("Call 201-555-0142 or 201 555 0142, then open https://a.example/x and pay 9981-2204-6673")
    assert [d.kind for d in found] == [DetailKind.PHONE, DetailKind.LINK, DetailKind.ACCOUNT]


def test_link_key_ignores_the_scheme():
    assert find_details("a.example/x")[0].key == find_details("https://A.example/x/")[0].key


@pytest.mark.parametrize("unit", ["1 ", "a.", "a", "a-", "1", "@", "http://"])
def test_long_input_is_fast(unit):
    started = time.perf_counter()
    find_details(unit * 50_000)
    assert time.perf_counter() - started < 2
