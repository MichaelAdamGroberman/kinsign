"""Reads iMessage and SMS history from the Messages database on a Mac.

The database is opened read-only. Nothing is written, marked as read or sent.
This runs only on the person's own machine, and the program needs Full Disk
Access to open the file.

Limits worth knowing:
- Not tried on a real Mac. The tests build a small database of their own.
- Newer messages keep their text only in a packed field (attributedBody). The
  reader for it is a best-effort reading of Apple's format; a message it cannot
  read is skipped.
- Contact names are not read, so every message comes with an address only.
- Rows with no phone number or email address of their own are skipped, which can
  include some messages the person sent, such as to a group.
- Only the newest messages are read, up to the limit.
"""
from __future__ import annotations

import os
import sqlite3
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Iterator

from .contacts import Communication, ConnectorError

_CANNOT_OPEN = "Could not open the Messages database. On a Mac, give this program Full Disk Access"
_APPLE_EPOCH = 978_307_200  # seconds from 1970-01-01 to 2001-01-01 UTC
_NANOSECONDS_ABOVE = 10**11
_QUERY = (
    "SELECT m.ROWID, m.text, m.attributedBody, m.date, m.is_from_me, h.id "
    "FROM message m LEFT JOIN handle h ON m.handle_id = h.ROWID "
    "ORDER BY m.date DESC LIMIT ?"
)


def text_from_attributed_body(blob: bytes) -> str:
    """The message text held in an attributedBody blob, or "" if it cannot be read.

    The text follows the word NSString and the two bytes 01 2B. Then comes its
    length: one byte, or 81 and two bytes, or 82 and four bytes.
    """
    if not isinstance(blob, bytes):
        return ""
    name = blob.find(b"NSString")
    if name < 0:
        return ""
    marker = blob.find(b"\x01+", name + len(b"NSString"))
    if marker < 0:
        return ""
    start = marker + 2
    first = blob[start:start + 1]
    if not first:
        return ""
    size = {0x81: 2, 0x82: 4}.get(first[0])
    if size:
        written = blob[start + 1:start + 1 + size]
        if len(written) < size:
            return ""
        length = int.from_bytes(written, "little")
        start += 1 + size
    elif first[0] < 0x80:
        length = first[0]
        start += 1
    else:
        return ""
    text = blob[start:start + length]
    if len(text) < length:
        return ""
    try:
        return text.decode("utf-8")
    except UnicodeDecodeError:
        return ""


def _when(value: object, tz: tzinfo | None) -> str:
    """Local date and time from Apple's count since 2001, or "" if there is none."""
    if not isinstance(value, (int, float)) or value <= 0:
        return ""
    seconds = value / 10**9 if value > _NANOSECONDS_ABOVE else value
    try:
        moment = datetime.fromtimestamp(int(seconds) + _APPLE_EPOCH, tz)
    except (OverflowError, OSError, ValueError):
        return ""
    return moment.replace(tzinfo=None).isoformat(timespec="seconds")


@dataclass
class IMessageConnector:
    path: str = "~/Library/Messages/chat.db"
    limit: int = 2000
    tz: tzinfo | None = None  # None means this machine's local time
    name: str = "imessage"

    def _connect(self) -> sqlite3.Connection:
        """A read-only connection: SQLite itself refuses any write through it."""
        path = urllib.parse.quote(os.path.expanduser(self.path))
        connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        connection.text_factory = lambda raw: raw.decode("utf-8", "replace")  # one bad byte must not stop the read
        return connection

    def read(self) -> Iterator[Communication]:
        """Messages with text, newest first."""
        rows = None
        try:
            connection = self._connect()
            try:
                rows = connection.execute(_QUERY, (self.limit,)).fetchall()
            finally:
                connection.close()
        except sqlite3.Error:
            pass
        if rows is None:  # raised out here so the original error is not attached
            raise ConnectorError(_CANNOT_OPEN)

        for rowid, text, blob, date, is_from_me, handle in rows:
            if not isinstance(text, str) or not text:
                text = text_from_attributed_body(blob)
            if not handle or not text.strip():
                continue
            yield Communication(
                id=f"imessage:{rowid}",
                channel="text",
                direction="out" if is_from_me else "in",
                address=str(handle),
                when=_when(date, self.tz),
                body=text,
                source="imessage",
            )
