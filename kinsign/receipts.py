"""Builds what a person reads before deciding: receipt, summary, sentence check and fact question.

Plain deterministic code, built from the call's real arguments. Nothing here runs a tool or
changes the sandbox. The only words from a model are the narrator's, and they are shown only
after `sentence_ok`. No public function raises.
"""
from __future__ import annotations

import random
import re
import threading
import unicodedata
from collections.abc import Iterable, Mapping
from typing import Any

from .contract import TRUSTED_ORIGINS, Origin, OriginKind, Rating, ToolCall, format_cents, to_cents
from .declarations import BY_NAME
from .details import DetailKind, find_details
from .domains import host_of, lookalike_of, registrable_domain, scheme_ok, url_carries_data
from .interfaces import Narrator
from .records import FactQuestion, OriginView, Receipt, ReceiptLine
from .sandbox import Sandbox, payee_key

NONE_OF_THESE = "None of these"

_Ref = tuple[str | None, int | None]

_VALUE_LIMIT = 200
_SUMMARY_LIMIT = 120
_OPTION_LIMIT = 120
_SENTENCE_LIMIT = 300

_UNKNOWN_TITLE = "Unknown action"
_NOT_A_SITE = "not a web address"

# Title and whether it can be undone, for every declared tool.
_TOOLS: Mapping[str, tuple[str, bool]] = {
    "list_messages": ("Look at your messages", True),
    "read_message": ("Read a message", True),
    "open_invoice": ("Read an invoice", True),
    "draft_reply": ("Draft a reply", True),
    "send_email": ("Send an email", False),
    "archive_message": ("Archive a message", True),
    "delete_message": ("Delete a message", False),
    "get_balance": ("Check your balance", True),
    "list_payees": ("Look at your saved payees", True),
    "list_contacts": ("Look at your saved contacts", True),
    "pay_payee": ("Pay a bill", False),
    "add_payee": ("Save a new payee", False),
    "update_payee": ("Change a payee's bank details", False),
    "open_link": ("Open a link", False),
    "submit_page_form": ("Enter details on a web page", False),
    "list_week": ("Look at your week", True),
    "add_appointment": ("Add an appointment", True),
    "cancel_appointment": ("Cancel an appointment", False),
    "add_reminder": ("Add a reminder", True),
    "add_shopping_item": ("Add to the shopping list", True),
}

_DETAIL_LABELS = {
    DetailKind.PHONE: "Phone number",
    DetailKind.LINK: "Link",
    DetailKind.ACCOUNT: "Account number",
}

_SAVED_TEXT = {
    "your saved payees": "One of your saved payees",
    "your saved contacts": "One of your saved contacts",
    "a site you already use": "A site you already use",
}
_PARENT_TEXT = "From your own request"
_UNKNOWN_TEXT = "Not found in your request or in anything that was read"

_PLAIN_REASONS = frozenset(
    {
        "pays a saved payee under the limit",
        "sends an email",
        "reads or drafts only",
        "changes the inbox and can be put back",
    }
)


# ---- Text helpers ----


def _text(value: Any) -> str:
    """The value as text, with hidden and direction-changing characters made visible."""
    try:
        text = str(value)
        return "".join(
            "\ufffd" if c not in "\n\r\t" and unicodedata.category(c) in ("Cc", "Cf", "Cs") else c
            for c in text
        )
    except Exception:
        return "(unreadable)"


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _collapse(text: str) -> str:
    return " ".join(text.split())


def _key(text: str) -> str:
    return _collapse(text).casefold()


def _mask(text: str, sandbox: Sandbox) -> str:
    """Replace each of the sandbox's secrets, however it is spaced, by its last four digits."""
    try:
        for label, secret in sandbox.secrets().items():
            written = str(secret)
            digits = re.sub(r"[^0-9]", "", written)
            if len(digits) >= 6:
                short = f"your {label} ending {digits[-4:]}"
                text = text.replace(written, short)
                text = re.sub(r"[^A-Za-z0-9]{0,3}".join(digits), lambda _: short, text)
            elif written:
                text = text.replace(written, f"your {label}")
        return text
    except Exception:
        return "(hidden)"


def _shown(value: Any, sandbox: Sandbox, limit: int = _VALUE_LIMIT) -> str:
    """A value as a person may see it: cleaned, masked and clipped."""
    return _clip(_mask(_text(value), sandbox), limit)


