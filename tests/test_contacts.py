import time
from dataclasses import replace

import pytest

from kinsign.contacts import (
    ADVICE_CODES,
    CODE_FLAGS,
    MAX_FLAGS,
    Advice,
    CheckResult,
    Communication,
    Flag,
    KnownContact,
    Severity,
    build_profiles,
    check,
    check_all,
    contact_key,
    normal_address,
    with_advice,
)

CONTACTS = (
    KnownContact("Dana Park", ("dana.park@mailbox.example",), ("+1 201 555 0119",), ("Dana",)),
    KnownContact("Ruth Alvarez", ("ruth.alvarez@mailbox.example",), ("+1 201 555 0191",), ("Ruth",)),
    KnownContact("First Harbor Bank", ("alerts@firstharborbank.example",), ("+1 201 555 0192",)),
)
DANA = "+1 201 555 0119"
STRANGER = "+1 201 555 0193"
DANA_MAIL = "dana.park@mailbox.example"
BANK_MAIL = "alerts@firstharborbank.example"


def history():
    items = [
        Communication(f"h{n}", "text", address=DANA, when=f"2026-12-{n + 1:02d}T{8 + n:02d}:00:00", body=f"note {n}")
        for n in range(10)
    ]
    items.append(Communication("h10", "text", address=DANA, when="2026-12-20T21:00:00", body="night"))
    items += [
        Communication(f"o{n}", "text", "out", address=DANA, when=f"2026-12-2{n}T12:00:00", body="ok") for n in range(2)
    ]
    return items


PROFILES = build_profiles(history(), CONTACTS)


def text(body, address=STRANGER, **more):
    return Communication("x", "text", address=address, body=body, **more)


def mail(body, address=DANA_MAIL, **more):
    return Communication("x", "email", address=address, body=body, **more)


def codes(item, profiles=PROFILES):
    return [flag.code for flag in check(item, profiles).flags]


def flag(item, code, profiles=PROFILES):
    return next(f for f in check(item, profiles).flags if f.code == code)


def test_names_and_addresses_match_however_they_are_written():
    assert contact_key("  DANA   park ") == "dana park"
    assert normal_address(" Dana.Park@Mailbox.Example ") == DANA_MAIL
    assert normal_address("") == ""
    for written in ("+1 201 555 0119", "(201) 555-0119", "201.555.0119"):
        assert normal_address(written) == "2015550119"
        assert check(text("hello", written), PROFILES).contact == "Dana Park"


def test_an_imessage_email_address_matches_the_contact():
    result = check(text("hello", DANA_MAIL), PROFILES)
    assert result.contact == "Dana Park" and result.flags == () and result.severity is None


def test_a_profile_records_how_someone_usually_gets_in_touch():
    dana = PROFILES["dana park"]
    assert (dana.messages_in, dana.messages_out, dana.common, dana.on_file) == (11, 2, True, True)
    assert dana.channels == {"text"} and 8 in dana.hours and 21 in dana.hours and 3 not in dana.hours
    assert dana.samples[0] == "night" and len(dana.samples) == 5
    assert dana.last_seen == "2026-12-21T12:00:00"
    assert PROFILES["ruth alvarez"].common is False


def test_a_fake_in_the_history_never_becomes_known():
    fake = text("Hi, this is Dana", display_name="Dana Park", when="2026-12-01T10:00:00")
    profiles = build_profiles([*history(), fake, replace(fake, id="y")], CONTACTS)
    assert set(profiles) == {"dana park", "ruth alvarez", "first harbor bank"}
    assert "2015550193" not in profiles["dana park"].phones
    assert "name_not_on_file" in codes(fake, profiles)


def test_an_address_the_person_wrote_to_is_learned():
    sent = Communication("o", "text", "out", address="+1 201 555 0198", body="see you")
    got = text("yes", "+1 201 555 0198", display_name="Sam Lee")
    learned = build_profiles([sent, got], CONTACTS)["sam lee"]
    assert not learned.on_file and learned.phones == {"2015550198"} and learned.messages_in == 1
    assert build_profiles([sent])["+1 201 555 0198"].name == "+1 201 555 0198"


def test_a_learned_name_never_joins_an_address_book_contact():
    sent = Communication("o", "text", "out", address=STRANGER, display_name="Dana Park", body="who is this")
    profiles = build_profiles([sent], CONTACTS)
    assert profiles["dana park"].phones == {"2015550119"}
    assert profiles["+1 201 555 0193"].on_file is False


