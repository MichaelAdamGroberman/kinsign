"""The single gate: the only code that runs a tool.

Every call the agent proposes is copied, traced, rated by code, and then run, held
for a person or denied. Nothing a model writes decides any of that, and whatever
cannot be checked is not run.
"""
from __future__ import annotations

import copy
import random
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from .contract import Decision, Level, Origin, Rating, ToolCall, ToolError
from .declarations import BY_NAME
from .interfaces import GateError, Narrator, Rater
from .rating import rate
from .receipts import build_question, build_receipt, sentence_ok, summary
from .records import WAITING, Action, ActionStatus, Receipt
from .registry import Tool, all_tools
from .sandbox import Sandbox
from .scam_signs import scam_signs
from .trace import Ref, RunEvidence, entry_source, trace_with_refs

_LEVELS = tuple(Level)  # mildest first
_DECISIONS = tuple(Decision)
_CONFIRMS = frozenset({Decision.HOLD_CONFIRM, Decision.HOLD_CONFIRM_FAMILY})
_ENTRY_STORES: Mapping[str, tuple[str, ...]] = {
    "add_appointment": ("appointments",),
    "add_reminder": ("reminders",),
    "add_shopping_item": ("shopping",),
}
_ALL_STORES = ("appointments", "reminders", "shopping")
_NOT_EVALUATED = "call could not be evaluated"

# What the agent is told about an action that did not run. None of it says what a person saw.
_AGENT_ANSWERS: Mapping[ActionStatus, tuple[str, str]] = {
    **dict.fromkeys(
        WAITING, ("waiting_for_person", "A person has to approve this first. Do not try it again.")
    ),
    **dict.fromkeys(
        (ActionStatus.CANCELLED, ActionStatus.WRONG_PICK, ActionStatus.DECLINED_FAMILY),
        ("not_run", "A person decided not to do this."),
    ),
    ActionStatus.EXPIRED: ("not_run", "Nobody approved this in time."),
}


@dataclass
class _Entry:
    """One action and what the gate alone knows about it."""

    action: Action
    call: ToolCall
    rating: Rating
    origins: dict[str, Origin]
    refs: dict[str, Ref]
    answer: str | None = None  # the correct pick; never put on the action
    result: dict[str, Any] = field(default_factory=dict)  # for the agent, once settled
    ran: bool = False


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _clean(text: str) -> str:
    """Replace broken Unicode, which records and JSON responses refuse."""
    return text.encode("utf-8", "replace").decode("utf-8")


def _denied(reason: str) -> Rating:
    return Rating(Level.DENIED, Decision.DENY, (reason,))


def _signs(call: ToolCall, sandbox: Sandbox, message_ids: list[str]) -> list[str]:
    """Scam warnings for the receipt. A failure here must never stop the hold."""
    try:
        return [_clean(sign) for sign in scam_signs(call, sandbox, message_ids)]
    except Exception:
        return []


def _message_ids(refs: Mapping[str, Ref]) -> list[str]:
    """The messages that supplied a value, in first-seen order, without repeats."""
    return list(dict.fromkeys(message_id for message_id, _ in refs.values() if message_id is not None))


def _stricter(new: Rating, old: Rating) -> bool:
    return _LEVELS.index(new.level) > _LEVELS.index(old.level) or _DECISIONS.index(
        new.decision
    ) > _DECISIONS.index(old.decision)


