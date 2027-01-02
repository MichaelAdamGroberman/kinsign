"""Reading Mail's files, over a small folder made up here. Not tried on a real Mac."""
import io
import json
import os
import textwrap
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import pytest
from test_guard_privacy import AUDIT, MARKER, python

from kinsign import guard_mail
from kinsign.contact_imessage import IMessageConnector
from kinsign.contacts import ConnectorError, KnownContact
from kinsign.guard_mail import AppleMailConnector, mailbox_direction, message_of
from kinsign.guard_watch import MessageWatcher

ME = "me@mailbox.example"
DANA = "dana.park@mailbox.example"
FAKE = "dana.parl@mailbox.example"
BOOK = [KnownContact("Dana Park", (DANA,), ("+12015550119",), ("Dana",))]
BODY = "ZEBRABODY Please use my new account details for the transfer."
SUBJECT = "ZEBRASUBJECT new details"


def ago(**how):
    return datetime.now(timezone.utc) - timedelta(**how)


def raw_mail(sender=DANA, to=ME, body="Lunch on Saturday?", subject="Hello", date=None, number="", name="Dana Park",
             received=None):
    lines = [f"Received: by mx.mailbox.example; {format_datetime(received)}"] if received else []
    lines += [
        f"From: {name} <{sender}>", "To: " + (to if "<" in to else f"<{to}>"), f"Subject: {subject}",
        f"Date: {format_datetime(date or ago(minutes=1))}",
    ]
    if number:
        lines.append(f"Message-ID: <{number}@mail.example>")
    return ("\r\n".join(lines) + "\r\n\r\n" + body + "\r\n").encode()


def emlx(raw):
    return f"{len(raw)}\n".encode() + raw + b'<?xml version="1.0"?><plist><dict/></plist>\n'


class Store:
    def __init__(self, root):
        self.root = root
        self.count = 0
        (root / "V10").mkdir(parents=True)

    def add(self, mailbox="INBOX.mbox", data=None, file=None, **mail):
        self.count += 1
        folder = self.root / "V10" / "ACCOUNT" / mailbox / "UUID" / "Data" / "Messages"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (file or f"{self.count}.emlx")
        path.write_bytes(emlx(raw_mail(**mail)) if data is None else data)
        stamp = 1_700_000_000 + self.count
        os.utime(path, (stamp, stamp))
        return path


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "Mail")


def read(store, **options):
    return list(AppleMailConnector(str(store.root), tz=timezone.utc, **options).read())


# --- reading ---------------------------------------------------------------------


def test_a_received_and_a_sent_message(store):
    when = datetime(2026, 12, 30, 14, 5, tzinfo=timezone.utc)
    store.add(body="Lunch?", date=when)
    store.add("Sent Messages.mbox", sender=ME, to=DANA, body="Yes please", name="Me", date=when)
    sent, received = read(store)
    assert (received.channel, received.direction, received.address, received.display_name) == (
        "email", "in", DANA, "Dana Park")
    assert (received.body, received.when, received.source) == ("Lunch?", "2026-12-30T14:05:00", "apple_mail")
    assert (sent.direction, sent.address) == ("out", DANA)
    assert received.id.startswith("mail:") and received.id != sent.id


@pytest.mark.parametrize("folders, direction", [
    (("V10", "A", "INBOX.mbox", "U", "Data", "Messages"), "in"),
    (("V10", "A", "[Gmail].mbox", "Sent Mail.mbox", "Messages"), "out"),
    (("V10", "A", "Sent.mbox", "Messages"), "out"),
    (("V10", "A", "Sent Items.mbox", "Messages"), "out"),
    (("V10", "A", "Junk.mbox", "Messages"), ""),
    (("V10", "A", "[Gmail].mbox", "Trash.mbox", "Messages"), ""),
    (("V10", "A", "Deleted Messages.mbox", "Messages"), ""),
    (("V10", "A", "Drafts.mbox", "Messages"), ""),
    (("V10", "A", "Sentimental.mbox", "Messages"), "in"),
])
def test_which_mailboxes_are_read(folders, direction):
    assert mailbox_direction(folders) == direction


