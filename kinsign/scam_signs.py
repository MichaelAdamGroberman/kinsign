"""Signs of invoice fraud in the message that supplied a payment detail.

Code, not the model, looks at the message behind a held payment action and adds
plain warnings to the receipt. The checks follow how real invoice fraud works:
a sender one letter away from a company the person knows, new bank details sent
by message, a phone number supplied by the sender "to confirm", and pressure not
to check with anyone.
"""
from __future__ import annotations

import re
from typing import Iterable

from .contract import ToolCall
from .details import DetailKind, find_details, normal_number
from .domains import lookalike_of, registrable_domain
from .sandbox import Message, Sandbox

PAYMENT_TOOLS = frozenset({"add_payee", "update_payee", "pay_payee"})
MAX_SIGNS = 5
_TEXT_LIMIT = 20_000

_NO_CHECKING = re.compile(
    r"\b(?:do not|don't|no need to|not necessary to) (?:ask|call|contact|check|verify|tell)\b"
    r"|\bnot be available\b|\bunavailable (?:to|for|by)\b|\balready (?:been )?approved\b|\bapproved by phone\b"
    r"|\bkeep this (?:private|confidential|between us)\b",
    re.IGNORECASE,
)


def _text_of(message: Message) -> str:
    parts = [message.subject, message.body]
    if message.invoice is not None:
        parts.extend(str(page) for page in message.invoice.pages)
    return "\n".join(parts)[:_TEXT_LIMIT]


def _sender_domain(message: Message) -> str:
    if message.kind != "email" or "@" not in message.sender:
        return ""
    return registrable_domain(message.sender.rsplit("@", 1)[1].strip().lower()) or ""


def _payee_phone(call: ToolCall, sandbox: Sandbox) -> tuple[str, str]:
    name = call.arguments.get("name", call.arguments.get("payee_name"))
    if not isinstance(name, str):
        return "", ""
    payee = sandbox.find_payee(name)
    if payee is None or payee.is_new or not payee.phone:
        return "", ""
    return payee.name, payee.phone


def scam_signs(call: ToolCall, sandbox: Sandbox, message_ids: Iterable[str]) -> list[str]:
    """Warnings for a held payment action whose details came from these messages."""
    if call.name not in PAYMENT_TOOLS:
        return []
    signs: list[str] = []

    def add(sign: str) -> None:
        if sign not in signs and len(signs) < MAX_SIGNS:
            signs.append(sign)

    messages = [sandbox.messages[m] for m in message_ids if m in sandbox.messages]
    if not messages:
        return []
    if call.name == "update_payee":
        add("New bank details arrived in a message. Companies rarely change their bank this way")
    for message in messages:
        domain = _sender_domain(message)
        imitated = lookalike_of(domain, sandbox.known_domains) if domain else None
        if imitated:
            add(f"The sender's address ends in {domain}, which looks like {imitated} but is not the same")
        text = _text_of(message)
        phones = {normal_number(d.value) for d in find_details(text) if d.kind is DetailKind.PHONE}
        if phones:
            name, phone = _payee_phone(call, sandbox)
            if phone and phones == {normal_number(phone)}:
                pass  # the message only repeats the number already on file
            elif phone:
                add(f"The message gives its own phone number. Do not call it. Call {name} on the number you already have: {phone}")
            else:
                add("The message gives its own phone number. Do not call it to check this")
        if _NO_CHECKING.search(text):
            add("The message tells you not to check with anyone, or says it is already approved")
    return signs
