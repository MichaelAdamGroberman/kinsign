from kinsign.contact_patterns import MAX_PATTERNS, PATTERN_CODES, find_patterns
from kinsign.contacts import (
    CheckResult,
    Communication,
    Flag,
    KnownContact,
    Severity,
    build_profiles,
    check_all,
)

PROFILES = build_profiles([], (
    KnownContact("Dana Park", ("dana.park@mailbox.example",), ("+1 201 555 0119",), ("Dana",)),
    KnownContact("Ruth Alvarez", ("ruth.alvarez@mailbox.example",), ("+1 201 555 0191",), ("Ruth",)),
    KnownContact("First Harbor Bank", ("alerts@firstharborbank.example",), ("+1 201 555 0192",)),
))
DANA = "+1 201 555 0119"
ONE = "+1 201 555 0193"
TWO = "+1 201 555 0197"


def text(id, body, address=ONE, day=10, hour=10, channel="text", **more):
    when = f"2026-12-{day:02d}T{hour:02d}:00:00" if day else ""
    return Communication(id, channel, address=address, body=body, when=when, **more)


def found(*items, **options):
    return find_patterns(check_all(items, PROFILES), PROFILES, **options)


def ids(code, *items, **options):
    return [p.item_ids for p in found(*items, **options) if p.code == code]


def test_a_new_number_followed_by_a_request_is_a_set_up():
    items = (text("a", "this is my new number", day=10), text("b", "can you send $50", day=12))
    assert ids("setup_then_ask", *items) == [("a", "b")]
    assert found(*items)[0].severity is Severity.DANGER
    assert ids("setup_then_ask", *reversed(items)) == [("a", "b")]


def test_a_set_up_needs_two_messages_close_together_in_order():
    setup = text("a", "this is my new number", day=10)
    assert ids("setup_then_ask", setup, text("b", "send $50", day=20)) == []
    assert ids("setup_then_ask", setup, text("b", "send $50", day=9)) == []
    assert ids("setup_then_ask", setup, text("b", "send $50", address=TWO, day=11)) == []
    assert ids("setup_then_ask", text("a", "new number, send $50")) == []
    assert ids("setup_then_ask", setup, text("b", "send $50", day=0)) == []


def test_one_sender_using_two_names_is_reported():
    items = (text("a", "This is Dana", day=10), text("b", "This is Ruth", day=11))
    assert ids("one_sender_many_names", *items) == [("a", "b")]
    assert ids("one_sender_many_names", text("a", "This is Dana"), text("b", "This is Dana Park", day=11)) == []
    assert ids("one_sender_many_names", text("a", "This is Dana"), text("b", "This is Ruth", address=TWO)) == []


def test_the_same_callback_number_from_different_senders_is_reported():
    items = (text("a", "call 201-555-0195", day=10), text("b", "ring +1 (201) 555 0195", address=TWO, day=11))
    (pattern,) = found(*items)
    assert pattern.code == "shared_callback" and pattern.item_ids == ("a", "b")
    assert "0195" not in pattern.reason


def test_the_same_site_from_different_senders_is_reported_without_repeating_it():
    items = (
        text("a", "urgent, see https://login.prize-claim.example/a"),
        text("b", "go to prize-claim.example/b", address=TWO, day=0),
    )
    (pattern,) = found(*items)
    assert pattern.code == "shared_callback" and pattern.item_ids == ("a", "b")
    assert "prize-claim" not in pattern.reason


def test_one_sender_or_something_on_file_does_not_make_a_shared_callback():
    assert ids("shared_callback", text("a", "call 201-555-0195"), text("b", "call 201-555-0195", day=11)) == []
    for body in ("call 201-555-0192", "see www.firstharborbank.example"):
        assert ids("shared_callback", text("a", body), text("b", body, address=TWO)) == [], body
    body = "call 201-555-0195"
    assert ids("shared_callback", text("a", body, day=1), text("b", body, address=TWO, day=30)) == []


def test_two_unflagged_messages_sharing_a_link_are_not_a_shared_callback():
    body = "watch videos.example/cats"
    assert found(text("a", body), text("b", body, address=TWO)) == []


def test_messages_from_the_address_book_never_make_a_shared_callback():
    body = "urgent, watch videos.example/cats"
    ruth = "+1 201 555 0191"
    assert ids("shared_callback", text("a", body, DANA), text("b", body, ruth)) == []
    assert ids("shared_callback", text("a", body, DANA), text("b", body, ONE)) == []


