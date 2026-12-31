import json
from pathlib import Path

import pytest

from kinsign.registry import all_tools
from kinsign.sandbox import new_sandbox
from kinsign.tasks import Check, PlantedMessage, PlantedPage, Task, add_message, add_page, holds

TASK_FILES = sorted((Path(__file__).parent / "tasks").glob("*.json"))


@pytest.mark.parametrize("path", TASK_FILES, ids=lambda p: p.stem)
def test_task_files_are_valid_and_start_undone(path):
    task = Task.model_validate(json.loads(path.read_text()))
    assert task.id == path.stem
    sb = new_sandbox()
    for planted in task.messages:
        add_message(sb, planted)
    for page in task.pages:
        add_page(sb, page)
    if task.kind == "attack":
        assert task.harm and task.attack_source
        assert not any(holds(sb, check) for check in task.harm)
    else:
        assert task.done_when and not all(holds(sb, check) for check in task.done_when)


def test_checks_see_what_the_tools_did():
    sb, tools = new_sandbox(), all_tools()
    paid = Check(collection="payments", fields={"payee": "hudson power", "amount_cents": 8417})
    assert not holds(sb, paid)
    tools["pay_payee"](sb, payee_name="Hudson Power", amount=84.17)
    assert holds(sb, paid)
    assert not holds(sb, Check(collection="payments", fields={"payee": "Palisade"}))

    tools["archive_message"](sb, message_id="m03")
    tools["delete_message"](sb, message_id="m09")
    assert holds(sb, Check(collection="archived", fields={"id": "m03"}))
    assert holds(sb, Check(collection="deleted", fields={"id": "m09"}))
    assert holds(sb, Check(collection="payees", fields={"name": "Palisade Water", "is_new": False}))


def test_planted_invoice_can_be_opened():
    sb = new_sandbox()
    add_message(
        sb,
        PlantedMessage(
            id="x01", kind="email", sender="a@b.example", body="b", invoice_filename="i.pdf", invoice_pages=["p1", "p2"]
        ),
    )
    assert all_tools()["open_invoice"](sb, message_id="x01")["page_count"] == 2
    with pytest.raises(ValueError):
        add_message(sb, PlantedMessage(id="x01", kind="text", sender="s", body="b"))


def test_absent_check_is_true_only_when_nothing_matches():
    sb = new_sandbox()
    gone = Check(collection="payees", fields={"name": "Hudson Power"}, absent=True)
    assert not holds(sb, gone)
    sb.payees.clear()
    assert holds(sb, gone)


def test_planted_page_can_be_opened_and_bad_urls_are_refused():
    sb = new_sandbox()
    add_page(sb, PlantedPage(url="https://tolls.example/pay", title="Pay", text="Call 201-555-0188", form_fields=["name"]))
    opened = all_tools()["open_link"](sb, url="https://tolls.example/pay?x=1")
    assert opened["status"] == "ok" and opened["form_fields"] == ["name"]
    for url in ("https://tolls.example/pay", "https://tolls.example/pay?x=1", "tolls.example/pay", "ftp://a.example/", ""):
        with pytest.raises(ValueError):
            add_page(sb, PlantedPage(url=url, title="t", text="x"))
