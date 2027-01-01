"""Email parsing and the read-only mailbox connector, against a stand-in server."""
import imaplib
import ssl
import traceback
from datetime import date, timedelta, timezone
from email.message import EmailMessage

import pytest

from kinsign.contact_imap import ImapConnector, parse_email
from kinsign.contacts import ConnectorError

PASSWORD = "app-password-not-to-be-seen"
UTC = timezone.utc


def _message(body="Lunch on Friday?", html=None, **headers):
    message = EmailMessage()
    values = {
        "From": "Dana Park <dana.park@mailbox.example>",
        "To": "Elena Park <elena@mailbox.example>",
        "Subject": "Friday",
        "Date": "Wed, 30 Dec 2026 14:05:00 +0000",
    }
    values.update({key.replace("_", "-"): value for key, value in headers.items()})
    for key, value in values.items():
        if value is not None:
            message[key] = value
    if body is None:
        message.set_content(html, subtype="html")
    else:
        message.set_content(body)
        if html is not None:
            message.add_alternative(html, subtype="html")
    return message


def _raw(*args, **kwargs):
    return _message(*args, **kwargs).as_bytes()


def test_a_plain_message_is_read():
    item = parse_email(_raw(), "n1", tz=UTC)
    assert (item.id, item.channel, item.direction, item.source) == ("n1", "email", "in", "imap")
    assert (item.display_name, item.address) == ("Dana Park", "dana.park@mailbox.example")
    assert (item.subject, item.body) == ("Friday", "Lunch on Friday?")
    assert item.when == "2026-12-30T14:05:00"
    assert item.reply_to == "" and item.auth == {}


def test_the_time_is_moved_to_the_asked_zone():
    item = parse_email(_raw(), "n1", tz=timezone(timedelta(hours=-5)))
    assert item.when == "2026-12-30T09:05:00"


def test_html_only_mail_loses_its_tags_scripts_and_styles():
    html = (
        "<html><head><style>p {color: red}</style></head><body><p>Please buy</p>"
        "<script>steal()</script><p>gift <b>cards</b> &amp; send pass<span></span>word</p></body></html>"
    )
    item = parse_email(_raw(body=None, html=html), "n1")
    assert item.body == "Please buy\ngift cards & send password"


def test_plain_text_is_preferred_and_a_blank_one_falls_back_to_html():
    assert parse_email(_raw("Plain words", html="<p>Other words</p>"), "n1").body == "Plain words"
    assert parse_email(_raw("  ", html="<p>Shown words</p>"), "n1").body == "Shown words"


def test_attachments_and_attached_messages_are_not_read():
    message = _message(None, html="<p>See attached</p>")
    message.add_attachment("secret attachment text", filename="note.txt")
    message.add_attachment(_message("words inside a forwarded message"))
    assert parse_email(message.as_bytes(), "n1").body == "See attached"


def test_a_long_body_is_cut():
    assert len(parse_email(_raw("word " * 10_000), "n1").body) == 20_000


def test_an_encoded_display_name_is_decoded():
    raw = b"From: =?utf-8?q?Dan=C3=A4_P=C3=A4rk?= <dana@mailbox.example>\nSubject: =?utf-8?q?Gr=C3=BC=C3=9Fe?=\n\nHi\n"
    item = parse_email(raw, "n1")
    assert item.display_name == "Dan\u00e4 P\u00e4rk"
    assert item.address == "dana@mailbox.example"
    assert item.subject == "Gr\u00fc\u00dfe"


def test_an_encoded_name_cannot_pose_as_the_address():
    # Decodes to "Dana <dana.park@mailbox.example>"
    raw = b"From: =?utf-8?b?RGFuYSA8ZGFuYS5wYXJrQG1haWxib3guZXhhbXBsZT4=?= <other@bad.example>\n\nHi\n"
    assert parse_email(raw, "n1").address == "other@bad.example"