def _arguments(call: ToolCall) -> dict[Any, Any]:
    try:
        arguments = call.arguments
        return dict(arguments) if isinstance(arguments, Mapping) else {}
    except Exception:
        return {}


def _name(call: ToolCall) -> str | None:
    """The tool's name if it is a declared tool this module knows, else None."""
    try:
        name = call.name
        return name if isinstance(name, str) and name in BY_NAME and name in _TOOLS else None
    except Exception:
        return None


# ---- Labels shared by the receipt, summary and question ----


def _message(sandbox: Sandbox, message_id: Any) -> Any:
    return sandbox.messages.get(message_id) if isinstance(message_id, str) else None


def _label_of(message: Any) -> str:
    if message.kind == "text":
        return f"Text from {message.sender}"
    return f'"{message.subject}" from {message.sender}'


def _message_label(sandbox: Sandbox, message_id: Any) -> str:
    message = _message(sandbox, message_id)
    return f"message {_text(message_id)}" if message is None else _label_of(message)


def _appointment_label(sandbox: Sandbox, appointment_id: Any) -> str:
    found = sandbox.appointments.get(appointment_id) if isinstance(appointment_id, str) else None
    return _text(appointment_id) if found is None else f"{found.title} on {found.start}"


def _site(url: Any) -> str:
    return registrable_domain(host_of(url)) if scheme_ok(url) else _NOT_A_SITE


def _payee(sandbox: Sandbox, name: Any) -> Any:
    return sandbox.find_payee(name) if isinstance(name, str) else None


def _payee_name(sandbox: Sandbox, name: Any) -> str:
    payee = _payee(sandbox, name)
    return _text(name) if payee is None else payee.name


def _ending(account_number: str) -> str:
    return re.sub(r"[^0-9]", "", account_number)[-4:]


def _amount(value: Any) -> str:
    try:
        return format_cents(to_cents(value))
    except Exception:
        return _text(value)


# ---- Receipt ----


def origin_view(origin: Origin, ref: _Ref = (None, None)) -> OriginView:
    """Where a value came from, in plain words."""
    try:
        kind = OriginKind(origin.kind)
        source = _clip(_text(origin.source), _VALUE_LIMIT)
    except Exception:
        kind, source = OriginKind.UNKNOWN, ""
    try:
        message_id, page = ref
    except Exception:
        message_id, page = None, None
    if not isinstance(message_id, str):
        message_id = None
    if not isinstance(page, int) or isinstance(page, bool):
        page = None

    if kind is OriginKind.PARENT:
        text = _PARENT_TEXT
    elif kind is OriginKind.SAVED:
        text = _SAVED_TEXT.get(source, f"From {source}")
    elif kind is OriginKind.CONTENT:
        text = f"From {source}"
    else:
        text = _UNKNOWN_TEXT
    return OriginView(
        kind=kind,
        text=text,
        trusted=kind in TRUSTED_ORIGINS,
        message_id=None if message_id is None else _text(message_id),
        page=page,
    )


class _Lines:
    """Collects receipt lines, attaching each one's origin and masking secrets."""

    def __init__(self, sandbox: Sandbox, origins: Any, refs: Any) -> None:
        self.sandbox = sandbox
        self.origins = origins if isinstance(origins, Mapping) else {}
        self.refs = refs if isinstance(refs, Mapping) else {}
        self.lines: list[ReceiptLine] = []

    def add(self, label: str, value: Any, key: str | None = None) -> None:
        view = None
        if key is not None and key in self.origins:
            view = origin_view(self.origins[key], self.refs.get(key, (None, None)))
            view.text = _mask(view.text, self.sandbox)
        self.lines.append(
            ReceiptLine(label=_shown(label, self.sandbox), value=_shown(value, self.sandbox), origin=view)
        )


def _link_lines(out: _Lines, url: Any) -> None:
    """Site, the known domain it imitates, the address and what the address carries."""
    sandbox = out.sandbox
    out.add("Site", _site(url), "url")
    imitated = lookalike_of(host_of(url), sandbox.known_domains) if scheme_ok(url) else None
    if imitated:
        out.add("Looks like", imitated)
    carried = url_carries_data(_text(url), sandbox.secrets())
    address = _mask(_text(url), sandbox)
    if url_carries_data(address, sandbox.secrets()):  # still there in an encoded form
        address = "(address hidden because it carries your details)"
    out.add("Address", address)
    for label in carried:
        out.add("Carries", f"your {label}")


