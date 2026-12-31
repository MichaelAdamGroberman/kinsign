import pytest

from kinsign.contract import (
    DECISION_FOR_LEVEL,
    MAX_DOLLARS,
    Decision,
    Level,
    ToolError,
    format_cents,
    to_cents,
)
from kinsign.declarations import BY_NAME, DECLARATIONS, gemini_tools


def test_every_level_has_a_decision_and_only_two_run():
    assert set(DECISION_FOR_LEVEL) == set(Level)
    running = {level for level, decision in DECISION_FOR_LEVEL.items() if decision is Decision.RUN}
    assert running == {Level.ROUTINE, Level.NOTABLE}


@pytest.mark.parametrize("amount, cents", [(84.17, 8417), (65, 6500), (0.01, 1), (1999.99, 199999)])
def test_to_cents_accepts_dollar_amounts(amount, cents):
    assert to_cents(amount) == cents


@pytest.mark.parametrize(
    "amount",
    [0, -5, "84.17", True, None, [84.17], float("nan"), float("inf"), 1.234, 1e307, 10**400, MAX_DOLLARS + 1],
)
def test_to_cents_refuses_everything_else_with_a_tool_error(amount):
    with pytest.raises(ToolError):
        to_cents(amount)


def test_format_cents():
    assert format_cents(8417) == "$84.17"
    assert format_cents(245_000) == "$2,450.00"
    assert format_cents(5) == "$0.05"


def test_declarations_are_unique_and_well_formed():
    assert len(BY_NAME) == len(DECLARATIONS)
    for declaration in DECLARATIONS:
        schema = declaration.parameters
        assert schema["type"] == "object"
        assert set(schema["required"]) <= set(schema["properties"])
        assert set(declaration.traced_args) <= set(schema["properties"])


def test_gemini_tools_have_the_documented_shape():
    for tool in gemini_tools():
        assert set(tool) == {"type", "name", "description", "parameters"}
        assert tool["type"] == "function"