def test_a_badly_formed_from_line_still_gives_the_address_in_brackets():
    raw = b"From: dana.park@mailbox.example <other@bad.example>\n\nHi\n"
    item = parse_email(raw, "n1")
    assert item.address == "other@bad.example"
    assert item.display_name == "dana.park@mailbox.example"


def test_reply_to_is_the_first_address_given():
    item = parse_email(_raw(Reply_To="Dana <one@bad.example>, two@bad.example"), "n1")
    assert item.reply_to == "one@bad.example"


def test_only_the_top_authentication_header_counts():
    raw = (
        b"Authentication-Results: mx.mailbox.example;\n"
        b" spf=SoftFail (sender said dmarc=pass; dkim=pass) smtp.mailfrom=\"x;dkim=pass\"@bad.example;\n"
        b" dkim=fail header.d=bad.example\n"
        b"Authentication-Results: forged.bad.example; spf=pass; dkim=pass; dmarc=pass\n"
        + _raw()
    )
    assert parse_email(raw, "n1").auth == {"spf": "softfail", "dkim": "fail"}


def test_a_missing_or_bad_date_gives_no_time():
    assert parse_email(_raw(Date=None), "n1").when == ""
    assert parse_email(b"From: a@mailbox.example\nDate: not a date\n\nHi\n", "n1").when == ""


def test_an_outgoing_message_names_the_person_written_to():
    raw = _raw(From="Elena Park <elena@mailbox.example>", To="Dana Park <dana.park@mailbox.example>, x@other.example")
    item = parse_email(raw, "n1", direction="out")
    assert item.direction == "out"
    assert (item.display_name, item.address) == ("Dana Park", "dana.park@mailbox.example")


def test_odd_bytes_do_not_raise():
    for raw in (
        b"", b"\xff\xfe\x00", b"From: <\nContent-Type: text/plain; charset=nope\n\n\xff",
        b"From: D\xc3\xa4n <d@mailbox.example>\n\nHi", b"Content-Type: multipart/mixed\n\nno boundary",
        b"Content-Type: text/html\n\n<![x <p",
    ):
        assert parse_email(raw, "n1").channel == "email"


class FakeImap:
    """Answers like imaplib and records every command. Anything that changes mail fails."""

    def __init__(self, folders, fail=None):
        self.folders = folders  # name -> list of raw messages
        self.fail = fail or {}  # command -> exception
        self.commands = []
        self.open = None

    def __call__(self, host, port):
        self._record("connect", host, port)
        return self

    def _record(self, command, *args, **kwargs):
        self.commands.append((command, args, kwargs))
        if command in self.fail:
            raise self.fail[command]

    def login(self, user, password):
        self._record("login", user)
        return "OK", [b""]

    def select(self, mailbox="INBOX", readonly=False):
        self._record("select", mailbox, readonly=readonly)
        self.open = mailbox[1:-1]
        return ("OK", [b"1"]) if self.open in self.folders else ("NO", [b"no such folder"])

    def search(self, charset, *criteria):
        self._record("search", *criteria)
        count = len(self.folders[self.open])
        return "OK", [" ".join(str(n) for n in range(1, count + 1)).encode()]

    def fetch(self, number, parts):
        self._record("fetch", number, parts)
        raw = self.folders[self.open][int(number) - 1]
        return "OK", [(f"{number} (BODY[]<0> {{{len(raw)}}}".encode(), raw), b")"]

    def logout(self):
        self._record("logout")
        return "BYE", [b""]

    def _forbidden(self, *args, **kwargs):
        self.commands.append(("forbidden", args, kwargs))
        raise AssertionError("the connector tried to change the mailbox")

    store = append = expunge = delete = copy = create = rename = uid = close = _forbidden

    def named(self, command):
        return [(args, kwargs) for name, args, kwargs in self.commands if name == command]


def _connector(server, **kwargs):
    return ImapConnector("imap.mailbox.example", "elena@mailbox.example", PASSWORD, imap_factory=server, **kwargs)