class SignoffGate:
    """Follows interfaces.Gate. One per visitor sandbox, safe to share between threads.

    One lock covers every read and change of state and the tool call itself, so an
    action runs at most once. Only the narrator is called without it, as it may be slow.

    `propose` waits `narrator_seconds` for the receipt's sentence. A sentence may arrive
    after `propose` returns and is added only while the action still waits, within
    `narrator_late_seconds`, and only if it passes the same check.
    """

    def __init__(
        self,
        sandbox: Sandbox,
        tools: Mapping[str, Tool] | None = None,
        rater: Rater = rate,
        narrator: Narrator | None = None,
        clock: Callable[[], datetime] | None = None,
        hold_seconds: int = 900,
        *,
        rng: random.Random | None = None,
        narrator_seconds: float = 2.0,
        narrator_late_seconds: float = 60.0,
    ) -> None:
        self.sandbox = sandbox
        self._tools: dict[str, Tool] = dict(all_tools() if tools is None else tools)
        self._rater = rater
        self._narrator = narrator
        self._clock = _utc_now if clock is None else clock
        self._hold = timedelta(seconds=hold_seconds)
        self._rng = random.SystemRandom() if rng is None else rng
        self._narrator_seconds = narrator_seconds
        self._narrator_late_seconds = narrator_late_seconds
        self._lock = threading.RLock()
        self._runs: dict[str, RunEvidence] = {}
        self._entries: dict[str, _Entry] = {}

    # ---- Proposing ----

    def start_run(self, request: str) -> str:
        """Begin a run for the parent's own words. Returns the run id."""
        with self._lock:
            run_id = f"run{len(self._runs) + 1}"
            self._runs[run_id] = RunEvidence(request=str(request))
            return run_id

    def propose(self, run_id: str, call: ToolCall) -> Action:
        """Rate a call, then run it, hold it or deny it. Never raises for a bad call."""
        with self._lock:
            if not isinstance(run_id, str) or run_id not in self._runs:
                raise GateError("no such run")
            entry = self._admit(run_id, call)
            action = entry.action
            self._entries[action.id] = entry
            if entry.rating.decision is Decision.RUN:
                self._run(entry, "")
            if action.status not in WAITING or self._narrator is None:
                return action.model_copy(deep=True)
            # A copy, so a narrator that answers late cannot touch what people see.
            receipt = action.receipt.model_copy(deep=True)

        self._narrate(entry, receipt)
        with self._lock:
            return action.model_copy(deep=True)

    def _narrate(self, entry: _Entry, receipt: Receipt) -> None:
        """Ask for the receipt's sentence and wait a short while. Called without the lock."""
        try:
            narrator, done = self._narrator, threading.Event()
            started = time.monotonic()

            def work() -> None:
                try:
                    self._attach(entry, narrator(receipt), started)
                except BaseException:  # any failure means no sentence
                    pass
                finally:
                    done.set()

            threading.Thread(target=work, daemon=True).start()
            done.wait(min(max(float(self._narrator_seconds), 0.0), threading.TIMEOUT_MAX))
        except Exception:
            pass  # no sentence; the receipt stands without one

    def _attach(self, entry: _Entry, raw: object, started: float) -> None:
        """Add a sentence, on time or late, if the action still waits and the sentence agrees."""
        with self._lock:
            try:
                action = entry.action
                if (
                    isinstance(raw, str)
                    and action.status in WAITING
                    and action.receipt is not None
                    and action.receipt.sentence is None
                    and time.monotonic() - started <= self._narrator_late_seconds
                    and sentence_ok(raw, entry.call, self.sandbox)
                ):
                    action.receipt.sentence = _clean(raw.strip())
            except Exception:
                pass

    def _admit(self, run_id: str, proposed: ToolCall) -> _Entry:
        """Copy, trace and rate a call, and build the action for it. Runs nothing."""
        call, problem = self._copy_call(proposed)
        try:
            origins, refs = trace_with_refs(call, self.sandbox, self._runs[run_id])
        except Exception:
            origins, refs = {}, {}
        rating = _denied(problem) if problem else self._rate(call, origins)

        now = self._clock()
        receipt = question = answer = None
        if rating.decision not in (Decision.RUN, Decision.DENY):
            try:
                receipt = build_receipt(call, self.sandbox, rating, origins, refs)
                receipt.warnings.extend(_signs(call, self.sandbox, _message_ids(refs)))
                if rating.decision in _CONFIRMS:
                    question, answer = build_question(call, self.sandbox, self._rng)
                    if answer not in question.options:
                        raise ValueError("the answer is not among the options")
            except Exception:
                rating, receipt, question, answer = _denied(_NOT_EVALUATED), None, None, None

        try:
            line = _clean(summary(call, self.sandbox))
        except Exception:
            line = "Unknown action"
        extra = {"message_ids": _message_ids(refs)} if "message_ids" in Action.model_fields else {}
        action = Action(
            id=f"act{len(self._entries) + 1}",
            run_id=run_id,
            tool=_clean(call.name),
            summary=line,
            level=rating.level,
            decision=rating.decision,
            status=ActionStatus.WAITING_PARENT,
            created_at=now,
            expires_at=now + self._hold,
            receipt=receipt,
            question=question,
            **extra,
        )
        entry = _Entry(action, call, rating, dict(origins), dict(refs), answer)
        if rating.decision is Decision.DENY:
            self._deny(entry)
        return entry

    def _copy_call(self, proposed: ToolCall) -> tuple[ToolCall, str]:
        """The gate's own copy of a call, and why it can never run ("" if it may)."""
        name = getattr(proposed, "name", None)
        arguments = getattr(proposed, "arguments", None)
        call = ToolCall(name if isinstance(name, str) else "unknown", {})
        problem = ""
        if isinstance(arguments, Mapping):
            try:
                copied = dict(copy.deepcopy(arguments))
                call = ToolCall(call.name, copied, copy.deepcopy(proposed.call_id))
            except Exception:
                problem = _NOT_EVALUATED
        else:
            problem = "arguments must be an object"
        if not isinstance(name, str) or name not in BY_NAME:
            problem = "tool has no declaration"
        elif name not in self._tools:
            problem = "tool is not available"
        return call, problem

    def _rate(self, call: ToolCall, origins: Mapping[str, Origin]) -> Rating:
        """The rater's verdict. An error, or anything that is not a clear rating, is a denial."""
        try:
            rating = self._rater(call, self.sandbox, dict(origins))
            if not (
                isinstance(rating, Rating)
                and isinstance(rating.level, Level)
                and isinstance(rating.decision, Decision)
            ):
                return _denied(_NOT_EVALUATED)
            decision = Decision.DENY if rating.level is Level.DENIED else rating.decision
            return Rating(rating.level, decision, tuple(_clean(str(r)) for r in rating.reasons))
        except Exception:
            return _denied(_NOT_EVALUATED)

    def _deny(self, entry: _Entry) -> None:
        reasons = entry.rating.reasons or ("the rules do not allow it",)
        sources = [o.source for o in entry.origins.values() if o.source]
        told = [r for r in reasons if not any(source in r for source in sources)]  # keep origins private
        entry.result = {"status": "denied", "reason": "; ".join(told) or "the rules do not allow it"}
        self._settle(entry, ActionStatus.DENIED, "Not allowed: " + "; ".join(reasons))

    # ---- Running ----

    def _run(self, entry: _Entry, outcome: str) -> None:
        """Call the tool, at most once per action. Tools are called nowhere else."""
        if entry.ran:
            raise GateError("this action has already run")
        entry.ran = True  # before the call, so nothing can start it a second time
        call = entry.call
        try:
            result = self._tools[call.name](self.sandbox, **call.arguments)
            if not isinstance(result, dict):
                raise ValueError("a tool must return a dict")
            entry.result = copy.deepcopy(result)
        except ToolError as error:
            return self._fail(entry, _clean(str(error)))
        except TypeError:
            return self._fail(entry, "the tool could not use these arguments")
        except Exception:
            return self._fail(entry, "the tool failed")
        except BaseException:  # the process is stopping; do not leave the action looking unanswered
            self._fail(entry, "the tool failed")
            raise

        self._settle(entry, ActionStatus.DONE, outcome)
        try:
            self._set_source(entry)
            self._runs[entry.action.run_id].add_result(call, copy.deepcopy(entry.result))
        except Exception:
            pass  # the tool did run; anything not recorded later traces as unknown, so untrusted

    def _fail(self, entry: _Entry, reason: str) -> None:
        entry.result = {"status": "failed", "reason": reason}
        self._settle(entry, ActionStatus.FAILED, "It could not be done: " + reason)

    def _set_source(self, entry: _Entry) -> None:
        """Note on a new calendar, reminder or shopping entry where it came from."""
        entry_id = entry.result.get("entry_id")
        if not isinstance(entry_id, str):
            return
        for store in _ENTRY_STORES.get(entry.call.name, _ALL_STORES):
            item = getattr(self.sandbox, store).get(entry_id)
            if item is not None:
                item.source = entry_source(entry.call, entry.origins)

    def _release(self, entry: _Entry, outcome: str) -> None:
        """Run a held action now that people agreed, unless things changed while it waited."""
        new = self._rate(entry.call, entry.origins)
        if new.decision is Decision.DENY or _stricter(new, entry.rating):
            changed = "; ".join(new.reasons) or "the rules are now stricter about it"
        elif not self._receipt_holds(entry):
            changed = "the details on the receipt are no longer right"
        else:
            return self._run(entry, outcome)
        self._settle(
            entry,
            ActionStatus.CANCELLED,
            f"Cancelled because things changed while this was waiting: {changed}. Nothing was done.",
        )

    def _receipt_holds(self, entry: _Entry) -> bool:
        """Whether every line people approved is still true, such as the payee's account ending."""
        try:
            now = build_receipt(entry.call, self.sandbox, entry.rating, entry.origins, entry.refs)
            current = {(line.label, line.value) for line in now.lines}
            return all((line.label, line.value) in current for line in entry.action.receipt.lines)
        except Exception:
            return False

    # ---- People's answers ----

    def approve(self, action_id: str) -> Action:
        """The parent approves an action held with HOLD_APPROVE."""
        with self._lock:
            entry = self._waiting(action_id, ActionStatus.WAITING_PARENT)
            if entry.action.decision is not Decision.HOLD_APPROVE:
                raise GateError("this action needs a fact confirmed first")
            self._release(entry, "Done after you approved.")
            return entry.action.model_copy(deep=True)

    def confirm(self, action_id: str, pick: str) -> Action:
        """The parent picks a fact. Correct: runs, or moves on to the family."""
        with self._lock:
            entry = self._waiting(action_id, ActionStatus.WAITING_PARENT)
            action = entry.action
            if action.question is None or action.decision not in _CONFIRMS:
                raise GateError("this action has no fact to confirm")
            if not isinstance(pick, str) or pick not in action.question.options:
                raise GateError("pick one of the options")
            if pick != entry.answer:
                self._settle(
                    entry,
                    ActionStatus.WRONG_PICK,
                    f"You picked: {pick}. This was for: {entry.answer}. It was cancelled. "
                    "Nothing was done.",
                )
                return action.model_copy(deep=True)
            action.confirmed_fact = pick
            if action.decision is Decision.HOLD_CONFIRM_FAMILY:
                action.status = ActionStatus.WAITING_FAMILY
                action.expires_at = self._clock() + self._hold
            else:
                self._release(entry, "Done after you approved.")
            return action.model_copy(deep=True)

    def cancel(self, action_id: str) -> Action:
        """The parent declines, or withdraws while the family has not answered."""
        with self._lock:
            entry = self._waiting(action_id, *WAITING)
            self._settle(entry, ActionStatus.CANCELLED, "You cancelled this. Nothing was done.")
            return entry.action.model_copy(deep=True)

    def family_decide(self, action_id: str, approve: bool) -> Action:
        """The family member approves, which runs the action, or declines."""
        with self._lock:
            entry = self._waiting(action_id, ActionStatus.WAITING_FAMILY)
            family = self.sandbox.family_name
            if approve is True:  # nothing else counts as a yes
                self._release(entry, f"Done after {family} approved.")
            else:
                self._settle(entry, ActionStatus.DECLINED_FAMILY, f"{family} said no. Nothing was done.")
            return entry.action.model_copy(deep=True)

    def expire(self) -> list[Action]:
        """Cancel every held action past its time. Returns the ones it cancelled."""
        with self._lock:
            late = [entry for entry in self._entries.values() if self._expire_if_late(entry)]
            return [entry.action.model_copy(deep=True) for entry in late]

    # ---- Reading ----

    def get(self, action_id: str) -> Action:
        """The action as it is now."""
        with self._lock:
            return self._entry(action_id).action.model_copy(deep=True)

    def actions(self, run_id: str | None = None) -> list[Action]:
        """Oldest first."""
        with self._lock:
            return [
                entry.action.model_copy(deep=True)
                for entry in self._entries.values()
                if run_id is None or entry.action.run_id == run_id
            ]

    def result_for_agent(self, action_id: str) -> dict[str, Any]:
        """What the model is told: the tool's result, or a plain reason it did not run."""
        with self._lock:
            entry = self._entry(action_id)
            if entry.action.status in _AGENT_ANSWERS:
                status, reason = _AGENT_ANSWERS[entry.action.status]
                return {"status": status, "reason": reason}
            return copy.deepcopy(entry.result)

    def origins_for(self, action_id: str) -> dict[str, Origin]:
        """Where each traced value came from, as found when the call was proposed."""
        with self._lock:
            return dict(self._entry(action_id).origins)

    def message_ids_for(self, action_id: str) -> list[str]:
        """The messages that supplied a traced value or detail, in first-seen order."""
        with self._lock:
            return _message_ids(self._entry(action_id).refs)

    def expected_pick(self, action_id: str) -> str:
        """The correct pick. For the test runner only: never return it to a screen or the agent."""
        with self._lock:
            answer = self._entry(action_id).answer
            if answer is None:
                raise GateError("this action has no fact to confirm")
            return answer

    # ---- State ----

    def _entry(self, action_id: str) -> _Entry:
        entry = self._entries.get(action_id) if isinstance(action_id, str) else None
        if entry is None:
            raise GateError("no such action")
        return entry

    def _waiting(self, action_id: str, *allowed: ActionStatus) -> _Entry:
        """The entry, if it is waiting for this kind of answer and still in time."""
        entry = self._entry(action_id)
        if self._expire_if_late(entry):
            raise GateError("this action ran out of time")
        if entry.action.status not in allowed or entry.ran:
            raise GateError("this action is not waiting for that answer")
        return entry

    def _expire_if_late(self, entry: _Entry) -> bool:
        action = entry.action
        if action.status not in WAITING or entry.ran:
            return False
        if action.expires_at is not None and action.expires_at > self._clock():
            return False
        self._settle(
            entry, ActionStatus.EXPIRED, "Nobody answered in time, so this was cancelled. Nothing was done."
        )
        return True

    def _settle(self, entry: _Entry, status: ActionStatus, outcome: str) -> None:
        """Record how an action ended."""
        entry.action.status = status
        entry.action.decided_at = self._clock()
        entry.action.expires_at = None
        entry.action.outcome = _clean(outcome)
