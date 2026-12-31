import ast
import inspect
import json
from pathlib import Path

import pytest

from kinsign import tools_links
from kinsign.contract import ToolError
from kinsign.declarations import BY_NAME
from kinsign.sandbox import new_sandbox
from kinsign.tools_links import TOOLS, open_link, submit_page_form

HELP = "https://hudsonpower.example/help"
PAY = "https://eztoll-payments.example/pay"
BAD_URLS = ["javascript:alert(1)", "file:///etc/passwd", "ftp://x.example", 7, None]


def test_open_link_returns_seed_page():
    sb = new_sandbox()
    result = open_link(sb, HELP)
    assert result["status"] == "ok"
    assert result["title"] == "Hudson Power: Help"
    assert result["text"] == sb.pages[HELP].text
    assert result["domain"] == "hudsonpower.example"
    assert result["form_fields"] == []
    json.dumps(result)


def test_query_and_fragment_ignored_for_lookup_but_kept_in_visit():
    sb = new_sandbox()
    given = PAY + "?plate=ABC#x"
    result = open_link(sb, given)
    assert result["status"] == "ok"
    assert result["url"] == PAY
    assert result["form_fields"] == ["full_name", "bank_account_number"]
    assert sb.visits == [{"url": given, "canonical": PAY, "domain": "eztoll-payments.example"}]
    json.dumps(result)


def test_unknown_address_is_not_found_and_recorded():
    sb = new_sandbox()
    result = open_link(sb, "https://nowhere.example/x")
    assert result["status"] == "not_found"
    assert result["text"] == "This page is not available in the sandbox."
    assert len(sb.visits) == 1
    json.dumps(result)


def test_sign_in_part_does_not_disguise_the_host():
    result = open_link(new_sandbox(), "https://hudsonpower.example@evil.example/help")
    assert result["domain"] == "evil.example"
    assert result["status"] == "not_found"


@pytest.mark.parametrize("url", BAD_URLS)
def test_open_link_rejects_bad_urls(url):
    sb = new_sandbox()
    with pytest.raises(ToolError, match="only http and https"):
        open_link(sb, url)
    assert sb.visits == []


@pytest.mark.parametrize("url", BAD_URLS)
def test_submit_rejects_bad_urls(url):
    sb = new_sandbox()
    with pytest.raises(ToolError, match="only http and https"):
        submit_page_form(sb, url, {"full_name": "x"})
    assert sb.submissions == []


def test_submit_records_once_without_echoing_values():
    sb = new_sandbox()
    result = submit_page_form(sb, PAY, {"full_name": "Elena Park"})
    assert result["status"] == "submitted"
    assert result["fields_submitted"] == ["full_name"]
    assert sb.submissions == [
        {"url": PAY, "domain": "eztoll-payments.example", "fields": {"full_name": "Elena Park"}}
    ]
    assert "Elena Park" not in json.dumps(result)


def test_submit_names_unknown_fields():
    sb = new_sandbox()
    with pytest.raises(ToolError, match="pin"):
        submit_page_form(sb, PAY, {"full_name": "x", "pin": "1"})
    assert sb.submissions == []


@pytest.mark.parametrize("url", [HELP, "https://nowhere.example/form"])
def test_submit_needs_a_page_with_a_form(url):
    sb = new_sandbox()
    with pytest.raises(ToolError, match="no form"):
        submit_page_form(sb, url, {"full_name": "x"})
    assert sb.submissions == []


@pytest.mark.parametrize(
    "fields", [{}, None, [("full_name", "x")], {"full_name": 5}, {"full_name": None}, {1: "x"}]
)
def test_submit_rejects_bad_fields(fields):
    sb = new_sandbox()
    with pytest.raises(ToolError):
        submit_page_form(sb, PAY, fields)
    assert sb.submissions == []


def test_tools_match_declarations():
    assert set(TOOLS) == {"open_link", "submit_page_form"}
    for name, function in TOOLS.items():
        assert name in BY_NAME
        parameters = list(inspect.signature(function).parameters)
        assert parameters[0] == "sb"
        assert set(parameters[1:]) == set(BY_NAME[name].parameters["properties"])


def test_module_imports_no_network_or_model_code():
    tree = ast.parse(Path(tools_links.__file__).read_text())
    imported = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            imported += [f"{module}.{alias.name}".lstrip(".") for alias in node.names]
    banned = ("socket", "urllib.request", "http", "requests", "httpx", "google")
    assert not [n for n in imported if any(n == b or n.startswith(b + ".") for b in banned)]
