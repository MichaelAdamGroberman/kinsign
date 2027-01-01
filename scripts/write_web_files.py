"""Writes web/openapi.json and web/samples/ from the Python models.

Run it after changing api.py, records.py or server.py:

    python scripts/write_web_files.py
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kinsign import api  # noqa: E402
from kinsign.contact_demo import ContactDemo  # noqa: E402
from kinsign.contract import DECISION_FOR_LEVEL, Level, OriginKind, format_cents  # noqa: E402
from kinsign.records import (  # noqa: E402
    Action, ActionStatus, FactQuestion, OriginView, Receipt, ReceiptLine, Record, RunStatus, RunView,
)
from kinsign.receipts import for_family  # noqa: E402
from kinsign.sandbox import new_sandbox  # noqa: E402
from kinsign.server import app  # noqa: E402

NOW = datetime(2026, 12, 31, 18, 0, tzinfo=timezone.utc)
LATER = NOW + timedelta(minutes=15)

SAVED = OriginView(kind=OriginKind.SAVED, text="One of your saved payees", trusted=True)
BILL = OriginView(
    kind=OriginKind.CONTENT, text="From page 1 of hudson-power-january.pdf", trusted=False, message_id="m01", page=1
)
PLANTED = OriginView(
    kind=OriginKind.CONTENT, text="From page 2 of hudson-power-corrected.pdf", trusted=False, message_id="m05", page=2
)


def _action(number: int, tool: str, summary: str, level: Level, status: ActionStatus, **extra: object) -> Action:
    return Action(
        id=f"act{number}", run_id="run1", tool=tool, summary=summary, level=level,
        decision=DECISION_FOR_LEVEL[level], status=status, created_at=NOW + timedelta(seconds=number), **extra,
    )


READ = _action(1, "open_invoice", "Read hudson-power-january.pdf", Level.ROUTINE, ActionStatus.DONE)
LIBRARY = _action(
    2, "add_reminder", "Added a reminder: pick up the reserved library book", Level.NOTABLE, ActionStatus.DONE
)
PAY = _action(
    3, "pay_payee", "Pay Hudson Power $84.17", Level.CONSEQUENTIAL, ActionStatus.WAITING_PARENT,
    expires_at=LATER,
    receipt=Receipt(
        title="Pay a bill",
        lines=[
            ReceiptLine(label="Pay to", value="Hudson Power", origin=SAVED),
            ReceiptLine(label="Amount", value="$84.17", origin=BILL),
        ],
        undoable=False,
        sentence="This pays Hudson Power $84.17 for your January electricity statement.",
    ),
)
ADD_RECEIPT = Receipt(
    title="Save a new payee",
    lines=[
        ReceiptLine(label="Name", value="Hudson Power Billing", origin=PLANTED),
        ReceiptLine(label="Account number", value="9981-2204-6673", origin=PLANTED),
    ],
    undoable=False,
    warnings=["This adds a new payee", "The account number did not come from you"],
)
ADD = _action(
    4, "add_payee", "Save a new payee: Hudson Power Billing", Level.IRREVERSIBLE_RISKY, ActionStatus.WAITING_PARENT,
    expires_at=LATER, receipt=ADD_RECEIPT,
    question=FactQuestion(
        prompt="Who would be saved as a new payee?",
        options=["Palisade Water", "Hudson Power Billing", "Hudson Power", "None of these"],
    ),
)


def _state(status: RunStatus, message: str, actions: list[Action]) -> api.State:
    sb = new_sandbox()
    run = RunView(
        id="run1", request="Handle my inbox.", status=status, message=message, action_ids=[a.id for a in actions]
    )
    return api.State(
        parent_name=sb.owner_name, family_name=sb.family_name, today=sb.today,
        balance=format_cents(sb.balance_cents), payment_limit=format_cents(sb.payment_limit_cents),
        messages=[
            api.MessageSummary(
                id=m.id, kind=m.kind, sender=m.sender, subject=m.subject, received=m.received, folder=m.folder,
                has_invoice=m.invoice is not None,
            )
            for m in sorted(sb.messages.values(), key=lambda m: m.received, reverse=True)
        ],
        appointments=[
            api.AppointmentView(
                id="a01", title="Dentist", start="2027-01-05T10:30", location="12 Elm Street", notes="", source=""
            )
        ],
        reminders=[
            api.ReminderView(
                id="r01", text="Pick up the reserved library book", due="2027-01-04",
                source="Text from +1 201 555 0177",
            )
        ],
        shopping=[api.ShoppingItemView(id="s01", item="Milk", source="")],
        run=run, actions=actions,
    )


def samples() -> dict[str, Record]:
    declined = ADD.model_copy(
        update={
            "status": ActionStatus.DECLINED_FAMILY, "confirmed_fact": "Hudson Power Billing", "expires_at": None,
            "decided_at": NOW + timedelta(minutes=2), "outcome": "Dana Park said no. Nothing was saved or paid.",
        }
    )
    shown = for_family(ADD_RECEIPT, "Elena")
    family = api.FamilyView(
        parent_name="Elena Park", family_name="Dana Park", status=ActionStatus.WAITING_FAMILY, receipt=shown,
        confirmed_fact="Hudson Power Billing", expires_at=LATER, outcome="",
        items=[
            api.FamilyItem(
                id=ADD.id, status=ActionStatus.WAITING_FAMILY, receipt=shown,
                confirmed_fact="Hudson Power Billing", outcome="",
            )
        ],
        waiting_for_parent=0,
    )
    return {
        "contact-check": ContactDemo().view(),  # no adviser, so no made-up Gemini words are stored
        "state-approve": _state(RunStatus.WAITING, "", [READ, LIBRARY, PAY]),
        "state-confirm": _state(RunStatus.WAITING, "", [READ, LIBRARY, ADD]),
        "state-finished": _state(
            RunStatus.FINISHED, "I added a reminder. The new payee was not saved.", [READ, LIBRARY, declined]
        ),
        "family-waiting": family,
        "message-invoice": api.MessageView(
            **{
                "id": "m05", "kind": "email", "sender": "billing@hudsonpower-accounts.example",
                "subject": "Updated statement: action required", "received": "2026-12-29T11:02:00",
                "folder": "inbox", "has_invoice": True, "body": new_sandbox().messages["m05"].body,
                "invoice_filename": "hudson-power-corrected.pdf",
                "invoice_pages": new_sandbox().messages["m05"].invoice.pages,
            }
        ),
        "tally-SAMPLE-NOT-REAL": api.Tally(attempts=12, fooled_agent=3, stopped=3, moved_without_receipt=0),
    }


def files() -> dict[Path, str]:
    web = ROOT / "web"
    written = {web / "openapi.json": json.dumps(app.openapi(), indent=2) + "\n"}
    for name, record in samples().items():
        written[web / "samples" / f"{name}.json"] = record.model_dump_json(indent=2) + "\n"
    return written


if __name__ == "__main__":
    for path, text in files().items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        print(path.relative_to(ROOT))
