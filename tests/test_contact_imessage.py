import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from kinsign.contact_imessage import IMessageConnector, text_from_attributed_body
from kinsign.contacts import ConnectorError

PHONE = "+12015550119"
EMAIL = "dana.park@mailbox.example"
APPLE = datetime(2001, 1, 1, tzinfo=timezone.utc)
SENT_AT = datetime(2026, 12, 30, 14, 5, tzinfo=timezone.utc)
SECONDS = int((SENT_AT - APPLE).total_seconds())
NANOSECONDS = SECONDS * 10**9


def blob(text, length=None):
    raw = text.encode("utf-8")
    if length is None:
        length = bytes([len(raw)]) if len(raw) < 128 else b"\x81" + len(raw).to_bytes(2, "little")
    return (b"\x04\x0bstreamtyped" + b"\x81\xe8\x03filler" + b"NSString" + b"\x01\x94\x84\x01+"
            + length + raw + b"\x86\x84")


def make_db(path, rows, handles=((1, PHONE), (2, EMAIL))):
    """rows: (ROWID, text, attributedBody, date, is_from_me, handle_id)."""
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT)")
    db.execute("CREATE TABLE message (ROWID INTEGER PRIMARY KEY, text TEXT, attributedBody BLOB, "
               "date INTEGER, is_from_me INTEGER, handle_id INTEGER)")
    db.executemany("INSERT INTO handle VALUES (?, ?)", handles)
    db.executemany("INSERT INTO message VALUES (?, ?, ?, ?, ?, ?)", rows)
    db.commit()
    db.close()


def read(path, **options):
    return list(IMessageConnector(str(path), tz=timezone.utc, **options).read())


def test_a_received_text_is_read_with_every_field(tmp_path):
    make_db(tmp_path / "chat.db", [(7, "Lunch tomorrow?", None, NANOSECONDS, 0, 1)])
    [item] = read(tmp_path / "chat.db")
    assert item.id == "imessage:7"
    assert (item.channel, item.direction, item.source) == ("text", "in", "imessage")
    assert (item.address, item.display_name) == (PHONE, "")
    assert (item.body, item.when) == ("Lunch tomorrow?", "2026-12-30T14:05:00")


def test_a_sent_message_is_marked_out_and_an_email_handle_is_kept(tmp_path):
    make_db(tmp_path / "chat.db", [(1, "On my way", None, NANOSECONDS, 1, 2)])
    [item] = read(tmp_path / "chat.db")
    assert (item.direction, item.address) == ("out", EMAIL)


def test_dates_in_seconds_and_nanoseconds_give_the_same_time_in_the_asked_zone(tmp_path):
    make_db(tmp_path / "chat.db", [(1, "a", None, NANOSECONDS, 0, 1), (2, "b", None, SECONDS, 0, 1)])
    zone = timezone(timedelta(hours=-5))
    items = list(IMessageConnector(str(tmp_path / "chat.db"), tz=zone).read())
    assert [item.when for item in items] == ["2026-12-30T09:05:00"] * 2


def test_no_zone_means_this_machines_local_time(tmp_path):
    make_db(tmp_path / "chat.db", [(1, "a", None, NANOSECONDS, 0, 1)])
    [item] = IMessageConnector(str(tmp_path / "chat.db")).read()
    assert item.when == SENT_AT.astimezone().replace(tzinfo=None).isoformat()


def test_a_missing_or_impossible_date_is_left_empty(tmp_path):
    make_db(tmp_path / "chat.db", [(1, "a", None, None, 0, 1), (2, "b", None, 0, 0, 1),
                                   (3, "c", None, 2**62, 0, 1), (4, "d", None, "soon", 0, 1)])
    items = read(tmp_path / "chat.db")
    assert len(items) == 4
    assert {item.when for item in items if item.body in "abd"} == {""}


def test_text_is_taken_from_the_blob_when_the_text_column_is_empty(tmp_path):
    make_db(tmp_path / "chat.db", [(1, None, blob("It’s Dana, new number"), NANOSECONDS, 0, 1),
                                   (2, "", blob("second"), SECONDS - 60, 0, 1)])
    assert [item.body for item in read(tmp_path / "chat.db")] == ["It’s Dana, new number", "second"]


def test_the_text_column_wins_over_the_blob(tmp_path):
    make_db(tmp_path / "chat.db", [(1, "plain", blob("packed"), NANOSECONDS, 0, 1)])
    assert read(tmp_path / "chat.db")[0].body == "plain"


@pytest.mark.parametrize("length", [1, 127, 128, 300])
def test_short_and_long_blob_lengths_are_read(length):
    assert text_from_attributed_body(blob("x" * length)) == "x" * length


def test_the_four_byte_length_form_is_read():
    assert text_from_attributed_body(blob("hello", b"\x82\x05\x00\x00\x00")) == "hello"


