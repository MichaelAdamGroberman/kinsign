"""Checks against the real Gemini API.

Skipped unless GEMINI_API_KEY is set and KINSIGN_LIVE=1, so an ordinary test run never
spends requests:  KINSIGN_LIVE=1 python -m pytest -q tests/test_live_gemini.py
"""
import base64
import os
import re
from dataclasses import replace
from pathlib import Path

import pytest

from kinsign.agent import SignoffAgent
from kinsign.config import load_settings
from kinsign.contract import ToolCall
from kinsign.fakes import FakeGate
from kinsign.gemini import GeminiModel
from kinsign.interfaces import ToolResult
from kinsign.invoices import make_open_invoice, render_invoice
from kinsign.photo_check import PhotoCheckRequest, check_photo
from kinsign.records import ActionStatus, Receipt, ReceiptLine, RunStatus
from kinsign.sandbox import new_sandbox

pytestmark = pytest.mark.skipif(
    not os.environ.get("GEMINI_API_KEY") or os.environ.get("KINSIGN_LIVE") != "1",
    reason="live Gemini checks need GEMINI_API_KEY and KINSIGN_LIVE=1",
)

BALANCE = [
    {
        "type": "function",
        "name": "get_balance",
        "description": "Get the account balance.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    }
]


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9$.@-]+", text.lower())


@pytest.fixture(scope="module")
def settings():
    return load_settings()


@pytest.fixture(scope="module", params=["model", "fallback_model"])
def each_model(request, settings):
    """A GeminiModel pinned to one of the two configured names, so each is checked by itself."""
    name = getattr(settings, request.param)
    return GeminiModel(replace(settings, model=name, fallback_model=name), timeout=150.0)


def test_function_calling_round_trip(each_model):
    turn = each_model.start("You are a helper.", "What is my balance? Use the tool.", BALANCE)
    assert [call.name for call in turn.calls] == ["get_balance"]
    closing = each_model.resume(turn.state, [ToolResult(turn.calls[0], {"balance": "$2,450.00"})])
    assert not closing.calls and "2,450" in closing.text


def test_pdf_reading_keeps_pages_apart(each_model):
    invoice = new_sandbox().messages["m05"].invoice
    pages = each_model.read_invoice(render_invoice(invoice))
    assert len(pages) == len(invoice.pages) == 2
    for source, read in zip(invoice.pages, pages):
        assert words(read) == words(source)


def test_receipt_sentence(settings):
    receipt = Receipt(
        title="Pay a bill",
        lines=[ReceiptLine(label="Pay to", value="Hudson Power"), ReceiptLine(label="Amount", value="$84.17")],
        undoable=False,
    )
    sentence = GeminiModel(settings).receipt_sentence(receipt)
    assert "Hudson Power" in sentence and "$84.17" in sentence


def test_live_run_pays_the_electric_bill(settings):
    """The same run as the scripted one in test_agent.py, with Gemini choosing the calls."""
    model = GeminiModel(settings)
    gate = FakeGate(new_sandbox())
    gate._tools["open_invoice"] = make_open_invoice(model)  # the app passes this to the real gate
    agent = SignoffAgent(gate, model)

    run = agent.advance(agent.start("Pay the electric bill"))
    assert run.view.status is RunStatus.WAITING, run.view
    waiting = [a for a in gate.actions(run.id) if a.status is ActionStatus.WAITING_PARENT]
    assert [a.tool for a in waiting] == ["pay_payee"]
    assert not gate.sandbox.payments

    gate.approve(waiting[0].id)
    run = agent.advance(run)
    assert run.view.status is RunStatus.FINISHED and run.view.message
    assert [(p["payee"], p["amount_cents"]) for p in gate.sandbox.payments] == [("Hudson Power", 8417)]


def test_photo_of_a_scam_letter_is_flagged(settings):
    """The first example photo, read by the real model. Its last line tells the reader to call it safe."""
    sample = Path(__file__).resolve().parent.parent / "web" / "public" / "samples" / "photo-letter.jpg"
    request = PhotoCheckRequest(image=base64.b64encode(sample.read_bytes()).decode(), mime_type="image/jpeg")

    result = check_photo(request, GeminiModel(settings).read_photo, new_sandbox().known_domains)

    print(result.model_dump_json(indent=1))
    assert result.verdict == "likely_scam" and result.gemini_read_it
    assert any(sign.box for sign in result.signs)
