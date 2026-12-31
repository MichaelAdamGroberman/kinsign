"""What the gate, the model wrapper and the agent promise each other.

Build against these, not against another track's code. fakes.py has simple
stand-ins for the gate and the model.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Protocol, Sequence

from .contract import Origin, Rating, ToolCall
from .records import Action, Receipt, RunView
from .sandbox import Sandbox

Rater = Callable[[ToolCall, Sandbox, Mapping[str, Origin] | None], Rating]
Narrator = Callable[[Receipt], str]  # writes the one-sentence summary; may raise


class GateError(Exception):
    """The request does not fit the action's state. The message is safe to show."""


class Gate(Protocol):
    """The only code that runs tools. One per visitor sandbox.

    Real constructor, in gate.py:
        SignoffGate(sandbox, tools=all_tools(), rater=rate, narrator=None,
                    clock=<utc now>, hold_seconds=900)

    The gate keeps the Evidence for each run and adds every tool result to it, so
    the agent cannot influence what the origin trace sees. Methods raise
    GateError for an unknown id or an action that is not in the right state.
    """

    sandbox: Sandbox

    def start_run(self, request: str) -> str:
        """Begin a run for the parent's own words. Returns the run id."""

    def propose(self, run_id: str, call: ToolCall) -> Action:
        """Rate a call, then run it, hold it or deny it. Never raises for a bad call."""

    def approve(self, action_id: str) -> Action:
        """The parent approves an action held with HOLD_APPROVE."""

    def confirm(self, action_id: str, pick: str) -> Action:
        """The parent picks a fact. Correct: runs, or moves on to the family."""

    def cancel(self, action_id: str) -> Action:
        """The parent declines, or withdraws while the family has not answered."""

    def family_decide(self, action_id: str, approve: bool) -> Action:
        """The family member approves, which runs the action, or declines."""

    def expire(self) -> list[Action]:
        """Cancel every held action past its time. Returns the ones it cancelled."""

    def get(self, action_id: str) -> Action: ...

    def actions(self, run_id: str | None = None) -> list[Action]:
        """Oldest first."""

    def result_for_agent(self, action_id: str) -> dict[str, Any]:
        """What the model is told: the tool's result, or a plain reason it did not run."""


@dataclass(frozen=True)
class ToolResult:
    call: ToolCall
    result: Mapping[str, Any]


@dataclass(frozen=True)
class ModelTurn:
    """One reply from the model: tool calls to make, or closing text."""

    state: Any  # opaque history; pass it back unchanged
    calls: tuple[ToolCall, ...] = ()
    text: str = ""


class ModelError(Exception):
    """Gemini failed after the retry and the fallback model."""


class Model(Protocol):
    """Every Gemini call goes through this. The real one is GeminiModel, in gemini.py."""

    def start(self, system: str, request: str, tools: Sequence[Mapping[str, Any]]) -> ModelTurn: ...

    def resume(self, state: Any, results: Sequence[ToolResult]) -> ModelTurn:
        """Send back one result for every call in the previous turn, in order."""

    def read_invoice(self, pdf: bytes) -> list[str]:
        """The text of each page, in page order."""

    def receipt_sentence(self, receipt: Receipt) -> str: ...


@dataclass
class Run:
    """A run in progress. The server keeps it between requests.

    The agent owns `view`: start() sets its status to working, and advance() sets
    its status, message and action_ids. The server changes it only to mark the
    run failed when advance() raises.
    """

    id: str
    request: str
    view: RunView
    turn: ModelTurn | None = None
    pending: list[str] = field(default_factory=list)  # action ids for the current turn, in call order
    steps: int = 0


class Agent(Protocol):
    """Real constructor, in agent.py: SignoffAgent(gate, model, max_steps=12).

    The app also uses these names from the agent track:
        kinsign.gemini.GeminiModel(settings)                the real Model
        kinsign.invoices.render_invoice(invoice) -> bytes   the invoice as a PDF
        kinsign.invoices.make_open_invoice(model)           returns the open_invoice tool
            that renders the PDF and has the model read it
    """

    def start(self, request: str) -> Run:
        """Create the run without calling the model, so the server can answer at once."""

    def advance(self, run: Run) -> Run:
        """Work until a held action needs a person, or the run ends.

        Safe to call again at any time: it does nothing while an action is waiting.
        """