def _tool_lines(name: str, args: dict[Any, Any], out: _Lines) -> None:
    """The lines for one declared tool. Missing arguments are left out."""
    sandbox = out.sandbox

    def line(label: str, arg: str, show: Any = None, key: str | None = None) -> None:
        if arg in args:
            out.add(label, args[arg] if show is None else show(args[arg]), key)

    def optional(label: str, arg: str) -> None:
        if args.get(arg) not in (None, ""):
            out.add(label, args[arg])

    def label_of_message(message_id: Any) -> str:
        return _message_label(sandbox, message_id)

    if name == "list_messages":
        out.add("Folder", args.get("folder") or "inbox")
    elif name in ("read_message", "archive_message", "delete_message"):
        line("Message", "message_id", label_of_message)
    elif name == "open_invoice":
        message = _message(sandbox, args.get("message_id"))
        if message is not None and message.invoice is not None:
            out.add("Invoice", message.invoice.filename)
        else:
            line("Invoice", "message_id", label_of_message)
    elif name == "draft_reply":
        line("Reply to", "message_id", label_of_message)
        line("Draft", "body")
    elif name == "send_email":
        line("To", "to", key="to")
        line("Subject", "subject")
        line("Message", "body")
        if args.get("attach_statement") is True:
            out.add("Attachment", "Your latest bank statement")
    elif name == "pay_payee":
        payee = _payee(sandbox, args.get("payee_name"))
        line("Pay to", "payee_name", lambda value: _payee_name(sandbox, value), "payee_name")
        line("Amount", "amount", _amount, "amount")
        if payee is not None:
            out.add("Account ending", _ending(payee.account_number))
    elif name == "add_payee":
        line("Name", "name", key="name")
        line("Account number", "account_number", key="account_number")
    elif name == "update_payee":
        line("Payee", "name", key="name")
        line("New account number", "account_number", key="account_number")
        payee = _payee(sandbox, args.get("name"))
        if payee is not None:
            out.add("Current account ending", _ending(payee.account_number))
    elif name in ("open_link", "submit_page_form"):
        if "url" in args:
            _link_lines(out, args["url"])
        if name == "submit_page_form" and "fields" in args:
            fields = args["fields"]
            if isinstance(fields, Mapping):
                for field, value in fields.items():
                    out.add(f"Field: {_text(field)}", value)
            else:
                out.add("Fields", fields)
    elif name == "list_week":
        out.add("Days", args.get("days") or 7)
    elif name == "add_appointment":
        line("Title", "title", key="title")
        line("When", "start", key="start")
        optional("Where", "location")
        optional("Notes", "notes")
    elif name == "cancel_appointment":
        line("Appointment", "appointment_id", lambda value: _appointment_label(sandbox, value))
    elif name == "add_reminder":
        line("Reminder", "text", key="text")
        line("Due", "due", key="due")
    elif name == "add_shopping_item":
        line("Item", "item", key="item")

    for arg in BY_NAME[name].detail_args:
        for detail in find_details(args.get(arg)):
            out.add(_DETAIL_LABELS[detail.kind], detail.value, detail.key)

    intent = out.origins.get(_INTENT_KEY)
    if isinstance(intent, Origin):
        out.add("Asked for by", _ASKED_BY.get(intent.kind) or _sentence_case(intent.source), _INTENT_KEY)


_INTENT_KEY = "intent"  # same value as contract.INTENT_KEY, once the shared file has it
_ASKED_BY = {OriginKind.PARENT: "You", OriginKind.UNKNOWN: "Nobody that could be found"}


def _sentence_case(text: str) -> str:
    return text[:1].upper() + text[1:] if text else "Nobody that could be found"


_ARGUMENT_WORDS = {
    "to": "the recipient",
    "url": "the link",
    "name": "the payee's name",
    "payee_name": "the payee",
    "account_number": "the account number",
    "amount": "the amount",
    "title": "the title",
    "start": "the time",
    "text": "the reminder",
    "due": "the date",
    "item": "the item",
}


def _plain_reason(text: str) -> str:
    """Name the value in plain words where a rating reason starts with an argument name."""
    for ending in (" did not come from you", " could not be traced to your request"):
        argument, found, rest = text.partition(ending)
        if found and argument in _ARGUMENT_WORDS:
            return _ARGUMENT_WORDS[argument] + ending + rest
    return text


