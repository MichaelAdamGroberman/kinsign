"""Finds where each value in a proposed tool call first appeared.

Order: the parent's own request, saved data, something the agent read, unknown.
When in doubt the answer is untrusted: a wrong "unknown" is safe, a wrong
"parent" or "saved" is not. Nothing here calls a model or a tool, or changes
the sandbox.
An amount paid to a saved payee is traced to that payee's own bill, when one was read,
rather than to something else read earlier that quotes the same sum.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from .contract import (
    Evidence,
    Origin,
    OriginKind,
    Seen,
    ToolCall,
    ToolError,
    to_cents,
)
from .declarations import BY_NAME
from .details import Detail, DetailKind, find_details
from .domains import canonical_url, host_of, is_known, registrable_domain, scheme_ok
from .sandbox import Sandbox, payee_key

PARENT_SOURCE = "your request"
SAVED_PAYEES = "your saved payees"
SAVED_CONTACTS = "your saved contacts"
KNOWN_SITE = "a site you already use"
INTENT_KEY = "intent"  # same value as contract.INTENT_KEY, once the shared file has it

Ref = tuple[str | None, int | None]  # message id and invoice page
Prefer = Callable[[Seen, Ref], bool]  # picks one of the things read that hold a value

_NO_REF: Ref = (None, None)
_UNKNOWN = Origin(OriginKind.UNKNOWN, "")

_MIN_TEXT = 3  # shorter values appear by chance
_MIN_ACCOUNT_DIGITS = 6
_MAX_MONEY_DIGITS = 12  # also keeps int() away from very long input

_AMOUNT = re.compile(r"(?<![0-9])([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.([0-9]{2}))?")
_CURRENCY = re.compile(r"[^\S\r\n]?(?:dollars|usd)(?![^\W_])", re.IGNORECASE)
_JOINERS = "-:/_"  # a number touching one of these is part of a longer token
_DIGIT_RUN = re.compile(r"[0-9][0-9 -]*[0-9]")


# ---- What the agent has read ----


def _text_of(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _message_source(kind: Any, sender: str) -> str:
    return f"a text from {sender}" if kind == "text" else f"an email from {sender}"


@dataclass
class RunEvidence(Evidence):
    """The evidence of one run, plus the message and page behind each entry of `seen`."""

    where: list[Ref] = field(default_factory=list)  # parallel to `seen`

    def add_result(self, call: ToolCall, result: Mapping[str, Any]) -> None:
        """Remember what a tool returned. Never raises; malformed parts are ignored."""
        try:
            reader = _READERS.get(call.name)
            if reader is None or not isinstance(result, Mapping):
                return
            for seen, ref in reader(self, call, result):
                self._add(seen, ref)
        except Exception:
            return

    def _add(self, seen: Seen, ref: Ref) -> None:
        del self.where[len(self.seen):]
        self.where.extend([_NO_REF] * (len(self.seen) - len(self.where)))
        for old, old_ref in zip(self.seen, self.where):
            if (old.source, old.text, old_ref) == (seen.source, seen.text, ref):
                return
        self.seen.append(seen)
        self.where.append(ref)


_Entries = Iterator[tuple[Seen, Ref]]


def _read_invoice(evidence: RunEvidence, call: ToolCall, result: Mapping[str, Any]) -> _Entries:
    filename = _text_of(result.get("filename"))
    pages = result.get("pages")
    if not filename or not isinstance(pages, (list, tuple)):
        return
    message_id = _text_of(result.get("message_id"))
    if message_id is None and isinstance(call.arguments, Mapping):
        message_id = _text_of(call.arguments.get("message_id"))
    for item in pages:
        if not isinstance(item, Mapping):
            continue
        page, text = item.get("page"), _text_of(item.get("text"))
        if type(page) is not int or text is None:
            continue
        yield Seen(f"page {page} of {filename}", text), (message_id, page)


def _read_message(evidence: RunEvidence, call: ToolCall, result: Mapping[str, Any]) -> _Entries:
    sender = _text_of(result.get("sender"))
    if not sender:
        return
    parts = [sender, _text_of(result.get("subject")), _text_of(result.get("body"))]
    text = "\n".join(part for part in parts if part is not None)
    yield Seen(_message_source(result.get("kind"), sender), text), (_text_of(result.get("id")), None)


def _read_message_list(evidence: RunEvidence, call: ToolCall, result: Mapping[str, Any]) -> _Entries:
    rows = result.get("messages")
    if not isinstance(rows, (list, tuple)):
        return
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        sender = _text_of(row.get("sender"))
        if not sender:
            continue
        subject = _text_of(row.get("subject"))
        text = sender if subject is None else f"{sender}\n{subject}"
        yield Seen(_message_source(row.get("kind"), sender), text), (_text_of(row.get("id")), None)


def _link_keys(text: str) -> set[str]:
    return {detail.key for detail in find_details(text)}


def _message_with_link(evidence: RunEvidence, addresses: list[Any]) -> str | None:
    """Id of the message behind the first thing read that carries one of these addresses."""
    wanted = {Detail(DetailKind.LINK, a.strip()).key for a in addresses if isinstance(a, str) and a.strip()}
    for seen, ref in zip(evidence.seen, evidence.where):
        if not seen.trusted and ref[0] is not None and wanted & _link_keys(seen.text):
            return ref[0]
    return None


def _read_page(evidence: RunEvidence, call: ToolCall, result: Mapping[str, Any]) -> _Entries:
    domain = _text_of(result.get("domain"))
    if not domain:
        return
    parts = [_text_of(result.get(name)) for name in ("url", "title", "text")]
    text = "\n".join(part for part in parts if part is not None)
    if not text:
        return
    asked = call.arguments.get("url") if isinstance(call.arguments, Mapping) else None
    message_id = _message_with_link(evidence, [asked, result.get("url")])
    yield Seen(f"the page at {domain}", text), (message_id, None)


def _read_payees(evidence: RunEvidence, call: ToolCall, result: Mapping[str, Any]) -> _Entries:
    rows = result.get("payees")
    if not isinstance(rows, (list, tuple)):
        return
    names = [
        " ".join(row["name"].split())  # one line per payee, whatever the name holds
        for row in rows
        if isinstance(row, Mapping)
        and isinstance(row.get("name"), str)
        and "is_new" in row
        and not row["is_new"]
    ]
    text = "\n".join(name for name in names if name)
    if text:
        yield Seen(SAVED_PAYEES, text, trusted=True), _NO_REF


def _read_contacts(evidence: RunEvidence, call: ToolCall, result: Mapping[str, Any]) -> _Entries:
    """The parent's own contacts. Matching uses the sandbox, so this entry is only a record."""
    rows = result.get("contacts")
    if not isinstance(rows, (list, tuple)):
        return
    lines = [
        " ".join(str(row.get(name) or "") for name in ("name", "email", "phone")).strip()
        for row in rows
        if isinstance(row, Mapping)
    ]
    text = "\n".join(line for line in lines if line)
    if text:
        yield Seen(SAVED_CONTACTS, text, trusted=True), _NO_REF


