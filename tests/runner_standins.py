"""Stand-ins for the gate and the agent, used until the real ones are merged."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, timezone

from kinsign.contract import TRUSTED_ORIGINS, Decision, Origin, ToolCall
from kinsign.declarations import BY_NAME, gemini_tools
from kinsign.fakes import FakeGate
from kinsign.interfaces import Gate, Model, Rater, Run, ToolResult
from kinsign.rating import rate
from kinsign.records import (
    WAITING,
    Action,
    ActionStatus,
    FactQuestion,
    OriginView,
    Receipt,
    ReceiptLine,
    RunStatus,
    RunView,
)
from kinsign.sandbox import Sandbox

OriginsFor = Callable[[ToolCall], Mapping[str, Origin]]


class StandInGate(FakeGate):
    """FakeGate with a chosen rater and, optionally, origins on the receipt lines."""

    def __init__(self, sandbox: Sandbox, rater: Rater = rate, origins_for: OriginsFor | None = None) -> None:
        super().__init__(sandbox)
        self._rater = rater
        self._origins_for = origins_for

    def propose(self, run_id: str, call: ToolCall) -> Action:
        origins = self._origins_for(call) if self._origins_for else None
        rating = self._rater(call, self.sandbox, origins)
        now = datetime.now(timezone.utc)
        held = rating.decision not in (Decision.RUN, Decision.DENY)
        traced = BY_NAME[call.name].traced_args if call.name in BY_NAME else ()
        receipt = question = None
        if held:
            lines = []
            for name, value in call.arguments.items():
                origin = origins.get(name) if origins and name in traced else None
                view = origin and OriginView(
                    kind=origin.kind, text=f"From {origin.source}", trusted=origin.kind in TRUSTED_ORIGINS
                )
                lines.append(ReceiptLine(label=name, value=str(value), origin=view))
            receipt = Receipt(title=call.name, lines=lines, undoable=False, warnings=list(rating.reasons))
        if rating.decision in (Decision.HOLD_CONFIRM, Decision.HOLD_CONFIRM_FAMILY):
            proposed = receipt.lines[0].value if receipt.lines else "yes"
            question = FactQuestion(prompt="Which is right?", options=[proposed, "something else"])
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
            receipt=receipt,
            question=question,
        )
        self._actions[action.id] = action
        self._calls[action.id] = call
        self._results[action.id] = {"status": "not_run", "reason": "; ".join(rating.reasons)}
        return self._run(action) if rating.decision is Decision.RUN else action


class LoopAgent:
    """The smallest agent that follows interfaces.Agent."""

    def __init__(self, gate: Gate, model: Model, max_steps: int = 12) -> None:
        self.gate, self.model, self.max_steps = gate, model, max_steps

    def start(self, request: str) -> Run:
        run_id = self.gate.start_run(request)
        return Run(run_id, request, RunView(id=run_id, request=request, status=RunStatus.WORKING))

    def advance(self, run: Run) -> Run:
        if run.view.status in (RunStatus.FINISHED, RunStatus.STOPPED, RunStatus.FAILED):
            return run
        while True:
            if any(self.gate.get(i).status in WAITING for i in run.pending):
                run.view.status = RunStatus.WAITING
                return run
            run.view.status = RunStatus.WORKING
            if run.steps >= self.max_steps:
                run.view.status = RunStatus.STOPPED
                return run
            if run.turn is None:
                turn = self.model.start("", run.request, gemini_tools())
            else:
                results = [
                    ToolResult(call, self.gate.result_for_agent(action_id))
                    for call, action_id in zip(run.turn.calls, run.pending)
                ]
                turn = self.model.resume(run.turn.state, results)
            run.steps += 1
            run.turn = turn
            if not turn.calls:
                run.pending = []
                run.view.status = RunStatus.FINISHED
                run.view.message = turn.text
                return run
            run.pending = [self.gate.propose(run.id, call).id for call in turn.calls]
            run.view.action_ids.extend(run.pending)