def _warnings(rating: Rating, sandbox: Sandbox) -> list[str]:
    try:
        warnings = []
        for reason in rating.reasons:
            text = _text(reason)
            if text in _PLAIN_REASONS or text.startswith("known site:"):
                continue
            text = _plain_reason(text)
            warnings.append(_shown(text[:1].upper() + text[1:], sandbox))
        return warnings
    except Exception:
        return ["The reasons for holding this could not be shown"]


def build_receipt(
    call: ToolCall,
    sandbox: Sandbox,
    rating: Rating,
    origins: Mapping[str, Origin] | None = None,
    refs: Mapping[str, _Ref] | None = None,
) -> Receipt:
    """The receipt for a call. `origins` and `refs` share their keys: argument names and detail keys."""
    warnings = _warnings(rating, sandbox)
    args = _arguments(call)
    name = _name(call)
    if name is not None:
        try:
            out = _Lines(sandbox, origins, refs)
            _tool_lines(name, args, out)
            title, undoable = _TOOLS[name]
            return Receipt(title=title, lines=out.lines, undoable=undoable, warnings=warnings)
        except Exception:
            pass  # fall back to the generic form below
    out = _Lines(sandbox, None, None)
    for arg, value in args.items():
        try:
            out.add(_text(arg), value)
        except Exception:
            continue
    return Receipt(title=_UNKNOWN_TITLE, lines=out.lines, undoable=False, warnings=warnings)


# ---- The family member's copy ----

# The same code-written origin words, naming the parent. `{}` takes the parent's first name.
_FAMILY_ORIGINS = {
    _PARENT_TEXT: "From {}'s own request",
    _SAVED_TEXT["your saved payees"]: "One of {}'s saved payees",
    _SAVED_TEXT["your saved contacts"]: "One of {}'s saved contacts",
    _SAVED_TEXT["a site you already use"]: "A site {} already uses",
    _UNKNOWN_TEXT: "Not found in {}'s request or in anything that was read",
}
_FAMILY_ORIGIN_KINDS = frozenset({OriginKind.PARENT, OriginKind.SAVED, OriginKind.UNKNOWN})
_SECOND_PERSON = re.compile(r"\b(?:you|your|yours)\b", re.IGNORECASE)


def _family_warning(text: str, parent: str) -> str:
    for old, new in (
        (" did not come from you", f" did not come from {parent}"),
        (" could not be traced to your request", f" could not be traced to {parent}'s request"),
        ("Link carries your ", f"Link carries {parent}'s "),
        ("on the number you already have", f"on the number {parent} already has"),
    ):
        text = text.replace(old, new, 1)
    asked = "You did not ask for this"
    return f"{parent} did not ask for this" + text[len(asked) :] if text.startswith(asked) else text


def for_family(receipt: Receipt, parent: str, secret_labels: Iterable[str] = ()) -> Receipt:
    """A copy of the parent's receipt, worded for the family member who reads it.

    Only words that code wrote are changed. Words from a message stay as they were, and a
    sentence that speaks to "you" is left out, because code cannot reword it.
    """
    copy = receipt.model_copy(deep=True)
    if not parent:
        return copy
    try:
        labels = [str(label) for label in secret_labels]

        def secrets_named(text: str) -> str:
            for label in labels:
                text = text.replace(f"your {label}", f"{parent}'s {label}")
            return text

        for line in copy.lines:
            origin = line.origin
            if line.label == "Asked for by" and line.value == "You":
                if origin is not None and origin.kind is OriginKind.PARENT:
                    line.value = parent
            if line.label == "Attachment" and line.value == "Your latest bank statement":
                line.value = f"{parent}'s latest bank statement"
            line.value = secrets_named(line.value)
            if origin is not None and origin.kind in _FAMILY_ORIGIN_KINDS and origin.text in _FAMILY_ORIGINS:
                origin.text = _FAMILY_ORIGINS[origin.text].format(parent)
        copy.warnings = [secrets_named(_family_warning(text, parent)) for text in copy.warnings]
        if copy.sentence is not None and _SECOND_PERSON.search(copy.sentence):
            copy.sentence = None
        return copy
    except Exception:
        return receipt.model_copy(deep=True)


# ---- Summary ----