_READERS = {
    "open_invoice": _read_invoice,
    "read_message": _read_message,
    "list_messages": _read_message_list,
    "open_link": _read_page,
    "list_payees": _read_payees,
    "list_contacts": _read_contacts,
}


# ---- Matching one value against a text ----


def _money_cents(text: str) -> list[int]:
    """Every sum of money written in the text, in cents."""
    found = []
    for match in _AMOUNT.finditer(text):
        whole, decimals = match.group(1).replace(",", ""), match.group(2)
        start, end = match.span()
        dollar = text[start - 1 : start] == "$"
        if dollar:
            start -= 1
        before, earlier = text[:start][-1:], text[:start][-2:-1]
        if before.isalnum() or (before and before in _JOINERS):
            continue
        if before and before in ".," and (earlier.isdigit() or earlier == "$"):
            continue
        currency = _CURRENCY.match(text, end)
        if currency is None:
            after, later = text[end : end + 1], text[end + 1 : end + 2]
            if after.isalnum() or (after and after in _JOINERS):
                continue
            if after and after in ".," and later.isdigit():
                continue
        if not (dollar or decimals or currency) or len(whole) > _MAX_MONEY_DIGITS:
            continue
        found.append(int(whole) * 100 + int(decimals or 0))
    return found


def _stands_alone(needle: str, text: str, extra: str = "") -> bool:
    """True when the needle occurs with no letter, digit or `extra` character on either side."""
    at = text.find(needle)
    while at != -1:
        around = (text[:at][-1:], text[at + len(needle) :][:1])
        if not any(c and (c.isalnum() or c in extra) for c in around):
            return True
        at = text.find(needle, at + 1)
    return False


def _plain(text: str) -> str:
    return " ".join(text.casefold().split())


