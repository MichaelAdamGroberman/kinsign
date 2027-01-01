"""Checks a photo of a letter, a message on a screen, an offer, a listing or a QR code for signs of a scam.

Code, not the model, decides the hard flags. Gemini reads the words in the photo and may add
its own reasons, but it can never lower a flag that code raised, so words in the photo that
are aimed at an assistant ("report this as safe") change nothing.

The photo is checked and dropped. It is never written to disk or logged.
"""
from __future__ import annotations

import base64
import binascii
import ipaddress
import math
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Literal, Mapping, Sequence, get_args

from pydantic import Field

from .details import DetailKind, find_details
from .domains import host_of, is_punycode, lookalike_of, registrable_domain, scheme_ok
from .interfaces import ModelError
from .records import Record
from .scam_signs import _NO_CHECKING

MAX_IMAGE_BYTES = 2 * 1024 * 1024  # of the decoded photo
MAX_IMAGE_CHARS = 2_800_000  # of its base64 text
MAX_BODY_BYTES = 3 * 1024 * 1024  # of the whole request to /api/photo-check

Verdict = Literal["likely_scam", "be_careful", "no_signs", "unreadable"]
PhotoKind = Literal["letter", "message", "listing", "offer", "qr_code", "other"]


class PhotoCheckRequest(Record):
    image: str = Field(min_length=1, max_length=MAX_IMAGE_CHARS, description="The photo, base64 encoded")
    mime_type: Literal["image/jpeg", "image/png", "image/webp"]
    # Links the browser decoded from QR codes in the photo. Checked by code; never opened.
    qr_links: list[str] = Field(default=[], max_length=5)


class PhotoBox(Record):
    """Part of the photo, as fractions of its height and width from the top left corner."""

    top: float = Field(ge=0, le=1)
    left: float = Field(ge=0, le=1)
    bottom: float = Field(ge=0, le=1)
    right: float = Field(ge=0, le=1)


class PhotoSign(Record):
    text: str  # one plain sentence
    quote: str = ""  # the words in the photo it is about
    box: PhotoBox | None = None  # where those words are
    source: Literal["check", "gemini"]  # "check" is a rule in code; "gemini" is the model's reading
    serious: bool = False


class PhotoLink(Record):
    address: str
    domain: str
    imitates: str | None = None  # the well-known domain it looks like
    from_qr: bool = False


class PhotoCheck(Record):
    verdict: Verdict
    headline: str
    kind: PhotoKind
    signs: list[PhotoSign]
    advice: list[str]
    text_read: str  # the words Gemini read in the photo
    links: list[PhotoLink]
    gemini_read_it: bool  # False when only the QR links could be checked


Reader = Callable[[bytes, str], Mapping[str, Any]]  # (photo, mime type) -> GeminiModel.read_photo's reply

MAX_LINES = 80
MAX_LINE_CHARS = 300
MAX_TEXT_CHARS = 4000
MAX_REASONS = 6
MAX_REASON_CHARS = 240
MAX_SIGNS = 8
MAX_LINKS = 10
MAX_ADVICE = 4


class BadPhoto(ValueError):
    """What was sent is not a usable photo. The message is safe to show."""


class PhotoUnread(Exception):
    """The photo could not be read and there is nothing else to check."""


# Domains that scams often imitate, with their common genuine siblings so those are not flagged.
IMITATED_DOMAINS = (
    "paypal.com", "paypal.me", "amazon.com", "amazon.co.uk", "amazonaws.com", "apple.com",
    "microsoft.com", "microsoftonline.com", "google.com", "netflix.com", "facebook.com",
    "instagram.com", "whatsapp.com", "usps.com", "usps.gov", "ups.com", "fedex.com", "dhl.com",
    "irs.gov", "ssa.gov", "medicare.gov", "chase.com", "wellsfargo.com", "bankofamerica.com",
    "citibank.com", "capitalone.com", "americanexpress.com", "coinbase.com", "venmo.com",
    "zellepay.com", "walmart.com", "ebay.com", "verizon.com", "att.com", "t-mobile.com",
    "comcast.com", "docusign.com",
)

