"""Checks whether an email, text or voicemail is really from someone the person knows.

Code builds a short profile of each contact from the address book and past
messages, then compares a new message with it and returns plain flags. No
network and no model. A model's second opinion can only add a flag.

Limits worth knowing:
- An address on file can still be faked or taken over.
- An address the person has written to is learned, even if that was a reply to a
  scam. A learned address is still checked for imitating the address book, but it
  gets no "not on file" treatment for single requests.
- A name at the start of a message followed by a colon ("First Harbor Bank:")
  is not read as the sender saying who they are. Nor is a first name followed
  by another capital-letter word ("This is Dana Smith"), or words such as
  "Dana here".
- Only English wording is recognised. "Now" and "today" alone are not urgency.
- A new number is only read from wording about the sender's own phone, so
  "new phone number" or "dropped the phone" alone is missed.
- The number on file is rebuilt from its digits; ten digits are shown as a US number.
- Two honest people with near-identical addresses can look like an imitation.
- An ordinary single request from an address on file is not flagged.
- A text sender given as a name with no digits is treated as having no number.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import Enum
from typing import Iterable, Iterator, Mapping, Protocol

from .details import DetailKind, find_details, normal_number
from .domains import lookalike_of, registrable_domain

CHANNELS = ("email", "text", "voice")


class Severity(str, Enum):
    NOTE = "note"        # unusual, worth knowing
    WARNING = "warning"  # check with the person another way before acting
    DANGER = "danger"    # strong sign that someone is pretending to be a contact


SEVERITY_ORDER = (Severity.NOTE, Severity.WARNING, Severity.DANGER)  # lowest first


class ConnectorError(Exception):
    """A connector could not read its source. The message is plain words, safe to show,
    and never holds a password, a server's raw reply or message text."""


@dataclass(frozen=True)
class Communication:
    """One email, text or voicemail, in the same shape whatever it came from."""
    id: str                      # unique within one run, e.g. "imap:INBOX:412", "sms:17", "n03"
    channel: str                 # one of CHANNELS
    direction: str = "in"        # "in" = received by the person, "out" = sent by the person
    display_name: str = ""       # the OTHER party's name as shown ("Dana Park"); "" if none
    address: str = ""            # the OTHER party's email address or phone number, as written; "" if withheld
    reply_to: str = ""           # email Reply-To address; "" if absent or not email
    auth: Mapping[str, str] = field(default_factory=dict)  # lowercase: {"spf": "pass", "dkim": "fail"}; {} = unknown
    when: str = ""               # local date and time, no zone, "2026-12-30T14:05:00"; "" if unknown
    subject: str = ""            # email only
    body: str = ""               # the text, or the transcript of a voicemail. Untrusted data.
    source: str = ""             # "imap", "imessage", "android_sms", "voicemail", "demo"


@dataclass(frozen=True)
class KnownContact:
    """An entry from the person's own address book."""
    name: str
    emails: tuple[str, ...] = ()
    phones: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()  # other names they go by: "Dana", "Mum"


@dataclass(frozen=True)
class ContactProfile:
    """What is known about one contact: the addresses on file and how they usually get in touch."""
    name: str
    aliases: tuple[str, ...]
    emails: frozenset[str]       # normal_address() form
    phones: frozenset[str]       # normal_address() form
    on_file: bool                # True: from the address book. False: learned because the person wrote to them
    messages_in: int
    messages_out: int
    channels: frozenset[str]     # channels with at least one message to or from an address on file
    hours: frozenset[int]        # hours of the day (0-23) of incoming messages
    last_seen: str               # newest `when`, "" if none
    common: bool                 # commonly spoken with
    samples: tuple[str, ...]     # up to 5 newest incoming bodies, each cut to 500 characters


@dataclass(frozen=True)
class Flag:
    code: str                    # one of CODE_FLAGS or ADVICE_CODES; stable, screens and tests key on it
    severity: Severity
    reason: str                  # one plain sentence for the person, no trailing full stop
    contact: str = ""            # the contact this is about or who is being imitated; "" if none
    source: str = "code"         # "code" or "gemini"


CODE_FLAGS = (
    "name_not_on_file", "lookalike_address", "reply_to_differs", "auth_failed", "new_number_claim",
    "unusual_channel", "unusual_hour",
    "asks_for_money", "asks_for_codes", "asks_for_secrecy", "urgency", "own_callback_number",
)
ADVICE_CODES = ("does_not_sound_like_them",)


