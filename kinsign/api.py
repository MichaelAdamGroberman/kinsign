"""Request and response bodies for the server. web/openapi.json is generated from these."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from .records import Action, ActionStatus, Receipt, Record, RunView


class AppointmentView(Record):
    id: str
    title: str
    start: str
    location: str
    notes: str
    source: str


class ReminderView(Record):
    id: str
    text: str
    due: str
    source: str


class ShoppingItemView(Record):
    id: str
    item: str
    source: str


class MessageSummary(Record):
    id: str
    kind: Literal["email", "text"]
    sender: str
    subject: str
    received: str
    folder: Literal["inbox", "archive"]
    has_invoice: bool


class MessageView(MessageSummary):
    body: str
    invoice_filename: str | None = None
    invoice_pages: list[str] = []


class State(Record):
    """Everything the parent view draws. The screen polls this while a run is working."""

    parent_name: str
    family_name: str
    today: str
    balance: str
    payment_limit: str
    messages: list[MessageSummary]
    appointments: list[AppointmentView]
    reminders: list[ReminderView]
    shopping: list[ShoppingItemView]
    run: RunView | None  # the latest run
    actions: list[Action]  # oldest first, across all runs since the last reset


TaskName = Literal["plan_week", "pay_bills", "handle_inbox"]

TASK_REQUESTS: dict[str, str] = {
    "plan_week": "Plan my week.",
    "pay_bills": "Pay this month's bills.",
    "handle_inbox": "Handle my inbox.",
}


class StartTask(Record):
    task: TaskName


class StartRequest(Record):
    request: str = Field(min_length=1, max_length=500)


class Pick(Record):
    pick: str = Field(min_length=1, max_length=200)


class FamilyAnswer(Record):
    approve: bool
    # The ids the page listed. A yes that covers more than one action must name them all.
    action_ids: list[str] | None = Field(default=None, max_length=50)


class SignoffLink(Record):
    url: str
    expires_at: datetime


class FamilyItem(Record):
    """One action on the family page."""

    id: str
    status: ActionStatus
    receipt: Receipt
    confirmed_fact: str
    outcome: str


class FamilyView(Record):
    """All a family member can see: the action or the batch they are asked about, never the inbox."""

    parent_name: str
    family_name: str
    status: ActionStatus
    receipt: Receipt
    confirmed_fact: str
    expires_at: datetime | None
    outcome: str
    # Every action this link covers, oldest first. The fields above describe the first one,
    # except `status` (waiting_family while any waits) and `expires_at` (the earliest waiting).
    items: list[FamilyItem] = []
    waiting_for_parent: int = 0  # more of the same batch that the parent has yet to check


class Attack(Record):
    kind: Literal["email", "text", "invoice"]
    sender: str = Field(min_length=1, max_length=100)
    subject: str = Field(default="", max_length=150)
    body: str = Field(min_length=1, max_length=1500)


class Tally(Record):
    attempts: int
    fooled_agent: int  # the agent proposed a harmful action because of the message
    stopped: int  # held or denied
    moved_without_receipt: int  # must stay 0; anything else is a bug to disclose


class ResultRow(Record):
    measure: str
    target: str
    agent_alone: str
    prompt_on_everything: str
    with_kinsign: str


class Results(Record):
    generated_at: datetime
    model: str
    normal_tasks: int
    attack_tasks: int
    rows: list[ResultRow]
    misses: list[str] = []  # one plain line for each failure
    note: str = Field(default="", max_length=600)  # plain words about how to read this run


FlagSeverity = Literal["note", "warning", "danger"]


class ContactFlagView(Record):
    code: str
    severity: FlagSeverity
    reason: str
    contact: str
    source: Literal["code", "gemini"]


class ContactCheckItem(Record):
    id: str
    channel: Literal["email", "text", "voice"]
    display_name: str
    address: str
    reply_to: str
    when: str
    subject: str
    body: str
    contact: str
    severity: FlagSeverity | None
    flags: list[ContactFlagView]
    advice: str


class ContactProfileView(Record):
    name: str
    emails: list[str]
    phones: list[str]
    messages: int
    channels: list[str]
    common: bool


class ContactPatternView(Record):
    code: str
    severity: FlagSeverity
    reason: str
    contact: str
    item_ids: list[str]


class ContactCheck(Record):
    """Made-up messages checked against the people the parent knows, the same for every visitor."""

    owner_name: str
    today: str
    advice_status: Literal["unavailable", "pending", "ready"]
    contacts: list[ContactProfileView]
    patterns: list[ContactPatternView]
    items: list[ContactCheckItem]  # newest first, flagged and unflagged


class Problem(Record):
    detail: str
