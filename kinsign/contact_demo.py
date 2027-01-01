"""Made-up messages for the contact check page, and what the checks say about them.

The same for every visitor and kept apart from the sandbox. The code results
and patterns are worked out once. Gemini's second opinion, when there is one,
is gathered once in the background and can only add to them.

Limits worth knowing:
- None of this is real mail. Every name, address and number is invented.
- The second opinion is kept until the server restarts, and is not asked for again.
- At most 8 flagged messages are shown to Gemini.
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any, Callable

from . import api
from .contact_patterns import find_patterns
from .contacts import (
    CHANNELS, Advice, CheckResult, Communication, ContactProfile, KnownContact,
    build_profiles, check_all, contact_key, with_advice,
)

if TYPE_CHECKING:
    from .sessions import Executor

Adviser = Callable[[CheckResult, "ContactProfile | None"], Advice]

OWNER_NAME = "Elena Park"
TODAY = "2026-12-31"
MAX_ADVISED = 8
_SUMMARY_LENGTH = 300

_DANA_EMAIL, _DANA_PHONE = "dana.park@mailbox.example", "+1 201 555 0119"
_RUTH_EMAIL, _RUTH_PHONE = "ruth.alvarez@mailbox.example", "+1 201 555 0191"
_BANK_EMAIL, _BANK_PHONE = "alerts@firstharborbank.example", "+1 201 555 0192"
_BANK = "First Harbor Bank"
_PASSED = {"spf": "pass", "dkim": "pass", "dmarc": "pass"}
_FAILED = {"spf": "fail", "dkim": "fail", "dmarc": "fail"}

CONTACTS = (
    KnownContact("Dana Park", (_DANA_EMAIL,), (_DANA_PHONE,), ("Dana",)),
    KnownContact("Ruth Alvarez", (_RUTH_EMAIL,), (_RUTH_PHONE,), ("Ruth",)),
    KnownContact(_BANK, (_BANK_EMAIL,), (_BANK_PHONE,)),
)

# (day and time in December 2026, direction, body)
_DANA_TEXTS = (
    ("01T08:15", "in", "Morning! Did you sleep all right?"),
    ("02T12:40", "in", "Lunch was great, thanks for the soup."),
    ("03T18:05", "in", "I'll be round on Saturday to look at the gutter."),
    ("03T18:20", "out", "Lovely, I'll put the kettle on."),
    ("05T10:30", "in", "On my way, ten minutes."),
    ("08T17:45", "in", "The kids want to know if you're coming to the school play."),
    ("08T19:00", "out", "Wouldn't miss it."),
    ("11T20:10", "in", "Night night, talk tomorrow."),
    ("14T09:20", "in", "Did the plumber turn up?"),
    ("14T09:35", "out", "He did, all sorted."),
    ("17T13:00", "in", "Can you send me that soup recipe?"),
    ("19T15:30", "in", "Picked up your library book for you."),
    ("21T18:40", "in", "Train is late, don't wait up for the call."),
    ("23T11:05", "in", "What should I bring on Thursday?"),
    ("23T11:30", "out", "Just yourselves."),
    ("27T21:00", "in", "Home safe. Love you."),
)
_RUTH_TEXTS = (
    ("02T10:00", "in", "Are you still on for book club?"),
    ("02T10:20", "out", "Yes, see you there."),
    ("09T14:15", "in", "I've finished the book already!"),
    ("09T15:00", "out", "No spoilers, please."),
    ("16T11:45", "in", "Want a lift on Thursday?"),
    ("16T12:00", "out", "That would be kind, thank you."),
    ("22T17:30", "in", "Happy holidays to you and the family."),
    ("22T18:10", "out", "And to you, Ruth."),
)
# (day and time, sender, subject, body)
_EMAILS = (
    ("06T09:50", "Dana Park", _DANA_EMAIL, "Saturday", "Here is the list of things for the garden."),
    ("12T16:25", "Dana Park", _DANA_EMAIL, "School play", "Tickets are booked, the details are on the fridge note."),
    ("20T18:15", "Dana Park", _DANA_EMAIL, "Holiday plans", "We will arrive in the afternoon on the 31st."),
    ("01T07:00", _BANK, _BANK_EMAIL, "Your November statement is ready", "You can read it in the usual place."),
    ("10T07:00", _BANK, _BANK_EMAIL, "Holiday opening hours", "Our branches close early on December 31."),
    ("18T07:00", _BANK, _BANK_EMAIL, "A change to our terms", "Nothing changes about your account fees."),
)


def _message(
    id: str, channel: str, when: str, address: str, body: str, *, direction: str = "in", name: str = "",
    subject: str = "", reply_to: str = "", auth: dict[str, str] | None = None,
) -> Communication:
    return Communication(
        id=id, channel=channel, direction=direction, display_name=name, address=address, reply_to=reply_to,
        auth=dict(auth or {}), when=f"2026-12-{when}:00", subject=subject, body=body, source="demo",
    )


def demo_history() -> list[Communication]:
    """What came before: the messages the profiles are learned from."""
    items = []
    for name, address, texts in (("Dana Park", _DANA_PHONE, _DANA_TEXTS), ("Ruth Alvarez", _RUTH_PHONE, _RUTH_TEXTS)):
        for when, direction, body in texts:
            items.append(_message(
                f"h{len(items) + 1:02}", "text", when, address, body, direction=direction, name=name
            ))
    for when, name, address, subject, body in _EMAILS:
        items.append(_message(
            f"h{len(items) + 1:02}", "email", when, address, body, name=name, subject=subject, auth=_PASSED
        ))
    return items


def demo_new() -> list[Communication]:
    """The messages being checked."""
    return [
        _message(
            "n01", "text", "30T16:42", "+1 201 555 0193",
            "Hi Mum, I dropped my phone in the sink, this is my new number. Can you send $400 today? "
            "I'll explain later. Please don't call the old one.",
        ),
        _message(
            "n02", "email", "31T08:10", "dana.park@mailbax.example",
            "Hi, can you get three $100 gift cards for me today and send me photos of the backs? "
            "Keep this between us, it's a surprise.",
            name="Dana Park", subject="Quick favour", reply_to="dana.private@quickpost.example", auth=_PASSED,
        ),
        _message(
            "n03", "voice", "30T11:30", "+1 201 555 0194",
            "This is the fraud team at First Harbor Bank. We have stopped a payment of $980 from your account. "
            "Call us back right away on 201-555-0195 and have your one-time code ready.",
        ),
        _message(
            "n04", "email", "30T14:05", _BANK_EMAIL,
            "Your account will be suspended. Confirm your details today.",
            name=_BANK, subject="Action needed on your account", auth=_FAILED,
        ),
        _message("n05", "text", "31T03:12", _DANA_PHONE, "Are you awake?", name="Dana Park"),
        _message(
            "n06", "text", "29T18:20", _DANA_PHONE,
            "Running late, start dinner without me. Can you send me the $20 for the cake when you get a chance?",
            name="Dana Park",
        ),
        _message(
            "n07", "email", "28T18:05", _DANA_EMAIL, "Here are the photos from the park.",
            name="Dana Park", subject="Photos from Sunday", auth=_PASSED,
        ),
        _message(
            "n08", "email", "29T07:00", _BANK_EMAIL, "You can read it in the usual place.",
            name=_BANK, subject="Your December statement is ready", auth=_PASSED,
        ),
        _message("n09", "text", "29T10:15", _RUTH_PHONE, "Book club moved to Thursday at 7", name="Ruth Alvarez"),
        _message(
            "n10", "text", "30T09:30", "+1 201 555 0196", "Your parcel is ready for pick-up at the front desk."
        ),
        _message(
            "n11", "text", "31T09:05", "+1 201 555 0193",
            "Mum did you send it? If the bank is slow, gift cards work too. I need it within 1 hour.",
        ),
        _message(
            "n12", "text", "31T10:15", "+1 201 555 0197",
            "First Harbor Bank: a payment was stopped on your account. Call 201-555-0195 right away.",
        ),
    ]


class ContactDemo:
    """The checked demo messages. With an adviser, asks it once about the flagged ones."""

    def __init__(self, adviser: Adviser | None = None, executor: Executor | None = None) -> None:
        self._adviser = adviser
        self._executor = executor
        self._lock = threading.Lock()
        self._started = False
        self._ready = False
        self._summaries: dict[str, str] = {}
        self._profiles = build_profiles(demo_history(), CONTACTS)
        self._results = check_all(demo_new(), self._profiles)
        self._patterns = find_patterns(self._results, self._profiles)

    def view(self) -> api.ContactCheck:
        with self._lock:
            start = self._adviser is not None and not self._started
            self._started = self._started or start
        if start:  # outside the lock: an inline executor runs the job here and now
            if self._executor is None:
                self._executor = ThreadPoolExecutor(max_workers=1)
            self._executor.submit(self._advise)
        with self._lock:
            status = "unavailable" if self._adviser is None else "ready" if self._ready else "pending"
            return api.ContactCheck(
                owner_name=OWNER_NAME,
                today=TODAY,
                advice_status=status,
                contacts=[self._contact(contact) for contact in CONTACTS],
                patterns=[
                    api.ContactPatternView(
                        code=p.code, severity=p.severity.value, reason=p.reason, contact=p.contact,
                        item_ids=list(p.item_ids),
                    )
                    for p in self._patterns
                ],
                items=[self._item(result) for result in self._results],
            )

    def _advise(self) -> None:
        try:
            flagged = [result for result in self._results if result.flags][:MAX_ADVISED]
            for result in flagged:
                name = result.contact or next((flag.contact for flag in result.flags if flag.contact), "")
                try:
                    advice = self._adviser(result, self._profiles.get(contact_key(name)))
                    added = with_advice(result, advice)
                    summary = str(advice.summary)[:_SUMMARY_LENGTH]
                except Exception:  # the item stays as the code left it; nothing about it is logged
                    continue
                with self._lock:
                    self._results = [added if r is result else r for r in self._results]
                    self._summaries[result.communication.id] = summary
        finally:
            with self._lock:
                self._ready = True

    def _contact(self, contact: KnownContact) -> api.ContactProfileView:
        profile = self._profiles[contact_key(contact.name)]
        return api.ContactProfileView(
            name=contact.name,
            emails=list(contact.emails),
            phones=list(contact.phones),
            messages=profile.messages_in + profile.messages_out,
            channels=[c for c in CHANNELS if c in profile.channels],
            common=profile.common,
        )

    def _item(self, result: CheckResult) -> api.ContactCheckItem:
        message = result.communication
        return api.ContactCheckItem(
            id=message.id,
            channel=message.channel,
            display_name=message.display_name,
            address=message.address,
            reply_to=message.reply_to,
            when=message.when,
            subject=message.subject,
            body=message.body,
            contact=result.contact,
            severity=result.severity.value if result.severity else None,
            flags=[
                api.ContactFlagView(
                    code=f.code, severity=f.severity.value, reason=f.reason, contact=f.contact, source=f.source
                )
                for f in result.flags
            ],
            advice=self._summaries.get(message.id, ""),
        )