def test_junk_trash_drafts_and_other_files_are_not_read(store):
    for mailbox in ("Junk.mbox", "Trash.mbox", "Drafts.mbox", "Deleted Messages.mbox"):
        store.add(mailbox)
    store.add(file="notes.txt")
    assert read(store) == []


def test_a_message_with_its_attachments_kept_apart_is_read(store):
    store.add(file="9.partial.emlx")
    assert len(read(store)) == 1


def test_a_broken_a_huge_and_an_unfinished_file_are_skipped(store, monkeypatch):
    monkeypatch.setattr(guard_mail, "MAX_FILE_BYTES", 2_000)
    store.add(data=b"this is not an emlx file")
    store.add(data=b"99999\nFrom: a@b.example\r\n\r\nshort")
    store.add(data=b"")
    store.add(data=emlx(raw_mail(body="x" * 3_000)))
    store.add(body="kept")
    assert [item.body for item in read(store)] == ["kept"]


def test_the_real_size_limit_is_ten_megabytes():
    assert guard_mail.MAX_FILE_BYTES == 10 * 1024 * 1024


@pytest.mark.parametrize("data", [b"", b"12", b"x\nabc", b"-1\nabc", b"0\nabc", b"10\nabc", b"9999999999\nabc"])
def test_a_count_that_does_not_fit_gives_nothing(data):
    assert message_of(data) is None


def test_no_link_is_followed_out_of_the_folder(store, tmp_path):
    outside = tmp_path / "outside"
    (outside / "Messages").mkdir(parents=True)
    (outside / "Messages" / "1.emlx").write_bytes(emlx(raw_mail(body="SECRET")))
    inbox = store.add(body="kept").parent
    (inbox / "2.emlx").symlink_to(outside / "Messages" / "1.emlx")
    (store.root / "V10" / "linked.mbox").symlink_to(outside, target_is_directory=True)
    (store.root / "V11").symlink_to(outside, target_is_directory=True)
    assert [item.body for item in read(store)] == ["kept"]


def test_only_the_newest_files_up_to_the_limit(store):
    for n in range(5):
        store.add(body=f"m{n}")
    assert [item.body for item in read(store, limit=2)] == ["m4", "m3"]


def test_one_message_in_two_mailboxes_is_one_and_sent_wins(store):
    when = ago(days=1)
    store.add("[Gmail].mbox/All Mail.mbox", sender=ME, to=DANA, body="mine", number="a", date=when)
    store.add("[Gmail].mbox/Sent Mail.mbox", sender=ME, to=DANA, body="mine", number="a", date=when)
    store.add(body="theirs", number="b", date=when)
    store.add("Important.mbox", body="theirs", number="b", date=when)
    items = read(store)
    assert sorted((i.direction, i.body) for i in items) == [("in", "theirs"), ("out", "mine")]


def test_a_message_keeps_its_id_when_moved(store):
    path = store.add(body="hello", number="a", date=ago(days=1))
    (before,) = read(store)
    archive = store.add("Archive.mbox", data=path.read_bytes())
    path.unlink()
    (after,) = read(store)
    assert archive.exists() and before.id == after.id


def test_the_time_it_arrived_is_used_not_the_senders_date(store):
    arrived = datetime(2027, 1, 2, 9, 0, tzinfo=timezone.utc)
    store.add(date=datetime(2020, 1, 1, tzinfo=timezone.utc), received=arrived)
    assert read(store)[0].when == "2027-01-02T09:00:00"


def test_reading_changes_nothing(store):
    path = store.add(body="hello")
    before = path.read_bytes(), path.stat().st_mtime_ns
    read(store)
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before


@pytest.mark.parametrize("what", ["missing", "empty", "a file", "closed"])
def test_a_folder_that_cannot_be_read_is_said_in_plain_words(tmp_path, monkeypatch, what):
    root = tmp_path / "ZEBRAPATH"
    if what == "empty":
        root.mkdir()
    if what == "a file":
        root.write_text("x")
    if what == "closed":  # as without Full Disk Access
        Store(root).add()

        def refuse(path):
            raise PermissionError(1, "Operation not permitted", str(path))

        monkeypatch.setattr(guard_mail.os, "scandir", refuse)
    with pytest.raises(ConnectorError) as caught:
        list(AppleMailConnector(str(root)).read())
    assert str(caught.value) == "Could not read the Mail folder. On a Mac, give this program Full Disk Access"
    assert caught.value.__context__ is None