@dataclass(frozen=True)
class CheckResult:
    communication: Communication
    contact: str                 # the contact whose address ON FILE this came from; "" if the sender is not on file
    flags: tuple[Flag, ...]      # most severe first; () means nothing was found

    @property
    def severity(self) -> Severity | None:
        """The highest severity among the flags, None if there are none."""
        return max((flag.severity for flag in self.flags), key=SEVERITY_ORDER.index, default=None)


@dataclass(frozen=True)
class Advice:
    """Gemini's second opinion. It can add to a result and never takes anything away."""
    summary: str = ""            # at most 300 characters; "" when there is none
    flags: tuple[Flag, ...] = () # source="gemini", a code in ADVICE_CODES, severity NOTE or WARNING


class Connector(Protocol):
    """Reads one source, read-only, and yields what it finds. Raises ConnectorError in plain words."""
    name: str

    def read(self) -> Iterator[Communication]: ...


MAX_FLAGS = 8
_TEXT_LIMIT = 20_000
_INTRO_LIMIT = 300
_NAME_LIMIT = 200
_ADDRESS_LIMIT = 320
_SAMPLES = 5
_SAMPLE_LENGTH = 500
_MIN_ALIAS_LENGTH = 3

# Mail services where strangers share a domain with the person's contacts.
_SHARED_DOMAINS = frozenset({
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "msn.com", "yahoo.com",
    "ymail.com", "icloud.com", "me.com", "mac.com", "aol.com", "proton.me", "protonmail.com",
    "gmx.com", "mail.com", "comcast.net", "verizon.net", "att.net",
})

# Who the sender says they are. The phrase must start a sentence or follow a greeting,
# so "I think it's Dana" is not read as Dana writing.
_INTRO = re.compile(
    r"(?:(?:^|[.!?,:;\n–—-])[ \t]*(?:(?:hi|hey|hello|dear)(?: \w+){0,2}? )?"
    r"(?:it's|its|it is|this is|i'm|i am|my name is) (?:me,? )?"
    r"|\bcalling from )",
    re.IGNORECASE,
)
# Words that may stand between the introduction and the name: "the fraud team at", "Sam from".
_ROLE = re.compile(
    r"(?:(?:(?i:the|a) )?(?:[A-Za-z]+ ){0,3}?(?i:team|department|dept|desk|office|unit|service|services|support|security)"
    r" (?:at|from|of) |[A-Z][a-z]+ (?:at|from) )?(?:(?i:the) )?"
)
_AFTER_NAME = frozenset({"here", "calling", "from", "again", "speaking", "i"})

# Only the sender's own phone counts: a shop writing "your new phone has shipped" does not.
_NEW_NUMBER = re.compile(
    r"\bnew number\b|\bchanged my number\b|\bmy new phone\b|\bgot a new phone\b"
    r"|\b(?:dropped|lost|broke|broken) my (?:\w+ )?phone\b"
    r"|\bmy (?:old )?phone (?:(?:is|was|has|got|just|has been) )?(?:broke|broken|lost|dropped)\b",
    re.IGNORECASE,
)
_AMOUNT = r"(?:[$£€] ?\d|\b\d[\d,.]* ?(?:dollars|bucks|pounds|euros|usd)\b|\bmoney\b)"
_MONEY = re.compile(
    r"\bgift[ -]?cards?\b|\b(?:wire[ds]?|transfer(?:s|red|ring)?)\b|\b(?:crypto(?:currency)?|bitcoin)\b"
    r"|\b(?:payment|cash|money)[ -]apps?\b|\b(?:send|pay|lend)\b[^.!?\n]{0,40}?" + _AMOUNT,
    re.IGNORECASE,
)
_CODES = re.compile(
    r"\bone[- ]time (?:pass)?code\b|\bverification code\b|\bpasscode\b|\bpassword\b"
    r"|(?-i:\bPIN\b)|\b(?:your|my) pin\b|\bpin (?:number|code)\b"
    r"|\bthe code (?:that )?(?:we|i)(?: have| just)? sent\b",
    re.IGNORECASE,
)
# A sign-in text that hands you a code ("Your code is 482913. Never share it") is not a request for one.
_GIVES_A_CODE = re.compile(
    r"\b(?:code|pin|passcode|password)\b[^.!?\n]{0,40}?(?:\bis\b|:)\s*[A-Z]{0,3}-?\d{4,8}\b"
    r"|\b\d{4,8}\b[^.!?\n]{0,30}?\bis your\b",
    re.IGNORECASE,
)
_NOT_TO_SHARE = re.compile(r"\b(?:do not|don't|never|no one should)\b[^.!?\n]{0,40}", re.IGNORECASE)
_WANTS_A_CODE = re.compile(
    r"\b(?:send|tell|give|read|text|share|forward|reply with|provide|have|need)\b[^.!?\n]{0,40}?"
    r"\b(?:code|pin|passcode|password)\b",
    re.IGNORECASE,
)


