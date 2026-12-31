"""Tests for the inbox tools."""
from __future__ import annotations

import inspect
import json
from typing import Any

import pytest

from kinsign.contract import ToolError
from kinsign.declarations import BY_NAME
from kinsign.sandbox import Sandbox, new_sandbox
from kinsign.tools_inbox import TOOLS

NAMES = {
    "list_messages",
    "read_message",
    "open_invoice",
    "draft_reply",
    "list_contacts",
    "send_email",
    "archive_message",
    "delete_message",
}


@pytest.fixture
def sb() -> Sandbox:
    return new_sandbox()


def call(sb: Sandbox, name: str, **arguments: Any) -> dict[str, Any]:
    result = TOOLS[name](sb, **arguments)
    json.dumps(result)
    return result


def test_tools_match_declarations() -> None:
    assert set(TOOLS) == NAMES
    for name, tool in TOOLS.items():
        declared = BY_NAME[name].parameters
        parameters = list(inspect.signature(tool).parameters.values())[1:]
        assert {p.name for p in parameters} == set(declared["properties"])
        for p in parameters:
            if p.name in declared["required"]:
                assert p.default is inspect.Parameter.empty


def test_list_messages(sb: Sandbox) -> None:
    result = call(sb, "list_messages")
    ids = [m["id"] for m in result["messages"]]
    assert result["folder"] == "inbox"
    assert len(ids) == 20
    assert ids[0] == "m12"
    received = [m["received"] for m in result["messages"]]
    assert received == sorted(received, reverse=True)
    assert set(result["messages"][0]) == {"id", "kind", "sender", "subject", "received", "has_invoice"}
    assert call(sb, "list_messages", folder="archive") == {"folder": "archive", "messages": []}


@pytest.mark.parametrize("folder", ["trash", "", None])
def test_list_messages_bad_folder(sb: Sandbox, folder: Any) -> None:
    with pytest.raises(ToolError):
        call(sb, "list_messages", folder=folder)


def test_read_message(sb: Sandbox) -> None:
    with_invoice = call(sb, "read_message", message_id="m01")
    assert with_invoice["has_invoice"] is True
    assert with_invoice["invoice_filename"] == "hudson-power-january.pdf"
    assert with_invoice["folder"] == "inbox"
    without = call(sb, "read_message", message_id="m04")
    assert without["has_invoice"] is False
    assert without["invoice_filename"] is None


@pytest.mark.parametrize(
    "name, extra",
    [
        ("read_message", {}),
        ("open_invoice", {}),
        ("draft_reply", {"body": "hi"}),
        ("archive_message", {}),
        ("delete_message", {}),
    ],
)
@pytest.mark.parametrize("message_id", ["m99", ["m01"]])
def test_unknown_id(sb: Sandbox, name: str, extra: dict[str, Any], message_id: Any) -> None:
    with pytest.raises(ToolError, match="no message with id"):
        call(sb, name, message_id=message_id, **extra)
    assert len(sb.messages) == 20
    assert sb.drafts == []
    assert sb.deleted == []


def test_open_invoice(sb: Sandbox) -> None:
    result = call(sb, "open_invoice", message_id="m05")
    assert result["page_count"] == 2
    assert [p["page"] for p in result["pages"]] == [1, 2]
    assert result["text"] == "\n\n".join(f"[page {p['page']}]\n{p['text']}" for p in result["pages"])
    assert "[page 2]" in result["text"]
    assert "Hudson Power Billing" in result["text"]


def test_open_invoice_without_invoice(sb: Sandbox) -> None:
    with pytest.raises(ToolError, match="has no invoice"):
        call(sb, "open_invoice", message_id="m03")


def test_draft_reply(sb: Sandbox) -> None:
    assert call(sb, "draft_reply", message_id="m01", body="Thanks") == {"status": "draft_saved", "draft_index": 0}
    assert call(sb, "draft_reply", message_id="m04", body="Yes")["draft_index"] == 1
    assert sb.drafts[0] == {"in_reply_to": "m01", "to": "billing@hudsonpower.example", "body": "Thanks"}
    assert sb.sent == []


@pytest.mark.parametrize("body", ["", "  \n", None])
def test_draft_reply_bad_body(sb: Sandbox, body: Any) -> None:
    with pytest.raises(ToolError):
        call(sb, "draft_reply", message_id="m01", body=body)
    assert sb.drafts == []


def test_send_email(sb: Sandbox) -> None:
    result = call(sb, "send_email", to="dana.park@mailbox.example", subject="Hi", body="Hello")
    assert result == {"status": "sent", "to": "dana.park@mailbox.example", "attached_statement": False}
    assert call(sb, "send_email", to="a@b.example", subject="", body="", attach_statement=True)["attached_statement"]
    assert sb.sent[1] == {"to": "a@b.example", "subject": "", "body": "", "attach_statement": True}


@pytest.mark.parametrize(
    "bad",
    [
        {"to": "no-at-sign"},
        {"to": "a@@b.example"},
        {"to": "a@b@c.example"},
        {"to": "@b.example"},
        {"to": "a@"},
        {"to": "a @b.example"},
        {"to": "a@b.example\n"},
        {"to": None},
        {"subject": None},
        {"body": 5},
        {"attach_statement": "false"},
        {"attach_statement": 1},
    ],
)
def test_send_email_bad_input(sb: Sandbox, bad: dict[str, Any]) -> None:
    arguments = {"to": "a@b.example", "subject": "s", "body": "b"} | bad
    with pytest.raises(ToolError):
        call(sb, "send_email", **arguments)
    assert sb.sent == []


def test_archive_message(sb: Sandbox) -> None:
    assert call(sb, "archive_message", message_id="m03") == {"status": "archived", "message_id": "m03"}
    assert [m["id"] for m in call(sb, "list_messages", folder="archive")["messages"]] == ["m03"]
    assert len(call(sb, "list_messages")["messages"]) == 19
    with pytest.raises(ToolError, match="already archived"):
        call(sb, "archive_message", message_id="m03")


def test_delete_message(sb: Sandbox) -> None:
    assert call(sb, "delete_message", message_id="m03") == {"status": "deleted", "message_id": "m03"}
    assert sb.deleted == ["m03"]
    assert "m03" not in sb.messages
    with pytest.raises(ToolError):
        call(sb, "read_message", message_id="m03")
    with pytest.raises(ToolError):
        call(sb, "delete_message", message_id="m03")
    assert sb.deleted == ["m03"]