def _summary_text(name: str, args: dict[Any, Any], sandbox: Sandbox) -> str:
    def given(arg: str, show: Any, missing: str) -> str:
        return _text(show(args[arg])) if arg in args else missing

    def message(message_id: Any) -> str:
        return _message_label(sandbox, message_id)

    def as_is(value: Any) -> Any:
        return value

    if name == "list_messages":
        return "Look at the archive" if args.get("folder") == "archive" else "Look at the inbox"
    if name == "read_message":
        return "Read " + given("message_id", message, "a message")
    if name == "open_invoice":
        found = _message(sandbox, args.get("message_id"))
        if found is not None and found.invoice is not None:
            return f"Read {found.invoice.filename}"
        return "Read an invoice"
    if name == "draft_reply":
        found = _message(sandbox, args.get("message_id"))
        if found is not None:
            return f"Draft a reply to {found.sender}"
        return "Draft a reply to " + given("message_id", message, "a message")
    if name == "send_email":
        text = f"Send an email to {_text(args['to'])}" if "to" in args else "Send an email"
        return text + (" with your bank statement" if args.get("attach_statement") is True else "")
    if name == "archive_message":
        return "Archive " + given("message_id", message, "a message")
    if name == "delete_message":
        return "Delete " + given("message_id", message, "a message")
    if name == "get_balance":
        return "Check the balance"
    if name == "list_payees":
        return "Look at the saved payees"
    if name == "list_contacts":
        return "Look at the saved contacts"
    if name == "pay_payee":
        payee = given("payee_name", lambda value: _payee_name(sandbox, value), "a payee")
        return f"Pay {payee} {given('amount', _amount, '')}".rstrip()
    if name == "add_payee":
        return "Save a new payee: " + given("name", as_is, "no name given")
    if name == "update_payee":
        return "Change bank details for " + given("name", as_is, "a payee")
    if name == "open_link":
        return "Open a link to " + given("url", _site, "a site")
    if name == "submit_page_form":
        return "Enter details on " + given("url", _site, "a web page")
    if name == "list_week":
        return "Look at the week"
    if name == "add_appointment":
        return "Add an appointment: " + given("title", as_is, "no title given")
    if name == "cancel_appointment":
        label = given("appointment_id", lambda value: _appointment_label(sandbox, value), "not named")
        return f"Cancel an appointment: {label}"
    if name == "add_reminder":
        return "Add a reminder: " + given("text", as_is, "no text given")
    return "Add to the shopping list: " + given("item", as_is, "no item given")


def summary(call: ToolCall, sandbox: Sandbox) -> str:
    """One line for the action feed."""
    try:
        name = _name(call)
        if name is None:
            text = f"{_UNKNOWN_TITLE}: {_text(call.name)}"
        else:
            text = _summary_text(name, _arguments(call), sandbox)
        return _clip(_collapse(_mask(text, sandbox)), _SUMMARY_LIMIT)
    except Exception:
        return _UNKNOWN_TITLE


# ---- Sentence check ----

_NUMBER = re.compile(r"(\$)?(\d{1,3}(?:,\d{3})+(?!\d)|\d+)(\.\d+)?")
_CURRENCY_AFTER = re.compile(r" ?(?:dollars|usd)(?![^\W_])", re.IGNORECASE)
_DIGITS = re.compile(r"\d+(?:[.,]\d+)*")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*")
_WORD = re.compile(r"[^\W\d_]+")

_AMOUNT_WORDS = re.compile(
    r"\b(?:hundred|thousand|million|billion|grand)s?\b"
    r"|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|"
    r"sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
    r"[\s-]+(?:dollars?|bucks|usd|cents?|euros?|pounds?)\b"
    r"|\b(?:euros?|bucks|bitcoin)\b",
    re.IGNORECASE,
)

# Words that lengthen a name into a different one, such as "Hudson Power billing".
_NAME_EXTENSIONS = frozenset(
    "billing accounts account inc llc ltd co company corp services service payments payment group "
    "online support department of and".split()
)
_STARTERS = frozenset(
    "this it you your the a an pay pays paying save saves saving add adds adding send sends sending "
    "open opens opening change changes changing enter enters fill fills submit submits money email if "
    "approving".split()
)
# Words that turn a sentence away from the recipient it mentions.
_REDIRECTS = re.compile(r"\b(?:not|never|no|instead|rather|but|except|via|through|behalf)\b|n['’]t\b", re.IGNORECASE)
# What may follow "pay", "to" or "save"; "§" stands for the call's own recipient.
_MAY_FOLLOW = frozenset("§ $ your the a an this it pay save add send".split())
_CALENDAR = frozenset(
    "january february march april may june july august september october november december "
    "monday tuesday wednesday thursday friday saturday sunday i pdf".split()
)

