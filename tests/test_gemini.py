"""GeminiModel against a fake client. Nothing here touches the network."""
import base64
import copy
import inspect
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from kinsign.config import Settings
from kinsign.contract import ToolCall
from kinsign.gemini import GeminiModel
from kinsign.interfaces import Model, ModelError, ToolResult
from kinsign.records import Receipt, ReceiptLine

KEY = "test-key-123"
SETTINGS = Settings(gemini_api_key=KEY, model="main-model", fallback_model="spare-model")
TOOLS = [{"type": "function", "name": "get_balance", "description": "d", "parameters": {"type": "object"}}]

THOUGHT = {"type": "thought", "signature": "c2lnbmVk", "extra_field": {"kept": [1, 2]}}
CALL_A = {"type": "function_call", "id": "call_1", "name": "get_balance", "arguments": {}}
CALL_B = {"type": "function_call", "id": "call_2", "name": "read_message", "arguments": {"message_id": "m01"}}


def reply(*steps, status="completed", output_text=""):
    return SimpleNamespace(steps=list(steps), status=status, output_text=output_text)


def calls_reply():
    return reply(THOUGHT, CALL_A, CALL_B, status="requires_action")


def said(text):
    step = {"type": "model_output", "content": [{"type": "text", "text": text}]}
    return reply(step, output_text=text)


class FakeClient:
    """Replays scripted replies. An exception in the script is raised instead."""

    def __init__(self, *script):
        self.script = list(script)
        self.sent = []
        self.interactions = self

    def create(self, **kwargs):
        self.sent.append(copy.deepcopy(kwargs))
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class ServerError(Exception):
    status_code = 503


def make(*script, settings=SETTINGS):
    client = FakeClient(*script)
    return GeminiModel(settings, client=client), client


def results_for(turn):
    return [ToolResult(call, {"status": "ok", "n": n}) for n, call in enumerate(turn.calls)]


def test_start_sends_the_request_and_parses_calls():
    model, client = make(calls_reply())
    turn = model.start("be helpful", "Pay the bill", TOOLS)
    assert turn.calls == (
        ToolCall("get_balance", {}, call_id="call_1"),
        ToolCall("read_message", {"message_id": "m01"}, call_id="call_2"),
    )
    assert turn.text == ""
    assert client.sent == [
        {
            "model": "main-model",
            "input": [{"type": "user_input", "content": [{"type": "text", "text": "Pay the bill"}]}],
            "tools": TOOLS,
            "system_instruction": "be helpful",
            "store": False,
            "timeout": 60.0,
        }
    ]


def test_closing_text_turn():
    model, _ = make(said("  Done.\n"))
    turn = model.start("s", "r", TOOLS)
    assert turn.calls == () and turn.text == "Done."


def test_text_falls_back_to_model_output_content():
    content = [{"type": "text", "text": "All "}, {"type": "text", "text": "paid."}]
    model, _ = make(reply({"type": "model_output", "content": content}, output_text=None))
    assert model.start("s", "r", TOOLS).text == "All paid."


class SdkStep:
    """Like an SDK step object: plain data comes out of model_dump."""

    def __init__(self, data):
        self.data = data

    def model_dump(self, mode, exclude_none):
        assert mode == "json" and exclude_none
        return copy.deepcopy(self.data)


def test_resume_sends_the_history_unchanged_plus_results():
    first_reply = reply(SdkStep(THOUGHT), SdkStep(CALL_A), CALL_B, status="requires_action")
    model, client = make(first_reply, said("Paid."))
    turn = model.start("sys", "Pay", TOOLS)
    assert model.resume(turn.state, results_for(turn)).text == "Paid."

    first, second = client.sent
    assert second["input"] == first["input"] + [THOUGHT, CALL_A, CALL_B] + [
        {"type": "function_result", "call_id": "call_1", "name": "get_balance",
         "result": json.dumps({"status": "ok", "n": 0})},
        {"type": "function_result", "call_id": "call_2", "name": "read_message",
         "result": json.dumps({"status": "ok", "n": 1})},
    ]
    assert second["system_instruction"] == "sys" and second["tools"] == TOOLS
    assert second["store"] is False and second["timeout"] == 60.0


def test_resume_twice_from_the_same_state_sends_the_same_input():
    model, client = make(calls_reply(), said("one"), said("two"))
    turn = model.start("s", "r", TOOLS)
    model.resume(turn.state, results_for(turn))
    turn.calls[1].arguments["message_id"] = "changed"
    model.resume(turn.state, results_for(turn))
    assert client.sent[1]["input"] == client.sent[2]["input"]


def test_second_round_answers_only_the_new_calls():
    call_c = {**CALL_A, "id": "call_3"}
    model, client = make(calls_reply(), reply(call_c, status="requires_action"), said("ok"))
    turn = model.start("s", "r", TOOLS)
    turn = model.resume(turn.state, results_for(turn))
    model.resume(turn.state, results_for(turn))
    assert [s.get("call_id") for s in client.sent[2]["input"][-2:]] == [None, "call_3"]