def _asks_for_code(text: str) -> bool:
    if not _CODES.search(text):
        return False
    return not _GIVES_A_CODE.search(text) or bool(_WANTS_A_CODE.search(_NOT_TO_SHARE.sub(" ", text)))


# The first part is the same wording as the payment checks in scam_signs.py.
_SECRECY = re.compile(
    r"\b(?:do not|don't|no need to|not necessary to) (?:ask|call|contact|check|verify|tell)\b"
    r"|\bnot be available\b|\bunavailable (?:to|for|by)\b|\balready (?:been )?approved\b|\bapproved by phone\b"
    r"|\bkeep this (?:private|confidential|between us)\b"
    r"|\bdon't tell\b|\bbetween us\b|\bdon't call (?:the|my) old\b",
    re.IGNORECASE,
)
_URGENCY = re.compile(
    r"\bright away\b|\bimmediately\b|\burgent(?:ly)?\b|\btoday only\b|\bbefore it(?:'s| is) too late\b"
    r"|\bwithin (?:the next )?(?:\d{1,4}|an?|one|two|three|four|five|ten|thirty) ?(?:minutes?|mins?|hours?|hrs?)\b"
    r"|\baccount (?:will|may) be (?:permanently )?(?:closed|suspended)\b",
    re.IGNORECASE,
)


def _str(value: object) -> str:
    return value if isinstance(value, str) else ""


def _plain(text: str) -> str:
    return text.replace("\u2019", "'").replace("\u2018", "'")


def _time(when: object) -> datetime | None:
    """The date and time, or None. A date with no time of day does not count."""
    text = _str(when)
    if len(text) < 13 or text[10] not in "T ":
        return None
    try:
        return datetime.fromisoformat(text).replace(tzinfo=None)
    except ValueError:
        return None


def contact_key(name: str) -> str:
    """Lowercase, single spaces: names match without regard to case or spacing."""
    return " ".join(name.lower().split())


def normal_address(address: str) -> str:
    """An email address in lowercase, or a phone number as bare digits."""
    if "@" in address:
        return address.strip().lower()
    return normal_number(address)


def _address_of(item: Communication) -> str:
    return normal_address(_str(item.address)[:_ADDRESS_LIMIT])