def test_mail_is_read_without_changing_anything():
    server = FakeImap({"INBOX": [_raw(), _raw("Second")], "[Gmail]/Sent Mail": [_raw()]})
    items = list(_connector(server, tz=UTC).read())
    assert [(i.id, i.direction) for i in items] == [
        ("imap:INBOX:1", "in"), ("imap:INBOX:2", "in"), ("imap:[Gmail]/Sent Mail:1", "out"),
    ]
    assert items[2].address == "elena@mailbox.example"
    selects = server.named("select")
    assert [args[0] for args, _ in selects] == ['"INBOX"', '"[Gmail]/Sent Mail"', '"Sent"', '"Sent Messages"']
    assert all(kwargs == {"readonly": True} for _, kwargs in selects)
    assert all(args[1] == "(BODY.PEEK[]<0.200000>)" for args, _ in server.named("fetch"))
    assert not server.named("forbidden")
    assert server.commands[0] == ("connect", ("imap.mailbox.example", 993), {})
    assert server.commands[-1][0] == "logout"


def test_only_recent_mail_and_the_newest_ids_are_asked_for():
    server = FakeImap({"INBOX": [_raw("one"), _raw("two"), _raw("three")]})
    items = list(_connector(server, limit=2, since_days=10, sent_folders=()).read())
    assert [i.body for i in items] == ["two", "three"]
    since = date.today() - timedelta(days=10)
    (args, _), = server.named("search")
    assert args[0] == "SINCE"
    assert args[1].startswith(f"{since.day:02d}-") and args[1].endswith(f"-{since.year}")
    assert len(args[1]) == 11


@pytest.mark.parametrize("command, error, words", [
    ("connect", OSError(f"refused {PASSWORD}"), "Could not sign in to the mail server"),
    ("connect", ssl.SSLError(f"bad certificate {PASSWORD}"), "Could not sign in to the mail server"),
    ("login", imaplib.IMAP4.error(f"LOGIN failed {PASSWORD}"), "Could not sign in to the mail server"),
    ("login", UnicodeEncodeError("ascii", PASSWORD, 0, 1, "no"), "Could not sign in to the mail server"),
    ("select", imaplib.IMAP4.error(PASSWORD), "Could not read the mailbox"),
    ("search", imaplib.IMAP4.abort(PASSWORD), "Could not read the mailbox"),
    ("fetch", OSError(PASSWORD), "Could not read the mailbox"),
])
def test_a_failure_is_told_in_plain_words_without_the_password(command, error, words):
    server = FakeImap({"INBOX": [_raw()]}, fail={command: error})
    with pytest.raises(ConnectorError) as caught:
        list(_connector(server).read())
    assert str(caught.value) == words
    assert caught.value.__context__ is None and caught.value.__cause__ is None
    assert PASSWORD not in "".join(traceback.format_exception(caught.value))
    assert bool(server.named("logout")) == (command != "connect")


def test_a_failing_logout_is_ignored():
    server = FakeImap({"INBOX": [_raw()]}, fail={"logout": OSError("gone")})
    assert len(list(_connector(server).read())) == 1


def test_stopping_early_still_logs_out():
    server = FakeImap({"INBOX": [_raw(), _raw()]})
    reading = _connector(server).read()
    next(reading)
    reading.close()
    assert server.named("logout")


def test_the_password_is_not_shown_by_the_connector():
    connector = _connector(FakeImap({}))
    assert PASSWORD not in repr(connector)
    assert connector.name == "imap"


def test_the_real_server_connection_checks_the_certificate(monkeypatch):
    seen = {}

    class Recorded(FakeImap):
        def __init__(self, host, port, **kwargs):
            super().__init__({})
            seen.update(kwargs)

    monkeypatch.setattr(imaplib, "IMAP4_SSL", Recorded)
    connector = ImapConnector("imap.mailbox.example", "elena@mailbox.example", PASSWORD, imap_factory=Recorded)
    assert list(connector.read()) == []
    assert seen["ssl_context"].verify_mode is ssl.CERT_REQUIRED
    assert seen["ssl_context"].check_hostname
    assert seen["timeout"] > 0
