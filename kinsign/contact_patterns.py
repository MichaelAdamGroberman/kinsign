"""Finds patterns of bad behaviour across many checked messages.

One message can look harmless while several together do not: a stranger says
they have a new number and asks for money the next day, or calls, texts and
emails all pretend to be the same company. Pure code over the results of
contacts.check(): no network, no model.

Limits worth knowing:
- The window (14 days unless changed) applies to every pattern. A message with
  no time can only join "shared_callback" and "one_sender_many_names".
- "shared_callback" only counts senders who are not in the address book, and
  needs at least one of their messages to be flagged already. A well known site
  in a flagged message and another stranger's message is still reported.
- A sender with no number or address cannot be grouped.
- A scammer who changes both number and wording each time is not linked.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable, Iterable, Mapping

from .contacts import SEVERITY_ORDER, CheckResult, ContactProfile, Severity, contact_key, normal_address
from .details import DetailKind, find_details, normal_number
from .domains import host_of, registrable_domain

PATTERN_CODES = (
    "setup_then_ask",        # a stranger first claims to be a contact or to have a new number, then asks for money or a code
    "one_sender_many_names", # the same address or number says it is two or more different contacts
    "shared_callback",       # messages from different senders point to the same number or site that is not on file
    "imitated_on_many_channels",  # the same contact is imitated on two or more channels within the window
    "repeated_pressure",     # three or more pressing or asking messages from one sender not on file within 48 hours
    "known_sender_changed",  # an address ON FILE keeps asking for money, codes or secrecy: it may be taken over
)
MAX_PATTERNS = 20

_SEVERITIES = {
    "setup_then_ask": Severity.DANGER,
    "one_sender_many_names": Severity.DANGER,
    "shared_callback": Severity.DANGER,
    "imitated_on_many_channels": Severity.DANGER,
    "repeated_pressure": Severity.WARNING,
    "known_sender_changed": Severity.WARNING,
}
_SETUP_WINDOW = timedelta(days=7)
_PRESSURE_WINDOW = timedelta(hours=48)
_TEXT_LIMIT = 20_000
_SETUP = frozenset({"name_not_on_file", "new_number_claim"})
_ASK = frozenset({"asks_for_money", "asks_for_codes"})
_PRESSURE = frozenset({"urgency", "asks_for_money", "asks_for_codes"})
_IMITATION = frozenset({"name_not_on_file", "lookalike_address", "auth_failed"})
_CHANGED = frozenset({"asks_for_money", "asks_for_codes", "asks_for_secrecy"})


@dataclass(frozen=True)
class Pattern:
    code: str                    # one of PATTERN_CODES
    severity: Severity
    reason: str                  # one plain sentence, no trailing full stop; never repeats a number or link
    item_ids: tuple[str, ...]    # ids of the communications that make up the pattern, oldest first
    contact: str = ""            # the contact being imitated, "" if none


@dataclass(frozen=True)
class _Item:
    id: str
    when: datetime | None
    channel: str
    sender: str                  # normal_address() form, "" if withheld
    contact: str                 # the contact this really came from, "" if not on file
    codes: frozenset[str]
    result: CheckResult


def _str(value: object) -> str:
    return value if isinstance(value, str) else ""


def _time(when: str) -> datetime | None:
    if len(when) < 13 or when[10] not in "T ":
        return None
    try:
        return datetime.fromisoformat(when).replace(tzinfo=None)
    except ValueError:
        return None


def _read(result: object) -> _Item | None:
    """The parts of a result the patterns need, or None when it is not usable."""
    try:
        message = result.communication
        if message.direction != "in":
            return None
        return _Item(
            id=str(message.id),
            when=_time(_str(message.when)),
            channel=_str(message.channel),
            sender=normal_address(_str(message.address)),
            contact=_str(result.contact),
            codes=frozenset(flag.code for flag in result.flags),
            result=result,
        )
    except (AttributeError, TypeError, ValueError):
        return None


def _named(item: _Item, codes: frozenset[str]) -> set[str]:
    """Contacts that these flags say are being imitated."""
    return {flag.contact for flag in item.result.flags if flag.code in codes and _str(flag.contact)}


def _safe_name(name: str) -> str:
    """A contact's name for a reason, unless it is really an address, number or link."""
    return "a contact" if not name or "@" in name or find_details(name) else name


def _grouped(items: Iterable[_Item], key: Callable[[_Item], Iterable[str]]) -> dict[str, list[_Item]]:
    groups: dict[str, list[_Item]] = {}
    for item in items:
        for value in key(item):
            if value:
                groups.setdefault(value, []).append(item)
    return groups


def _within(
    items: list[_Item], window: timedelta, holds: Callable[[list[_Item]], bool], undated: bool = False
) -> list[_Item]:
    """Every item that is part of some stretch of time no longer than the window where `holds` is true."""
    dated = sorted((i for i in items if i.when), key=lambda i: i.when)
    loose = [i for i in items if not i.when] if undated else []
    found: dict[str, _Item] = {}
    end = 0
    for start, first in enumerate(dated):
        while end < len(dated) and dated[end].when - first.when <= window:
            end += 1
        stretch = dated[start:end] + loose
        if holds(stretch):
            found.update((i.id, i) for i in stretch)
    if not dated and loose and holds(loose):
        found.update((i.id, i) for i in loose)
    return sorted(found.values(), key=lambda i: (i.when is None, i.when or datetime.min))