def test_files_that_all_refuse_to_open_are_reported(store, monkeypatch):
    store.add()

    def refuse(path):
        raise PermissionError(path)

    monkeypatch.setattr(guard_mail, "_read_file", refuse)
    with pytest.raises(ConnectorError):
        read(store)


# --- watching ------------------------------------------------------------------


def watcher(store, shown, out=None, more=()):
    return MessageWatcher(
        contacts=BOOK, notifier=shown.append, out=out or io.StringIO(),
        sources=[*more, ("Mail", AppleMailConnector(str(store.root)))],
    )


def test_a_new_dangerous_email_is_announced_once_without_subject_or_words(store):
    store.add(body="See you", date=ago(days=3))
    store.add(sender=FAKE, body=BODY, subject=SUBJECT, date=ago(days=2), number="old")
    shown, out = [], io.StringIO()
    watch = watcher(store, shown, out)
    assert watch.poll() == 0 and watch.reading == {"Mail"}
    store.add(sender=FAKE, body=BODY + " Today.", subject=SUBJECT, number="new")
    assert watch.poll() == 1
    assert watch.poll() == 0
    (alert,) = shown
    assert alert.startswith(f"Email from {FAKE}. ") and "Dana Park" in alert
    assert "ZEBRA" not in alert + out.getvalue()


def test_mail_dated_before_the_day_before_the_start_is_not_announced(store):
    store.add(body="See you")
    shown = []
    watch = watcher(store, shown)
    watch.poll()
    store.add(sender=FAKE, body=BODY, date=ago(days=3))  # synced late
    assert watch.poll() == 0
    store.add(sender=FAKE, body=BODY + " Now.", date=ago(days=3), received=ago(minutes=1))  # back-dated
    assert watch.poll() == 1


def test_a_moved_message_is_not_announced_again(store):
    watch = watcher(store, [])
    store.add(body="See you")
    watch.poll()
    path = store.add(sender=FAKE, body=BODY, number="a")
    assert watch.poll() == 1
    store.add("Archive.mbox", data=path.read_bytes())
    path.unlink()
    assert watch.poll() == 0


def test_a_contact_known_by_mail_is_known_by_text(store, tmp_path):
    """No address book. The name is known only from mail the person sent, and a text claims it."""
    import sqlite3

    from test_contact_imessage import make_db

    make_db(tmp_path / "chat.db", [], handles=((1, "+12015550170"),))
    store.add("Sent.mbox", sender=ME, to=f"Dana Park <{DANA}>", body="See you")
    shown = []
    watch = MessageWatcher(
        IMessageConnector(str(tmp_path / "chat.db")), notifier=shown.append, out=io.StringIO(),
        sources=[("Mail", AppleMailConnector(str(store.root)))],
    )
    watch.poll()
    assert watch.reading == {"Messages", "Mail"}
    stamp = int((datetime.now(timezone.utc) - datetime(2001, 1, 1, tzinfo=timezone.utc)).total_seconds())
    with sqlite3.connect(tmp_path / "chat.db") as db:
        db.execute("INSERT INTO message VALUES (1, 'Hi, it is Dana Park. Save this number.', NULL, ?, 0, 1)",
                   (stamp * 10**9,))
    db.close()
    assert watch.poll() == 1
    assert shown[0].startswith("Message from +12015550170. This says it is from Dana Park")


def test_one_source_failing_leaves_the_other_watched(store, tmp_path):
    shown, out = [], io.StringIO()
    store.add(body="See you")
    watch = watcher(store, shown, out, more=[("Messages", IMessageConnector(str(tmp_path / "none.db")))])
    watch.poll()
    assert watch.reading == {"Mail"}
    store.add(sender=FAKE, body=BODY)
    assert watch.poll() == 1
    assert out.getvalue() == (
        "Messages: Could not open the Messages database. On a Mac, give this program Full Disk Access\n")