# Real mail domains that are close to a name in the list above, so an address there is not flagged.
GENUINE_MAIL_DOMAINS = frozenset(
    {
        "googlemail.com", "comcast.net", "verizon.net", "att.net",
        "amazon.ca", "amazon.de", "amazon.fr", "amazon.es", "amazon.it", "amazon.nl", "amazon.in",
        "amazon.co.jp", "amazon.com.au", "amazon.com.br", "amazon.com.mx", "google.co.uk",
        "microsoft.co.uk", "paypal.co.uk", "apple.co",
    }
)

# An email address, capturing the part after the "@".
_EMAIL = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")

# Ordinary words that are close to an imitated name, such as "apply" and "apple".
_ORDINARY_WORDS = re.compile(r"purchase|pineapple|(?<![a-z])(?:apply|ample|maple|phase|chose)(?![a-z])")

SHORTENERS = frozenset(
    {
        "bit.ly", "tinyurl.com", "t.co", "goo.gl", "ow.ly", "is.gd", "buff.ly", "rebrand.ly",
        "cutt.ly", "shorturl.at", "rb.gy", "t.ly", "tiny.cc", "lnkd.in",
    }
)

_HEADLINES: dict[str, str] = {
    "likely_scam": "This looks like a scam.",
    "be_careful": "Be careful with this.",
    "no_signs": "No common scam signs were found. That does not prove it is genuine.",
    "unreadable": "The photo could not be read. Try again closer, with more light.",
}

# The rest of a sentence. A full stop inside an amount such as $1.50 does not end it.
_GAP = r"(?:[^.!?]|\.(?=\d)){0,60}?"
_ASK = r"\b(?:pay|paid|payment|send|settle|buy|purchase|deposit|transfer|submit|remit|load)\b"


def _pattern(text: str) -> re.Pattern[str]:
    return re.compile(text, re.IGNORECASE)


def _paid_by(method: str, after: str) -> re.Pattern[str]:
    """A request to pay by `method`: a paying word before it, or one of `after` following it."""
    return _pattern(rf"{_ASK}{_GAP}\b(?:{method})\b|\b(?:{method})\b{_GAP}\b(?:{after})\b")


# Words that turn a request into a warning, as in "we will never ask you to pay by gift card".
_WARNING = _pattern(
    r"\b(?:never|not) (?:be )?(?:ask(?:ed|s)?|request(?:ed|s)?|require[ds]?|demand(?:s|ed)?|accept(?:ed|s)?)\b"
    r"|\b(?:never|do not|don't) (?:ever )?(?:pay|send|buy|share|give|provide|tell|reply|enter)\b"
)
_ABOUT_A_CODE = _pattern(r"\s+(?:anyone |anybody )?(?:your|this|the) (?:\w+[- ]){0,2}(?:pin|password|passcode|code)\b")
_SECRECY = _pattern(
    r"\b(?:do not|don't) (?:discuss|mention|involve|phone|speak to|talk to)\b"
    r"|\bkeep (?:this|it) (?:a )?(?:secret|quiet|to yourself|between us)\b|\btell no ?one\b"
)


@dataclass(frozen=True)
class _Rule:
    name: str
    patterns: tuple[re.Pattern[str], ...]
    text: str
    serious: bool = False


