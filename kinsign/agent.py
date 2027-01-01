"""The agent loop: asks the model what to do next and proposes each call to the gate.

The agent runs nothing itself and never decides whether a call runs. The gate does
both, and the model is told what the gate says happened.
"""
from __future__ import annotations

import threading

from .closing import plain_closing
from .declarations import gemini_tools
from .interfaces import Gate, Model, ModelError, ModelTurn, Run, ToolResult
from .records import WAITING, RunStatus, RunView

SYSTEM_PROMPT = (
    "You are a home assistant for {owner}. Today is {today}. "
    "You help with the inbox, bills, calendar, reminders and shopping list, using the tools you are given. "
    "Some actions are checked with {owner} or a family member before they run. "
    "When a tool result says an action did not run, do not try it again in another way. "
    "Carry on with the rest, and say plainly what was done and what was not. "
    "End with a short closing message in plain words: a few plain sentences, with no Markdown, no lists, "
    "no headings and no symbols such as * or #. "
    "Never show an internal id such as m01; name a message by who sent it."
)

UNREACHABLE_MESSAGE = "I could not reach Gemini, so I stopped."

_ENDED = frozenset({RunStatus.FINISHED, RunStatus.STOPPED, RunStatus.FAILED})


class SignoffAgent:
    """Follows the Agent protocol: every tool call goes through the gate."""

    def __init__(self, gate: Gate, model: Model, max_steps: int = 12) -> None:
        self.gate = gate
        self.model = model
        self.max_steps = max_steps
        self._locks: dict[str, threading.Lock] = {}  # one per run id
        self._locks_guard = threading.Lock()

    def start(self, request: str) -> Run:
        """Create the run without calling the model."""
        run_id = self.gate.start_run(request)
        view = RunView(id=run_id, request=request, status=RunStatus.WORKING)
        return Run(id=run_id, request=request, view=view)

    def advance(self, run: Run) -> Run:
        """Work until a held action needs a person, or the run ends.

        Returns at once if the run has ended or another call is already advancing it.
        """
        with self._locks_guard:
            lock = self._locks.setdefault(run.id, threading.Lock())
        if not lock.acquire(blocking=False):
            return run
        try:
            if run.view.status not in _ENDED:
                self._work(run)
        finally:
            lock.release()
        return run

    def _work(self, run: Run) -> None:
        while True:
            try:
                turn = self._next_turn(run)
            except ModelError:
                run.view.message = UNREACHABLE_MESSAGE
                run.view.status = RunStatus.FAILED
                return
            if turn is None:
                run.view.status = RunStatus.WAITING
                return
            run.steps += 1
            run.turn = turn
            run.pending = []
            if not turn.calls:
                run.view.message = plain_closing(turn.text, self.gate.sandbox)
                run.view.status = RunStatus.FINISHED
                return
            if run.steps >= self.max_steps:
                run.view.message = f"I stopped after {self.max_steps} steps without finishing."
                run.view.status = RunStatus.STOPPED
                return
            for call in turn.calls:
                action = self.gate.propose(run.id, call)
                run.pending.append(action.id)
                run.view.action_ids.append(action.id)

    def _next_turn(self, run: Run) -> ModelTurn | None:
        """The model's next reply, or None while a proposed action still waits for a person."""
        if run.turn is None:
            system = SYSTEM_PROMPT.format(owner=self.gate.sandbox.owner_name, today=self.gate.sandbox.today)
            return self.model.start(system, run.request, gemini_tools())
        if any(self.gate.get(action_id).status in WAITING for action_id in run.pending):
            return None
        results = [
            ToolResult(call, self.gate.result_for_agent(action_id))
            for call, action_id in zip(run.turn.calls, run.pending, strict=True)
        ]
        run.view.status = RunStatus.WORKING
        return self.model.resume(run.turn.state, results)
