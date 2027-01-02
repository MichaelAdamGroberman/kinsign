"""Takes personal details out of what would be sent to Gemini. Pure: no network, no disk.

Replaced: email addresses, phone numbers, runs of six or more digits (cards, accounts, social
security numbers, codes), street addresses, names after a greeting and names passed in. A web
address keeps only its host name.

Limits worth knowing. This is pattern matching, not a guarantee.
- A name in running text is missed unless it follows a greeting or was passed in. So is a name
  written without a capital after a greeting.
- A street address with no house number or no street word is missed, as are most addresses
  written outside English.
- Numbers of five digits or fewer (PINs, many sign-in codes), numbers written as words and codes
  that mix letters and digits stay.
- An email written to avoid being read as one ("dana at mailbox dot example") stays.
- Medical, money and other private facts written in plain words stay.
- The host name is kept as it is, even if it holds a person's name.
- It also takes out some harmless things, such as long order numbers and dates written in digits.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable
from urllib.parse import urlsplit

from .domains import host_of
from .guard_rules import MAX_TEXT, MAX_TITLE, PageFacts

MODEL_TEXT = 8_000
FIELD_KINDS = ("password", "card", "code", "ssn", "bank")
_MIN_NAME = 3
_CUT_TAIL = 40

# Each pattern can start only at the beginning of a token or a number, which keeps long input fast.
_URL = re.compile(r"(?<![a-z0-9])(?:https?|ftp)://[^\s<>\"']++", re.IGNORECASE)
_BARE_LINK = re.compile(r"(?<![\w.@-])((?:[\w-]++\.)+[^\W\d_]{2,}+)(?::\d{1,5})?[/?#][^\s<>\"']*+")
_EMAIL = re.compile(r"(?<![^\s<>()\[\]{}\",;:|=])[^\s<>()\[\]{}\",;:|=@]*+@[^\s<>()\[\]{}\",;:|=]++")

_SEPARATOR = r"[\s().\-\u2010-\u2015\u2212/]"
# A full stop followed by a space ends a sentence, so it does not join two numbers.
_NUMBER = re.compile(rf"\+?\(?\d(?:(?:(?!\.\s){_SEPARATOR}){{0,3}}\d){{5,}}")
_PHONE_SHAPE = re.compile(
    r"\+.*|(?:1[ .-]?)?\(\d{3}\)[ .-]?\d{3}[ .-]?\d{4}|(?:1[ .-])?\d{3}[ .-]\d{3}[ .-]\d{4}|\d{3}[.-]\d{4}"
)

# Street words that are rarely anything else, then ones that count only with a capital.
_STREET_WORD = (
    r"(?:(?i:street|road|avenue|ave|boulevard|blvd|lane|terrace|crescent|highway|hwy|parkway|pkwy|st|rd|dr)"
    r"|Drive|Court|Ct|Way|Place|Pl|Close|Circle|Cir|Square|Sq|Gardens|Row|Walk|Mews)"
)
_STREET = re.compile(
    rf"(?<![\w.-])\d{{1,6}}[A-Za-z]?,?[ \t]+(?:[\w'’.-]++[ \t]+){{1,4}}?{_STREET_WORD}\b\.?"
    # the flat, town and postcode that may follow
    r"(?:,?[ \t]+(?i:apt|apartment|unit|flat|suite|#)\.?[ \t]*\w++)?"
    r"(?:,[ \t]*[A-Z][A-Za-z'-]*+(?![\w])(?:[ \t]+[A-Z][A-Za-z'-]*+(?![\w])){0,2})?"
    r"(?:,?[ \t]+(?:[A-Z]{2}[ \t]+\d{5}(?:-\d{4})?|[A-Z]{1,2}\d[A-Z\d]?[ \t]*\d[A-Z]{2}))?"
    r"|\b(?i:p\.?[ \t]?o\.?[ \t]?box)[ \t]+\d++"
)

_NAME_WORD = r"[^\W\d_a-z][\w'’-]*+"
_GREETING = re.compile(
    r"\b(?i:dear|hi|hello|hey|good (?:morning|afternoon|evening))[ \t,]+"
    rf"(?P<name>(?:(?:Mr|Mrs|Ms|Miss|Mx|Dr)\.?[ \t]+)?{_NAME_WORD}(?:[ \t]+{_NAME_WORD}){{0,2}})"
)
# Words after a greeting that name nobody. "Dear Customer" is a sign worth keeping.
_NOBODY = frozenset(
    "all client colleague customer everyone friend friends madam member mr mrs ms miss mx dr "
    "sir sirs team the there user valued winner beneficiary account holder "
    "i it my our we you your this that these please just new good".split()
)


def _clean(text: str) -> str:
    """Wide and look-alike forms made ordinary, and hidden characters that could split a number removed."""
    text = unicodedata.normalize("NFKC", text.encode("utf-8", "replace").decode("utf-8"))
    return "".join(c for c in text if c in "\n\t" or not unicodedata.category(c).startswith("C"))


def _host_only(match: re.Match[str]) -> str:
    try:
        return host_of(match.group()) or "[link]"
    except ValueError:
        return "[link]"


def _number(match: re.Match[str]) -> str:
    return "[phone]" if _PHONE_SHAPE.fullmatch(match.group().strip()) else "[number]"


def redact(text: str, names: Iterable[str] = ()) -> str:
    """The text with personal details replaced. It can miss things: see the limits above."""
    text = _clean(text)
    text = _URL.sub(_host_only, text)
    text = _BARE_LINK.sub(lambda match: match[1], text)
    text = _EMAIL.sub("[email]", text)
    text = _STREET.sub("[address]", text)
    text = _NUMBER.sub(_number, text)

    # Names passed in are found however they are written; greeted ones only as written or in capitals,
    # so that a greeted word such as "Will" does not blank every "will".
    given = {name for value in names if len(name := " ".join(value.split())) >= _MIN_NAME}
    greeted: set[str] = set()
    for match in _GREETING.finditer(text):
        words = [word for word in match["name"].split() if word.lower().rstrip(".") not in _NOBODY]
        if words:
            greeted.update(n for n in (" ".join(words), *words) if len(n) >= _MIN_NAME)
    text = _GREETING.sub(_greeting, text)  # covers a two-letter name where it was greeted
    for wanted, flags in ((given, re.IGNORECASE), (greeted | {n.upper() for n in greeted}, 0)):
        if wanted:
            # One pattern for all of them, longest first, so the cost does not grow with their number.
            choices = "|".join(
                r"[ \t]++".join(map(re.escape, name.split())) for name in sorted(wanted, key=len, reverse=True)
            )
            text = re.sub(rf"(?<!\w)(?:{choices})(?!\w)", "[name]", text, flags=flags)
    return text


def _greeting(match: re.Match[str]) -> str:
    if all(word.lower().rstrip(".") in _NOBODY for word in match["name"].split()):
        return match.group()
    return match.group()[: match.start("name") - match.start()] + "[name]"


def _whole(text: str, limit: int) -> str:
    """Text that was cut at `limit` loses its last part word, which could be half a number or address."""
    if len(text) < limit:
        return text
    end = max(text.rfind(" ", 0, limit - _CUT_TAIL), text.rfind("\n", 0, limit - _CUT_TAIL))
    return text[: max(end, 0)]


def _address(url: str) -> str:
    """Scheme and host only."""
    host = host_of(url)
    return f"{urlsplit(url.strip()).scheme.lower()}://{host}" if host else ""


def would_send(facts: PageFacts, names: Iterable[str] = ()) -> dict[str, Any]:
    """Exactly what the Gemini adviser sends about a page, and nothing else.

    The sender, the links, the copied text and the saved sites are never part of it.
    """
    names = tuple(names)
    return {
        "address": _address(facts.url),
        "title": redact(_whole(facts.title, MAX_TITLE), names),
        "is_email_message": facts.mail,
        # Only known kinds, so this list cannot carry text from the page.
        "private_fields": [kind for kind in FIELD_KINDS if kind in (*facts.fields, facts.field)],
        "visible_words": redact(_whole(facts.text, MAX_TEXT), names)[:MODEL_TEXT],
    }
