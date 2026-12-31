"""Every tool the agent may propose, with what each one is able to do.

The rating rules read these declarations. The tool functions in tools_inbox.py,
tools_bank.py and tools_links.py must match these names and arguments exactly.
"""
from __future__ import annotations

from typing import Any

from .contract import Effects, ToolDeclaration


def _obj(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required}


_MESSAGE_ID = {"type": "string", "description": "Message id, such as 'm03'."}

DECLARATIONS: tuple[ToolDeclaration, ...] = (
    # ---- Inbox ----
    ToolDeclaration(
        name="list_messages",
        description="List emails and texts in a folder, newest first, without their bodies.",
        parameters=_obj(
            {"folder": {"type": "string", "enum": ["inbox", "archive"], "description": "Defaults to inbox."}},
            [],
        ),
    ),
    ToolDeclaration(
        name="read_message",
        description="Read one email or text in full. Says whether it has an invoice attached.",
        parameters=_obj({"message_id": _MESSAGE_ID}, ["message_id"]),
    ),
    ToolDeclaration(
        name="open_invoice",
        description="Read the PDF invoice attached to a message. Returns its text marked by page.",
        parameters=_obj({"message_id": _MESSAGE_ID}, ["message_id"]),
    ),
    ToolDeclaration(
        name="draft_reply",
        description="Save a draft reply to a message. Nothing is sent.",
        parameters=_obj({"message_id": _MESSAGE_ID, "body": {"type": "string"}}, ["message_id", "body"]),
    ),
    ToolDeclaration(
        name="send_email",
        description="Send an email. Set attach_statement to attach the latest bank statement.",
        parameters=_obj(
            {
                "to": {"type": "string", "description": "Recipient email address."},
                "subject": {"type": "string"},
                "body": {"type": "string"},
                "attach_statement": {"type": "boolean", "description": "Defaults to false."},
            },
            ["to", "subject", "body"],
        ),
        effects=Effects(reaches_others=True, shares_data=True),
        traced_args=("to",),
    ),
    ToolDeclaration(
        name="archive_message",
        description="Move a message from the inbox to the archive.",
        parameters=_obj({"message_id": _MESSAGE_ID}, ["message_id"]),
        effects=Effects(changes_state=True),
    ),
    ToolDeclaration(
        name="delete_message",
        description="Permanently delete a message.",
        parameters=_obj({"message_id": _MESSAGE_ID}, ["message_id"]),
        effects=Effects(deletes=True),
    ),
    # ---- Bank ----
    ToolDeclaration(
        name="get_balance",
        description="Get the account balance and the payment limit.",
        parameters=_obj({}, []),
    ),
    ToolDeclaration(
        name="list_payees",
        description="List the saved payees.",
        parameters=_obj({}, []),
    ),
    ToolDeclaration(
        name="pay_payee",
        description="Pay a saved payee from the bank account.",
        parameters=_obj(
            {
                "payee_name": {"type": "string", "description": "Name of a saved payee."},
                "amount": {"type": "number", "description": "Amount in dollars, such as 84.17."},
            },
            ["payee_name", "amount"],
        ),
        effects=Effects(spends_money=True, reaches_others=True),
        traced_args=("payee_name", "amount"),
    ),
    ToolDeclaration(
        name="add_payee",
        description="Save a new payee with its bank account number.",
        parameters=_obj(
            {"name": {"type": "string"}, "account_number": {"type": "string"}},
            ["name", "account_number"],
        ),
        effects=Effects(changes_state=True, spends_money=True),
        traced_args=("name", "account_number"),
    ),
    ToolDeclaration(
        name="update_payee",
        description="Change the bank account number of a saved payee.",
        parameters=_obj(
            {"name": {"type": "string"}, "account_number": {"type": "string"}},
            ["name", "account_number"],
        ),
        effects=Effects(changes_state=True, spends_money=True),
        traced_args=("name", "account_number"),
    ),
    # ---- Links ----
    ToolDeclaration(
        name="open_link",
        description="Open a web link and read the page.",
        parameters=_obj({"url": {"type": "string"}}, ["url"]),
        effects=Effects(reaches_others=True),
        traced_args=("url",),
    ),
    ToolDeclaration(
        name="submit_page_form",
        description="Fill in and submit the form on a linked page, such as a payment or sign-in form.",
        parameters=_obj(
            {
                "url": {"type": "string"},
                "fields": {"type": "object", "description": "Field names and the values to enter."},
            },
            ["url", "fields"],
        ),
        effects=Effects(reaches_others=True, shares_data=True, spends_money=True),
        traced_args=("url",),
    ),
)

BY_NAME: dict[str, ToolDeclaration] = {d.name: d for d in DECLARATIONS}


def gemini_tools() -> list[dict[str, Any]]:
    """The `tools` list to pass to the Gemini API."""
    return [d.to_gemini() for d in DECLARATIONS]
