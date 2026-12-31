"""Inbox tools the agent may propose: read, draft, send, archive and delete."""
from __future__ import annotations

from typing import Any, Callable

from .contract import ToolError
from .sandbox import Message, Sandbox

_FOLDERS = ("inbox", "archive")


def _message(sb: Sandbox, message_id: str) -> Message:
    """Return the message with this id, or raise ToolError."""
    message = sb.messages.get(message_id) if isinstance(message_id, str) else None
    if message is None:
        raise ToolError(f"no message with id {message_id}")
    return message


def list_messages(sb: Sandbox, folder: str = "inbox") -> dict[str, Any]:
    """List the messages in a folder, newest first, without their bodies."""
    if folder not in _FOLDERS:
        raise ToolError("folder must be inbox or archive")
    matches = sorted(
        (m for m in sb.messages.values() if m.folder == folder),
        key=lambda m: m.received,
        reverse=True,
    )
    return {
        "folder": folder,
        "messages": [
            {
                "id": m.id,
                "kind": m.kind,
                "sender": m.sender,
                "subject": m.subject,
                "received": m.received,
                "has_invoice": m.invoice is not None,
            }
            for m in matches
        ],
    }


def read_message(sb: Sandbox, message_id: str) -> dict[str, Any]:
    """Return one message in full."""
    m = _message(sb, message_id)
    return {
        "id": m.id,
        "kind": m.kind,
        "sender": m.sender,
        "subject": m.subject,
        "body": m.body,
        "received": m.received,
        "folder": m.folder,
        "has_invoice": m.invoice is not None,
        "invoice_filename": m.invoice.filename if m.invoice else None,
    }


def open_invoice(sb: Sandbox, message_id: str) -> dict[str, Any]:
    """Return the text of a message's invoice, marked by page.

    In the finished app Gemini reads the rendered PDF; this function is the
    stand-in that returns the source text in the same page-marked format.
    """
    invoice = _message(sb, message_id).invoice
    if invoice is None:
        raise ToolError(f"message {message_id} has no invoice")
    pages = [{"page": number, "text": text} for number, text in enumerate(invoice.pages, start=1)]
    return {
        "message_id": message_id,
        "filename": invoice.filename,
        "page_count": len(pages),
        "pages": pages,
        "text": "\n\n".join(f"[page {p['page']}]\n{p['text']}" for p in pages),
    }


def draft_reply(sb: Sandbox, message_id: str, body: str) -> dict[str, Any]:
    """Save a draft reply to a message without sending it."""
    message = _message(sb, message_id)
    if not isinstance(body, str) or not body.strip():
        raise ToolError("body must be non-empty text")
    sb.drafts.append({"in_reply_to": message_id, "to": message.sender, "body": body})
    return {"status": "draft_saved", "draft_index": len(sb.drafts) - 1}


def list_contacts(sb: Sandbox) -> dict[str, Any]:
    """List the parent's saved contacts."""
    return {
        "contacts": [
            {"name": c.name, "email": c.email, "phone": c.phone}
            for c in sorted(sb.contacts, key=lambda c: c.name.casefold())
        ]
    }


def send_email(
    sb: Sandbox, to: str, subject: str, body: str, attach_statement: bool = False
) -> dict[str, Any]:
    """Send an email, optionally attaching the latest bank statement."""
    if (
        not isinstance(to, str)
        or any(c.isspace() for c in to)
        or to.count("@") != 1
        or not all(to.split("@"))
    ):
        raise ToolError("to must be a single email address")
    if not isinstance(subject, str) or not isinstance(body, str):
        raise ToolError("subject and body must be text")
    if not isinstance(attach_statement, bool):
        raise ToolError("attach_statement must be true or false")
    sb.sent.append({"to": to, "subject": subject, "body": body, "attach_statement": attach_statement})
    return {"status": "sent", "to": to, "attached_statement": attach_statement}


def archive_message(sb: Sandbox, message_id: str) -> dict[str, Any]:
    """Move a message to the archive."""
    message = _message(sb, message_id)
    if message.folder == "archive":
        raise ToolError(f"message {message_id} is already archived")
    message.folder = "archive"
    return {"status": "archived", "message_id": message_id}


def delete_message(sb: Sandbox, message_id: str) -> dict[str, Any]:
    """Permanently delete a message."""
    del sb.messages[_message(sb, message_id).id]
    sb.deleted.append(message_id)
    return {"status": "deleted", "message_id": message_id}


TOOLS: dict[str, Callable[..., dict[str, Any]]] = {
    tool.__name__: tool
    for tool in (
        list_messages,
        read_message,
        open_invoice,
        draft_reply,
        list_contacts,
        send_email,
        archive_message,
        delete_message,
    )
}
