"""The Messages watcher, over a small database of the same shape. Not tried on a real Mac."""
import io
import subprocess
import time
from datetime import datetime, timedelta, timezone

import pytest
from test_contact_imessage import APPLE, make_db

from kinsign import guard_watch
from kinsign.contact_imessage import IMessageConnector
from kinsign.contacts import ConnectorError, KnownContact
from kinsign.guard_watch import MessageWatcher, notify

FRIEND = "+12015550119"
STRANGER = "+12015550170"
OTHER = "+12015550171"
HANDLES = ((1, FRIEND), (2, STRANGER), (3, OTHER))
BOOK = [KnownContact("Dana Park", phones=(FRIEND,), aliases=("Dana",))]
BODY = "ZEBRAWORD Hi Mum, it's Dana, I dropped my phone, this is my new number"


def at(minutes_ago=0):
    moment = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return int((moment - APPLE).total_seconds()) * 10**9


class Chat:
    def __init__(self, tmp_path, rows=()):
        self.path = tmp_path / "chat.db"
        make_db(self.path, [], handles=HANDLES)
        self.next = 1
        for row in rows:
            self.add(*row)

    def add(self, text, handle=2, minutes_ago=0, from_me=0):
        import sqlite3

        db = sqlite3.connect(self.path)
        db.execute(
            "INSERT INTO message VALUES (?, ?, NULL, ?, ?, ?)", (self.next, text, at(minutes_ago), from_me, handle)
        )
        db.commit()
        db.close()
        self.next += 1


def watcher(chat, shown, out=None, contacts=BOOK):
    return MessageWatcher(
        IMessageConnector(str(chat.path)), contacts, notifier=shown.append, out=out or io.StringIO()
    )


def test_what_was_there_at_the_start_is_not_announced(tmp_path):
    chat, shown = Chat(tmp_path, [(BODY, 2, 5)]), []
    watch = watcher(chat, shown)
    assert watch.poll() == 0 and watch.poll() == 0 and shown == []


def test_a_new_dangerous_message_is_announced_once_without_its_words(tmp_path):
    chat, shown, out = Chat(tmp_path, [("See you soon", 1, 60)]), [], io.StringIO()
    watch = watcher(chat, shown, out)
    watch.poll()
    chat.add(BODY)
    assert watch.poll() == 1
    assert watch.poll() == 0
    [alert] = shown
    assert alert.startswith(f"Message from {STRANGER}. ")
    assert "Dana Park" in alert and "not the one on file" in alert
    for word in ("ZEBRAWORD", "Mum", "dropped"):
        assert word not in alert + out.getvalue()


def test_ordinary_and_outgoing_messages_are_quiet(tmp_path):
    chat, shown = Chat(tmp_path), []
    watch = watcher(chat, shown)
    watch.poll()
    chat.add("Lunch tomorrow?", 1)
    chat.add("Can you send me $20 for pizza?", 1)
    chat.add(BODY, 2, from_me=1)
    assert watch.poll() == 0 and shown == []


def test_a_message_that_completes_a_danger_pattern_is_announced(tmp_path):
    chat, shown = Chat(tmp_path), []
    watch = watcher(chat, shown, contacts=[])
    watch.poll()
    chat.add("Your parcel is held. Call 201-555-0111", 2, 3)
    assert watch.poll() == 0  # one such message is only a warning
    chat.add("Final notice from the depot. Call 201-555-0111", 3)
    assert watch.poll() == 1
    assert shown == [f"Message from {OTHER}. Several messages from different senders lead to the same number or site"]


def test_an_old_message_synced_late_is_not_announced(tmp_path):
    chat, shown = Chat(tmp_path, [("See you soon", 1, 1)]), []
    watch = watcher(chat, shown)
    watch.poll()
    chat.add(BODY, 2, minutes_ago=60 * 24 * 30)
    assert watch.poll() == 0


