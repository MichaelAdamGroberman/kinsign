"""Reads the mail that the Mac's Mail app keeps on disk, into the shape the contact check uses.

Files are only opened for reading. No mail password is needed or kept, and nothing is sent,
changed or marked as read. The program needs Full Disk Access to see the folder.

Limits worth knowing:
- Not tried on a real Mac. The tests build a small folder of their own, from what is known
  about Mail's layout.
- Only the Mail app. Webmail in a browser is the extension's job.
- Files named .partial.emlx are read too. Mail uses them for messages whose attachments it
  keeps apart; the words of the message are still inside.
- A file over 10 MB is skipped. Only the first 200,000 bytes of a message are read.
- Junk, Trash, Drafts and deleted mailboxes are skipped. They are told by their English names,
  so a folder named in another language is read, and another language's Sent folder is taken
  for received mail.
- Only the newest messages are read, up to the limit. Older ones are not part of what is known
  about a contact.
- A message that cannot be parsed is skipped without a word.
"""
from __future__ import annotations

import hashlib
import os
import stat
from dataclasses import dataclass, replace
from datetime import tzinfo
from email.parser import BytesHeaderParser
from typing import Iterator

from .contact_imap import _BYTE_LIMIT, _local_time, parse_email
from .contacts import Communication, ConnectorError

MAIL_ROOT = "~/Library/Mail"
MAX_FILE_BYTES = 10 * 1024 * 1024
_CANNOT_OPEN = "Could not read the Mail folder. On a Mac, give this program Full Disk Access"
_SENT = frozenset({"sent", "sent messages", "sent mail", "sent items"})
_SKIPPED = frozenset({
    "junk", "junk email", "junk e-mail", "spam", "bulk mail", "trash", "bin", "drafts", "deleted",
    "deleted messages", "deleted items", "outbox",
})


def mailbox_direction(folders: tuple[str, ...]) -> str:
    """ "in", "out", or "" for a mailbox that is not read. `folders` are the path's folder names."""
    names = {folder[: -len(".mbox")].strip().lower() for folder in folders if folder.lower().endswith(".mbox")}
    if names & _SKIPPED:
        return ""
    return "out" if names & _SENT else "in"


def _read_file(path: str) -> bytes | None:
    """The file's start, or None when it is too big or not an ordinary file."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as file:
        facts = os.fstat(file.fileno())
        if not stat.S_ISREG(facts.st_mode) or facts.st_size > MAX_FILE_BYTES:
            return None
        return file.read(MAX_FILE_BYTES)


def message_of(data: bytes) -> bytes | None:
    """The email inside an emlx file: a byte count, that many bytes, then a list we ignore."""
    first, newline, rest = data.partition(b"\n")
    count = first.strip()
    if not newline or not count.isdigit() or len(count) > 9:
        return None
    length = int(count)
    if not 0 < length <= len(rest):  # still being written, or broken
        return None
    return rest[:length]


@dataclass
class AppleMailConnector:
    root: str = MAIL_ROOT
    limit: int = 600
    tz: tzinfo | None = None  # None means this machine's local time
    name: str = "apple_mail"

    def read(self) -> Iterator[Communication]:
        """Messages, newest file first. A copy of one message in a second mailbox is left out."""
        found = None
        try:
            found = self._files()
        except (OSError, ValueError):
            pass
        if found is None:  # raised out here so the original error, which holds a path, is not attached
            raise ConnectorError(_CANNOT_OPEN)

        kept: dict[str, Communication] = {}
        unopened = 0
        for path, direction in found:
            try:
                data = _read_file(path)
                raw = None if data is None else message_of(data)
                if raw is None:
                    continue
                key, item = self._parse(raw[:_BYTE_LIMIT], path, direction)
            except OSError:
                unopened += 1
                continue
            except Exception:  # its words could quote the message, so they are dropped
                continue
            # The copy in Sent wins, or "All Mail" would make the person's own mail look received.
            if key not in kept or (item.direction == "out" and kept[key].direction == "in"):
                kept[key] = item
        if found and unopened == len(found):
            raise ConnectorError(_CANNOT_OPEN)
        yield from kept.values()

    def _files(self) -> list[tuple[str, str]]:
        """(path, direction) of the newest message files. Links are never followed."""
        root = os.path.expanduser(self.root)
        with os.scandir(root) as entries:
            versions = [e.path for e in entries if e.name.startswith("V") and e.is_dir(follow_symlinks=False)]
        if not versions:
            raise OSError("no mail store")

        errors: list[OSError] = []
        files: list[tuple[int, str, str]] = []
        for version in versions:
            for folder, _, names in os.walk(version, onerror=errors.append, followlinks=False):
                parts = tuple(os.path.relpath(folder, root).split(os.sep))
                if parts[-1] != "Messages":
                    continue
                direction = mailbox_direction(parts)
                if not direction:
                    continue
                for name in names:
                    if not name.endswith(".emlx"):
                        continue
                    path = os.path.join(folder, name)
                    try:
                        facts = os.lstat(path)
                    except OSError as error:
                        errors.append(error)
                        continue
                    if stat.S_ISREG(facts.st_mode):
                        files.append((facts.st_mtime_ns, path, direction))
        if errors and not files:
            raise errors[0]
        files.sort(reverse=True)
        return [(path, direction) for _, path, direction in files[: max(0, self.limit)]]

    def _parse(self, raw: bytes, path: str, direction: str) -> tuple[str, Communication]:
        item = parse_email(raw, "", direction, self.tz)
        headers = BytesHeaderParser().parsebytes(raw)
        number = str(headers.get("message-id") or "").strip()
        # The same message in two mailboxes, or moved to another, keeps one id.
        same = "\0".join((number, item.body, item.subject)) if number else path
        key = hashlib.sha256(same.encode("utf-8", "replace")).hexdigest()[:24]
        # The top Received line was written by the server that took the message in. The Date line
        # is the sender's own, and an old date there must not hide a message that has just come.
        arrived = headers.get_all("received") or []
        when = _local_time(str(arrived[0]).rpartition(";")[2].strip(), self.tz) if arrived else ""
        return key, replace(item, id=f"mail:{key}", when=when or item.when, source="apple_mail")