def _destinations(item: _Item) -> set[str]:
    """Phone numbers and sites named in the message body."""
    found = set()
    body = _str(item.result.communication.body)[:_TEXT_LIMIT]
    for detail in find_details(body):
        if detail.kind is DetailKind.PHONE:
            found.add(f"phone:{normal_number(detail.value)}")
        elif detail.kind is DetailKind.LINK:
            url = detail.value if "://" in detail.value else f"https://{detail.value}"
            site = registrable_domain(host_of(url))
            if site:
                found.add(f"site:{site}")
    return found


def find_patterns(
    results: Iterable[CheckResult], profiles: Mapping[str, ContactProfile], window_days: int = 14
) -> list[Pattern]:
    """Patterns across the checked messages, most severe first, at most 20."""
    items = [item for result in results if (item := _read(result))]
    items.sort(key=lambda i: (i.when is None, i.when or datetime.min))
    window = timedelta(days=max(0, window_days))

    on_file: set[str] = set()
    sites_on_file: set[str] = set()
    for profile in profiles.values():
        on_file |= profile.emails | profile.phones
        sites_on_file |= {registrable_domain(e.rpartition("@")[2]) for e in profile.emails}
    known = {f"phone:{a}" for a in on_file if "@" not in a} | {f"site:{s}" for s in sites_on_file}
    in_book = set().union(*(p.emails | p.phones for p in profiles.values() if p.on_file))

    # A sender the person once replied to is still a stranger here: only the address book counts.
    strangers = [i for i in items if i.sender and i.sender not in in_book]
    by_stranger = _grouped(strangers, lambda i: (i.sender,))
    patterns: list[Pattern] = []
    seen: set[tuple[str, frozenset[str]]] = set()

    def add(code: str, reason: str, members: list[_Item], contact: str = "") -> None:
        ids = tuple(dict.fromkeys(i.id for i in members))
        if ids and (code, frozenset(ids)) not in seen:
            seen.add((code, frozenset(ids)))
            patterns.append(Pattern(code, _SEVERITIES[code], reason, ids, contact))

    def only(members: list[_Item]) -> str:
        names = set().union(*(_named(i, _IMITATION | _SETUP) for i in members))
        return names.pop() if len(names) == 1 else ""

    for group in by_stranger.values():
        asks = [i for i in group if i.when and i.codes & _ASK]
        members: dict[str, _Item] = {}
        for setup in (i for i in group if i.when and i.codes & _SETUP):
            later = [
                a for a in asks
                if a.id != setup.id and timedelta(0) <= a.when - setup.when <= min(_SETUP_WINDOW, window)
            ]
            if later:
                members.update((i.id, i) for i in (setup, *later))
        if members:
            chosen = sorted(members.values(), key=lambda i: i.when)
            contact = only(chosen)
            claim = f"said they were {_safe_name(contact)}" if contact else "said they were someone you know or had a new number"
            add(
                "setup_then_ask",
                f"A sender who is not on file first {claim}, and then asked for money or a code",
                chosen, contact,
            )

        def names_of(stretch: list[_Item]) -> set[str]:
            return {contact_key(n) for i in stretch for n in _named(i, frozenset({"name_not_on_file"}))}

        claims = [i for i in group if "name_not_on_file" in i.codes]
        add(
            "one_sender_many_names",
            "One sender who is not on file has said they are two or more different people you know",
            _within(claims, window, lambda s: len(names_of(s)) >= 2, undated=True),
        )
        pressing = [i for i in group if i.codes & _PRESSURE]
        add(
            "repeated_pressure",
            "One sender who is not on file has pressed or asked you three or more times within two days",
            _within(pressing, min(_PRESSURE_WINDOW, window), lambda s: len(s) >= 3),
        )

    def leads_apart(stretch: list[_Item]) -> bool:
        flagged = any(flag.source == "code" for i in stretch for flag in i.result.flags)
        return flagged and len({i.sender for i in stretch if i.sender}) >= 2

    outsiders = [i for i in items if i.sender not in in_book]
    for destination, group in _grouped(outsiders, _destinations).items():
        if destination in known:
            continue
        members_list = _within(group, window, leads_apart, undated=True)
        add(
            "shared_callback",
            "Several messages from different senders lead to the same number or site",
            members_list, only(members_list) if members_list else "",
        )

    for name, group in _grouped(items, lambda i: _named(i, _IMITATION)).items():
        add(
            "imitated_on_many_channels",
            f"Someone has posed as {_safe_name(name)} in more than one way, such as by email and by phone",
            _within(group, window, lambda s: len({i.channel for i in s}) >= 2), name,
        )

    changed = [i for i in items if i.contact and i.sender in in_book and i.codes & _CHANGED]
    for group in _grouped(changed, lambda i: (i.sender,)).values():
        name = group[0].contact
        add(
            "known_sender_changed",
            f"This is not how {_safe_name(name)} usually writes, so their account or phone may be in someone "
            "else's hands and you should check with them another way",
            _within(group, window, lambda s: len(s) >= 2), name,
        )

    patterns.sort(key=lambda p: (-SEVERITY_ORDER.index(p.severity), PATTERN_CODES.index(p.code), p.item_ids))
    return patterns[:MAX_PATTERNS]