@pytest.mark.parametrize("body", [
    "This is Dana", "it's Dana Park", "Hi Mum, it's me, Dana", "Hey it\u2019s Dana here",
    "This is the fraud team at First Harbor Bank", "I am calling from First Harbor Bank",
    "This is Sam from First Harbor Bank", "This is The Fraud Team at First Harbor Bank",
])
def test_someone_not_on_file_saying_they_are_a_contact_is_flagged(body):
    found = flag(text(body), "name_not_on_file")
    assert found.severity is Severity.DANGER and found.contact in ("Dana Park", "First Harbor Bank")
    assert "not the one on file" in found.reason and "+1 201 555 01" in found.reason


@pytest.mark.parametrize("body", [
    "say hi to Dana Park for me", "I saw Dana yesterday", "I think it's Dana Park who rang",
    "This is Dana's neighbour", "This is Dana Smith from the dentist", "This is Danapoint Marina",
    "This is a photo from Dana", "First Harbor Bank: a payment was stopped",
])
def test_merely_mentioning_a_contact_is_not_a_claim(body):
    assert "name_not_on_file" not in codes(text(body))


def test_the_name_shown_counts_but_a_very_short_alias_never_does():
    assert "name_not_on_file" in codes(text("hello", display_name="dana  PARK"))
    profiles = build_profiles([], [KnownContact("Albert Ng", phones=("201 555 0198",), aliases=("Al",))])
    assert codes(text("This is Al", display_name="Al"), profiles) == []
    assert "name_not_on_file" not in codes(text("hello", DANA, display_name="Dana Park"))


def test_an_email_domain_one_letter_off_is_named():
    found = flag(mail("hi", "dana.park@mailbax.example"), "lookalike_address")
    assert "ends in mailbax.example, which looks like mailbox.example" in found.reason
    assert found.contact == "Dana Park" and found.severity is Severity.DANGER
    assert "lookalike_address" in codes(mail("hi", "billing@firstharb0rbank.example"))


def test_a_name_part_one_letter_off_is_named():
    found = flag(mail("hi", "dana.parks@mailbox.example"), "lookalike_address")
    assert found.reason == f"The address dana.parks@mailbox.example looks like {DANA_MAIL} but is not the same"


def test_a_stranger_on_a_shared_mail_service_is_not_a_lookalike():
    assert codes(mail("hi", "bob.jones@mailbax.example")) == []
    assert codes(mail("hi", "bob.jones@mailbox.example")) == []
    assert "lookalike_address" not in codes(mail("hi", BANK_MAIL))
    assert "lookalike_address" not in codes(text("hi", "dana.park@mailbax.example"))


def test_replies_going_elsewhere_are_flagged():
    stranger = mail("hi", "bob@shop.example", reply_to="bob@other.example")
    assert flag(stranger, "reply_to_differs").severity is Severity.WARNING
    assert flag(mail("hi", reply_to="x@other.example"), "reply_to_differs").severity is Severity.DANGER
    claimed = mail("hi", "bob@shop.example", display_name="Dana Park", reply_to="x@other.example")
    assert flag(claimed, "reply_to_differs").severity is Severity.DANGER
    assert "reply_to_differs" not in codes(mail("hi", reply_to="Dana.Park@mailbox.example"))


def test_failed_sending_checks_count_for_a_contacts_domain_only():
    for result in ("fail", "softfail"):
        assert flag(mail("hi", BANK_MAIL, auth={"spf": result}), "auth_failed").severity is Severity.DANGER
    other = flag(mail("hi", "help@firstharborbank.example", auth={"dmarc": "fail"}), "auth_failed")
    assert other.contact == "First Harbor Bank"
    for auth in ({}, {"spf": "pass", "dkim": "none"}):
        assert codes(mail("hi", BANK_MAIL, auth=auth)) == []
    assert codes(mail("hi", "bob@shop.example", auth={"spf": "fail"})) == []


def test_a_new_number_from_a_stranger_is_flagged():
    for body in ("this is my new number", "I got a new phone", "I changed my number", "I dropped my phone",
                 "lost my old phone"):
        assert "new_number_claim" in codes(text(body)), body
    assert "new_number_claim" in codes(Communication("v", "voice", address=STRANGER, body="new number"))
    assert flag(text("It's Dana, new number"), "new_number_claim").contact == "Dana Park"
    assert "new_number_claim" not in codes(text("I got a new phone", DANA))
    assert "new_number_claim" not in codes(mail("my new number", "bob@shop.example"))
    assert "new_number_claim" not in codes(text("I lost my keys. Phone me"))


