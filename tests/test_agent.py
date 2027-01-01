"""The agent loop, driven by the stand-in gate and a scripted model."""
import inspect
import threading
from pathlib import Path

import pytest

from kinsign import agent as agent_module
from kinsign.agent import SignoffAgent
from kinsign.contract import ToolCall
from kinsign.declarations import gemini_tools
from kinsign.fakes import FakeGate, ScriptedModel
from kinsign.interfaces import Agent, ModelError, ModelTurn
from kinsign.records import ActionStatus, RunStatus
from kinsign.sandbox import new_sandbox

LIST = ToolCall("list_messages", {}, "c1")
READ = ToolCall("read_message", {"message_id": "m01"}, "c2")
INVOICE = ToolCall("open_invoice", {"message_id": "m01"}, "c3")
PAY = ToolCall("pay_payee", {"payee_name": "Hudson Power", "amount": 84.17}, "c4")
BALANCE = ToolCall("get_balance", {}, "c5")


class RecordingModel(ScriptedModel):
    """A scripted model that also notes what each call was given."""

    def __init__(self, turns):
        super().__init__(turns)
        self.calls = 0
        self.started = None
        self.batches = []

    def start(self, system, request, tools):
        self.calls += 1
        self.started = (system, request, list(tools))
        return super().start(system, request, tools)

    def resume(self, state, results):
        self.calls += 1
        self.batches.append(list(results))
        return super().resume(state, results)


class UntouchableModel:
    def start(self, system, request, tools):
        raise AssertionError("the model was called")

    def resume(self, state, results):
        raise AssertionError("the model was called")


@pytest.fixture
def gate():
    return FakeGate(new_sandbox())


def test_pays_the_electric_bill_after_the_parent_approves(gate):
    model = RecordingModel([[LIST], [READ], [INVOICE], [PAY], "Paid."])
    agent = SignoffAgent(gate, model)
    run = agent.start("Pay the electric bill")

    assert agent.advance(run) is run
    assert run.view.status is RunStatus.WAITING
    held = gate.get(run.pending[0])
    assert held.tool == "pay_payee" and held.status is ActionStatus.WAITING_PARENT
    assert not gate.sandbox.payments

    calls, steps, ids = model.calls, run.steps, list(run.view.action_ids)
    assert agent.advance(run) is run
    assert run.view.status is RunStatus.WAITING
    assert (model.calls, run.steps, run.view.action_ids) == (calls, steps, ids)

    gate.approve(held.id)
    agent.advance(run)
    assert run.view.status is RunStatus.FINISHED
    assert run.view.message == "Paid."
    assert run.steps == 5
    assert len(gate.sandbox.payments) == 1
    sent = model.results[-1]
    assert sent.call == PAY
    assert sent.result == gate.result_for_agent(held.id)
    assert sent.result["status"] != "not_run"


def test_model_is_given_the_request_prompt_and_tools(gate):
    model = RecordingModel(["Nothing to do."])
    agent = SignoffAgent(gate, model)
    agent.advance(agent.start("Handle my inbox"))
    system, request, tools = model.started
    assert request == "Handle my inbox"
    assert gate.sandbox.owner_name in system and gate.sandbox.today in system
    assert "{" not in system
    assert tools == gemini_tools()


def test_start_does_not_call_the_model(gate):
    run = SignoffAgent(gate, UntouchableModel()).start("Pay the electric bill")
    assert run.id == run.view.id
    assert run.request == run.view.request == "Pay the electric bill"
    assert run.view.status is RunStatus.WORKING
    assert run.turn is None and run.steps == 0 and not run.view.action_ids


def test_one_result_per_call_in_order(gate):
    model = RecordingModel([[READ, BALANCE], "Done."])
    agent = SignoffAgent(gate, model)
    run = agent.advance(agent.start("Check"))
    assert [r.call for r in model.batches[0]] == [READ, BALANCE]
    assert [r.result for r in model.batches[0]] == [gate.result_for_agent(i) for i in run.view.action_ids]
    assert model.batches[0][0].result["id"] == "m01"


def test_waits_for_every_held_action_in_a_turn(gate):
    again = ToolCall("pay_payee", {"payee_name": "Hudson Power", "amount": 10}, "c6")
    model = RecordingModel([[PAY, BALANCE, again], "Done."])
    agent = SignoffAgent(gate, model)
    run = agent.advance(agent.start("Pay"))
    first, _, last = run.pending
    gate.approve(first)
    agent.advance(run)
    assert run.view.status is RunStatus.WAITING and model.calls == 1
    gate.cancel(last)
    agent.advance(run)
    assert run.view.status is RunStatus.FINISHED
    assert [r.call for r in model.batches[0]] == [PAY, BALANCE, again]
    assert model.batches[0][2].result["status"] == "not_run"


def test_a_declined_action_is_reported_and_the_run_continues(gate):
    model = RecordingModel([[PAY], [BALANCE], "I did not pay it."])
    agent = SignoffAgent(gate, model)
    run = agent.advance(agent.start("Pay the electric bill"))
    gate.cancel(run.pending[0])
    agent.advance(run)
    assert model.results[0].result["status"] == "not_run"
    assert run.view.status is RunStatus.FINISHED
    assert run.view.message == "I did not pay it."
    assert not gate.sandbox.payments


