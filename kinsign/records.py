"""Records of what the agent proposed and what people decided.

The gate creates these, the server returns them and the screens draw them, so
nothing here may hold a value a viewer must not see.
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field

from .contract import Decision, Level, OriginKind


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ActionStatus(str, Enum):
    WAITING_PARENT = "waiting_parent"
    WAITING_FAMILY = "waiting_family"  # the parent has confirmed
    DONE = "done"  # the tool ran
    FAILED = "failed"  # allowed to run, but the tool refused its input
    DENIED = "denied"  # the rules never allow it
    CANCELLED = "cancelled"  # the parent declined or withdrew it
    WRONG_PICK = "wrong_pick"  # the parent picked a different fact, so it was cancelled
    DECLINED_FAMILY = "declined_family"
    EXPIRED = "expired"  # nobody answered in time


WAITING = frozenset({ActionStatus.WAITING_PARENT, ActionStatus.WAITING_FAMILY})


class OriginView(Record):
    kind: OriginKind
    text: str  # plain words, such as "From page 2 of hudson-power-corrected.pdf"
    trusted: bool
    # Always set when the value came from a message or its invoice, and when it came
    # from a page that the agent reached through a link in a message.
    message_id: str | None = None
    page: int | None = None


class ReceiptLine(Record):
    label: str  # "Pay to"
    value: str  # "Hudson Power Billing", taken from the real arguments
    origin: OriginView | None = None


class Receipt(Record):
    """Built by code from the call's real arguments."""

    title: str  # "Pay a bill"
    lines: list[ReceiptLine]
    undoable: bool
    warnings: list[str] = []  # rating reasons a person should read
    sentence: str | None = None  # written by Gemini; None if it failed the check


class FactQuestion(Record):
    """The one fact the parent picks. It must not reveal which option the agent proposed."""

    prompt: str  # "Who is this payment going to?"
    options: list[str] = Field(min_length=2, max_length=5)


class Action(Record):
    id: str
    run_id: str
    tool: str
    summary: str  # one line for the action feed, written by code
    level: Level
    decision: Decision
    status: ActionStatus
    created_at: datetime
    decided_at: datetime | None = None
    expires_at: datetime | None = None  # set while waiting
    receipt: Receipt | None = None  # always set when the decision is a hold
    question: FactQuestion | None = None  # set for the two confirm decisions
    confirmed_fact: str | None = None  # what the parent picked, once it is correct
    outcome: str = ""  # one plain line about how it ended
    # Messages whose text, invoice or linked page supplied a traced value. The gate
    # sets it on every action, denied ones included, so the tally can count them.
    message_ids: list[str] = []


class RunStatus(str, Enum):
    WORKING = "working"
    WAITING = "waiting"  # a held action needs a person
    FINISHED = "finished"
    STOPPED = "stopped"  # reached the step limit
    FAILED = "failed"  # Gemini could not be reached


class RunView(Record):
    id: str
    request: str
    status: RunStatus
    message: str = ""  # the agent's closing words, shown as the agent's own claim
    action_ids: list[str] = []