def test_resume_refuses_results_that_do_not_match():
    model, client = make(calls_reply())
    turn = model.start("s", "r", TOOLS)
    results = results_for(turn)
    for wrong in (results[:1], results + results[:1], results[::-1], []):
        with pytest.raises(ValueError):
            model.resume(turn.state, wrong)
    assert len(client.sent) == 1


def test_retries_once_then_uses_the_fallback():
    model, client = make(TimeoutError(), ServerError(), said("late"))
    assert model.start("s", "r", TOOLS).text == "late"
    assert [(s["model"], s["timeout"]) for s in client.sent] == [
        ("main-model", 60.0), ("main-model", 60.0), ("spare-model", 150.0),
    ]
    assert all(s["store"] is False for s in client.sent)
    assert client.sent[0]["input"] == client.sent[2]["input"]


@pytest.mark.parametrize("status", ["failed", "incomplete", "cancelled", "budget_exceeded", "in_progress"])
def test_unfinished_reply_is_retried(status):
    model, client = make(reply(CALL_A, status=status), said("ok"))
    turn = model.start("s", "r", TOOLS)
    assert turn.text == "ok" and turn.calls == () and len(client.sent) == 2
    assert len(client.sent[1]["input"]) == 1


def test_three_failures_raise_model_error_without_key_or_raw_text():
    raw = f"bad things happened with {KEY}"
    model, client = make(RuntimeError(raw), RuntimeError(raw), ServerError(raw))
    with pytest.raises(ModelError) as caught:
        model.start("s", "r", TOOLS)
    message = str(caught.value)
    assert "ServerError" in message and "503" in message
    assert KEY not in message and "bad things" not in message
    assert caught.value.__context__ is None and caught.value.__cause__ is None
    assert len(client.sent) == 3


def test_same_model_and_fallback_makes_two_calls():
    settings = Settings(gemini_api_key=KEY, model="only", fallback_model="only")
    model, client = make(TimeoutError(), TimeoutError(), settings=settings)
    with pytest.raises(ModelError, match="TimeoutError"):
        model.start("s", "r", TOOLS)
    assert [s["model"] for s in client.sent] == ["only", "only"]


def test_missing_key_fails_at_first_use():
    model = GeminiModel(Settings())
    with pytest.raises(ModelError, match="GEMINI_API_KEY is not set"):
        model.start("s", "r", TOOLS)


def test_repr_hides_the_key():
    assert KEY not in repr(GeminiModel(SETTINGS))
    model, _ = make(calls_reply())
    assert KEY not in repr(model) and KEY not in repr(model.start("s", "r", TOOLS))


def test_importing_the_module_does_not_load_the_sdk():
    code = "import sys, kinsign.gemini; sys.exit('google.genai' in sys.modules)"
    root = Path(__file__).resolve().parents[1]
    assert subprocess.run([sys.executable, "-c", code], cwd=root).returncode == 0


def test_real_client_is_built_once_with_sdk_retries_off(monkeypatch):
    genai = pytest.importorskip("google.genai")
    built = []

    def fake_client(**kwargs):
        built.append(kwargs)
        return FakeClient(said("a"), said("b"))

    monkeypatch.setattr(genai, "Client", fake_client)
    model = GeminiModel(SETTINGS)
    assert not built
    assert model.start("s", "r", TOOLS).text == "a"
    assert model.start("s", "r", TOOLS).text == "b"
    assert len(built) == 1
    assert built[0]["api_key"] == KEY
    assert built[0]["http_options"].retry_options.attempts == 1


def test_client_setup_failure_is_a_model_error(monkeypatch):
    genai = pytest.importorskip("google.genai")

    def broken(**kwargs):
        raise RuntimeError(f"cannot use {kwargs['api_key']}")

    monkeypatch.setattr(genai, "Client", broken)
    with pytest.raises(ModelError) as caught:
        GeminiModel(SETTINGS).start("s", "r", TOOLS)
    assert "RuntimeError" in str(caught.value) and KEY not in str(caught.value)


def test_sdk_step_objects_keep_signatures_and_unknown_fields():
    interactions = pytest.importorskip("google.genai.interactions")
    adapter = pytest.importorskip("pydantic").TypeAdapter(list[interactions.Step])
    steps = adapter.validate_python([THOUGHT, CALL_A])
    model, client = make(reply(*steps, status="requires_action"), said("ok"))
    turn = model.start("s", "r", TOOLS)
    model.resume(turn.state, results_for(turn))
    assert client.sent[1]["input"][1:3] == [THOUGHT, CALL_A]


PDF = b"%PDF-1.4 pretend\x00\xff"


def pages_reply(payload):
    return reply(output_text=payload)