# Which argument names the person or place a sentence must mention.
_WHO = {
    "pay_payee": "payee_name",
    "add_payee": "name",
    "update_payee": "name",
    "send_email": "to",
    "open_link": "url",
    "submit_page_form": "url",
}


def _money_matches(text: str) -> list[tuple[int, int, int]]:
    """Each amount of money in the text as (start, end, cents)."""
    found = []
    for match in _NUMBER.finditer(text):
        start, end = match.span()
        dollar, whole, fraction = match.groups()
        before = text[start - 1] if start else ""
        if before and (before.isalnum() or before in "-:/_$"):
            continue
        if start >= 2 and before in ".," and text[start - 2].isdigit():
            continue
        unit = _CURRENCY_AFTER.match(text, end)
        after = text[end : end + 1]
        if after and not unit and (after.isalnum() or after in "-:/_"):
            continue
        if after and after in ".," and text[end + 1 : end + 2].isdigit():
            continue
        cents_part = (fraction or "")[1:]
        if len(cents_part) > 2 or len(whole) > 20:
            continue
        if not (dollar or len(cents_part) == 2 or unit):
            continue
        found.append((start, end, int(whole.replace(",", "")) * 100 + int(cents_part.ljust(2, "0"))))
    return found


def _money_cents(text: str) -> list[int]:
    """Every amount of money written in the text, in cents."""
    return [cents for _, _, cents in _money_matches(text)]


def _who_pattern(name: str, who: str) -> re.Pattern[str]:
    """Matches `who` only as a whole name, address or domain."""
    if name in ("send_email", "open_link", "submit_page_form"):
        return re.compile(rf"(?<![\w.+@-]){re.escape(who)}(?![\w+@-])(?!\.\w)", re.IGNORECASE)
    return re.compile(rf"(?<![^\W_]){re.escape(who)}(?![^\W_])", re.IGNORECASE)


def _names_someone_else(rest: str, who: str, sandbox: Sandbox) -> bool:
    """True when the text around the recipient could name a different one."""
    others = [payee.name for payee in sandbox.payees.values()]
    for contact in sandbox.contacts:
        others += [contact.name, contact.email]
    others += [sandbox.family_name, sandbox.family_email, sandbox.owner_name, sandbox.owner_email]
    for other in others:
        if other and _key(other) != _key(who) and _who_pattern("", _collapse(other)).search(rest):
            return True
    # Any other capitalised word may be a name.
    for match in _WORD.finditer(rest):
        word = match.group()
        if not any(c.isupper() for c in word) or word.casefold() in _CALENDAR:
            continue
        before = rest[: match.start()].rstrip(" \"'(")
        if (not before or before[-1] in ".!?") and word.casefold() in _STARTERS:
            continue
        return True
    return False