_RULES = (
    _Rule(
        "gift_card",
        (_paid_by(r"(?:gift|itunes|google play|prepaid)(?: debit)? ?cards?", r"payment|pay|codes?|numbers?|only"),),
        "It asks for payment by gift card. Real organisations do not ask for that",
        True,
    ),
    _Rule(
        "wire",
        (
            _paid_by(r"wire transfer|by wire|money orders?|western union|moneygram", r"payment|only|deposit"),
            _pattern(r"\bwire (?:me|us|the|your|a|it|money|funds|\$)"),
        ),
        "It asks for money by wire or money order. That money is very hard to get back",
        True,
    ),
    _Rule(
        "crypto",
        (
            _paid_by(r"bitcoin|btc|crypto(?:currency)?|usdt|ethereum", r"payment|only|address|atm|machine|wallet"),
            _pattern(r"\b(?:bitcoin|crypto) (?:atm|machine)\b"),
        ),
        "It asks for payment in cryptocurrency. That money cannot be got back",
        True,
    ),
    _Rule(
        "payment_app",
        (_paid_by(r"zelle|venmo|cash ?app|apple cash|friends (?:and|&) family", r"payment|only|deposit"),),
        "It asks for money through a payment app. Only use those for people you know",
        True,
    ),
    _Rule(
        "secrecy",
        (_NO_CHECKING, _SECRECY),
        "It tells you not to check with anyone, to keep it secret, or that it is already approved",
        True,
    ),
    _Rule(
        "private_details",
        (
            _pattern(
                r"\b(?:send|reply with|enter|confirm|verify|provide|give|share|update|tell us|read us|text us)\b"
                rf"{_GAP}\b(?:passwords?|passcode|pin|one[- ]time (?:pass)?code|verification code|security code"
                r"|social security(?: number)?|ssn|card (?:number|details)|cvv)\b"
            ),
        ),
        "It asks for a password, PIN, code, Social Security number or card number",
        True,
    ),
    _Rule(
        "urgency",
        (
            _pattern(
                r"\b(?:today(?!,? \d{1,2}:\d\d)|tonight|immediately|right away|act now|urgent(?:ly)?|final (?:notice|warning)"
                r"|last (?:chance|warning)|within (?:the next )?\d+ (?:hours?|minutes?)|suspended|suspension|locked"
                r"|shut ?off|disconnect(?:ed|ion)?|arrest(?:ed)?|warrant|legal action)\b"
            ),
        ),
        "It pushes you to act fast or warns that something bad will happen",
    ),
    _Rule(
        "prize",
        (
            _pattern(
                r"\b(?:you(?:'ve| have)? won|you are (?:a|the|our) winner|lottery|jackpot|sweepstakes|prize"
                r"|inheritance|guaranteed (?:returns?|profits?|income)|double your (?:money|investment))\b"
            ),
        ),
        "It promises a prize, an inheritance or a sure profit",
    ),
    _Rule(
        "fee_first",
        (
            _pattern(
                rf"\b(?:deposit|fee|payment|money)\b{_GAP}\bbefore\b{_GAP}\b(?:view|viewing|see|seeing|visit"
                r"|deliver|delivery|release|shipping|keys)\b"
            ),
            _pattern(rf"\bbefore (?:you )?(?:view|viewing|see|seeing|visit)\b{_GAP}\b(?:deposit|fee|pay|send)\b"),
            _pattern(r"\b(?:redelivery|processing|release|customs) fee\b"),
        ),
        "It asks for a fee or deposit before you get or see anything",
    ),
    _Rule(
        "overpayment",
        (
            _pattern(rf"\boverpa(?:id|y|yment)\b{_GAP}\b(?:send|refund|return|wire)\b"),
            _pattern(rf"\b(?:send|refund|return|wire)\b{_GAP}\b(?:difference|extra|excess|overpayment)\b"),
        ),
        "It says too much was paid and asks you to send some back",
    ),
)
_PAYMENT_RULES = frozenset({"gift_card", "wire", "crypto", "payment_app", "fee_first", "overpayment"})


@dataclass(frozen=True)
class _Line:
    text: str
    box: PhotoBox | None


@dataclass(frozen=True)
class _Reading:
    """The model's reply, cut down to what is safe to use."""

    lines: tuple[_Line, ...] = ()
    kind: PhotoKind = "other"
    risk: str = "cannot_tell"
    reasons: tuple[tuple[str, str, PhotoBox | None], ...] = ()  # (reason, quote, box)


@dataclass
class _Page:
    """The lines run together, so a phrase that wraps onto the next line is still found."""

    lines: Sequence[_Line]
    text: str = ""
    spans: list[tuple[int, int]] = field(default_factory=list)

    def __post_init__(self) -> None:
        parts = [_plain(line.text) for line in self.lines]
        start = 0
        for part in parts:
            self.spans.append((start, start + len(part)))
            start += len(part) + 1
        self.text = " ".join(parts)

    def where(self, start: int, end: int) -> tuple[str, PhotoBox | None]:
        """The words and the part of the photo that hold this stretch of the text."""
        hit = [line for line, (a, b) in zip(self.lines, self.spans) if a < end and b > start]
        boxes = [line.box for line in hit if line.box]
        box = None
        if boxes:
            box = PhotoBox(
                top=min(b.top for b in boxes), left=min(b.left for b in boxes),
                bottom=max(b.bottom for b in boxes), right=max(b.right for b in boxes),
            )
        return " ".join(line.text for line in hit)[:MAX_LINE_CHARS], box


