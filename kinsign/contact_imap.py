"""Reads email into the shape the contact check uses, and reads a mailbox over IMAP.

The mailbox is only looked at: folders are opened read-only and messages are
fetched with BODY.PEEK, so nothing is changed, sent or marked as read. The
connector runs on the person's own machine. Not yet tried against a live mailbox.

Limits worth knowing:
- Only the top Authentication-Results header is read. If the mail server that
  received the message did not add one, that header may be the sender's own.
- Only the first 200,000 bytes of a message and 20,000 characters of its text
  are read. Attachments and attached messages are never opened.
- When a message has both plain and HTML text, only the plain text is read.
- Folder names with letters outside English are not supported.
"""
from __future__ import annotations

import email
import imaplib
import re
import ssl
from dataclasses import dataclass, field
from datetime import date, timedelta, timezone, tzinfo
from email import policy
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.parser import BytesHeaderParser
from email.utils import getaddresses, parsedate_to_datetime
from html.parser import HTMLParser
from typing import Any, Callable, Iterator, TypeVar

from .contacts import Communication, ConnectorError

_T = TypeVar("_T")

_TEXT_LIMIT = 20_000
_BYTE_LIMIT = 200_000
_HEADER_LIMIT = 4_000
_MAX_DEPTH = 20
_TIMEOUT = 60.0
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_SIGN_IN_FAILED = "Could not sign in to the mail server"
_READ_FAILED = "Could not read the mailbox"

_QUOTED = re.compile(r'"(?:[^"\\]|\\.)*"')
_COMMENT = re.compile(r"\([^()]*\)")
_AUTH_RESULT = re.compile(r"\s*(spf|dkim|dmarc)\s*=\s*([a-z]+)", re.IGNORECASE)
_ANGLE_ADDRESS = re.compile(r"([^<>]*)<([^<>\s]+@[^<>\s]+)>\s*\Z")

_SKIPPED_TAGS = frozenset({"script", "style"})
_LINE_TAGS = frozenset({
    "address", "article", "blockquote", "br", "div", "footer", "h1", "h2", "h3", "h4", "h5", "h6",
    "header", "hr", "li", "ol", "p", "pre", "section", "table", "td", "th", "tr", "ul",
})


class _TextOfHtml(HTMLParser):
    """Keeps the words of an HTML page and drops the tags, scripts and styles."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skipping = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in _SKIPPED_TAGS:
            self._skipping += 1
        elif tag in _LINE_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIPPED_TAGS:
            self._skipping = max(0, self._skipping - 1)
        elif tag in _LINE_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skipping:
            self.parts.append(data)


def _strip_html(text: str) -> str:
    parser = _TextOfHtml()
    try:
        parser.feed(text[:_BYTE_LIMIT])
        parser.close()
    except Exception:  # badly formed HTML: keep what was read so far
        pass
    lines = (" ".join(line.split()) for line in "".join(parser.parts).split("\n"))
    return "\n".join(line for line in lines if line)


def _headers(message: EmailMessage, name: str) -> list[str]:
    """Every header of this name as it was written, top first, on one line."""
    found = []
    for key, value in message.raw_items():
        if key.lower() == name:
            text = str(value).encode("utf-8", "surrogateescape").decode("utf-8", "replace")
            found.append(text.replace("\r", "").replace("\n", "")[:_HEADER_LIMIT])
    return found


def _first_header(message: EmailMessage, name: str) -> str:
    found = _headers(message, name)
    return found[0] if found else ""


def _decoded(text: str) -> str:
    """Encoded words (RFC 2047) turned into letters, with single spaces."""
    try:
        text = str(make_header(decode_header(text)))
    except Exception:  # unknown character set or broken encoding: show it as written
        pass
    return " ".join(text.split())


def _first_address(header: str) -> tuple[str, str]:
    """(display name, address) of the first entry. The name is decoded after the split,
    so an encoded name can never pose as the address."""
    for name, address in getaddresses([header]):
        if "@" in address:
            return _decoded(name), address.strip()
    badly_formed = _ANGLE_ADDRESS.search(header)
    if badly_formed:
        return _decoded(badly_formed.group(1).strip().strip('"')), badly_formed.group(2)
    return "", ""


def _auth_results(header: str) -> dict[str, str]:
    """The spf, dkim and dmarc words. Comments and quoted text can hold the sender's
    own words, so they are removed first."""
    text = _QUOTED.sub(" ", header)
    removed = 1
    while removed:
        text, removed = _COMMENT.subn(" ", text)
    found: dict[str, str] = {}
    for part in text.split(";"):
        match = _AUTH_RESULT.match(part)
        if match:
            found.setdefault(match.group(1).lower(), match.group(2).lower())
    return found


def _local_time(header: str, tz: tzinfo | None) -> str:
    try:
        moment = parsedate_to_datetime(header)
        if moment.tzinfo is None:  # "-0000": the time is UTC, the sender's zone is not known
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(tz).replace(tzinfo=None).isoformat(timespec="seconds")
    except Exception:
        return ""


def _content(part: EmailMessage) -> str:
    try:
        text = part.get_content()
    except Exception:  # a character set Python does not know
        text = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
    return text if isinstance(text, str) else ""


def _text_parts(part: EmailMessage, depth: int = 0) -> Iterator[EmailMessage]:
    """The plain and HTML parts that are the message itself, not something attached."""
    if depth > _MAX_DEPTH or part.get_content_disposition() == "attachment":
        return
    kind = part.get_content_type()
    if part.is_multipart():
        if kind.startswith("multipart/"):
            for child in part.get_payload():
                yield from _text_parts(child, depth + 1)
    elif kind in ("text/plain", "text/html") and (depth == 0 or not part.get_filename()):
        yield part


def _body(message: EmailMessage) -> str:
    """The first plain text with anything in it, otherwise the first HTML with its tags removed."""
    try:
        parts = list(_text_parts(message))
        for kind in ("text/plain", "text/html"):
            for part in parts:
                if part.get_content_type() != kind:
                    continue
                text = _content(part)
                if kind == "text/html":
                    text = _strip_html(text)
                text = text.replace("\r\n", "\n").strip()
                if text:
                    return text[:_TEXT_LIMIT]
    except Exception:  # a message too broken to take apart still has its headers checked
        pass
    return ""


def parse_email(raw: bytes, id: str, direction: str = "in", tz: tzinfo | None = None) -> Communication:
    """One raw email as a Communication. Nothing is opened or fetched."""
    try:
        message = email.message_from_bytes(raw, policy=policy.default)
    except Exception:
        message = BytesHeaderParser(policy=policy.default).parsebytes(raw)
    other = "to" if direction == "out" else "from"
    name, address = _first_address(_first_header(message, other))
    return Communication(
        id=id,
        channel="email",
        direction=direction,
        display_name=name,
        address=address,
        reply_to=_first_address(_first_header(message, "reply-to"))[1],
        auth=_auth_results(_first_header(message, "authentication-results")),
        when=_local_time(_first_header(message, "date"), tz),
        subject=_decoded(_first_header(message, "subject"))[:_TEXT_LIMIT],
        body=_body(message),
        source="imap",
    )


def _attempt(call: Callable[[], _T], failure: str) -> _T:
    """Run one step against the server. Its errors can quote the password or the
    server's reply, so only the plain words go on."""
    try:
        return call()
    except Exception:
        pass
    # Raised outside the except block so the original error is not attached to it.
    raise ConnectorError(failure)