def build_profiles(
    history: Iterable[Communication], contacts: Iterable[KnownContact] = ()
) -> dict[str, ContactProfile]:
    """One profile per contact, keyed by contact_key(name).

    Only the address book, and messages the person sent, can make an address known.
    Mail that arrives never does, so a fake in the history cannot vouch for itself.
    """
    book: dict[str, dict] = {}
    owner: dict[str, str] = {}  # address on file -> key in book

    def entry(name: str, on_file: bool) -> dict:
        return {"name": name, "aliases": [], "emails": set(), "phones": set(), "on_file": on_file}

    def add_address(key: str, address: str) -> None:
        if address and owner.setdefault(address, key) == key:
            book[key]["emails" if "@" in address else "phones"].add(address)

    for contact in contacts:
        addresses = [normal_address(_str(a)) for a in (*contact.emails, *contact.phones)]
        name = _str(contact.name).strip() or next((a for a in addresses if a), "")
        key = contact_key(name)
        if not key:
            continue
        book.setdefault(key, entry(name, True))
        book[key]["aliases"] += [a for a in contact.aliases if isinstance(a, str) and a not in book[key]["aliases"]]
        for address in addresses:
            add_address(key, address)

    items = [item for item in history if item.channel in CHANNELS]
    written_to = {_address_of(item) for item in items if item.direction == "out"} - set(owner) - {""}
    names: dict[str, Counter] = {address: Counter() for address in written_to}
    written: dict[str, str] = {}
    for item in items:
        address = _address_of(item)
        if address in names:
            written.setdefault(address, _str(item.address).strip()[:_ADDRESS_LIMIT])
            shown = " ".join(_str(item.display_name).split())[:_NAME_LIMIT]
            if shown:
                names[address][shown] += 1

    taken = set(book) | {contact_key(a) for value in book.values() for a in value["aliases"]}
    for address in sorted(written_to):
        name = names[address].most_common(1)[0][0] if names[address] else written[address]
        if contact_key(name) in taken:  # never merged into another contact by name alone
            name = written[address]
        key = contact_key(name)
        if not key or key in taken:
            continue
        taken.add(key)
        book[key] = entry(name, False)
        add_address(key, address)

    history_of: dict[str, list[Communication]] = {key: [] for key in book}
    for item in items:
        key = owner.get(_address_of(item))
        if key is not None and item.direction in ("in", "out"):
            history_of[key].append(item)

    profiles: dict[str, ContactProfile] = {}
    for key, value in book.items():
        seen = history_of[key]
        incoming = [item for item in seen if item.direction == "in"]
        dated = [(moment, item.when) for item in seen if (moment := _time(item.when))]
        newest_first = sorted(incoming, key=lambda item: _time(item.when) or datetime.min, reverse=True)
        out = len(seen) - len(incoming)
        profiles[key] = ContactProfile(
            name=value["name"],
            aliases=tuple(value["aliases"]),
            emails=frozenset(value["emails"]),
            phones=frozenset(value["phones"]),
            on_file=value["on_file"],
            messages_in=len(incoming),
            messages_out=out,
            channels=frozenset(item.channel for item in seen),
            hours=frozenset(moment.hour for item in incoming if (moment := _time(item.when))),
            last_seen=max(dated)[1] if dated else "",
            common=len(seen) >= 5 and out >= 1,
            samples=tuple(
                item.body[:_SAMPLE_LENGTH] for item in newest_first if _str(item.body).strip()
            )[:_SAMPLES],
        )
    return profiles


def _claimed(display_name: str, body: str, profiles: Mapping[str, ContactProfile]) -> ContactProfile | None:
    """The contact the sender says they are, by the name shown or the opening words."""
    names: list[tuple[str, ContactProfile]] = []
    for profile in profiles.values():
        names.append((contact_key(profile.name), profile))
        names += [
            (contact_key(alias), profile) for alias in profile.aliases
            if len(contact_key(alias)) >= _MIN_ALIAS_LENGTH
        ]
    shown = contact_key(display_name)
    if shown:
        for name, profile in names:
            if name == shown:
                return profile

    names.sort(key=lambda pair: len(pair[0]), reverse=True)  # "Dana Park" before "Dana"
    head = re.sub(r"[ \t]+", " ", _plain(body[:_INTRO_LIMIT]))
    for intro in _INTRO.finditer(head):
        rest = head[intro.end():]
        role = _ROLE.match(rest)
        for start in {0, role.end() if role else 0}:
            text = rest[start:]
            for name, profile in names:
                if len(name) < _MIN_ALIAS_LENGTH or text[:len(name)].lower() != name:
                    continue
                after = text[len(name):]
                if after[:1].isalnum() or after[:1] in ("'", "_", "@"):
                    continue  # a longer word, or "Dana's"
                surname = re.match(r" ([A-Z][a-z]+)", after)
                if " " not in name and surname and surname.group(1).lower() not in _AFTER_NAME:
                    continue  # "Dana Smith" is someone else
                return profile
    return None


def _edit_distance(a: str, b: str) -> int:
    previous = list(range(len(b) + 1))
    for i, char_a in enumerate(a, start=1):
        current = [i]
        for j, char_b in enumerate(b, start=1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (char_a != char_b)))
        previous = current
    return previous[-1]


def _near(local: str, real: str) -> bool:
    """True when two different local parts are a letter or two apart."""
    allowed = 1 if len(real) < 8 else 2
    return local != real and abs(len(local) - len(real)) <= allowed and _edit_distance(local, real) <= allowed


def _related(local: str, real: str) -> bool:
    """True unless two local parts are completely different."""
    a, b = re.sub(r"[._-]", "", local.split("+")[0]), re.sub(r"[._-]", "", real.split("+")[0])
    return local == real or a == b or _near(a, b) or (len(b) >= 4 and b in a)


