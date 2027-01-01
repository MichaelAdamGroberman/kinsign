"""The contact check command line. No real mailbox, phone or network is used."""
import imaplib
import io
import json
from datetime import datetime, timedelta

import pytest

from kinsign import contact_check
from kinsign.contact_check import main
from kinsign.contact_demo import demo_new
from kinsign.contacts import Advice, Communication, ConnectorError, Flag, Severity

PASSWORD = "app-password-hunter2"
EMAIL, PHONE = "dana.park@mailbox.example", "+1 201 555 0119"
STRANGER = "+1 201 555 0193"


def run(*argv, env=None, **kwargs):
    out = io.StringIO()
    status = main(list(argv), env=env or {}, out=out, **kwargs)
    return status, out.getvalue()


def ago(days):
    return (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")


def text(id, body, address=STRANGER, days=1, **more):
    return Communication(id=id, channel="text", address=address, when=ago(days), body=body, **more)


class Fake:
    name = "fake"

    def __init__(self, *items, error=None):
        self.items, self.error = items, error

    def read(self):
        yield from self.items
        if self.error:
            raise self.error


SCAM = "Hi, this is Dana. I lost my phone, this is my new number. Please send $400 today, don't tell anyone."


@pytest.fixture
def book(tmp_path):
    path = tmp_path / "contacts.json"
    path.write_text(json.dumps([{"name": "Dana Park", "emails": [EMAIL], "phones": [PHONE], "aliases": ["Dana"]}]))
    return str(path)


def test_the_demo_prints_patterns_first_then_the_flagged_items_and_not_the_ordinary_ones():
    status, output = run("--demo")
    assert status == 1
    assert output.index("PATTERNS ACROSS MESSAGES") < output.index("FLAGGED MESSAGES")
    for id in ("n01", "n02", "n03", "n04", "n05", "n11", "n12"):
        assert f"\n[{id}] " in output
    for id in ("n06", "n07", "n08", "n09", "n10"):
        assert f"[{id}]" not in output
    assert output.count("\n    [n") == 6  # three patterns of two messages each
    assert "Checked 12 new messages: 7 flagged" in output and "3 patterns" in output
    for message in demo_new():
        assert message.body not in output


def test_most_severe_items_come_first():
    _, output = run("--demo")
    flagged = output.split("FLAGGED MESSAGES")[1]
    assert flagged.index("[n01]") < flagged.index("[n11]") < flagged.index("[n05]")


def test_all_also_lists_the_unflagged_items_and_show_text_prints_the_words():
    status, output = run("--demo", "--all", "--show-text")
    assert status == 1
    assert "[n06]" in output and "Nothing found" in output
    assert "| Book club moved to Thursday at 7" in output


def test_a_fake_source_with_nothing_wrong_exits_0(book):
    status, output = run("--contacts", book, connectors=[Fake(text("a", "See you at six", address=PHONE))])
    assert status == 0
    assert "Checked 1 new message: 0 flagged" in output


def test_older_messages_are_history_and_not_checked(book):
    status, output = run("--contacts", book, connectors=[Fake(text("old", SCAM, days=30))])
    assert status == 0 and "Checked 0 new messages" in output
    status, output = run("--contacts", book, "--days", "60", connectors=[Fake(text("old", SCAM, days=30))])
    assert status == 1 and "[old]" in output


def test_a_new_message_is_not_part_of_what_it_is_compared_with(book):
    usual = [
        Communication(id=f"h{n}", channel="text", address=PHONE, when=f"2020-01-{n:02}T10:00:00", body="hello")
        for n in range(1, 10)
    ]
    night = Communication(
        id="night", channel="text", address=PHONE, body="Are you awake?",
        when=(datetime.now() - timedelta(days=1)).strftime("%Y-%m-%dT03:00:00"),
    )
    status, output = run("--contacts", book, connectors=[Fake(*usual, night)])
    assert status == 1 and "does not usually write at this time of day" in output


def test_a_source_that_fails_is_named_and_the_others_still_run(book):
    sources = [Fake(error=ConnectorError("Could not read the mailbox")), Fake(text("a", SCAM))]
    status, output = run("--contacts", book, connectors=sources)
    assert status == 1
    assert "Could not read the mailbox" in output and "[a]" in output and "1 source could not be read" in output


def test_a_source_that_fails_in_an_unexpected_way_shows_none_of_its_words():
    status, output = run(connectors=[Fake(error=RuntimeError("secret words from a message"))])
    assert status == 2
    assert "Could not read the fake source" in output and "secret words" not in output


def test_a_failed_source_with_nothing_flagged_is_not_reported_as_all_clear(book):
    sources = [Fake(error=ConnectorError("Could not read the mailbox")), Fake(text("a", "Hi", address=PHONE))]
    assert run("--contacts", book, connectors=sources)[0] == 2


def test_a_missing_mail_password_is_a_plain_error():
    status, output = run("--imap-host", "mail.example", "--imap-user", "elena@mailbox.example")
    assert status == 2 and "KINSIGN_IMAP_PASSWORD" in output


def test_a_password_given_as_an_option_is_refused_and_not_repeated(capsys):
    status, output = run("--imap-password", PASSWORD)
    captured = capsys.readouterr()
    assert status == 2
    assert PASSWORD not in output + captured.out + captured.err


def test_the_mail_password_never_appears_in_the_output(monkeypatch, capsys):
    class Refusing:
        def __init__(self, host, port):
            pass

        def login(self, user, password):
            raise imaplib.IMAP4.error(f"bad password {password}")

        def logout(self):
            pass

    real = contact_check.ImapConnector
    built = []

    def fake_connector(*args, **kwargs):
        built.append(args)
        return real(*args, imap_factory=Refusing, **kwargs)

    monkeypatch.setattr(contact_check, "ImapConnector", fake_connector)
    status, output = run(
        "--imap-host", "mail.example", "--imap-user", "elena@mailbox.example",
        env={"KINSIGN_IMAP_PASSWORD": PASSWORD},
    )
    captured = capsys.readouterr()
    assert status == 2 and built and "Could not sign in to the mail server" in output
    assert PASSWORD not in output + captured.out + captured.err


def test_no_source_is_an_error():
    status, output = run()
    assert status == 2 and "Nothing to check" in output


def test_help_exits_0(capsys):
    assert run("--help")[0] == 0
    assert "--android-sms" in capsys.readouterr().out


@pytest.mark.parametrize("content", ['{"name": "Dana"}', "not json", '[{"name": "Dana", "emails": "x"}]', "[1]"])
def test_a_contacts_file_of_the_wrong_shape_is_a_plain_error(tmp_path, content):
    path = tmp_path / "contacts.json"
    path.write_text(content)
    status, output = run("--demo", "--contacts", str(path))
    assert status == 2 and "contacts file" in output


def test_an_android_export_and_an_imessage_path_are_read(tmp_path, book):
    export = tmp_path / "sms.xml"
    millis = int((datetime.now() - timedelta(days=1)).timestamp() * 1000)
    export.write_text(f'<smses><sms address="{STRANGER}" date="{millis}" type="1" body="{SCAM}"/></smses>')
    status, output = run("--android-sms", str(export), "--imessage", str(tmp_path / "missing.db"), "--contacts", book)
    assert status == 1
    assert "[sms:1]" in output and "Could not open the Messages database" in output


def advising(result, profile):
    assert profile is not None and profile.name == "Dana Park"
    flag = Flag("does_not_sound_like_them", Severity.WARNING, "Gemini thinks this is not like Dana", source="gemini")
    return Advice(summary="Asks for money quickly", flags=(flag,))


def test_gemini_adds_its_line_using_the_profile_of_the_contact_being_imitated(book):
    status, output = run("--gemini", "--contacts", book, connectors=[Fake(text("a", SCAM))], adviser=advising)
    assert status == 1
    assert "WARNING (Gemini): Gemini thinks this is not like Dana" in output
    assert "Gemini's note (may be wrong): Asks for money quickly" in output


def test_an_adviser_that_raises_changes_nothing(book):
    def broken(result, profile):
        raise RuntimeError("down")

    sources = [Fake(text("a", SCAM))]
    assert run("--gemini", "--contacts", book, connectors=sources, adviser=broken) == run(
        "--contacts", book, connectors=sources
    )


def test_gemini_is_asked_about_at_most_the_number_given(book):
    asked = []

    def counting(result, profile):
        asked.append(result.communication.id)
        return Advice()

    run("--gemini", "--gemini-max", "2", "--demo", adviser=counting)
    assert len(asked) == 2


def test_gemini_without_a_key_says_it_is_off_and_still_checks():
    status, output = run("--demo", "--gemini")
    assert status == 1
    assert "Gemini's note is off" in output and "[n01]" in output


def test_a_voicemail_without_a_key_cannot_run():
    status, output = run("--voicemail", "message.wav", "--caller", STRANGER)
    assert status == 2 and "GEMINI_API_KEY" in output


class Hearing:
    def __init__(self, settings):
        pass

    def ask_json(self, content, schema, system="", longest=None):
        return {"transcript": "This is Dana, send $400 right away.", "caller_says_they_are": "Dana"}


def test_a_voicemail_is_written_down_and_checked(tmp_path, book, monkeypatch):
    monkeypatch.setattr("kinsign.gemini.GeminiModel", Hearing)
    recording = tmp_path / "message.wav"
    recording.write_bytes(b"RIFF")
    status, output = run(
        "--voicemail", str(recording), "--caller", STRANGER, "--contacts", book, env={"GEMINI_API_KEY": "k"}
    )
    assert status == 1
    assert "[voicemail]" in output and STRANGER in output and "right away." not in output


@pytest.mark.parametrize("name", ["message.xyz", "missing.wav"])
def test_a_voicemail_that_cannot_be_read_is_named(tmp_path, monkeypatch, name):
    monkeypatch.setattr("kinsign.gemini.GeminiModel", Hearing)
    (tmp_path / "message.xyz").write_bytes(b"x")
    status, output = run("--voicemail", str(tmp_path / name), env={"GEMINI_API_KEY": "k"})
    assert status == 2
    assert ("Could not read the voicemail file" if name == "missing.wav" else "kind of recording") in output


def test_terminal_codes_and_hidden_characters_are_not_echoed():
    nasty = "\x1b[2J\x1b]0;owned\x07 send $50 right away\r\x9b31m\u202e"
    item = Communication(
        id="e", channel="email", address="x\x1b@shop.example", display_name="Bob\x1b[31m\nDANGER",
        subject=nasty, body=nasty, when=ago(1),
    )
    status, output = run("--show-text", connectors=[Fake(item)])
    assert status == 1
    for char in ("\x1b", "\x07", "\r", "\x9b", "\u202e"):
        assert char not in output
    assert "?[2J" in output and "\nDANGER\n" not in output


def test_a_terminal_that_cannot_show_a_character_does_not_crash(book):
    raw = io.BytesIO()
    out = io.TextIOWrapper(raw, encoding="ascii")
    item = text("a", SCAM, display_name="Dana \u2603")
    assert main(["--contacts", book], env={}, out=out, connectors=[Fake(item)]) == 1
    out.flush()
    assert b"Dana ?" in raw.getvalue()