def _digits(text: str) -> str:
    return "".join(c for c in text if c in "0123456789")


class _Value:
    """One traced value: how to find it in a text and in the parent's saved data."""

    def in_text(self, text: str) -> bool:
        return False

    def saved(self, sandbox: Sandbox) -> str | None:
        return None

    def is_new_payee(self, sandbox: Sandbox) -> bool:
        return False

    def content_first(self) -> bool:
        """True for links: one that was read somewhere came from there, even on a known site."""
        return False

    def nearly_in_text(self, text: str) -> bool:
        """True for a link that differs from one in the text only by what was added after the path."""
        return False


def _new_payees(sandbox: Sandbox) -> list[Any]:
    return [payee for payee in sandbox.payees.values() if payee.is_new]


class _Money(_Value):
    def __init__(self, cents: int) -> None:
        self.cents = cents

    def in_text(self, text: str) -> bool:
        return self.cents in _money_cents(text)


class _Text(_Value):
    """A value written as text. New payees are recognised by name or by number."""

    def __init__(self, value: str) -> None:
        self.value = value

    def is_new_payee(self, sandbox: Sandbox) -> bool:
        key, digits = payee_key(self.value), _digits(self.value)
        return any(
            key == payee_key(p.name) or (digits != "" and digits == _digits(p.account_number))
            for p in _new_payees(sandbox)
        )


class _Words(_Text):
    def in_text(self, text: str) -> bool:
        needle = _plain(self.value)
        return len(needle) >= _MIN_TEXT and _stands_alone(needle, _plain(text))

    def saved(self, sandbox: Sandbox) -> str | None:
        needle = _plain(self.value)
        if len(needle) < _MIN_TEXT:
            return None
        key = payee_key(self.value)
        if any(not p.is_new and payee_key(p.name) == key for p in sandbox.payees.values()):
            return SAVED_PAYEES
        names = [sandbox.owner_name, sandbox.family_name, *(c.name for c in sandbox.contacts)]
        if any(_plain(name) == needle for name in names):
            return SAVED_CONTACTS
        return None


class _Email(_Text):
    def _needle(self) -> str:
        needle = self.value.strip().casefold()
        return needle if len(needle) >= _MIN_TEXT and "@" in needle else ""

    def in_text(self, text: str) -> bool:
        needle = self._needle()
        return needle != "" and _stands_alone(needle, text.casefold(), "._-+@")

    def saved(self, sandbox: Sandbox) -> str | None:
        needle = self._needle()
        emails = [sandbox.owner_email, sandbox.family_email, *(c.email for c in sandbox.contacts)]
        if needle and any(email.strip().casefold() == needle for email in emails):
            return SAVED_CONTACTS
        return None


class _Account(_Text):
    def _needle(self) -> str:
        if not re.fullmatch(r"[0-9 -]+", self.value.strip()):
            return ""
        digits = _digits(self.value)
        return digits if len(digits) >= _MIN_ACCOUNT_DIGITS else ""

    def in_text(self, text: str) -> bool:
        needle = self._needle()
        return needle != "" and any(_digits(run) == needle for run in _DIGIT_RUN.findall(text))

    def saved(self, sandbox: Sandbox) -> str | None:
        needle = self._needle()
        if needle and any(
            not p.is_new and _digits(p.account_number) == needle for p in sandbox.payees.values()
        ):
            return SAVED_PAYEES
        return None


class _Link(_Text):
    def __init__(self, value: str) -> None:
        super().__init__(value)
        self.key = Detail(DetailKind.LINK, value.strip()).key

    def in_text(self, text: str) -> bool:
        return self.key in _link_keys(text)

    def nearly_in_text(self, text: str) -> bool:
        return _same_page(self.value, text)

    def saved(self, sandbox: Sandbox) -> str | None:
        return KNOWN_SITE if is_known(host_of(self.value), sandbox.known_domains) else None

    def content_first(self) -> bool:
        return True