def test_a_shop_writing_about_a_phone_is_not_a_new_number():
    for body in ("Your new phone has shipped", "new phone deals this week", "We fix a broken phone screen",
                 "You dropped your phone", "Lost phone? We can help"):
        assert "new_number_claim" not in codes(text(body)), body
    for body in ("this is my new phone", "this is my new number", "my phone broke", "lost my phone",
                 "I\u2019ve broken my phone", "I got a new phone"):
        assert "new_number_claim" in codes(text(body)), body


def test_replying_once_does_not_switch_off_the_imitation_checks():
    fake = "dana.park@mailbax.example"
    sent = Communication("o", "email", "out", address=fake, body="who is this")
    profiles = build_profiles([*history(), sent], CONTACTS)
    result = check(mail("hi", fake, display_name="Dana Park"), profiles)
    assert {"name_not_on_file", "lookalike_address"} <= {f.code for f in result.flags}
    assert result.contact == fake and {f.contact for f in result.flags} == {"Dana Park"}
    assert "lookalike_address" in codes(mail("hi", "dana.parks@mailbax.example"), profiles)


def test_a_learned_number_can_still_be_a_new_number_trick():
    sent = Communication("o", "text", "out", address=STRANGER, body="who is this")
    profiles = build_profiles([*history(), sent], CONTACTS)
    assert "new_number_claim" in codes(text("It's Dana, this is my new number"), profiles)
    assert "name_not_on_file" in codes(text("It's Dana, this is my new number"), profiles)


def test_a_way_of_writing_they_never_use_is_noted():
    assert codes(mail("hi")) == ["unusual_channel"]
    assert codes(mail("hi", BANK_MAIL)) == []  # too little history to say


def test_an_hour_they_never_write_at_is_noted():
    assert codes(text("Are you awake?", DANA, when="2026-12-30T03:12:00")) == ["unusual_hour"]
    for when in ("2026-12-30T07:10:00", "2026-12-30T22:59:00", "2026-12-30T18:20:00", "not a date", "2026-12-30"):
        assert codes(text("hi", DANA, when=when)) == [], when
    assert codes(text("hi", "+1 201 555 0191", when="2026-12-30T03:00:00")) == []


def test_hours_wrap_around_midnight():
    late = [text("x", DANA, when=f"2026-12-0{n}T23:00:00") for n in range(1, 9)]
    profiles = build_profiles(late, CONTACTS)
    assert codes(text("hi", DANA, when="2026-12-30T00:30:00"), profiles) == []


@pytest.mark.parametrize("code, yes, no", [
    ("asks_for_money",
     ("buy gift cards", "please wire it", "make a transfer", "send me $40", "pay 200 dollars", "lend me money",
      "use bitcoin", "open your payment app"),
     ("we stopped a payment of $980", "send me the photos", "the wireless is down")),
    ("asks_for_codes",
     ("read me the one-time code", "your verification code", "the passcode", "what is your PIN", "reset my password",
      "the code we sent"),
     ("the postcode is wrong", "put a pin in it", "dress code")),
    ("asks_for_secrecy",
     ("don't tell Dad", "Don\u2019t call the old one", "keep this between us", "no need to check", "it is already approved"),
     ("call me later", "tell Dad I said hi")),
    ("urgency",
     ("do it right away", "immediately", "urgent", "today only", "within 30 minutes", "within 1 hour",
      "before it's too late", "your account will be closed", "account will be suspended"),
     ("see you today", "within the week", "call now")),
])
def test_wording_that_asks_or_pushes_is_flagged(code, yes, no):
    for body in yes:
        assert code in codes(text(body)), body
    for body in no:
        assert code not in codes(text(body)), body


def test_one_ordinary_request_from_a_real_number_is_left_alone():
    assert codes(text("Can you send me the $20 for the cake?", DANA)) == []
    assert codes(text("The plumber is on 201-555-0133", DANA)) == []


def test_two_kinds_of_request_from_a_real_number_are_both_reported():
    assert codes(text("Send me $200 and don't tell Dad", DANA)) == ["asks_for_money", "asks_for_secrecy"]


def test_a_single_request_is_reported_once_something_else_is_wrong():
    assert "asks_for_money" in codes(mail("send me $20", auth={"spf": "fail"}))


