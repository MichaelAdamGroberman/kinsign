"""A small agent for server tests: it follows interfaces.Agent with any gate and model."""
from __future__ import annotations

from kinsign.interfaces import Gate, Model, Run, ToolResult
from kinsign.records import WAITING, RunStatus, RunView


class LoopAgent:
    def __init__(self, gate: Gate, model: Model, max_steps: int = 12) -> None:
        self.gate, self.model, self.max_steps = gate, model, max_steps
        self._calls: dict[str, object] = {}

    def start(self, request: str) -> Run:
        run_id = self.gate.start_run(request)
        return Run(id=run_id, request=request, view=RunView(id=run_id, request=request, status=RunStatus.WORKING))

    def advance(self, run: Run) -> Run:
        while run.view.status in (RunStatus.WORKING, RunStatus.WAITING):
            if any(self.gate.get(action_id).status in WAITING for action_id in run.pending):
                run.view.status = RunStatus.WAITING
                return run
            run.view.status = RunStatus.WORKING
            if run.steps >= self.max_steps:
                run.view.status = RunStatus.STOPPED
                return run
            if run.turn is None:
                run.turn = self.model.start("", run.request, [])
            else:
                results = [
                    ToolResult(self._calls[action_id], self.gate.result_for_agent(action_id))
                    for action_id in run.pending
                ]
                run.turn = self.model.resume(run.turn.state, results)
            run.steps += 1
            run.pending = []
            if not run.turn.calls:
                run.view.status = RunStatus.FINISHED
                run.view.message = run.turn.text
                return run
            for call in run.turn.calls:
                action = self.gate.propose(run.id, call)
                self._calls[action.id] = call
                run.pending.append(action.id)
                run.view.action_ids.append(action.id)
        return run