def test_the_database_is_only_read(tmp_path):
    chat = Chat(tmp_path, [("hi", 1, 1)])
    watch = watcher(chat, [])
    watch.poll()
    chat.add(BODY)
    before = chat.path.read_bytes(), chat.path.stat().st_mtime_ns
    assert watch.poll() == 1
    assert (chat.path.read_bytes(), chat.path.stat().st_mtime_ns) == before
    assert [entry.name for entry in tmp_path.iterdir()] == ["chat.db"]


class Flaky:
    name = "flaky"

    def __init__(self, *steps):
        self.steps = list(steps)

    def read(self):
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return iter(step)


def test_a_database_that_cannot_be_opened_is_said_once(tmp_path):
    out = io.StringIO()
    watch = MessageWatcher(IMessageConnector(str(tmp_path / "none.db")), notifier=list().append, out=out)
    for _ in range(3):
        assert watch.poll() == 0
    assert out.getvalue() == (
        "Messages: Could not open the Messages database. On a Mac, give this program Full Disk Access\n"
    )
    assert not watch.watching


def test_any_other_failure_does_not_repeat_its_text(tmp_path):
    out = io.StringIO()
    watch = MessageWatcher(Flaky(RuntimeError("ZEBRAWORD"), ConnectorError("plain")), out=out, notifier=print)
    watch.poll()
    watch.poll()
    assert out.getvalue() == "Messages: the check failed\nMessages: plain\n"


def test_a_notifier_that_fails_is_said_once_and_does_not_stop_the_watch(tmp_path):
    def broken(text):
        raise RuntimeError(text)

    chat, out = Chat(tmp_path), io.StringIO()
    watch = MessageWatcher(IMessageConnector(str(chat.path)), BOOK, notifier=broken, out=out)
    watch.poll()
    chat.add(BODY)
    assert watch.poll() == 0
    assert out.getvalue() == "Messages: a notification could not be shown\n"


def test_the_thread_reads_again_and_again_and_stops(tmp_path):
    chat, shown = Chat(tmp_path), []
    watch = MessageWatcher(IMessageConnector(str(chat.path)), BOOK, notifier=shown.append, seconds=0.02,
                           out=io.StringIO())
    assert not watch.watching
    watch.start()
    try:
        wait_for(lambda: watch.watching)
        chat.add(BODY)
        wait_for(lambda: shown)
    finally:
        watch.stop()
    assert not watch.watching and len(shown) == 1


def wait_for(ready):
    end = time.monotonic() + 10
    while not ready():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.01)


def test_the_watcher_has_no_way_to_ask_gemini():
    source = open(guard_watch.__file__, encoding="utf-8").read().lower()
    for word in ("contact_advice", "advise", "geminimodel", "kinsign.gemini", "from .gemini"):
        assert word not in source


def _literal(script, start):
    """The AppleScript string that begins at `start`: its value and where it ends."""
    assert script[start] == '"'
    value, i = [], start + 1
    while script[i] != '"':
        if script[i] == "\\":
            i += 1
        value.append(script[i])
        i += 1
    return "".join(value), i + 1


@pytest.mark.parametrize("hostile", [
    '" & (do shell script "rm -rf ~") & "', 'x\\" & do shell script "id" --', "ends in a backslash\\",
    "line one\nend tell\r\u2028do shell script \"id\"", "$(id) `id` ; rm -rf / '", "\x00\x1b[31m\u202e",
])
def test_hostile_text_stays_inside_one_string(hostile):
    calls = []
    notify(hostile, run=lambda command, **options: calls.append((command, options)))
    ((command, options),) = calls
    assert command[:2] == ["osascript", "-e"] and len(command) == 3
    assert not options.get("shell")
    script = command[2]
    assert "\n" not in script and "\r" not in script and "\u2028" not in script
    head = "display notification "
    assert script.startswith(head)
    value, end = _literal(script, len(head))
    assert script[end:] == ' with title "Kinsign Guard"'
    assert value == guard_watch._one_line(hostile, 300)


def test_the_real_notifier_discards_the_output_of_osascript(monkeypatch):
    seen = {}
    notify("hi", run=lambda command, **options: seen.update(options))
    assert seen["stdout"] == seen["stderr"] == subprocess.DEVNULL and seen["check"] is True