def test_a_callback_number_is_replaced_by_the_number_on_file():
    item = text("This is the fraud team at First Harbor Bank. Call 201-555-0195 now.")
    found = flag(item, "own_callback_number")
    assert "+1 201 555 0192" in found.reason and "0195" not in found.reason
    assert flag(text("call 201-555-0195"), "own_callback_number").reason.endswith("to check this")


def test_the_senders_own_number_or_the_number_on_file_is_not_a_callback_trick():
    assert codes(text("ring me on (201) 555-0193")) == []
    assert "own_callback_number" not in codes(text("Calling from First Harbor Bank, ring 201-555-0192"))


def test_a_full_fake_lists_the_most_severe_first():
    item = mail(
        "Buy three $100 gift cards and keep this between us", "dana.park@mailbax.example",
        display_name="Dana Park", reply_to="dana.private@quickpost.example",
    )
    assert codes(item) == [
        "name_not_on_file", "lookalike_address", "reply_to_differs", "asks_for_money", "asks_for_secrecy"
    ]
    assert check(item, PROFILES).severity is Severity.DANGER
    for found in check(item, PROFILES).flags:
        assert found.code in CODE_FLAGS and found.source == "code" and not found.reason.endswith(".")


def test_messages_the_person_sent_are_not_checked():
    sent = replace(text("send me $50 urgently"), direction="out")
    assert codes(sent) == []
    items = [sent, text("a", when="2026-12-01T10:00:00"), replace(text("b"), id="new", when="2026-12-02T10:00:00"),
             replace(text("c"), id="undated")]
    assert [r.communication.body for r in check_all(items, PROFILES)] == ["b", "a", "c"]


def test_a_huge_message_is_fast_and_the_list_stays_short():
    body = "it's Dana, new number, send $5 urgent don't tell your PIN call 201-555-0195 " * 20000
    for repeated in (body, "x " * 20000, "a." * 20000, "1 " * 20000, "@" * 20000):
        started = time.perf_counter()
        result = check(mail(repeated, "dana.park@mailbax.example", reply_to="a@b.example", subject=repeated), PROFILES)
        assert len(result.flags) <= MAX_FLAGS
        assert time.perf_counter() - started < 2


def test_empty_and_odd_input_does_not_raise():
    odd = [
        Communication("a", "text"),
        Communication("b", "email", address="@", reply_to="@", body="", when="soon"),
        Communication("c", "fax", address="+++", display_name="   ", when="2026-13-45T99:00:00"),
    ]
    assert all(check(item, PROFILES).flags == () for item in odd)
    assert all(check(item, {}).flags == () for item in odd)
    assert build_profiles(odd, [KnownContact("")])== {}


def advice_flag(**changes):
    made = Flag("does_not_sound_like_them", Severity.WARNING, "It does not read like them", "Dana Park", "gemini")
    return replace(made, **changes)


def test_advice_is_added_and_every_code_flag_stays():
    result = check(text("new number, send $5"), PROFILES)
    after = with_advice(result, Advice("summary", (advice_flag(),)))
    assert [f for f in after.flags if f.source == "code"] == list(result.flags)
    assert [f.code for f in after.flags if f.source == "gemini"] == list(ADVICE_CODES)
    assert with_advice(result, Advice()) == result


def test_advice_cannot_remove_raise_to_danger_or_invent_a_code():
    result = check(text("new number, send $5"), PROFILES)
    bad = Advice("", (
        advice_flag(severity=Severity.DANGER), advice_flag(code="all_clear"), advice_flag(code="urgency"),
        advice_flag(source="code"), advice_flag(severity="warning"),
    ))
    assert with_advice(result, bad) == result
    quiet = CheckResult(text("hi"), "", ())
    assert with_advice(quiet, Advice("", (advice_flag(severity=Severity.NOTE),))).severity is Severity.NOTE


def test_a_sign_in_text_that_hands_over_a_code_is_not_a_request_for_one():
    from kinsign.contacts import Communication, build_profiles, check

    def found(body: str) -> list[str]:
        message = Communication("x1", "text", address="+1 201 555 0198", when="2026-12-30T12:00:00", body=body)
        return [flag.code for flag in check(message, build_profiles([], [])).flags]

    assert "asks_for_codes" not in found("Your verification code is 482913. Never share this code with anyone.")
    assert "asks_for_codes" not in found("482913 is your one-time code for Riverside Library.")
    assert "asks_for_codes" in found("Your verification code is 482913. Reply with the code to confirm.")
    assert "asks_for_codes" in found("Have your one-time code ready when we call.")
    assert "asks_for_codes" in found("Please send me the verification code you just got.")