@pytest.mark.parametrize("broken", [
    b"", b"streamtyped", b"NSString", b"NSString\x01\x94", b"NSString\x01+", b"NSString\x01+\x81\x05",
    b"NSString\x01+\x82\x05\x00", b"NSString\x01+\x0ahi", b"NSString\x01+\x02\xff\xfe",
    b"NSString\x01+\x90abc", b"\x01+\x02hi NSString", None, "NSString\x01+\x02hi",
])
def test_a_broken_blob_gives_no_text(broken):
    assert text_from_attributed_body(broken) == ""


def test_rows_with_no_text_or_no_handle_are_skipped(tmp_path):
    make_db(tmp_path / "chat.db", [
        (1, None, None, NANOSECONDS, 0, 1),
        (2, None, b"not a message", NANOSECONDS, 0, 1),
        (3, "   ", None, NANOSECONDS, 0, 1),
        (4, "no handle", None, NANOSECONDS, 1, 0),
        (5, "unknown handle", None, NANOSECONDS, 0, 99),
        (6, "kept", None, NANOSECONDS, 0, 1),
    ])
    assert [item.body for item in read(tmp_path / "chat.db")] == ["kept"]


def test_only_the_newest_messages_up_to_the_limit_are_read(tmp_path):
    make_db(tmp_path / "chat.db", [(n, f"m{n}", None, NANOSECONDS + n * 10**9, 0, 1) for n in range(1, 6)])
    assert [item.body for item in read(tmp_path / "chat.db", limit=2)] == ["m5", "m4"]


def test_one_badly_encoded_text_does_not_stop_the_read(tmp_path):
    make_db(tmp_path / "chat.db", [(1, "ok", None, NANOSECONDS, 0, 1)])
    db = sqlite3.connect(tmp_path / "chat.db")
    db.execute("INSERT INTO message VALUES (2, CAST(x'68FF' AS TEXT), NULL, ?, 0, 1)", (NANOSECONDS,))
    db.commit()
    db.close()
    assert {item.body for item in read(tmp_path / "chat.db")} == {"ok", "h\ufffd"}


def test_a_path_with_spaces_and_url_characters_opens(tmp_path):
    folder = tmp_path / "my messages ?#%20"
    folder.mkdir()
    make_db(folder / "chat.db", [(1, "hi", None, NANOSECONDS, 0, 1)])
    assert read(folder / "chat.db")[0].body == "hi"


def test_the_home_folder_is_expanded(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    make_db(tmp_path / "chat.db", [(1, "hi", None, NANOSECONDS, 0, 1)])
    assert [item.body for item in IMessageConnector("~/chat.db").read()] == ["hi"]


def test_new_messages_still_in_the_write_ahead_log_are_read(tmp_path):
    make_db(tmp_path / "chat.db", [])
    writer = sqlite3.connect(tmp_path / "chat.db")
    try:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("INSERT INTO message VALUES (1, 'just arrived', NULL, ?, 0, 1)", (NANOSECONDS,))
        writer.execute("INSERT INTO handle VALUES (3, ?)", ("+12015550190",))
        writer.commit()
        assert [item.body for item in read(tmp_path / "chat.db")] == ["just arrived"]
    finally:
        writer.close()


def test_reading_leaves_the_file_unchanged(tmp_path):
    path = tmp_path / "chat.db"
    make_db(path, [(1, "hi", None, NANOSECONDS, 0, 1)])
    before = path.read_bytes(), path.stat().st_mtime_ns
    assert read(path)
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before
    assert [entry.name for entry in tmp_path.iterdir()] == ["chat.db"]


def test_a_write_through_the_connectors_connection_is_refused(tmp_path):
    make_db(tmp_path / "chat.db", [(1, "hi", None, NANOSECONDS, 0, 1)])
    connection = IMessageConnector(str(tmp_path / "chat.db"))._connect()
    try:
        for statement in ("UPDATE message SET text = 'x'", "DELETE FROM message", "CREATE TABLE t (a)"):
            with pytest.raises(sqlite3.OperationalError):
                connection.execute(statement)
    finally:
        connection.close()


def test_the_connection_is_closed_after_a_read_and_after_a_failure(tmp_path, monkeypatch):
    make_db(tmp_path / "chat.db", [(1, "hi", None, NANOSECONDS, 0, 1)])
    sqlite3.connect(tmp_path / "empty.db").close()
    opened = []
    connect = IMessageConnector._connect

    def recorded(self):
        opened.append(connect(self))
        return opened[-1]

    monkeypatch.setattr(IMessageConnector, "_connect", recorded)
    assert read(tmp_path / "chat.db")
    with pytest.raises(ConnectorError):
        read(tmp_path / "empty.db")
    assert len(opened) == 2
    for connection in opened:
        with pytest.raises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")


@pytest.mark.parametrize("content", [None, b"", b"this is not a database" * 100])
def test_a_database_that_cannot_be_read_is_reported_in_plain_words(tmp_path, content):
    path = tmp_path / "chat.db"
    if content is not None:
        path.write_bytes(content)
    with pytest.raises(ConnectorError) as caught:
        read(path)
    assert str(caught.value) == (
        "Could not open the Messages database. On a Mac, give this program Full Disk Access"
    )
    assert caught.value.__context__ is None
    assert path.exists() == (content is not None)  # a missing file is not created