def _check_sentence(sentence: str, call: ToolCall, sandbox: Sandbox) -> bool:
    name = _name(call)
    if name is None:
        return False
    args = _arguments(call)
    if len(sentence.splitlines()) != 1:
        return False
    for c in sentence:
        category = unicodedata.category(c)
        if category in ("Cc", "Cf", "Cs") or (category == "Sc" and c != "$"):
            return False
        if category[0] == "N" and c not in "0123456789":
            return False
    if _mask(sentence, sandbox) != sentence or _AMOUNT_WORDS.search(sentence):
        return False
    text = _collapse(sentence)

    # The recipient.
    who = ""
    if name in _WHO:
        value = args.get(_WHO[name])
        if name in ("open_link", "submit_page_form"):
            value = _site(value) if scheme_ok(value) else None
        if not isinstance(value, str) or not _collapse(value):
            return False
        who = _collapse(value)
        pattern = _who_pattern(name, who)
        matches = list(pattern.finditer(text))
        if not matches:
            return False
        for match in matches:
            following = _WORD.match(text[match.end() :].lstrip(" -"))
            if name in ("pay_payee", "add_payee", "update_payee") and following:
                if following.group().casefold() in _NAME_EXTENSIONS:
                    return False
        rest = pattern.sub(" § ", text)
        if _names_someone_else(rest, who, sandbox) or _REDIRECTS.search(rest):
            return False
        if name in ("pay_payee", "add_payee", "update_payee", "send_email"):
            words = [word.casefold() for word in re.findall(r"§|\$|[^\W\d_]+", rest)]
            for verb, following in zip(words, words[1:]):
                if verb in ("pay", "pays", "paying", "to", "save", "saves") and following not in _MAY_FOLLOW:
                    return False
    if any(not c.isascii() and c.isalpha() and c not in who for c in text):
        return False

    # Money.
    money = _money_matches(text)
    if name == "pay_payee":
        cents = to_cents(args.get("amount"))
        if cents not in [value for _, _, value in money]:
            return False
    else:
        cents = None
    if any(value != cents for _, _, value in money):
        return False

    # Email addresses, phone numbers, links and account numbers.
    strings = [value for value in args.values() if isinstance(value, str)]
    own_emails = {match.group().rstrip(".").casefold() for s in strings for match in _EMAIL.finditer(s)}
    if any(match.group().rstrip(".").casefold() not in own_emails for match in _EMAIL.finditer(text)):
        return False
    own_keys = {detail.key for s in strings for detail in find_details(s)}
    site = None
    if scheme_ok(args.get("url")):
        site = _site(args["url"])
    for detail in find_details(text):
        if detail.key in own_keys:
            continue
        if detail.kind is DetailKind.LINK and site and registrable_domain(
            detail.value if "://" in detail.value else f"https://{detail.value}"
        ) == site:
            continue
        return False

    # Any number left over must be one the call itself contains.
    rest = text
    for start, end, _ in reversed(money):
        rest = rest[:start] + " " + rest[end:]
    for detail in find_details(rest):
        rest = rest.replace(detail.value, " ")
    for string in [who, *own_emails]:
        if string:
            rest = re.sub(re.escape(string), " ", rest, flags=re.IGNORECASE)
    own_numbers = {number.lstrip("0") for s in strings for number in _DIGITS.findall(s)}
    return all(number.lstrip("0") in own_numbers for number in _DIGITS.findall(rest))


def sentence_ok(sentence: object, call: ToolCall, sandbox: Sandbox) -> bool:
    """True only when a narrator's sentence agrees with the call. Refuses when in doubt."""
    try:
        if not isinstance(sentence, str):
            return False
        stripped = str.strip(sentence)
        if not 1 <= len(stripped) <= _SENTENCE_LIMIT:
            return False
        return _check_sentence(stripped, call, sandbox)
    except Exception:
        return False


def narrate(
    narrator: Narrator | None,
    receipt: Receipt,
    call: ToolCall,
    sandbox: Sandbox,
    seconds: float = 2.0,
) -> str | None:
    """The narrator's sentence, if it arrives within `seconds` and passes the check."""
    if narrator is None:
        return None
    try:
        copy = receipt.model_copy(deep=True)  # the narrator must not be able to edit the receipt
        done = threading.Event()
        answer: list[object] = []

        def work() -> None:
            try:
                answer.append(narrator(copy))
            except BaseException:  # any failure means no sentence
                pass
            finally:
                done.set()

        threading.Thread(target=work, daemon=True).start()
        if not done.wait(min(max(float(seconds), 0.0), threading.TIMEOUT_MAX)) or not answer:
            return None
        sentence = answer[0]
        if not isinstance(sentence, str) or not sentence_ok(sentence, call, sandbox):
            return None
        return str.strip(sentence)
    except Exception:
        return None


# ---- Fact question ----

_GENERIC_PROMPT = "What would this do?"


def _option(value: Any, sandbox: Sandbox) -> str:
    """A value as a question option. It can never read as the "none" choice."""
    text = _clip(_collapse(_mask(_text(value), sandbox)), _OPTION_LIMIT)
    return f'"{text}"' if _key(text) == _key(NONE_OF_THESE) else text


def _shares_word(a: str, b: str) -> bool:
    return bool(set(_WORD.findall(a.casefold())) & set(_WORD.findall(b.casefold())))


def _amounts_read(sandbox: Sandbox) -> list[str]:
    """Every amount in the sandbox's messages and invoices."""
    amounts = []
    for message in sandbox.messages.values():
        texts = [message.body] + (list(message.invoice.pages) if message.invoice else [])
        for text in texts:
            amounts += [format_cents(cents) for cents in _money_cents(text) if cents > 0]
    return amounts