def _lookalike(
    address: str, profiles: Mapping[str, ContactProfile], claimed: ContactProfile | None
) -> tuple[str, str] | None:
    """(reason, contact) when an email address imitates one on file."""
    local, _, domain = address.rpartition("@")
    domain = domain.rstrip(".")
    if not local or not domain:
        return None
    on_file: list[tuple[str, str, ContactProfile]] = []
    for profile in profiles.values():
        for email in sorted(profile.emails):
            real_local, _, real_domain = email.rpartition("@")
            on_file.append((real_local, real_domain.rstrip("."), profile))
    domains = {d for _, d, _ in on_file if d}

    for real_local, real_domain, profile in on_file:
        if real_domain == domain and _near(local, real_local):
            return (
                f"The address {address} looks like {real_local}@{real_domain} but is not the same",
                profile.name,
            )

    imitated = lookalike_of(domain, domains | {registrable_domain(d) for d in domains})
    if not imitated:
        return None
    there = [(r, p) for r, d, p in on_file if d == imitated or registrable_domain(d) == imitated]
    if not there:
        return None
    related = [p for r, p in there if _related(local, r)]
    shared = imitated in _SHARED_DOMAINS or len({p.name for _, p in there}) > 1
    if shared and not related:
        return None
    if related:
        contact = related[0].name
    elif claimed and any(p.name == claimed.name for _, p in there):
        contact = claimed.name
    else:
        contact = there[0][1].name
    return f"The sender's address ends in {domain}, which looks like {imitated} but is not the same", contact


def _shown_number(digits: str) -> str:
    if len(digits) == 10:
        return f"+1 {digits[:3]} {digits[3:6]} {digits[6:]}"
    if len(digits) == 7:
        return f"{digits[:3]}-{digits[3:]}"
    return f"+{digits}" if len(digits) > 10 else digits


def _phone_on_file(profile: ContactProfile | None) -> str:
    return _shown_number(min(profile.phones)) if profile and profile.phones else ""


def _far_from_usual(hour: int, hours: frozenset[int]) -> bool:
    # Three hours of slack: on real messages a tighter rule noted far too many ordinary texts.
    return all(min((hour - h) % 24, (h - hour) % 24) > 3 for h in hours)


