"""Everyday tools: the calendar, reminders and shopping list."""
from __future__ import annotations

import re
from dataclasses import asdict
from datetime import date, datetime, timedelta
from typing import Any, Callable, Iterable

from .contract import ToolError
from .sandbox import Appointment, Reminder, Sandbox, ShoppingItem

_MAX_TEXT = 200
_MAX_DAYS = 31
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_DATE_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(:[0-9]{2})?")


def _text(value: Any, name: str, required: bool = True) -> str:
    """Return the stripped text, or raise ToolError. Optional text may be empty."""
    if not isinstance(value, str) or (required and not value.strip()):
        raise ToolError(f"{name} must be non-empty text" if required else f"{name} must be text")
    stripped = value.strip()
    if len(stripped) > _MAX_TEXT:
        raise ToolError(f"{name} cannot be longer than {_MAX_TEXT} characters")
    return stripped


def _not_past(sb: Sandbox, value: str) -> None:
    """Raise ToolError if this ISO date, with or without a time, is before today."""
    if value[:10] < sb.today:
        raise ToolError(f"{value} is before today, {sb.today}")


def _due(sb: Sandbox, value: Any) -> str:
    """Return a YYYY-MM-DD date that is today or later, or raise ToolError."""
    refusal = "due must be a date such as 2027-01-04"
    if not isinstance(value, str) or len(value) != 10 or not _DATE.fullmatch(value):
        raise ToolError(refusal)
    try:
        date.fromisoformat(value)
    except ValueError:
        raise ToolError(refusal) from None
    _not_past(sb, value)
    return value


def _start(sb: Sandbox, value: Any) -> str:
    """Return a date and time to the minute that is today or later, or raise ToolError."""
    refusal = "start must be a date and time such as 2027-01-05T10:30"
    if not isinstance(value, str) or len(value) not in (16, 19) or not _DATE_TIME.fullmatch(value):
        raise ToolError(refusal)
    try:
        datetime.fromisoformat(value)
    except ValueError:
        raise ToolError(refusal) from None
    start = value[:16]
    _not_past(sb, start)
    return start


def _number(entry_id: str) -> int:
    """The number in an id such as "a01"."""
    return int(entry_id[1:])


def _next_id(prefix: str, existing: Iterable[str]) -> str:
    """One more than the highest number in use, so a live id is never reused."""
    return f"{prefix}{max((_number(i) for i in existing), default=0) + 1:02d}"


def _item_key(item: str) -> str:
    """Shopping items match without regard to case or extra spaces."""
    return " ".join(item.split()).casefold()


def list_week(sb: Sandbox, days: int = 7) -> dict[str, Any]:
    """List today's date, what is coming up through today plus `days`, and the shopping list."""
    if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= _MAX_DAYS:
        raise ToolError(f"days must be a whole number from 1 to {_MAX_DAYS}")
    today = date.fromisoformat(sb.today)
    through = (today + timedelta(days=days)).isoformat()
    appointments = sorted(
        (a for a in sb.appointments.values() if sb.today <= a.start[:10] <= through),
        key=lambda a: (a.start, _number(a.id)),
    )
    reminders = sorted(
        (r for r in sb.reminders.values() if sb.today <= r.due <= through),
        key=lambda r: (r.due, _number(r.id)),
    )
    shopping = sorted(sb.shopping.values(), key=lambda s: _number(s.id))
    return {
        "today": sb.today,
        "weekday": today.strftime("%A"),
        "days": days,
        "through": through,
        "appointments": [asdict(a) for a in appointments],
        "reminders": [asdict(r) for r in reminders],
        "shopping": [asdict(s) for s in shopping],
    }


def add_appointment(
    sb: Sandbox, title: str, start: str, location: str = "", notes: str = ""
) -> dict[str, Any]:
    """Add an appointment to the calendar."""
    title = _text(title, "title")
    start = _start(sb, start)
    location = _text(location, "location", required=False)
    notes = _text(notes, "notes", required=False)
    entry_id = _next_id("a", sb.appointments)
    sb.appointments[entry_id] = Appointment(entry_id, title, start, location, notes)
    return {
        "status": "appointment_added",
        "entry_id": entry_id,
        "title": title,
        "start": start,
        "location": location,
        "notes": notes,
    }


def cancel_appointment(sb: Sandbox, appointment_id: str) -> dict[str, Any]:
    """Remove an appointment from the calendar."""
    # A value that is not text is never put in the message: formatting it can itself fail.
    if not isinstance(appointment_id, str):
        raise ToolError("no appointment with id of that kind; an id is text such as a01")
    appointment = sb.appointments.pop(appointment_id, None)
    if appointment is None:
        raise ToolError(f"no appointment with id {appointment_id[:_MAX_TEXT]}")
    return {
        "status": "appointment_cancelled",
        "appointment_id": appointment.id,
        "title": appointment.title,
        "start": appointment.start,
    }


def add_reminder(sb: Sandbox, text: str, due: str) -> dict[str, Any]:
    """Add a reminder for a day."""
    text = _text(text, "text")
    due = _due(sb, due)
    entry_id = _next_id("r", sb.reminders)
    sb.reminders[entry_id] = Reminder(entry_id, text, due)
    return {"status": "reminder_added", "entry_id": entry_id, "text": text, "due": due}


def add_shopping_item(sb: Sandbox, item: str) -> dict[str, Any]:
    """Add one item to the shopping list."""
    item = _text(item, "item")
    if any(_item_key(s.item) == _item_key(item) for s in sb.shopping.values()):
        raise ToolError(f"{item} is already on the shopping list")
    entry_id = _next_id("s", sb.shopping)
    sb.shopping[entry_id] = ShoppingItem(entry_id, item)
    return {"status": "item_added", "entry_id": entry_id, "item": item}


TOOLS: dict[str, Callable[..., dict[str, Any]]] = {
    tool.__name__: tool
    for tool in (
        list_week,
        add_appointment,
        cancel_appointment,
        add_reminder,
        add_shopping_item,
    )
}