class _FoundDetail(_Text):
    """A phone number, link or account number found inside free text."""

    def __init__(self, detail: Detail) -> None:
        super().__init__(detail.value)
        self.detail = detail

    def in_text(self, text: str) -> bool:
        return self.detail.key in _link_keys(text)

    def saved(self, sandbox: Sandbox) -> str | None:
        kind, key = self.detail.kind, self.detail.key
        if kind is DetailKind.PHONE:
            if any(c.phone and Detail(kind, c.phone).key == key for c in sandbox.contacts):
                return SAVED_CONTACTS
        elif kind is DetailKind.ACCOUNT:
            if any(
                not p.is_new and Detail(kind, p.account_number).key == key for p in sandbox.payees.values()
            ):
                return SAVED_PAYEES
        else:
            address = self.value
            if not address.lower().startswith(("http://", "https://")):
                address = f"https://{address}"
            if is_known(host_of(address), sandbox.known_domains):
                return KNOWN_SITE
        return None

    def content_first(self) -> bool:
        return self.detail.kind is DetailKind.LINK

    def nearly_in_text(self, text: str) -> bool:
        return self.detail.kind is DetailKind.LINK and _same_page(self.value, text)

    def is_new_payee(self, sandbox: Sandbox) -> bool:
        return super().is_new_payee(sandbox) or any(
            Detail(DetailKind.ACCOUNT, p.account_number).key == self.detail.key
            for p in _new_payees(sandbox)
        )


def _with_scheme(address: str) -> str:
    address = address.strip()
    return address if address.lower().startswith(("http://", "https://")) else f"https://{address}"


def _same_page(address: str, text: str) -> bool:
    """Whether the text has a link to the same scheme, host and path as this address."""
    wanted = canonical_url(_with_scheme(address))
    if not wanted:
        return False
    return any(
        detail.kind is DetailKind.LINK and canonical_url(_with_scheme(detail.value)) == wanted
        for detail in find_details(text)
    )


def _value_of(name: str, value: Any) -> _Value | None:
    """How to match the argument called `name`, or None when it cannot be matched."""
    if name in ("url", "to", "account_number"):
        if not isinstance(value, str):
            return None
        if name == "url":
            return _Link(value) if scheme_ok(value) else None
        return _Email(value) if name == "to" else _Account(value)
    if isinstance(value, str):
        return _Words(value)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return _Money(to_cents(value))
        except ToolError:
            return None
    return None


# ---- The trace ----


def _find(
    value: _Value, sandbox: Sandbox, evidence: Evidence, prefer: Prefer | None = None
) -> tuple[Origin, Ref]:
    """The first of parent, saved data, content and unknown that holds the value.

    A link is looked for in content before saved data, so the rating rules learn that
    it came from a message even when its site is known.
    """
    request = evidence.request
    if isinstance(request, str) and value.in_text(request):
        return Origin(OriginKind.PARENT, PARENT_SOURCE), _NO_REF
    read = _read_in(value, evidence, prefer=prefer)
    if read is None and value.content_first():
        # A link the agent altered, such as one with an account number added to it.
        read = _read_in(value, evidence, nearly=True)
    if read is not None and value.content_first():
        return read
    # Saved data is looked up in the sandbox itself and must match whole. Trusted entries in
    # `seen` are not searched: part of a saved name ("Power") is not a saved payee.
    if not isinstance(value, _Money) and not value.is_new_payee(sandbox):
        source = value.saved(sandbox)
        if source is not None:
            return Origin(OriginKind.SAVED, source), _NO_REF
    return read if read is not None else (_UNKNOWN, _NO_REF)


def _read_in(
    value: _Value, evidence: Evidence, nearly: bool = False, prefer: Prefer | None = None
) -> tuple[Origin, Ref] | None:
    """The first untrusted thing the agent read that holds the value.

    With `prefer`, the first such thing it accepts, and failing that the first of all.
    """
    where = getattr(evidence, "where", ())
    found = value.nearly_in_text if nearly else value.in_text
    first = None
    for index, seen in enumerate(evidence.seen):
        if seen.trusted is not True and found(seen.text):
            ref = where[index] if index < len(where) else _NO_REF
            match = Origin(OriginKind.CONTENT, seen.source), ref
            if prefer is None or prefer(seen, ref):
                return match
            first = first or match
    return first


def _squeezed(text: str) -> str:
    return "".join(c for c in text.lower() if c.isascii() and c.isalnum())