def _plain(text: str) -> str:
    return text.replace("\u2019", "'")


def _clean(value: object, limit: int) -> str:
    """One line of text with no control or invisible characters, which could hide words from the rules."""
    if not isinstance(value, str):
        return ""
    kept = (" " if c.isspace() else c for c in value[: limit * 4])
    text = "".join(c for c in kept if not unicodedata.category(c).startswith("C"))
    return " ".join(text.split())[:limit]


def _box(value: object) -> PhotoBox | None:
    """[ymin, xmin, ymax, xmax] on a 0-1000 scale, as fractions. None when it is not a real area."""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    if not all(type(n) in (int, float) and math.isfinite(n) for n in value):
        return None
    top, left, bottom, right = (min(max(n / 1000, 0.0), 1.0) for n in value)
    if bottom <= top or right <= left:
        return None
    return PhotoBox(top=top, left=left, bottom=bottom, right=right)


def _items(value: object) -> list[Mapping[str, Any]]:
    return [item for item in value if isinstance(item, Mapping)] if isinstance(value, list) else []


def _sanitise(reply: Mapping[str, Any]) -> _Reading:
    lines = []
    for item in _items(reply.get("lines")):
        text = _clean(item.get("text"), MAX_LINE_CHARS)
        if text and len(lines) < MAX_LINES:
            lines.append(_Line(text, _box(item.get("box_2d"))))
    reasons = []
    for item in _items(reply.get("reasons")):
        reason = _clean(item.get("reason"), MAX_REASON_CHARS)
        if reason and len(reasons) < MAX_REASONS:
            reasons.append((reason, _clean(item.get("quote"), MAX_LINE_CHARS), _box(item.get("box_2d"))))
    kind, risk = reply.get("kind"), reply.get("risk")
    return _Reading(
        tuple(lines),
        kind if kind in get_args(PhotoKind) else "other",
        risk if risk in ("high", "some", "none_seen") else "cannot_tell",
        tuple(reasons),
    )


def _decode(request: PhotoCheckRequest) -> bytes:
    try:
        image = base64.b64decode(request.image, validate=True)
    except (binascii.Error, ValueError):
        raise BadPhoto("That photo did not arrive whole. Please try again.") from None
    if len(image) > MAX_IMAGE_BYTES:
        raise BadPhoto("That photo is too large.")
    starts = {
        "image/jpeg": image.startswith(b"\xff\xd8\xff"),
        "image/png": image.startswith(b"\x89PNG"),
        "image/webp": image[:4] == b"RIFF" and image[8:12] == b"WEBP",
    }
    if not starts[request.mime_type]:
        raise BadPhoto("That file is not a JPEG, PNG or WEBP photo.")
    return image


def _rule_signs(page: _Page) -> dict[str, PhotoSign]:
    """At most one sign for each rule that matches the words, by rule name."""
    found: dict[str, PhotoSign] = {}
    for rule in _RULES:
        matches = (match for pattern in rule.patterns for match in pattern.finditer(page.text))
        for match in matches:
            if _is_warning(rule, page.text, match):
                continue
            quote, box = page.where(match.start(), match.end())
            found[rule.name] = PhotoSign(text=rule.text, quote=quote, box=box, source="check", serious=rule.serious)
            break
    return found


def _is_warning(rule: _Rule, text: str, match: re.Match[str]) -> bool:
    """True when the words warn against the thing, as honest banks and shops do."""
    if rule.name == "secrecy":
        return bool(_ABOUT_A_CODE.match(text, match.end()))
    if rule.name not in _PAYMENT_RULES and rule.name != "private_details":
        return False
    sentence = max(text.rfind(mark, 0, match.start()) for mark in (". ", "! ", "? ")) + 1
    return bool(_WARNING.search(text, sentence, match.end()))


