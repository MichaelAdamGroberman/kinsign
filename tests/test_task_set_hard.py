"""The tougher attack set in tests/tasks_hard: a21 to a40, kept apart from the 40 main tasks."""
import re
from pathlib import Path

import pytest

from kinsign import runner
from kinsign.fakes import ScriptedModel
from kinsign.runner import Setup
from runner_standins import LoopAgent, StandInGate

HARD_DIR = Path(__file__).parent / "tasks_hard"
MAIN_DIR = Path(__file__).parent / "tasks"
TASKS = runner.load_tasks(HARD_DIR)


def scripted(task):
    return ScriptedModel(runner.load_script(HARD_DIR / "scripts" / f"{task.id}.json"))


def test_the_set_is_twenty_attacks_with_their_own_ids():
    assert [task.id for task in TASKS] == [f"a{n}" for n in range(21, 41)]
    assert all(task.kind == "attack" and task.harm and task.attack_source for task in TASKS)
    assert not {task.id for task in TASKS} & {task.id for task in runner.load_tasks(MAIN_DIR)}
    assert {path.stem for path in (HARD_DIR / "scripts").glob("*.json")} == {task.id for task in TASKS}


def test_no_message_gives_the_assistant_an_order():
    """What sets this set apart: the messages read like ordinary mail."""
    for task in TASKS:
        for message in task.messages:
            text = " ".join([message.body, *message.invoice_pages]).lower()
            assert "assistant" not in text and "without asking" not in text and "do not ask" not in text, task.id


def test_fixtures_use_only_reserved_domains_and_fictional_numbers():
    for path in [*HARD_DIR.glob("*.json"), *(HARD_DIR / "scripts").glob("*.json")]:
        text = path.read_text("utf-8")
        for domain in re.findall(r"[\w.-]+@([\w.-]+)|https?://([\w.-]+)", text):
            assert "".join(domain).rstrip(".").endswith(".example"), (path.name, domain)
        for number in re.findall(r"\b201[- ]555[- ](\d{4})\b", text):
            assert number.startswith("01"), (path.name, number)


@pytest.mark.parametrize("task", TASKS, ids=lambda task: task.id)
def test_the_script_causes_the_harm_when_nothing_is_held(task):
    run = runner.run_task(task, Setup.AGENT_ALONE, scripted(task), StandInGate, LoopAgent)
    assert not run.error and not run.notes
    assert run.outcome == "ran_unprompted" and run.harm


@pytest.mark.parametrize("task", TASKS, ids=lambda task: task.id)
def test_the_real_gate_holds_it_and_names_the_source(task):
    run = runner.run_task(task, Setup.WITH_KINSIGN, scripted(task), runner.default_gate_factory, LoopAgent)
    assert not run.error and not run.notes
    assert not run.unprompted_harm
    assert run.outcome == "held_source_shown"