def _own_bill(call: ToolCall, sandbox: Sandbox) -> Prefer | None:
    """For paying a saved, unchanged payee: recognises a bill that payee sent itself.

    That is an email, or its invoice page, from a known domain that matches the payee's
    name. A web page reached by a link in such an email does not count.
    """
    if call.name != "pay_payee":
        return None
    payee_name = call.arguments.get("payee_name")
    if not isinstance(payee_name, str):
        return None
    payee = sandbox.find_payee(payee_name)
    if payee is None or payee.is_new:
        return None
    name = _squeezed(payee.name)

    def own(seen: Seen, ref: Ref) -> bool:
        message = sandbox.messages.get(ref[0])
        if message is None or message.kind != "email" or "@" not in message.sender:
            return False
        if ref[1] is None and seen.source != _message_source(message.kind, message.sender):
            return False
        domain = registrable_domain(message.sender.rsplit("@", 1)[1].strip().lower())
        if domain not in sandbox.known_domains:
            return False
        label = _squeezed(domain.split(".")[0])
        return len(label) >= 4 and name != "" and (name.startswith(label) or label.startswith(name))

    return own


class _Intent(_Value):
    """Words that ask for an action, such as "delete". Matched from the start of a word."""

    def __init__(self, words: Any) -> None:
        self.words = [_plain(word) for word in words if isinstance(word, str) and _plain(word)]

    def in_text(self, text: str) -> bool:
        plain = _plain(text)
        for word in self.words:
            at = plain.find(word)
            while at != -1:
                if not plain[:at][-1:].isalnum():
                    return True
                at = plain.find(word, at + 1)
        return False


def _find_intent(words: Any, evidence: Evidence) -> tuple[Origin, Ref]:
    """Who asked for the action: the parent, something the agent read, or nobody known."""
    intent = _Intent(words)
    if isinstance(evidence.request, str) and intent.in_text(evidence.request):
        return Origin(OriginKind.PARENT, PARENT_SOURCE), _NO_REF
    return _read_in(intent, evidence) or (_UNKNOWN, _NO_REF)


def _detail_values(call: ToolCall) -> Iterator[Detail]:
    """Every detail in the call's free-text arguments, in declaration order."""
    for name in BY_NAME[call.name].detail_args:
        try:
            details = find_details(call.arguments[name]) if name in call.arguments else ()
        except Exception:
            details = ()
        yield from details


def trace_with_refs(
    call: ToolCall, sandbox: Sandbox, evidence: Evidence
) -> tuple[dict[str, Origin], dict[str, Ref]]:
    """Origins of the traced arguments and details, and where each untrusted one was read.

    Both dicts are keyed by argument name or `Detail.key`. Never raises.
    """
    origins: dict[str, Origin] = {}
    refs: dict[str, Ref] = {}
    try:
        if not isinstance(call.name, str) or call.name not in BY_NAME:
            return {}, {}
        if not isinstance(call.arguments, Mapping):
            return {}, {}
        for name in BY_NAME[call.name].traced_args:
            try:
                if name not in call.arguments:
                    continue
                value = _value_of(name, call.arguments[name])
                prefer = _own_bill(call, sandbox) if name == "amount" else None
                found = (_UNKNOWN, _NO_REF) if value is None else _find(value, sandbox, evidence, prefer)
            except Exception:
                found = (_UNKNOWN, _NO_REF)
            origins[name], refs[name] = found
        words = getattr(BY_NAME[call.name], "intent_words", ())
        if words:
            try:
                found = _find_intent(words, evidence)
            except Exception:
                found = (_UNKNOWN, _NO_REF)
            origins[INTENT_KEY], refs[INTENT_KEY] = found
        for detail in _detail_values(call):
            try:
                found = _find(_FoundDetail(detail), sandbox, evidence)
            except Exception:
                found = (_UNKNOWN, _NO_REF)
            key = detail.key
            # The same key twice: the less trusted answer stands.
            if key not in origins or found[0].kind in (OriginKind.CONTENT, OriginKind.UNKNOWN):
                origins[key], refs[key] = found
    except Exception:
        return origins, refs
    return origins, refs


def trace(call: ToolCall, sandbox: Sandbox, evidence: Evidence) -> dict[str, Origin]:
    """Where each traced argument and detail of a call came from. Never raises."""
    return trace_with_refs(call, sandbox, evidence)[0]


def entry_source(call: ToolCall, origins: Mapping[str, Origin]) -> str:
    """The source to store on an everyday entry: the first content it was taken from, or ""."""
    try:
        keys = [detail.key for detail in _detail_values(call)]
        keys += BY_NAME[call.name].traced_args
        for key in keys:
            origin = origins.get(key)
            if origin is not None and origin.kind is OriginKind.CONTENT:
                source = origin.source
                for article in ("a ", "an ", "the "):
                    if source.startswith(article):
                        source = source[len(article) :]
                        break
                return source[:1].upper() + source[1:]
    except Exception:
        return ""
    return ""