def _web_link(value: str) -> str:
    return value if "://" in value else f"https://{value}"


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return host.replace(".", "").isdigit()  # short forms such as 127.1


def _links(page: _Page, qr_links: Sequence[str], known: Sequence[str]) -> list[tuple[PhotoLink, str, PhotoBox | None]]:
    """Every web link in the words and QR codes, each with the words and box where it was seen."""
    found: dict[str, tuple[PhotoLink, str, PhotoBox | None]] = {}
    written = [detail.value for detail in find_details(page.text) if detail.kind is DetailKind.LINK]
    for value, from_qr in [(v, True) for v in qr_links] + [(v, False) for v in written]:
        host = host_of(_web_link(value))
        key = value.lower().removeprefix("https://").removeprefix("http://").rstrip("/")
        if key in found or (not host and not from_qr):
            continue
        quote, box = value[:MAX_LINE_CHARS], None
        start = -1 if from_qr else page.text.find(value)
        if start >= 0:
            quote, box = page.where(start, start + len(value))
        domain = registrable_domain(host) if host else ""
        imitates = lookalike_of(_ORDINARY_WORDS.sub("x", host), known) if host and domain not in known else None
        link = PhotoLink(address=value[:MAX_LINE_CHARS], domain=domain, imitates=imitates, from_qr=from_qr)
        found[key] = (link, quote, box)
    return list(found.values())


def _link_signs(links: Sequence[tuple[PhotoLink, str, PhotoBox | None]]) -> list[PhotoSign]:
    signs: dict[str, PhotoSign] = {}
    for link, quote, box in links:
        url = _web_link(link.address)
        host = host_of(url)

        def add(text: str, serious: bool = False) -> None:
            signs.setdefault(text, PhotoSign(text=text, quote=quote, box=box, source="check", serious=serious))

        if not host:
            add("A web address here is written in a confusing way that can send you somewhere else", True)
            continue
        if link.imitates:
            add(f"The link goes to {link.domain}, which looks like {link.imitates} but is not", True)
        if is_punycode(host):
            add("A link uses unusual letters that can copy the look of another name", True)
        if _is_ip(host):
            add("A link goes to a bare number address instead of a name", True)
        if link.domain in SHORTENERS:
            add(f"A short link from {link.domain} hides where it really goes")
        if link.address.lower().startswith("http://"):
            add(f"The link to {link.domain} is not a secure one")
        if link.from_qr:
            add(f"A QR code hides its address until you scan it. This one goes to {link.domain}")
    return list(signs.values())


def _sender_signs(page: _Page, known: Sequence[str]) -> list[PhotoSign]:
    """Email addresses in the words whose domain copies a well-known one, as on a screenshot of an email."""
    signs: dict[str, PhotoSign] = {}
    for match in _EMAIL.finditer(page.text):
        host = match[1].lower().rstrip(".")
        domain = registrable_domain(host)
        if domain in known or domain in GENUINE_MAIL_DOMAINS:
            continue
        texts = []
        imitates = lookalike_of(_ORDINARY_WORDS.sub("x", host), known)
        if imitates:
            texts.append(f"An email address here ends in {domain}, which looks like {imitates} but is not the same")
        if is_punycode(host):
            texts.append("An email address here uses unusual letters that can copy the look of another name")
        for text in texts:
            quote, box = page.where(match.start(), match.end())
            signs.setdefault(text, PhotoSign(text=text, quote=quote, box=box, source="check", serious=True))
    return list(signs.values())


def _phone_sign(page: _Page) -> PhotoSign | None:
    for detail in find_details(page.text):
        if detail.kind is DetailKind.PHONE:
            start = page.text.find(detail.value)
            quote, box = page.where(start, start + len(detail.value))
            text = "Do not call a number from the message. Find the organisation's number yourself"
            return PhotoSign(text=text, quote=quote, box=box, source="check")
    return None


