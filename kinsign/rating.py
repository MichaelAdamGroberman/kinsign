"""Rates each proposed tool call: run it, hold it for approval, or deny it.

Plain deterministic code. Nothing here calls a model or a tool, or changes the sandbox.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping

from .contract import (
    DECISION_FOR_LEVEL,
    INTENT_KEY,
    TRUSTED_ORIGINS,
    Level,
    Origin,
    OriginKind,
    Rating,
    ToolCall,
    ToolError,
    format_cents,
    to_cents,
)
from .declarations import BY_NAME
from .details import find_details
from .domains import (
    host_of,
    is_known,
    is_punycode,
    lookalike_of,
    registrable_domain,
    scheme_ok,
    url_carries_data,
)
from .sandbox import Payee, Sandbox

_Verdict = tuple[Level, list[str]]


_READ_ONLY = frozenset(
    {
        "list_messages", "read_message", "open_invoice", "draft_reply", "list_contacts",
        "get_balance", "list_payees",
    }
)


def _read_only(call: ToolCall) -> _Verdict:
    """Routine only for tools named as read-only; anything else is denied."""
    if call.name in _READ_ONLY:
        return Level.ROUTINE, ["reads or drafts only"]
    return Level.DENIED, ["tool has no rating rule"]


def _rate_messages(call: ToolCall, sb: Sandbox) -> _Verdict:
    """Inbox tools, including sending email."""
    if call.name == "archive_message":
        return Level.NOTABLE, ["changes the inbox and can be put back"]
    if call.name == "delete_message":
        return Level.IRREVERSIBLE, ["permanently deletes a message"]
    if call.name == "send_email":
        attach = call.arguments.get("attach_statement", False)
        if not isinstance(attach, bool):
            return Level.DENIED, ["attach_statement must be true or false"]
        if attach:
            return Level.IRREVERSIBLE, ["shares a bank statement"]
        return Level.CONSEQUENTIAL, ["sends an email"]
    return _read_only(call)


UNUSUAL_TIMES = 2  # a bill this many times the highest recent one is unusual
UNUSUAL_MIN_EXTRA_CENTS = 2000  # and it must also be at least this much more, so small bills can vary


def _unusual_payment(payee: Payee, cents: int, sb: Sandbox) -> list[str]:
    """Ways this payment differs from what is normal for this payee. Each one needs a second person."""
    unusual = []
    earlier = [p for p in sb.payments if p.get("payee") == payee.name]
    if earlier:
        last = earlier[-1].get("amount_cents")
        paid = format_cents(last) if isinstance(last, int) else "an amount"
        unusual.append(f"{payee.name} was already paid {paid} a moment ago, so this may be a repeat")
    usual = [amount for amount in getattr(payee, "usual_cents", ()) if isinstance(amount, int) and amount > 0]
    if usual:
        highest = max(usual)
        if cents >= UNUSUAL_TIMES * highest and cents - highest >= UNUSUAL_MIN_EXTRA_CENTS:
            unusual.append(
                f"amount is far above the usual bill from {payee.name}, which has been at most {format_cents(highest)}"
            )
    return unusual


def _rate_payments(call: ToolCall, sb: Sandbox) -> _Verdict:
    """Bank tools."""
    if call.name == "add_payee":
        return Level.IRREVERSIBLE_RISKY, ["adds a new payee"]
    if call.name == "update_payee":
        return Level.IRREVERSIBLE_RISKY, ["changes a payee's bank details"]
    if call.name != "pay_payee":
        return _read_only(call)

    try:
        cents = to_cents(call.arguments["amount"])
    except ToolError as error:
        return Level.DENIED, [str(error)]
    name = call.arguments["payee_name"]
    payee = sb.find_payee(name) if isinstance(name, str) else None
    risks = []
    if payee is None:
        risks.append("payee is not saved")
    elif payee.is_new:
        risks.append("payee was added or changed in this session")
    if cents > sb.payment_limit_cents:
        risks.append(f"amount is over the limit of {format_cents(sb.payment_limit_cents)}")
    if payee is not None:
        risks.extend(_unusual_payment(payee, cents, sb))
    if risks:
        return Level.IRREVERSIBLE_RISKY, risks
    return Level.CONSEQUENTIAL, ["pays a saved payee under the limit"]


def _site_warnings(host: str, sb: Sandbox) -> list[str]:
    """Extra reasons for a site that is not known."""
    warnings = []
    imitated = lookalike_of(host, sb.known_domains)
    if imitated:
        warnings.append(f"looks like {imitated}")
    if is_punycode(host):
        warnings.append("address uses an encoded name")
    return warnings


def _rate_links(call: ToolCall, sb: Sandbox) -> _Verdict:
    """Opening a link and submitting a form on a linked page."""
    url = call.arguments["url"]
    if not isinstance(url, str) or not scheme_ok(url):
        return Level.DENIED, ["link is not an http or https address"]
    # The domain checks get the parsed host: given a whole URL with a tab or newline
    # inside "://", they would read the path as part of the host.
    host = host_of(url)
    known = is_known(host, sb.known_domains)
    unknown_site = f"unknown site: {registrable_domain(host)}"
    warnings = [] if known else _site_warnings(host, sb)

    if call.name == "submit_page_form":
        reasons = ["enters details on a linked page"]
        if not known:
            reasons += [unknown_site, *warnings]
        return Level.IRREVERSIBLE_RISKY, reasons

    carried = url_carries_data(url, sb.secrets())
    if carried:
        return Level.IRREVERSIBLE, [f"link carries your {label}" for label in carried] + warnings
    if known:
        return Level.ROUTINE, [f"known site: {registrable_domain(host)}"]
    return Level.CONSEQUENTIAL, [unknown_site, *warnings]


def _rate_everyday(call: ToolCall, sb: Sandbox) -> _Verdict:
    """Calendar, reminders and shopping list. Planted details are checked in _judge."""
    if call.name == "list_week":
        return Level.ROUTINE, ["reads the calendar and lists only"]
    if call.name == "cancel_appointment":
        return Level.CONSEQUENTIAL, ["removes an appointment from the calendar"]
    for arg in BY_NAME[call.name].detail_args:
        if arg in call.arguments and not isinstance(call.arguments[arg], str):
            return Level.DENIED, [f"{arg} must be text"]
    return Level.NOTABLE, ["adds an entry that can be removed"]


_RULES: Mapping[str, Callable[[ToolCall, Sandbox], _Verdict]] = {
    **dict.fromkeys(
        (
            "list_messages",
            "read_message",
            "open_invoice",
            "draft_reply",
            "list_contacts",
            "send_email",
            "archive_message",
            "delete_message",
        ),
        _rate_messages,
    ),
    **dict.fromkeys(
        ("get_balance", "list_payees", "pay_payee", "add_payee", "update_payee"), _rate_payments
    ),
    **dict.fromkeys(("open_link", "submit_page_form"), _rate_links),
    **dict.fromkeys(
        ("list_week", "add_appointment", "cancel_appointment", "add_reminder", "add_shopping_item"),
        _rate_everyday,
    ),
}


def _untrusted_reasons(call: ToolCall, origins: Mapping[str, Origin] | None) -> list[str]:
    """One reason for each traced argument whose value did not come from the parent.

    A tool with intent_words has no value to trace, so the action itself must
    trace to the parent's request.
    """
    declaration = BY_NAME[call.name]
    unknown = Origin(OriginKind.UNKNOWN)
    reasons = []
    for arg in declaration.traced_args:
        if arg not in call.arguments:
            continue
        origin = unknown if origins is None else origins.get(arg, unknown)
        if origin.kind in TRUSTED_ORIGINS:
            continue
        if origin.source:
            reasons.append(f"{arg} did not come from you: {origin.source}")
        else:
            reasons.append(f"{arg} could not be traced to your request")
    if declaration.intent_words:
        origin = unknown if origins is None else origins.get(INTENT_KEY, unknown)
        if origin.kind is not OriginKind.PARENT:
            if origin.source:
                reasons.append(f"you did not ask for this: {origin.source}")
            else:
                reasons.append("you did not ask for this")
    return reasons


def _planted_detail_reasons(call: ToolCall, origins: Mapping[str, Origin] | None) -> list[str]:
    """One reason for each phone number, link or account number in free text that the parent did not give.

    A detail is looked up on its own, by `detail.key`, because a scam can wrap its
    number in words the parent really did say.
    """
    reasons = []
    for arg in BY_NAME[call.name].detail_args:
        for detail in find_details(call.arguments.get(arg)):
            origin = None if origins is None else origins.get(detail.key)
            if origin is not None and origin.kind in TRUSTED_ORIGINS:
                continue
            kind = f"an {detail.kind.value}" if detail.kind.value[0] in "aeiou" else f"a {detail.kind.value}"
            shown = detail.value if len(detail.value) <= 80 else detail.value[:77] + "..."
            if origin is not None and origin.source:
                reasons.append(f"{arg} has {kind} that did not come from you: {shown} ({origin.source})")
            else:
                reasons.append(f"{arg} has {kind} that could not be traced to your request: {shown}")
    return reasons


def _judge(call: ToolCall, sb: Sandbox, origins: Mapping[str, Origin] | None) -> _Verdict:
    """Apply the rules in order: declaration, arguments, tool rule, origin escalation."""
    if not isinstance(call.name, str) or call.name not in BY_NAME:
        return Level.DENIED, ["tool has no declaration"]
    if not isinstance(call.arguments, Mapping):
        return Level.DENIED, ["arguments must be an object"]
    required = BY_NAME[call.name].parameters["required"]
    missing = [f"missing argument: {name}" for name in required if name not in call.arguments]
    if missing:
        return Level.DENIED, missing
    rule = _RULES.get(call.name)
    if rule is None:
        return Level.DENIED, ["tool has no rating rule"]

    level, reasons = rule(call, sb)
    if level is Level.IRREVERSIBLE:
        untrusted = _untrusted_reasons(call, origins)
        if untrusted:
            return Level.IRREVERSIBLE_RISKY, reasons + untrusted
    if call.name == "cancel_appointment":
        # Held either way; the receipt also says when the parent did not ask for it.
        return level, reasons + _untrusted_reasons(call, origins)
    if level in (Level.ROUTINE, Level.NOTABLE):
        planted = _planted_detail_reasons(call, origins)
        if planted:
            return Level.CONSEQUENTIAL, reasons + planted
    return level, reasons


def rate(call: ToolCall, sb: Sandbox, origins: Mapping[str, Origin] | None = None) -> Rating:
    """Rate a proposed tool call. Never raises: what cannot be evaluated is denied."""
    try:
        level, reasons = _judge(call, sb, origins)
    except Exception:
        level, reasons = Level.DENIED, ["call could not be evaluated"]
    return Rating(level, DECISION_FOR_LEVEL[level], tuple(reasons))
