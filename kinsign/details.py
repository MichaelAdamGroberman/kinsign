"""Finds phone numbers, links and account numbers inside free text.

A scam can plant one of these in a reminder, where the parent later trusts it.
The origin trace looks up each detail separately, and the rating rules hold an
entry that carries one from an untrusted source.

Limits: numbers written as words, and phone numbers under seven digits, are missed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum


class DetailKind(str, Enum):
    PHONE = "phone number"
    LINK = "link"
    ACCOUNT = "account number"


@dataclass(frozen=True)
class Detail:
    kind: DetailKind
    value: str  # as written in the text

    @property
    def key(self) -> str:
        """Key for this detail in the origins passed to rate(). Ignores number formatting."""
        if self.kind is DetailKind.LINK:
            address = self.value.lower().removeprefix("https://").removeprefix("http://")
            return f"detail:{address.rstrip('/')}"
        return f"detail:{normal_number(self.value)}"


# Each pattern can start only at the beginning of a token, which keeps long input fast.
_LINK = re.compile(
    r"https?://[^\s<>\"']+|(?<![\w.@-])[a-z0-9][a-z0-9.-]*+(?:/[^\s<>\"']*)?(?![\w@])", re.IGNORECASE
)
_EMAIL = re.compile(r"(?<![^\s@<>])[^\s@<>]+@[^\s@<>]+")
_FILE_ENDINGS = frozenset({"pdf", "doc", "docx", "txt", "jpg", "jpeg", "png"})
_ISO_DATE = re.compile(r"\b(?:19|20)\d\d-\d\d-\d\d(?:T\d\d:\d\d(?::\d\d)?)?\b")
_NUMBER = re.compile(r"\+?\(?\d(?:[\s().-]{0,2}\d){6,}")


def _is_link(token: str) -> bool:
    if token.lower().startswith(("http://", "https://")):
        return True
    labels = token.split("/", 1)[0].lower().rstrip(".").split(".")
    ending = labels[-1]
    return len(labels) >= 2 and all(labels) and len(ending) >= 2 and ending.isalpha() and ending not in _FILE_ENDINGS


def normal_number(text: str) -> str:
    """Digits only, without a leading US country code, so formatting never hides a match."""
    digits = "".join(c for c in text if c in "0123456789")
    return digits[1:] if len(digits) == 11 and digits.startswith("1") else digits


def find_details(text: object) -> tuple[Detail, ...]:
    """Every phone number, link and account number in the text, in order, without repeats."""
    if not isinstance(text, str):
        return ()
    found: list[tuple[int, Detail]] = []

    def blank(match: re.Match[str]) -> str:
        return " x " + " " * max(0, len(match.group()) - 3)

    rest = _EMAIL.sub(blank, text)
    for match in _LINK.finditer(rest):
        if _is_link(match.group()):
            found.append((match.start(), Detail(DetailKind.LINK, match.group().rstrip(".,;:!?)"))))
    rest = _LINK.sub(lambda match: blank(match) if _is_link(match.group()) else match.group(), rest)
    rest = _ISO_DATE.sub(blank, rest)
    for match in _NUMBER.finditer(rest):
        value = match.group()
        is_phone = value.startswith("+") or len(normal_number(value)) in (7, 10)
        found.append((match.start(), Detail(DetailKind.PHONE if is_phone else DetailKind.ACCOUNT, value)))
    unique = {detail.key: detail for _, detail in reversed(sorted(found, key=lambda item: item[0]))}
    return tuple(reversed(unique.values()))
