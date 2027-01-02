"""Watches Messages, and other sources such as Mail, and notifies of a dangerous new message.

It reads through connectors that only read, and judges with the contact check's own rules.
Everything read goes into one picture of the contacts, so a person known by text is known by
email too. No network, no model, and nothing of its own written to disk. The mark of what has
been seen is kept in memory only.

Limits worth knowing:
- Not tried on a real Mac. Reading needs Full Disk Access.
- A message that arrived while the watcher was not running is never announced.
- What the contact check calls danger is announced, and two more cases: a request for money
  together with a request to keep quiet, and an email address that copies a well-known
  company's; "there is a problem with your account" with its own number or link; and a number
  not on file that says it is someone's new number. Other milder warnings stay silent. A reply address at the sender's own domain is
  not announced.
- The notification shows the sender's address and the reason on screen, and the address is
  briefly visible in the process list of this computer. The message's words and subject are
  never in it.
- If a source cannot be read, that is said once on `out` and the others are still watched.
  Started at login, nobody sees `out`; `reading` says which sources work.
"""
from __future__ import annotations

import re
import subprocess
import sys
import threading
import unicodedata
from datetime import datetime, timedelta
from typing import Any, Callable, Iterable, Sequence, TextIO

from .contact_check import _IMESSAGE_LIMIT, _IMESSAGE_PATH, _is_new
from .contact_imessage import IMessageConnector
from .contact_patterns import find_patterns
from .details import DetailKind, find_details, normal_number
from .domains import host_of, lookalike_of, registrable_domain
from .photo_check import GENUINE_MAIL_DOMAINS, IMITATED_DOMAINS, _ORDINARY_WORDS
from .contacts import (
    Communication, Connector, ConnectorError, KnownContact, Severity, build_profiles, check_all, normal_address,
)

DEFAULT_SECONDS = 30.0
MESSAGES_PATH = _IMESSAGE_PATH
_WINDOW_DAYS = 14
_LATE = timedelta(days=1)  # a message delayed on its way still counts; one synced from long ago does not
_ADDRESS_LIMIT = 80
_TEXT_LIMIT = 300
_BODY_LIMIT = 20_000
_TITLE = "Kinsign Guard"

Notifier = Callable[[str], Any]


def _one_line(text: str, limit: int) -> str:
    """No line breaks, control characters or invisible ones, and cut to size."""
    kept = "".join(
        " " if c.isspace() else c for c in text
        if c.isspace() or not unicodedata.category(c).startswith("C")
    )
    return " ".join(kept.split())[:limit]


def _quoted(text: str) -> str:
    """An AppleScript string. Only a backslash or a quote can end or change it."""
    return '"' + _one_line(text, _TEXT_LIMIT).replace("\\", "\\\\").replace('"', '\\"') + '"'