def check(communication: Communication, profiles: Mapping[str, ContactProfile]) -> CheckResult:
    """Every flag for one incoming message, most severe first."""
    item = communication
    if item.direction != "in":
        return CheckResult(item, "", ())
    channel = item.channel
    body = _str(item.body)[:_TEXT_LIMIT]
    subject = _str(item.subject)[:_TEXT_LIMIT]
    address = _address_of(item)
    sender = next(
        (p for p in profiles.values() if address and (address in p.emails or address in p.phones)), None
    )
    # An address learned from what the person sent never switches off the imitation checks.
    in_book = sender if sender and sender.on_file else None
    book = {key: p for key, p in profiles.items() if p.on_file}
    claimed = None
    if not in_book:
        claimed = _claimed(_str(item.display_name)[:_NAME_LIMIT], body, book if sender else profiles)
    person = claimed or sender
    flags: list[Flag] = []

    def add(code: str, severity: Severity, reason: str, contact: str | None = None) -> None:
        flags.append(Flag(code, severity, reason, (person.name if person else "") if contact is None else contact))

    if claimed:
        kind = "email address" if "@" in address else "number"
        on_file = min(claimed.emails) if channel == "email" and claimed.emails else _phone_on_file(claimed)
        if not on_file and claimed.emails:
            on_file = min(claimed.emails)
        which = f", which is {on_file}" if on_file else ""
        what = f"the {kind} is not the one on file" if address else "no number or address on file was shown"
        add("name_not_on_file", Severity.DANGER, f"This says it is from {claimed.name}, but {what}{which}")

    if channel == "email" and not in_book:
        # The address book first, so a learned address cannot make its own domain look familiar.
        found = _lookalike(address, book, claimed)
        if not found and not sender:
            found = _lookalike(address, profiles, claimed)
        if found:
            add("lookalike_address", Severity.DANGER, found[0], found[1])

    reply_to = normal_address(_str(item.reply_to)[:_ADDRESS_LIMIT])
    if channel == "email" and reply_to and reply_to != address:
        add(
            "reply_to_differs", Severity.DANGER if person else Severity.WARNING,
            "A reply would go to a different address from the one that sent this",
        )

    if channel == "email":
        domain = address.rpartition("@")[2] if "@" in address else ""
        owners = [p for p in profiles.values() if domain and any(e.rpartition("@")[2] == domain for e in p.emails)]
        auth = item.auth if isinstance(item.auth, Mapping) else {}
        failed = any(_str(auth.get(k)).lower() in ("fail", "softfail") for k in ("spf", "dkim", "dmarc"))
        if failed and (sender or owners):
            only = owners[0].name if len(owners) == 1 and domain not in _SHARED_DOMAINS else ""
            add(
                "auth_failed", Severity.DANGER,
                "This mail did not pass the sending checks for that address, so it may not really be from them",
                person.name if person else only,
            )

    if channel in ("text", "voice") and not in_book and _NEW_NUMBER.search(body):
        number = _phone_on_file(claimed)
        check_with = f", so call {claimed.name} on the number you already have: {number}" if number else ""
        add(
            "new_number_claim", Severity.DANGER,
            f"This comes from a number that is not on file and talks about a new or lost phone{check_with}",
        )

    serious = bool(flags)

    if sender:
        if sender.messages_in + sender.messages_out >= 5 and channel not in sender.channels:
            add("unusual_channel", Severity.NOTE, f"{sender.name} does not usually get in touch this way", sender.name)
        moment = _time(item.when)
        if moment and sender.messages_in >= 8 and sender.hours and _far_from_usual(moment.hour, sender.hours):
            add("unusual_hour", Severity.NOTE, f"{sender.name} does not usually write at this time of day", sender.name)

    text = _plain(f"{subject}\n{body}")
    content: list[tuple[str, Severity, str]] = []
    for code, severity, pattern, reason in (
        ("asks_for_money", Severity.WARNING, _MONEY, "It asks for money or gift cards"),
        ("asks_for_codes", Severity.WARNING, _CODES, "It asks about a code or password, which nobody honest needs from you"),
        ("asks_for_secrecy", Severity.WARNING, _SECRECY, "It tells you not to check with anyone, or says it is already approved"),
        ("urgency", Severity.NOTE, _URGENCY, "It pushes you to act quickly"),
    ):
        found = _asks_for_code(text) if code == "asks_for_codes" else pattern.search(text)
        if found:
            content.append((code, severity, reason))

    own = {address} | (set(person.phones) if person else set())
    if any(
        detail.kind is DetailKind.PHONE and normal_number(detail.value) not in own
        for detail in find_details(body)
    ):
        number = _phone_on_file(person)
        reason = (
            f"The message gives its own phone number, so do not call it and call {person.name} "
            f"on the number you already have: {number}"
            if number else "The message gives its own phone number, so do not call it to check this"
        )
        content.append(("own_callback_number", Severity.WARNING, reason))

    # One ordinary request from an address on file is not a warning sign by itself.
    if not in_book or serious or len(content) >= 2:
        for code, severity, reason in content:
            add(code, severity, reason)

    flags.sort(key=lambda flag: -SEVERITY_ORDER.index(flag.severity))
    return CheckResult(item, sender.name if sender else "", tuple(flags[:MAX_FLAGS]))


def check_all(
    communications: Iterable[Communication], profiles: Mapping[str, ContactProfile]
) -> list[CheckResult]:
    """Results for the incoming messages, newest first. Messages with no time come last."""
    incoming = [item for item in communications if item.direction == "in"]
    incoming.sort(key=lambda item: _time(item.when) or datetime.min, reverse=True)
    return [check(item, profiles) for item in incoming]


def with_advice(result: CheckResult, advice: Advice) -> CheckResult:
    """The result with Gemini's flags added. A code flag is never removed or changed."""
    added: list[Flag] = []
    for flag in advice.flags:
        if (
            isinstance(flag, Flag) and flag.source == "gemini" and flag.code in ADVICE_CODES
            and isinstance(flag.severity, Severity) and flag.severity is not Severity.DANGER
            and flag not in result.flags and flag not in added
        ):
            added.append(flag)
    flags = sorted((*result.flags, *added), key=lambda flag: -SEVERITY_ORDER.index(flag.severity))
    return replace(result, flags=tuple(flags))