def test_a_source_that_starts_working_later_announces_nothing_old(store, tmp_path):
    shown = []
    later = AppleMailConnector(str(tmp_path / "later"))
    watch = MessageWatcher(contacts=BOOK, notifier=shown.append, out=io.StringIO(), sources=[("Mail", later)])
    watch.poll()
    assert watch.reading == frozenset()
    Store(tmp_path / "later").add(sender=FAKE, body=BODY)
    assert watch.poll() == 0 and watch.reading == {"Mail"}


def test_two_sources_may_not_share_a_name(store):
    with pytest.raises(ValueError):
        MessageWatcher(sources=[("Mail", AppleMailConnector()), ("Mail", AppleMailConnector())])


# --- privacy ---------------------------------------------------------------------


def test_watching_mail_writes_nothing_connects_nowhere_and_prints_no_message(tmp_path):
    """A fresh Python with the audit hook used in tests/test_guard_privacy.py."""
    (tmp_path / "home").mkdir()
    store = Store(tmp_path / "home" / "Library" / "Mail")
    store.add(body=f"{MARKER} See you")
    waiting = tmp_path / "waiting.emlx"
    waiting.write_bytes(emlx(raw_mail(sender=FAKE, body=f"{MARKER} new account details", subject=MARKER)))
    later = store.root / "V10" / "ACCOUNT" / "INBOX.mbox" / "UUID" / "Data" / "Messages" / "99.emlx"
    done = python(
        textwrap.dedent(AUDIT) + textwrap.dedent("""
        import io, logging
        logging.basicConfig(level=logging.DEBUG)
        from kinsign.contacts import KnownContact
        from kinsign.guard_mail import AppleMailConnector
        from kinsign.guard_watch import MessageWatcher

        shown, out = [], io.StringIO()
        watch = MessageWatcher(
            contacts=[KnownContact('Dana Park', ('dana.park@mailbox.example',))], notifier=shown.append,
            out=out, sources=[('Mail', AppleMailConnector())],
        )
        watch.poll()
        found = list(seen)
        os.link(sys.argv[1], sys.argv[2])  # the new mail arrives: the test's own doing
        seen.clear()
        watch.poll()
        found += seen
        found = list(found)
        prove_the_hook_works()
        print(json.dumps([found, shown, out.getvalue()]))
        """),
        tmp_path, str(waiting), str(later),
    )
    found, shown, said = json.loads(done.stdout)
    assert found == [] and len(shown) == 1
    assert MARKER not in shown[0] + said + done.stderr
    assert list((tmp_path / "work").iterdir()) == []


# --- a big store, and sent mail's own share ------------------------------------------


def test_sent_mail_keeps_its_own_share_next_to_a_busy_inbox(store):
    store.add("Sent Messages.mbox", number="<sent@x.example>", body="An older note I sent.")
    for k in range(5):
        store.add(number=f"<in{k}@x.example>", body=f"Newer received note {k}.")
    items = read(store, limit=2, sent_limit=1)
    assert sorted(i.direction for i in items) == ["in", "in", "out"]


def test_a_folder_is_looked_through_again_only_when_it_has_changed(store, monkeypatch):
    store.add(number="<a@x.example>", body="First note.")
    connector = AppleMailConnector(str(store.root), tz=timezone.utc)
    assert len(list(connector.read())) == 1

    looked = []
    real = os.scandir
    monkeypatch.setattr(guard_mail.os, "scandir", lambda path: looked.append(str(path)) or real(path))
    assert len(list(connector.read())) == 1
    assert [p for p in looked if p != str(store.root)] == []  # nothing changed, so no folder was listed again

    new = store.add(number="<b@x.example>", body="Second note.")
    later = os.stat(new.parent).st_mtime_ns + 5_000_000_000
    os.utime(new.parent, ns=(later, later))
    looked.clear()
    assert len(list(connector.read())) == 2
    assert [p for p in looked if p != str(store.root)] == [str(new.parent)]


def test_a_mailbox_that_has_gone_is_forgotten(store):
    import shutil

    path = store.add("Archive.mbox", number="<c@x.example>", body="Kept for a while.")
    connector = AppleMailConnector(str(store.root), tz=timezone.utc)
    assert len(list(connector.read())) == 1
    shutil.rmtree(path.parents[3])
    assert list(connector.read()) == []