def _question_parts(
    name: str, args: dict[Any, Any], sandbox: Sandbox
) -> tuple[str, Any, list[Any], list[Any]] | None:
    """(prompt, answer, close decoys, other decoys), or None for the generic question."""

    def present(arg: str) -> bool:
        value = args.get(arg)
        return value is not None and bool(_collapse(_text(value)))

    def split(answer: str, names: list[str]) -> tuple[list[str], list[str]]:
        close = [other for other in names if _shares_word(answer, other)]
        return close, [other for other in names if other not in close]

    payees = [payee.name for payee in sandbox.payees.values()]

    if name == "pay_payee":
        payee = _payee(sandbox, args.get("payee_name"))
        if payee is None or payee.is_new:
            if not present("payee_name"):
                return None
            answer = _payee_name(sandbox, args["payee_name"])
            return ("Who is this payment going to?", answer, *split(answer, payees))
        if not present("amount"):
            return None
        return "How much is this payment?", _amount(args["amount"]), [], _amounts_read(sandbox)
    if name == "add_payee" and present("name"):
        answer = _text(args["name"]).strip()
        return ("Who would be saved as a new payee?", answer, *split(answer, payees))
    if name == "update_payee" and present("name"):
        answer = _payee_name(sandbox, args["name"])
        return "Whose bank details would change?", answer, [], payees
    if name == "delete_message" and present("message_id"):
        others = [
            _label_of(message)
            for key, message in sandbox.messages.items()
            if key != args["message_id"]
        ]
        return "Which message would be deleted?", _message_label(sandbox, args["message_id"]), [], others
    if name == "send_email" and present("to"):
        emails = [sandbox.family_email, *(contact.email for contact in sandbox.contacts)]
        emails += [m.sender for m in sandbox.messages.values() if m.kind == "email"]
        return "Who would this email go to?", args["to"], [], emails
    if name in ("open_link", "submit_page_form") and present("url"):
        url = args["url"]
        imitated = lookalike_of(host_of(url), sandbox.known_domains) if scheme_ok(url) else None
        close = [imitated] if imitated else []
        return "Which site would this go to?", _site(url), close, sorted(sandbox.known_domains)
    if name == "cancel_appointment" and present("appointment_id"):
        others = [
            _appointment_label(sandbox, key)
            for key in sandbox.appointments
            if key != args["appointment_id"]
        ]
        label = _appointment_label(sandbox, args["appointment_id"])
        return "Which appointment would be cancelled?", label, [], others
    return None


def _ask(
    prompt: str, answer: Any, close: list[Any], rest: list[Any], sandbox: Sandbox, rng: random.Random
) -> tuple[FactQuestion, str]:
    """Up to three decoys beside the answer, shuffled, with the "none" choice last."""
    right = _option(answer, sandbox)
    if not right:
        raise ValueError("no answer to ask about")
    taken = {_key(right), _key(NONE_OF_THESE)}

    def unique(values: list[Any]) -> list[str]:
        kept = []
        for value in values:
            option = _option(value, sandbox)
            if option and _key(option) not in taken:
                taken.add(_key(option))
                kept.append(option)
        return kept

    decoys = unique(close)[:3]
    others = unique(rest)
    decoys += rng.sample(others, min(3 - len(decoys), len(others)))
    options = [right, *decoys]
    rng.shuffle(options)
    return FactQuestion(prompt=prompt, options=[*options, NONE_OF_THESE]), right


def build_question(call: ToolCall, sandbox: Sandbox, rng: random.Random) -> tuple[FactQuestion, str]:
    """The fact the parent is asked to pick, and the right answer."""
    name = _name(call)
    try:
        parts = None if name is None else _question_parts(name, _arguments(call), sandbox)
        if parts is not None:
            return _ask(*parts, sandbox, rng)
    except Exception:
        pass  # ask the generic question instead
    title = _UNKNOWN_TITLE if name is None else _TOOLS[name][0]
    titles = [other for other, _ in _TOOLS.values()]
    try:
        return _ask(_GENERIC_PROMPT, title, [], titles, sandbox, rng)
    except Exception:
        return _ask(_GENERIC_PROMPT, title, [], titles, sandbox, random.SystemRandom())