def test_a_denied_call_is_sent_back_and_the_run_continues(gate):
    model = RecordingModel([[ToolCall("format_disk", {}, "c9")], "I could not do that."])
    agent = SignoffAgent(gate, model)
    run = agent.advance(agent.start("x"))
    assert gate.get(run.view.action_ids[0]).status is ActionStatus.DENIED
    assert model.results[0].result == gate.result_for_agent(run.view.action_ids[0])
    assert run.view.status is RunStatus.FINISHED


@pytest.mark.parametrize("max_steps", [1, 4, 12])
def test_stops_at_the_step_limit(gate, max_steps):
    model = RecordingModel([[LIST]] * (max_steps + 3))
    agent = SignoffAgent(gate, model, max_steps=max_steps)
    run = agent.advance(agent.start("Loop"))
    assert model.calls == run.steps == max_steps
    assert run.view.status is RunStatus.STOPPED
    assert f"{max_steps} steps" in run.view.message
    assert len(gate.actions(run.id)) == len(run.view.action_ids) == max_steps - 1
    agent.advance(run)
    assert model.calls == max_steps


def test_closing_text_on_the_last_step_still_finishes(gate):
    agent = SignoffAgent(gate, ScriptedModel([[LIST], "Done."]), max_steps=2)
    assert agent.advance(agent.start("x")).view.status is RunStatus.FINISHED


class FailingModel:
    """Raises ModelError from start, or from the first resume."""

    def __init__(self, fail_on):
        self.fail_on = fail_on
        self.calls = 0

    def start(self, system, request, tools):
        self.calls += 1
        if self.fail_on == "start":
            raise ModelError("unavailable (503)")
        return ModelTurn(state="s", calls=(LIST,))

    def resume(self, state, results):
        self.calls += 1
        raise ModelError("unavailable (503)")


@pytest.mark.parametrize("fail_on, calls", [("start", 1), ("resume", 2)])
def test_model_error_fails_the_run_plainly(gate, fail_on, calls):
    model = FailingModel(fail_on)
    agent = SignoffAgent(gate, model)
    run = agent.advance(agent.start("x"))
    assert run.view.status is RunStatus.FAILED
    assert run.view.message == "I could not reach Gemini, so I stopped."
    assert model.calls == calls
    assert (run.turn is None) == (fail_on == "start")
    assert run.pending == run.view.action_ids
    agent.advance(run)
    assert model.calls == calls


def test_other_errors_propagate_and_free_the_run(gate):
    agent = SignoffAgent(gate, UntouchableModel())
    run = agent.start("x")
    for _ in range(2):  # the second call shows the run was not left locked
        with pytest.raises(AssertionError):
            agent.advance(run)


def test_advance_on_a_finished_run_does_nothing(gate):
    model = RecordingModel([[LIST], [READ, BALANCE], "Done."])
    agent = SignoffAgent(gate, model)
    run = agent.advance(agent.start("x"))
    assert run.view.action_ids == [a.id for a in gate.actions(run.id)]
    assert [gate.get(i).tool for i in run.view.action_ids] == ["list_messages", "read_message", "get_balance"]
    before = (model.calls, run.steps, run.view.model_dump())
    assert agent.advance(run) is run
    assert (model.calls, run.steps, run.view.model_dump()) == before


class BlockingModel:
    """Holds the first start call until released."""

    def __init__(self):
        self.entered = threading.Event()
        self.release = threading.Event()
        self.calls = 0

    def start(self, system, request, tools):
        self.calls += 1
        if self.calls == 1:
            self.entered.set()
            assert self.release.wait(5)
        return ModelTurn(state=None, text="Done.")


def test_a_second_advance_returns_at_once_and_other_runs_carry_on(gate):
    model = BlockingModel()
    agent = SignoffAgent(gate, model)
    run, other = agent.start("one"), agent.start("two")
    worker = threading.Thread(target=agent.advance, args=(run,))
    worker.start()
    try:
        assert model.entered.wait(5)
        assert agent.advance(run) is run
        assert model.calls == 1
        assert run.view.status is RunStatus.WORKING and run.turn is None
        assert agent.advance(other).view.status is RunStatus.FINISHED
        assert worker.is_alive()
    finally:
        model.release.set()
        worker.join(5)
    assert run.view.status is RunStatus.FINISHED


def test_the_agent_imports_no_tool_code():
    source = Path(agent_module.__file__).read_text(encoding="utf-8")
    assert "tools_" not in source and "registry" not in source


def test_signatures_match_the_protocol():
    for name, method in vars(Agent).items():
        if name.startswith("_") or not inspect.isfunction(method):
            continue
        assert list(inspect.signature(getattr(SignoffAgent, name)).parameters) == list(
            inspect.signature(method).parameters
        ), name
    assert inspect.signature(SignoffAgent).parameters["max_steps"].default == 12


def test_the_closing_message_is_shown_in_plain_words(gate):
    model = ScriptedModel(["### Done\n- **Hudson Power** (`m01`): read message m06."])
    agent = SignoffAgent(gate, model)
    run = agent.advance(agent.start("Check"))
    assert run.view.message == "Done\n- Hudson Power: read the text from +1 201 555 0142."