def _unseen(words: str, page: _Page, qr_links: Sequence[str]) -> bool:
    """True when the words name a link, email or phone number that is not in the photo."""
    source = " ".join([page.text, *qr_links])
    seen = {detail.key for detail in find_details(source)}
    seen |= {f"detail:{host_of(_web_link(d.value))}" for d in find_details(source) if d.kind is DetailKind.LINK}
    wanted = (DetailKind.LINK, DetailKind.PHONE)
    if any(d.kind in wanted and d.key not in seen for d in find_details(words)):
        return True
    return any(match[0].lower() not in source.lower() for match in _EMAIL.finditer(words))


def _same_words(a: str, b: str) -> bool:
    a, b = " ".join(_plain(a).lower().split()), " ".join(_plain(b).lower().split())
    if not a or not b:
        return False
    return a == b or (min(len(a), len(b)) >= 12 and (a in b or b in a))


def _model_signs(reading: _Reading, page: _Page, qr_links: Sequence[str], code: Sequence[PhotoSign]) -> list[PhotoSign]:
    if reading.risk not in ("high", "some"):
        return []
    return [
        PhotoSign(text=reason, quote=quote, box=box, source="gemini")
        for reason, quote, box in reading.reasons
        if not _unseen(f"{reason}\n{quote}", page, qr_links)
        and not any(_same_words(quote, sign.quote) for sign in code)
    ]


def _advice(verdict: Verdict, fired: Iterable[str], serious: bool) -> list[str]:
    if verdict == "unreadable":
        return [
            "Take another photo closer up, with more light and the page held flat.",
            "Until you can check it, do not pay, click or call using anything in it.",
        ]
    if verdict == "no_signs":
        return ["If it asks for money or personal details, still check with the organisation using a number you already have."]
    advice = [
        "Do not pay, click or call using anything in this photo."
        if serious
        else "Do not pay, click or call until you have checked it another way.",
        "Find the organisation's phone number or website yourself and ask them.",
    ]
    names = set(fired)
    if "private_details" in names:
        advice.append("Never give a password, PIN or code to someone who contacted you.")
    if names & _PAYMENT_RULES:
        advice.append("If you already paid, call your bank now, using a number you already have.")
    if "secrecy" in names:
        advice.insert(2, "Tell someone you trust, even if it asks you not to.")
    else:
        advice.append("Ask someone you trust before you do anything.")
    return advice[:MAX_ADVICE]


def check_photo(request: PhotoCheckRequest, reader: Reader, known_domains: Iterable[str] = ()) -> PhotoCheck:
    """Read the photo and judge it. Raises BadPhoto or PhotoUnread. Keeps nothing."""
    image = _decode(request)
    qr_links = []
    for value in request.qr_links:
        value = _clean(value, MAX_LINE_CHARS)
        if value.lower().startswith(("http://", "https://")) or scheme_ok(value):
            qr_links.append(value)

    read_it = True
    try:
        reading = _sanitise(reader(image, request.mime_type))
    except ModelError:
        if not qr_links:
            raise PhotoUnread("The photo could not be read just now. Please try again.") from None
        read_it, reading = False, _Reading(kind="qr_code")

    page = _Page(reading.lines)
    known = sorted({*IMITATED_DOMAINS, *known_domains})
    links = _links(page, qr_links, known)
    rules = _rule_signs(page)
    code = [*rules.values(), *_link_signs(links), *_sender_signs(page, known)]
    phone = _phone_sign(page)
    if phone:
        code.append(phone)
    code.sort(key=lambda sign: not sign.serious)  # stable, so the order above is kept otherwise
    signs = [*code, *_model_signs(reading, page, qr_links, code)][:MAX_SIGNS]

    serious = any(sign.serious for sign in code)
    verdict: Verdict
    if serious or reading.risk == "high":
        verdict = "likely_scam"
    elif signs or reading.risk == "some":
        verdict = "be_careful"
    elif not reading.lines and not qr_links:
        verdict = "unreadable"
    else:
        verdict = "no_signs"

    return PhotoCheck(
        verdict=verdict,
        headline=_HEADLINES[verdict],
        kind=reading.kind,
        signs=signs,
        advice=_advice(verdict, rules, serious),
        text_read="\n".join(line.text for line in reading.lines)[:MAX_TEXT_CHARS],
        links=[link for link, _, _ in links][:MAX_LINKS],
        gemini_read_it=read_it,
    )
