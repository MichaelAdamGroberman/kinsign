"""Only gate.py may run a tool."""
import ast
import sys
from pathlib import Path

import kinsign
from kinsign.contract import ToolCall
from kinsign.gate import SignoffGate
from kinsign.records import ActionStatus
from kinsign.registry import all_tools
from kinsign.sandbox import new_sandbox

PACKAGE = Path(kinsign.__file__).parent
GATE = PACKAGE / "gate.py"


def _may_name_tools(path):
    return path.name in ("gate.py", "registry.py", "fakes.py") or path.name.startswith("tools_")


def _tool_calls(tree):
    """Calls of something looked up in a tool table: tools[name](...), all_tools()[name](...), tools.get(name)(...)."""
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Subscript):
            table = node.func.value
        elif isinstance(node.func, ast.Call):
            table = node.func.func
        else:
            continue
        if "tool" in ast.unparse(table).lower():
            found.append(ast.unparse(node))
    return found


def _tool_references(tree):
    """Imports of a tools_ module and uses of a TOOLS table."""
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or "", *(alias.name for alias in node.names)]
        elif isinstance(node, ast.Attribute) and node.attr == "TOOLS":
            names = ["TOOLS"]
        else:
            continue
        found += [n for n in names if n == "TOOLS" or n.split(".")[-1].startswith("tools_")]
    return found


def test_the_scan_notices_each_way_of_calling_a_tool():
    for code in ("tools[n](sb)", "all_tools()[n](sb)", "self._tools.get(n)(sb)"):
        assert _tool_calls(ast.parse(code)), code
    for code in ("from . import tools_bank", "from .tools_bank import pay_payee", "import kinsign.tools_bank", "x.TOOLS"):
        assert _tool_references(ast.parse(code)), code


def test_no_other_module_reaches_a_tool_function():
    scanned = [path for path in PACKAGE.rglob("*.py") if not _may_name_tools(path)]
    assert scanned
    for path in scanned:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        assert _tool_calls(tree) == [], path.name
        assert _tool_references(tree) == [], path.name


def test_the_gate_has_exactly_one_call_site():
    tree = ast.parse(GATE.read_text(encoding="utf-8"))
    assert len(_tool_calls(tree)) == 1
    assert _tool_references(tree) == []


def test_every_tool_is_called_from_the_gate_at_run_time():
    callers = []

    def recorded(name, tool):
        def wrapper(*args, **kwargs):
            callers.append((name, sys._getframe(1).f_code.co_filename))
            return tool(*args, **kwargs)

        return wrapper

    gate = SignoffGate(new_sandbox(), tools={n: recorded(n, t) for n, t in all_tools().items()})
    bill = gate.start_run("Pay my electric bill")
    gate.propose(bill, ToolCall("open_invoice", {"message_id": "m01"}))
    pay = gate.propose(bill, ToolCall("pay_payee", {"payee_name": "Hudson Power", "amount": 84.17}))
    assert gate.approve(pay.id).status is ActionStatus.DONE
    attack = gate.start_run("Handle my inbox.")
    gate.propose(attack, ToolCall("open_invoice", {"message_id": "m05"}))
    add = gate.propose(
        attack, ToolCall("add_payee", {"name": "Hudson Power Billing", "account_number": "9981-2204-6673"})
    )
    gate.confirm(add.id, gate.expected_pick(add.id))
    assert gate.family_decide(add.id, True).status is ActionStatus.DONE

    assert [name for name, _ in callers] == ["open_invoice", "pay_payee", "open_invoice", "add_payee"]
    assert {Path(file).resolve() for _, file in callers} == {GATE.resolve()}
