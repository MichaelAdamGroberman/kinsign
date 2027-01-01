"""Reads text messages from an "SMS Backup & Restore" XML export made on an Android phone.

There is no way for an app to read Google Messages directly, so the person makes
an export and this reads the file. The file is opened for reading only, and
nothing in a message is followed or fetched.

Limits: not yet tried on a real export; the layout is rebuilt from the app's
published format. Picture and group messages (<mms>) are skipped, and so are
drafts and unsent messages. A file over 100 MB, a UTF-16 file, or one that
defines its own entities is refused. One badly formed entry makes the whole
file unreadable.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Iterator

from .contacts import Communication, ConnectorError

_MAX_BYTES = 100 * 1024 * 1024
_NOT_A_BACKUP = "This does not look like an SMS Backup & Restore file"
_TOO_BIG = "The SMS backup file is over 100 MB, which is too large to read"
_DIRECTIONS = {"1": "in", "2": "out"}

# A numbered character reference in the surrogate range, decimal or hex.
_HIGH = rb"&#(?:5(?:529[6-9]|5[3-9]\d\d|6[0-2]\d\d|63[01]\d)|[xX][dD][89abAB][0-9a-fA-F]{2});"
_LOW = rb"&#(?:5(?:6(?:3[2-9]\d|[4-9]\d\d)|7[0-2]\d\d|73[0-3]\d|734[0-3])|[xX][dD][c-fC-F][0-9a-fA-F]{2});"
_SURROGATES = re.compile(rb"(" + _HIGH + rb")(" + _LOW + rb")|" + _HIGH + rb"|" + _LOW)


def _code(reference: bytes) -> int:
    number = reference[2:-1]
    return int(number[1:], 16) if number[:1] in (b"x", b"X") else int(number)


def _join_surrogates(match: re.Match[bytes]) -> bytes:
    """The app writes an emoji as two halves, which XML does not allow. Make it one character."""
    high, low = match.group(1), match.group(2)
    if high is None:
        return b"&#65533;"  # half a character: show the "unknown character" mark
    return b"&#%d;" % (0x10000 + ((_code(high) - 0xD800) << 10) + (_code(low) - 0xDC00))


def _when(milliseconds: str, tz: tzinfo | None) -> str:
    """Local date and time from milliseconds since 1970, or "" if it makes no sense."""
    try:
        moment = datetime.fromtimestamp(int(milliseconds) // 1000, tz)
    except (ValueError, OverflowError, OSError):
        return ""
    return moment.replace(tzinfo=None).isoformat(timespec="seconds")


def parse_sms_xml(data: bytes, tz: tzinfo | None = None) -> Iterator[Communication]:
    """The received and sent text messages in an export. tz None means this machine's zone."""
    if len(data) > _MAX_BYTES:
        raise ConnectorError(_TOO_BIG)
    # The zero bytes of UTF-16 would hide a definition from the two checks after it.
    if b"\x00" in data or b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise ConnectorError(_NOT_A_BACKUP)
    try:
        root = ET.fromstring(_SURROGATES.sub(_join_surrogates, data))
    except (ET.ParseError, ValueError, LookupError):
        root = None
    # Raised out here so the parser's error, which can quote the file, is not attached.
    if root is None or root.tag != "smses":
        raise ConnectorError(_NOT_A_BACKUP)

    for index, sms in enumerate(root.iter("sms"), start=1):
        direction = _DIRECTIONS.get(sms.get("type", ""))
        if direction is None:
            continue
        name = sms.get("contact_name", "")
        yield Communication(
            id=f"sms:{index}",
            channel="text",
            direction=direction,
            display_name="" if name == "(Unknown)" else name,
            address=sms.get("address", ""),
            when=_when(sms.get("date", ""), tz),
            body=sms.get("body", ""),
            source="android_sms",
        )


@dataclass
class AndroidSmsConnector:
    """The text messages in one export file."""
    path: str
    tz: tzinfo | None = None
    name = "android_sms"

    def read(self) -> Iterator[Communication]:
        data = None
        try:
            with open(self.path, "rb") as file:
                data = file.read(_MAX_BYTES + 1)
        except OSError:
            pass
        if data is None:
            raise ConnectorError("Could not read the SMS backup file")
        yield from parse_sms_xml(data, self.tz)