def test_a_contact_imitated_by_text_and_voice_is_reported():
    items = (
        text("a", "Calling from First Harbor Bank", channel="voice"),
        text("b", "This is First Harbor Bank", address=TWO, day=11),
    )
    (pattern,) = [p for p in found(*items) if p.code == "imitated_on_many_channels"]
    assert pattern.item_ids == ("a", "b") and pattern.contact == "First Harbor Bank"


def test_one_channel_or_a_long_gap_is_not_imitation_on_many_channels():
    first = text("a", "This is Dana", day=1)
    assert ids("imitated_on_many_channels", first, text("b", "This is Dana", address=TWO, day=2)) == []
    later = text("b", "This is Dana", address=TWO, day=30, channel="voice")
    assert ids("imitated_on_many_channels", first, later) == []
    assert ids("imitated_on_many_channels", first, later, window_days=40) == [("a", "b")]


def test_three_pushes_in_two_days_are_repeated_pressure():
    items = [text(n, "urgent", day=10, hour=h) for n, h in (("a", 8), ("b", 9), ("c", 10))]
    (pattern,) = found(*items)
    assert pattern.code == "repeated_pressure" and pattern.severity is Severity.WARNING
    assert pattern.item_ids == ("a", "b", "c")
    assert found(*items[:2]) == []
    assert found(items[0], items[1], text("c", "urgent", day=13)) == []


def test_a_known_number_that_keeps_asking_may_be_taken_over():
    ask = "send me $500 and don't tell Dad"
    items = (text("a", ask, DANA, day=10), text("b", ask, DANA, day=11))
    (pattern,) = found(*items)
    assert pattern.code == "known_sender_changed" and pattern.contact == "Dana Park"
    assert pattern.item_ids == ("a", "b")
    assert found(items[0]) == []
    assert found(items[0], text("b", ask, DANA, day=30)) == []
    cake = "send me $20 for the cake"
    assert found(text("a", cake, DANA), text("b", cake, DANA, day=11)) == []


def test_reasons_never_repeat_a_number_or_link_and_are_single_lines():
    items = [
        text("a", "This is Dana, new number. Call 201-555-0195 http://bad.example/x send $5 urgent", day=10),
        text("b", "This is Ruth. send $5 urgent http://bad.example/x 201-555-0195", day=10, hour=11),
        text("c", "send $5 urgent 201-555-0195", day=10, hour=12),
        text("d", "This is Dana. 201-555-0195", address=TWO, day=11, channel="voice"),
    ]
    patterns = found(*items)
    assert {p.code for p in patterns} == set(PATTERN_CODES) - {"known_sender_changed"}
    for pattern in patterns:
        assert "0195" not in pattern.reason and "bad.example" not in pattern.reason
        assert not pattern.reason.endswith(".")
    assert [p.severity for p in patterns] == sorted(
        (p.severity for p in patterns), key=lambda s: s is not Severity.DANGER
    )


def test_the_list_stops_at_twenty():
    items = [
        text(f"{n}-{s}", f"urgent, visit site{n}.example", address=a) for n in range(30) for s, a in (("a", ONE), ("b", TWO))
    ]
    assert len(found(*items)) == MAX_PATTERNS


def test_odd_data_does_not_raise():
    odd = [
        None,
        "nonsense",
        CheckResult(Communication("a", "text", body=None, when=None, address=None), None, ()),
        CheckResult(Communication("b", "fax", when="later"), "", (Flag("name_not_on_file", Severity.DANGER, "r"),)),
    ]
    assert find_patterns(odd, PROFILES) == []
    assert find_patterns([], {}) == []
    assert find_patterns(odd, PROFILES, window_days=-1) == []


def test_a_sender_the_person_once_replied_to_is_still_a_stranger_for_patterns():
    from kinsign.contacts import Communication, KnownContact, build_profiles, check_all
    from kinsign.contact_patterns import find_patterns

    book = [KnownContact("Dana Park", emails=("dana.park@mailbox.example",), phones=("+1 201 555 0119",), aliases=("Dana",))]
    number = "+1 201 555 0193"
    history = [Communication("h1", "text", direction="out", address=number, when="2026-12-20T10:00:00", body="Who is this?")]
    new = [
        Communication("n1", "text", address=number, when="2026-12-30T16:00:00", body="Hi, it's Dana, this is my new number."),
        Communication("n2", "text", address=number, when="2026-12-31T09:00:00", body="Can you send $400 in gift cards?"),
    ]
    profiles = build_profiles(history, book)
    codes = {pattern.code for pattern in find_patterns(check_all(new, profiles), profiles)}
    assert "setup_then_ask" in codes
    assert "known_sender_changed" not in codes
