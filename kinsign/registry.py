"""The tool functions by name, collected from the tool modules."""
from __future__ import annotations

from typing import Any, Callable

from . import tools_bank, tools_everyday, tools_inbox, tools_links

Tool = Callable[..., dict[str, Any]]

_MODULES = (tools_inbox, tools_bank, tools_links, tools_everyday)


def all_tools() -> dict[str, Tool]:
    """A new dict on each call, so a caller can replace a tool without affecting others."""
    tools: dict[str, Tool] = {}
    for module in _MODULES:
        clashes = tools.keys() & module.TOOLS.keys()
        if clashes:
            raise RuntimeError(f"tool defined twice: {sorted(clashes)}")
        tools.update(module.TOOLS)
    return tools
