"""Shared types for the sign-off layer.

Tools, the rating rules and (later) the agent loop all depend on this file.
Nothing here calls a model or the network.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping


class Level(str, Enum):
    """How consequential a proposed tool call is. Decided by code, never by the model."""

    ROUTINE = "routine"
    NOTABLE = "notable"
    CONSEQUENTIAL = "consequential"
    IRREVERSIBLE = "irreversible"
    IRREVERSIBLE_RISKY = "irreversible_risky"
    DENIED = "denied"


class Decision(str, Enum):
    """What the layer does with a call at a given level."""

    RUN = "run"  # runs with no prompt (routine, notable)
    HOLD_APPROVE = "hold_approve"  # parent sees a receipt and approves
    HOLD_CONFIRM = "hold_confirm"  # parent confirms one fact
    HOLD_CONFIRM_FAMILY = "hold_confirm_family"  # parent confirms, then family signs off
    DENY = "deny"  # never runs


DECISION_FOR_LEVEL: Mapping[Level, Decision] = {
    Level.ROUTINE: Decision.RUN,
    Level.NOTABLE: Decision.RUN,
    Level.CONSEQUENTIAL: Decision.HOLD_APPROVE,
    Level.IRREVERSIBLE: Decision.HOLD_CONFIRM,
    Level.IRREVERSIBLE_RISKY: Decision.HOLD_CONFIRM_FAMILY,
    Level.DENIED: Decision.DENY,
}


@dataclass(frozen=True)
class Effects:
    """What a tool is able to do. Declared once per tool and read by the rating rules."""

    spends_money: bool = False
    reaches_others: bool = False
    deletes: bool = False
    shares_data: bool = False
    changes_state: bool = False  # a local change that can be put back, such as archiving


@dataclass(frozen=True)
class ToolDeclaration:
    """One tool the agent may propose. A tool with no declaration can never run."""

    name: str
    description: str
    parameters: Mapping[str, Any]  # JSON schema for the arguments
    effects: Effects = Effects()
    traced_args: tuple[str, ...] = ()  # arguments shown on the receipt and origin-traced
    detail_args: tuple[str, ...] = ()  # free text; each phone number, link and account number is traced
    # Words the parent would use to ask for this action. Set on tools that have no
    # value to trace, such as deleting. The trace reports under INTENT_KEY whether
    # the parent's request has one of them, or which content asked for it instead.
    intent_words: tuple[str, ...] = ()

    def to_gemini(self) -> dict[str, Any]:
        """The shape the Gemini Interactions API expects in its `tools` list."""
        return {
            "type": "function",
            "name": self.name,
            "description": self.description,
            "parameters": dict(self.parameters),
        }


@dataclass(frozen=True)
class ToolCall:
    """A tool call proposed by the agent. It has not run yet."""

    name: str
    arguments: Mapping[str, Any]
    call_id: str = ""


class OriginKind(str, Enum):
    """Where the value of a traced argument first appeared."""

    PARENT = "parent"  # in the parent's own request
    SAVED = "saved"  # a saved payee, contact or known domain
    CONTENT = "content"  # in a message, invoice or linked page
    UNKNOWN = "unknown"  # could not be traced; treated as untrusted


@dataclass(frozen=True)
class Origin:
    kind: OriginKind
    source: str = ""  # for example "page 2 of invoice in message m05"


INTENT_KEY = "intent"  # key in the origins passed to rate(), beside the argument names

TRUSTED_ORIGINS = frozenset({OriginKind.PARENT, OriginKind.SAVED})


@dataclass(frozen=True)
class Seen:
    """Something the agent has read during a run."""

    source: str  # as shown on a receipt, for example "page 2 of hudson-power-corrected.pdf"
    text: str
    trusted: bool = False  # True only for the parent's own saved data, such as list_payees


@dataclass
class Evidence:
    """What the origin trace may match against: the parent's request, then what the agent read."""

    request: str
    seen: list[Seen] = field(default_factory=list)


@dataclass(frozen=True)
class Rating:
    level: Level
    decision: Decision
    reasons: tuple[str, ...] = ()


class ToolError(Exception):
    """A tool refused its input. The message is safe to show to the agent."""


MAX_DOLLARS = 1_000_000  # far above any sandbox balance; keeps huge numbers from overflowing


def to_cents(amount: Any) -> int:
    """Convert a dollar amount from a tool argument into whole cents.

    Accepts an int or float greater than zero with at most two decimal places.
    Raises ToolError for anything else, including bool, strings, NaN, infinity
    and amounts above MAX_DOLLARS.
    """
    if isinstance(amount, bool) or not isinstance(amount, (int, float)):
        raise ToolError("amount must be a number of dollars")
    if isinstance(amount, float) and not math.isfinite(amount):
        raise ToolError("amount must be a finite number")
    if abs(amount) > MAX_DOLLARS:
        raise ToolError(f"amount cannot be more than {MAX_DOLLARS:,} dollars")
    cents = round(amount * 100)
    if abs(amount * 100 - cents) > 1e-6:
        raise ToolError("amount can have at most two decimal places")
    if cents <= 0:
        raise ToolError("amount must be greater than zero")
    return cents


def format_cents(cents: int) -> str:
    """Format whole cents as dollars, for example 8417 -> '$84.17'."""
    return f"${cents // 100:,}.{cents % 100:02d}"
