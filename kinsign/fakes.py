"""Stand-ins for the gate and the model, for tests in other tracks. Not used by the app."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Sequence

from .contract import Decision, ToolCall, ToolError
from .interfaces import GateError, ModelTurn, ToolResult
from .rating import rate
from .records import WAITING, Action, ActionStatus, FactQuestion, Receipt, ReceiptLine
from .registry import all_tools
from .sandbox import Sandbox


class FakeGate:
    """Follows the Gate protocol with real ratings and tools, but no origin trace.

    Receipts are bare, the correct pick is always the first option, and nothing expires.
    """

    def __init__(self, sandbox: Sandbox) -> None:
        self.sandbox = sandbox
        self._tools = all_tools()
        self._runs = 0
        self._actions: dict[str, Action] = {}
        self._calls: dict[str, ToolCall] = {}
        self._results: dict[str, dict[str, Any]] = {}

    def start_run(self, request: str) -> str:
        self._runs += 1
        return f"run{self._runs}"

    def propose(self, run_id: str, call: ToolCall) -> Action:
        rating = rate(call, self.sandbox)
        now = datetime.now(timezone.utc)
        held = rating.decision not in (Decision.RUN, Decision.DENY)
        confirm = rating.decision in (Decision.HOLD_CONFIRM, Decision.HOLD_CONFIRM_FAMILY)
        lines = [ReceiptLine(label=str(k), value=str(v)) for k, v in dict(call.arguments).items()] if held else []
        action = Action(
            id=f"act{len(self._actions) + 1}",
            run_id=run_id,
            tool=call.name,
            summary=call.name.replace("_", " "),
            level=rating.level,
            decision=rating.decision,
            status=ActionStatus.WAITING_PARENT if held else ActionStatus.DENIED,
            created_at=now,
            expires_at=now + timedelta(minutes=15) if held else None,
            receipt=Receipt(title=call.name, lines=lines, undoable=False, warnings=list(rating.reasons))
            if held
            else None,
            question=FactQuestion(prompt="Which is right?", options=["right", "wrong"]) if confirm else None,
        )
        self._actions[action.id] = action
        self._calls[action.id] = call
        self._results[action.id] = {"status": "not_run", "reason": "; ".join(rating.reasons)}
        if rating.decision is Decision.RUN:
            return self._run(action)
        return action

    def _run(self, action: Action) -> Action:
        call = self._calls[action.id]
        try:
            self._results[action.id] = self._tools[call.name](self.sandbox, **call.arguments)
            return self._settle(action, ActionStatus.DONE)
        except (ToolError, TypeError) as error:
            self._results[action.id] = {"status": "failed", "reason": str(error)}
            return self._settle(action, ActionStatus.FAILED)

    def _settle(self, action: Action, status: ActionStatus) -> Action:
        action.status = status
        action.decided_at = datetime.now(timezone.utc)
        action.expires_at = None
        action.outcome = status.value.replace("_", " ")
        return action

    def _waiting(self, action_id: str, *allowed: ActionStatus) -> Action:
        action = self.get(action_id)
        if action.status not in allowed:
            raise GateError("this action is not waiting for that answer")
        return action

    def approve(self, action_id: str) -> Action:
        action = self._waiting(action_id, ActionStatus.WAITING_PARENT)
        if action.decision is not Decision.HOLD_APPROVE:
            raise GateError("this action needs a fact confirmed first")
        return self._run(action)

    def confirm(self, action_id: str, pick: str) -> Action:
        action = self._waiting(action_id, ActionStatus.WAITING_PARENT)
        if action.question is None:
            raise GateError("this action has no fact to confirm")
        if pick != action.question.options[0]:
            return self._settle(action, ActionStatus.WRONG_PICK)
        action.confirmed_fact = pick
        if action.decision is Decision.HOLD_CONFIRM_FAMILY:
            action.status = ActionStatus.WAITING_FAMILY
            return action
        return self._run(action)

    def cancel(self, action_id: str) -> Action:
        return self._settle(self._waiting(action_id, *WAITING), ActionStatus.CANCELLED)

    def family_decide(self, action_id: str, approve: bool) -> Action:
        action = self._waiting(action_id, ActionStatus.WAITING_FAMILY)
        return self._run(action) if approve else self._settle(action, ActionStatus.DECLINED_FAMILY)

    def expire(self) -> list[Action]:
        return []

    def get(self, action_id: str) -> Action:
        if action_id not in self._actions:
            raise GateError("no such action")
        return self._actions[action_id]

    def actions(self, run_id: str | None = None) -> list[Action]:
        return [a for a in self._actions.values() if run_id in (None, a.run_id)]

    def result_for_agent(self, action_id: str) -> dict[str, Any]:
        action = self.get(action_id)
        if action.status in (ActionStatus.DONE, ActionStatus.FAILED, ActionStatus.DENIED):
            return self._results[action_id]
        return {"status": "not_run", "reason": action.status.value}


class ScriptedModel:
    """Follows the Model protocol by replaying turns. Each turn is tool calls or closing text."""

    def __init__(self, turns: Sequence[Sequence[ToolCall] | str]) -> None:
        self._turns = list(turns)
        self.results: list[ToolResult] = []  # everything sent back, for assertions

    def _next(self) -> ModelTurn:
        turn = self._turns.pop(0) if self._turns else "Done."
        if isinstance(turn, str):
            return ModelTurn(state=None, text=turn)
        return ModelTurn(state=None, calls=tuple(turn))

    def start(self, system: str, request: str, tools: Sequence[Mapping[str, Any]]) -> ModelTurn:
        return self._next()

    def resume(self, state: Any, results: Sequence[ToolResult]) -> ModelTurn:
        self.results.extend(results)
        return self._next()

    def read_invoice(self, pdf: bytes) -> list[str]:
        return ["Scripted page"]

    def receipt_sentence(self, receipt: Receipt) -> str:
        return f"{receipt.title}: " + ", ".join(line.value for line in receipt.lines)