def notify(text: str, run: Callable[..., Any] = subprocess.run) -> None:
    """One Mac notification. No shell is used, so the text is never read as a command."""
    script = f"display notification {_quoted(text)} with title {_quoted(_TITLE)}"
    run(
        ["osascript", "-e", script], check=True, timeout=10,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def _row(item: Communication) -> int:
    """The database row, which only grows as messages arrive."""
    tail = item.id.rpartition(":")[2]
    return int(tail) if tail.isdigit() else 0


class _RowMark:
    """For Messages: new means a higher database row than any seen at the first read."""

    def __init__(self, items: Sequence[Communication]) -> None:
        self._row = max((_row(i) for i in items), default=0)
        self._when = max((i.when for i in items), default="")

    def new(self, items: Sequence[Communication]) -> set[str]:
        oldest = _a_day_before(self._when)
        return {
            i.id for i in items
            if _row(i) > self._row and i.direction == "in" and (not i.when or i.when >= oldest)
        }

    def advance(self, items: Sequence[Communication]) -> None:
        self._row = max([self._row, *map(_row, items)])
        self._when = max([self._when, *(i.when for i in items)])


class _SeenMark:
    """For other sources: new means an id not seen before, dated after the day before the start."""

    def __init__(self, items: Sequence[Communication]) -> None:
        self._seen = {i.id for i in items}
        self._oldest = _a_day_before(datetime.now().isoformat(timespec="seconds"))

    def new(self, items: Sequence[Communication]) -> set[str]:
        return {
            i.id for i in items
            if i.id not in self._seen and i.direction == "in" and (not i.when or i.when >= self._oldest)
        }

    def advance(self, items: Sequence[Communication]) -> None:
        self._seen.update(i.id for i in items)


def _a_day_before(when: str) -> str:
    try:
        return (datetime.fromisoformat(when) - _LATE).isoformat(timespec="seconds")
    except (ValueError, OverflowError):
        return ""


_PAY_AND_HUSH = frozenset({"asks_for_money", "asks_for_secrecy"})


def _mail_domain(address: str) -> str:
    return registrable_domain(address.rsplit("@", 1)[1].strip().lower()) if "@" in address else ""


def _same_company_reply(flag: Any, message: Communication) -> bool:
    """True for a reply address at the sender's own domain, as billing@ and no-reply@ often are."""
    if flag.code != "reply_to_differs":
        return False
    sender, reply = _mail_domain(message.address), _mail_domain(message.reply_to)
    return bool(sender) and sender == reply


def _imitated_company(message: Communication) -> str:
    """Words for an email whose address copies a well-known company's, else ""."""
    domain = _mail_domain(message.address) if message.channel == "email" else ""
    if not domain or domain in IMITATED_DOMAINS or domain in GENUINE_MAIL_DOMAINS:
        return ""
    imitates = lookalike_of(_ORDINARY_WORDS.sub("x", domain), IMITATED_DOMAINS)
    return f"The address ends in {domain}, which looks like {imitates} but is not the same" if imitates else ""


_SCARE = re.compile(
    r"\b(?:unusual|suspicious|unauthori[sz]ed|fraudulent) (?:activity|sign[- ]?in|log[- ]?in|transactions?|charges?|payments?|purchases?)\b"
    r"|\bfraud (?:team|department|prevention|alert)\b"
    r"|\b(?:account|card|access|profile) (?:has been|is|was|will be) (?:locked|suspended|frozen|restricted|limited|closed|on hold)\b"
    r"|\b(?:verify|confirm|update|reactivate|unlock) your (?:account|identity|card|details|payment|billing|information)\b"
    r"|\b(?:redelivery|customs|release|processing) fee\b",
    re.IGNORECASE,
)
# An honest alert sends you to what you already have.
_OWN_MEANS = re.compile(
    r"\b(?:number )?on the back of your card\b|\byour (?:usual|local) branch\b|\bnumber on your statement\b", re.IGNORECASE,
)
_CHANGED_NUMBER = re.compile(
    r"\b(?:this is|here is|it'?s) my new (?:number|phone)\b|\bmy new number\b|\bnew number\b[^.!?\n]{0,30}\bsave it\b"
    r"|\b(?:changed|had to change|lost|broke|dropped) my (?:number|phone)\b|\bthis is the new (?:one|number)\b"
    r"|\b(?:got|have) a new (?:number|phone)\b|\btexting (?:you )?from a (?:new|different|friend'?s) (?:number|phone)\b",
    re.IGNORECASE,
)
_SAME_NUMBER = re.compile(r"\bsame number\b", re.IGNORECASE)


def _on_file(items: Iterable[Communication], contacts: Iterable[KnownContact]) -> frozenset[str]:
    """Every address in the address book, and every one the person has written to."""
    known = {normal_address(a) for c in contacts for a in (*c.emails, *c.phones)}
    known |= {normal_address(i.address) for i in items if i.direction == "out" and i.address}
    return frozenset(known - {""})


def _account_scare(message: Communication, on_file: frozenset[str]) -> str:
    """Words for "there is a problem with your account" that comes with its own number or link.

    A number or link that is on file is fine, and so is an alert that gives none. Limits: an
    honest alert from a company's real address that gives a new number is announced too.
    """
    text = f"{message.subject}\n{message.body}"[:_BODY_LIMIT]
    if not _SCARE.search(text) or _OWN_MEANS.search(text):
        return ""
    sender = _mail_domain(message.address)
    phone = link = False
    for detail in find_details(text):
        if detail.kind is DetailKind.PHONE and normal_number(detail.value) not in on_file:
            phone = True
        elif detail.kind is DetailKind.LINK:
            domain = registrable_domain(host_of(detail.value if "://" in detail.value else f"https://{detail.value}"))
            known = normal_address(message.address) in on_file and domain == sender
            link = link or bool(domain) and not known
    if phone:
        return "It says there is a problem with an account and gives its own number to call. Use a number you already have"
    if link:
        return "It says there is a problem with an account and gives its own link. Go to the site yourself instead"
    return ""


def _changed_number(
    message: Communication, items: Iterable[Communication], on_file: frozenset[str], asks_money: bool,
) -> str:
    """Words for a sender not on file who says they changed their number, or who asks for money after saying so."""
    sender = normal_address(message.address)
    if message.channel == "email" or not sender or sender in on_file:
        return ""

    def says_so(item: Communication) -> bool:
        body = item.body[:_BODY_LIMIT]
        return bool(_CHANGED_NUMBER.search(body)) and not _SAME_NUMBER.search(body)

    if says_so(message):
        return "A number you do not have says it is someone with a new number. Call the number you already have for them"
    if asks_money and any(
        i.direction == "in" and i.id != message.id and normal_address(i.address) == sender and says_so(i) for i in items
    ):
        return "A number that said it was someone's new number now asks for money. Call the number you already have for them"
    return ""


class MessageWatcher:
    """Reads every so often and announces new dangerous messages. Gemini is never used.

    `connector` is the Messages database. `sources` adds (name, connector) pairs, such as
    ("Mail", AppleMailConnector()). With neither, only Messages is watched.
    """

    def __init__(
        self, connector: Connector | None = None, contacts: Iterable[KnownContact] = (),
        notifier: Notifier = notify, seconds: float = DEFAULT_SECONDS, out: TextIO = sys.stdout,
        sources: Sequence[tuple[str, Connector]] = (),
    ) -> None:
        if connector is None and not sources:
            connector = IMessageConnector(MESSAGES_PATH, limit=_IMESSAGE_LIMIT)
        self._sources = ([("Messages", connector)] if connector is not None else []) + list(sources)
        if len({name for name, _ in self._sources}) != len(self._sources):
            raise ValueError("each source needs its own name")
        self._contacts = list(contacts)
        self._notifier = notifier
        self._seconds = seconds
        self._out = out
        self._marks: dict[str, _RowMark | _SeenMark] = {}
        self._reading: frozenset[str] = frozenset()
        self._said: set[str] = set()
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def reading(self) -> frozenset[str]:
        """Names of the sources that were read and checked at the last poll."""
        return self._reading

    @property
    def watching(self) -> bool:
        """True while the thread runs and at least one source worked at the last poll."""
        return bool(self._reading) and self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="kinsign-messages", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stopping.set()
        if self._thread is not None:
            self._thread.join(15)

    def _loop(self) -> None:
        while not self._stopping.is_set():
            self.poll()
            self._stopping.wait(self._seconds)

    def _say_once(self, line: str) -> None:
        if line in self._said:
            return
        self._said.add(line)
        try:
            self._out.write(line + "\n")
            self._out.flush()
        except (OSError, ValueError):
            pass

    def poll(self) -> int:
        """One read of every source. Gives back the number of notifications shown. Never raises."""
        read: dict[str, tuple[Connector, list[Communication]]] = {}
        for name, connector in self._sources:
            try:
                read[name] = (connector, list(connector.read()))
            except ConnectorError as error:  # its words are safe to show
                self._say_once(f"{name}: {error}")
            except Exception:  # its text could quote a message, so it is not shown
                self._say_once(f"{name}: the check failed")
        try:
            alerts = self._look(read)
        except Exception:  # as above
            self._reading = frozenset()
            self._say_once(f"{' and '.join(name for name, _ in self._sources)}: the check failed")
            return 0
        self._reading = frozenset(read)
        shown = 0
        for alert in alerts:
            try:
                self._notifier(alert)
                shown += 1
            except Exception:  # the error could repeat the address
                self._say_once("Messages: a notification could not be shown")
        return shown

    def _look(self, read: dict[str, tuple[Connector, list[Communication]]]) -> list[str]:
        new: set[str] = set()
        for name, (_, items) in read.items():
            if name in self._marks:
                new |= self._marks[name].new(items)
        everything = [item for _, items in read.values() for item in items]
        alerts = self._judge(everything, new) if new else []
        for name, (connector, items) in read.items():  # moved only after judging, so a failure is tried again
            if name in self._marks:
                self._marks[name].advance(items)
            else:  # the first read of a source only sets its mark
                kind = _RowMark if getattr(connector, "name", "") == "imessage" else _SeenMark
                self._marks[name] = kind(items)
        return alerts

    def _judge(self, items: list[Communication], new: set[str]) -> list[str]:
        """The words for each new message that is dangerous, alone or as part of a pattern."""
        cutoff = datetime.now() - timedelta(days=_WINDOW_DAYS)
        recent = [i for i in items if i.id in new or _is_new(i, cutoff)]
        chosen = {i.id for i in recent}
        profiles = build_profiles([i for i in items if i.id not in chosen], self._contacts)
        results = check_all(recent, profiles)
        patterns = [p for p in find_patterns(results, profiles) if p.severity is Severity.DANGER]

        on_file = _on_file(items, self._contacts)
        alerts = []
        for result in reversed(results):  # oldest first
            message = result.communication
            if message.id not in new:
                continue
            # Newsletters from different senders link to the same sites all day, so for email that
            # pattern says nothing. On a real mailbox it made 52 false alarms in 200 messages.
            reason = next(
                (p.reason for p in patterns if message.id in p.item_ids
                 and not (p.code == "shared_callback" and message.channel == "email")), "",
            )
            danger = [f for f in result.flags if f.severity is Severity.DANGER and not _same_company_reply(f, message)]
            codes = {f.code for f in result.flags}
            if danger:
                reason = danger[0].reason
            elif not reason and _PAY_AND_HUSH <= codes:
                reason = "It asks for money or gift cards and asks you to keep it quiet. Check with them another way first"
            elif not reason:
                reason = (
                    _imitated_company(message)
                    or _account_scare(message, on_file)
                    or _changed_number(message, items, on_file, "asks_for_money" in codes)
                )
            if reason:
                sender = _one_line(message.address, _ADDRESS_LIMIT) or "an unknown sender"
                kind = "Email" if message.channel == "email" else "Message"
                alerts.append(_one_line(f"{kind} from {sender}. {reason}", _TEXT_LIMIT))
        return alerts