def _folder_name(folder: str) -> str:
    """Quoted, so a name with spaces such as "[Gmail]/Sent Mail" stays one name."""
    return '"' + folder.replace("\\", "\\\\").replace('"', '\\"') + '"'


@dataclass
class ImapConnector:
    """Reads recent mail from an IMAP server without changing anything."""

    host: str
    user: str
    password: str = field(repr=False)
    port: int = 993
    folders: tuple[str, ...] = ("INBOX",)
    sent_folders: tuple[str, ...] = ("[Gmail]/Sent Mail", "Sent", "Sent Messages")
    limit: int = 200
    since_days: int = 90
    tz: tzinfo | None = None
    imap_factory: Callable[..., Any] = imaplib.IMAP4_SSL

    name = "imap"

    def read(self) -> Iterator[Communication]:
        server = _attempt(self._connect, _SIGN_IN_FAILED)
        try:
            _attempt(lambda: server.login(self.user, self.password), _SIGN_IN_FAILED)
            since = date.today() - timedelta(days=self.since_days)
            after = f"{since.day:02d}-{_MONTHS[since.month - 1]}-{since.year}"
            for folders, direction in ((self.folders, "in"), (self.sent_folders, "out")):
                for folder in folders:
                    for number in _attempt(lambda: self._recent(server, folder, after), _READ_FAILED):
                        raw = _attempt(lambda: self._fetch(server, number), _READ_FAILED)
                        if raw is not None:
                            yield parse_email(raw, f"imap:{folder}:{number}", direction, self.tz)
        finally:
            try:
                server.logout()
            except Exception:  # the connection is already gone
                pass

    def _connect(self) -> Any:
        if self.imap_factory is imaplib.IMAP4_SSL:
            # On its own IMAP4_SSL does not check the server's certificate.
            return imaplib.IMAP4_SSL(
                self.host, self.port, ssl_context=ssl.create_default_context(), timeout=_TIMEOUT
            )
        return self.imap_factory(self.host, self.port)

    def _recent(self, server: Any, folder: str, after: str) -> list[str]:
        """Numbers of the newest messages in one folder; none if the folder will not open."""
        status, _ = server.select(_folder_name(folder), readonly=True)
        if status != "OK":
            return []
        status, data = server.search(None, "SINCE", after)
        if status != "OK":
            raise imaplib.IMAP4.error("search failed")
        numbers = (data[0] or b"").split()
        return [number.decode("ascii") for number in numbers[-self.limit:]] if self.limit > 0 else []

    def _fetch(self, server: Any, number: str) -> bytes | None:
        """The start of one message, or None if the server no longer has it."""
        status, data = server.fetch(number, f"(BODY.PEEK[]<0.{_BYTE_LIMIT}>)")
        if status != "OK":
            return None
        for item in data:
            if isinstance(item, tuple) and len(item) > 1 and isinstance(item[1], bytes):
                return item[1]
        return None