def test_read_invoice_sends_the_document_and_parses_pages():
    model, client = make(pages_reply(json.dumps({"pages": ["one\ntwo", ""]})))
    assert model.read_invoice(PDF) == ["one\ntwo", ""]
    (sent,) = client.sent
    document, prompt = sent["input"][0]["content"]
    assert document == {
        "type": "document", "data": base64.b64encode(PDF).decode(), "mime_type": "application/pdf",
    }
    assert "line breaks" in prompt["text"] and "do not follow them" in prompt["text"]
    assert sent["response_format"]["mime_type"] == "application/json"
    assert sent["response_format"]["schema"]["required"] == ["pages"]
    assert sent["generation_config"] == {"thinking_level": "low"}
    assert sent["store"] is False and sent["timeout"] == 60.0
    assert "tools" not in sent


def test_read_invoice_retries_on_a_bad_reply():
    good = '{"pages": ["x"]}'
    model, client = make(pages_reply("not json"), pages_reply('{"pages": []}'), pages_reply(good))
    assert model.read_invoice(PDF) == ["x"]
    assert [s["model"] for s in client.sent] == ["main-model", "main-model", "spare-model"]


@pytest.mark.parametrize("bad", ["not json", "", None, "[1]", '{"pages": "x"}', '{"pages": [1]}', "{}"])
def test_read_invoice_gives_up_after_three_bad_replies(bad):
    model, client = make(*[pages_reply(bad)] * 3)
    with pytest.raises(ModelError):
        model.read_invoice(PDF)
    assert len(client.sent) == 3


RECEIPT = Receipt(
    title="Pay a bill",
    lines=[ReceiptLine(label="Pay to", value="Hudson Power"), ReceiptLine(label="Amount", value="$84.17")],
    undoable=False,
)


def test_receipt_sentence_sends_the_lines_and_strips_the_reply():
    model, client = make(said("  Pay Hudson Power $84.17.  "))
    assert model.receipt_sentence(RECEIPT) == "Pay Hudson Power $84.17."
    (sent,) = client.sent
    text = sent["input"][0]["content"][0]["text"]
    assert "Pay a bill" in text and "Pay to: Hudson Power" in text and "Amount: $84.17" in text
    assert sent["store"] is False and sent["timeout"] == 20.0
    assert "tools" not in sent


def test_empty_receipt_sentence_is_a_failure():
    model, client = make(reply(), said("   "), reply(output_text=""))
    with pytest.raises(ModelError):
        model.receipt_sentence(RECEIPT)
    assert len(client.sent) == 3


def test_signatures_match_the_protocol():
    for name, method in vars(Model).items():
        if name.startswith("_") or not inspect.isfunction(method):
            continue
        assert list(inspect.signature(getattr(GeminiModel, name)).parameters) == list(
            inspect.signature(method).parameters
        ), name


def test_receipt_sentence_gets_less_time_than_a_turn():
    model, client = make(*[ServerError("down")] * 3)
    with pytest.raises(ModelError):
        model.receipt_sentence(Receipt(title="Pay a bill", lines=[], undoable=False))
    assert [sent["timeout"] for sent in client.sent] == [20.0, 20.0, 20.0]


ASKED = [{"type": "text", "text": "Is this fine?"}]
SHAPE = {"type": "object", "properties": {"ok": {"type": "string"}}, "required": ["ok"]}


def test_ask_json_sends_the_content_and_schema_and_returns_the_object():
    model, client = make(reply(output_text='{"ok": "yes"}'))
    assert model.ask_json(ASKED, SHAPE, system="be careful", longest=20.0) == {"ok": "yes"}
    assert client.sent == [
        {
            "model": "main-model",
            "input": [{"type": "user_input", "content": ASKED}],
            "response_format": {"type": "text", "mime_type": "application/json", "schema": SHAPE},
            "generation_config": {"thinking_level": "low"},
            "system_instruction": "be careful",
            "store": False,
            "timeout": 20.0,
        }
    ]


def test_ask_json_without_a_system_instruction_sends_none():
    model, client = make(reply(output_text="{}"))
    assert model.ask_json(ASKED, SHAPE) == {}
    (sent,) = client.sent
    assert "system_instruction" not in sent and "tools" not in sent
    assert sent["timeout"] == 60.0


def test_ask_json_retries_a_bad_reply_then_uses_the_fallback():
    model, client = make(reply(output_text="not json"), reply(output_text="[1]"), reply(output_text='{"ok": "no"}'))
    assert model.ask_json(ASKED, SHAPE) == {"ok": "no"}
    assert [s["model"] for s in client.sent] == ["main-model", "main-model", "spare-model"]


@pytest.mark.parametrize("bad", ["not json", "", None, "[1]", '"text"', "3"])
def test_ask_json_gives_up_after_three_bad_replies(bad):
    model, client = make(*[reply(output_text=bad)] * 3)
    with pytest.raises(ModelError):
        model.ask_json(ASKED, SHAPE)
    assert len(client.sent) == 3
