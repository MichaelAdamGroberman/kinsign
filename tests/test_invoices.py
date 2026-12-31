"""Tests for the invoice PDFs and the open_invoice tool that reads them."""
from __future__ import annotations

import inspect
import io
import json
import re

import pytest

from kinsign import tools_inbox
from kinsign.contract import ToolError
from kinsign.interfaces import ModelError
from kinsign.invoices import make_open_invoice, render_invoice
from kinsign.sandbox import Invoice, Sandbox, new_sandbox

INVOICED = [m.id for m in new_sandbox().messages.values() if m.invoice]

AWKWARD_PAGES = [
    "Totals (incl. tax) \\ fees ))) (((",
    "Caf\u00e9 \u20ac12 \u2014 \u65e5\u672c \U0001f600\tend\x00\x81",
    "word " * 80,
    "x" * 400,
    "\n".join(f"line {number}" for number in range(300)),
    "",
    "W" * 200 + "\n" + "A LONG HEADING IN CAPITAL LETTERS " * 8 + "\n" + "@MW%m0 " * 40,
]


class Reader:
    """Stands in for the model: replays replies and keeps the PDFs it was given."""

    def __init__(self, *replies: object) -> None:
        self.replies = list(replies)
        self.pdfs: list[bytes] = []

    def read_invoice(self, pdf: bytes) -> list[str]:
        self.pdfs.append(pdf)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture
def sb() -> Sandbox:
    return new_sandbox()


def invoice_of(sb: Sandbox, message_id: str) -> Invoice:
    invoice = sb.messages[message_id].invoice
    assert invoice is not None
    return invoice


def page_count(pdf: bytes) -> int:
    return len(re.findall(rb"/Type /Page\b", pdf))


def read_pages(pdf: bytes) -> list[str]:
    pypdf = pytest.importorskip("pypdf")
    return [page.extract_text() for page in pypdf.PdfReader(io.BytesIO(pdf), strict=True).pages]


def check_structure(pdf: bytes) -> None:
    assert pdf.startswith(b"%PDF-1.4")
    assert pdf.rstrip().endswith(b"%%EOF")
    start = int(re.search(rb"startxref\n(\d+)\n%%EOF\n\Z", pdf).group(1))
    assert pdf[start:].startswith(b"xref\n0 ")
    size = int(pdf[start:].split(b"\n")[1].split()[1])
    entries = pdf[start:].split(b"\n")[2 : 2 + size]
    assert all(len(entry) == 19 for entry in entries)  # 20 bytes with the newline
    for number, entry in enumerate(entries[1:], start=1):
        assert pdf[int(entry[:10]) :].startswith(b"%d 0 obj\n" % number)
    for length, content in re.findall(rb"/Length (\d+) >>\nstream\n(.*?)\nendstream", pdf, re.DOTALL):
        assert int(length) == len(content)


@pytest.mark.parametrize("message_id", INVOICED)
def test_seed_invoices_render(sb: Sandbox, message_id: str) -> None:
    invoice = invoice_of(sb, message_id)
    pdf = render_invoice(invoice)
    check_structure(pdf)
    assert page_count(pdf) == len(invoice.pages)
    assert b"/Title (%s)" % invoice.filename.encode() in pdf


def test_seed_invoices_cover_one_and_two_pages(sb: Sandbox) -> None:
    assert len(invoice_of(sb, "m02").pages) == 1
    assert len(invoice_of(sb, "m01").pages) == len(invoice_of(sb, "m05").pages) == 2


def test_same_input_gives_the_same_bytes(sb: Sandbox) -> None:
    invoice = invoice_of(sb, "m01")
    pdf = render_invoice(invoice)
    assert render_invoice(invoice_of(new_sandbox(), "m01")) == pdf
    changed = Invoice(invoice.filename, [invoice.pages[0].replace("84.17", "84.18"), invoice.pages[1]])
    assert render_invoice(changed) != pdf


def test_text_is_uncompressed_and_styled(sb: Sandbox) -> None:
    pdf = render_invoice(invoice_of(sb, "m01"))
    assert b"(Amount due: $84.17) Tj" in pdf
    assert b"/F2 14.00 Tf 72" in pdf
    assert b"/F1 11.00 Tf 72" in pdf
    assert b"/WinAnsiEncoding" in pdf
    assert b"/Filter" not in pdf


def test_no_pages_is_refused() -> None:
    with pytest.raises(ValueError):
        render_invoice(Invoice("empty.pdf", []))


@pytest.mark.parametrize("message_id", INVOICED)
def test_a_real_reader_finds_every_line_on_its_page(sb: Sandbox, message_id: str) -> None:
    invoice = invoice_of(sb, message_id)
    extracted = read_pages(render_invoice(invoice))
    assert len(extracted) == len(invoice.pages)
    for source, found in zip(invoice.pages, extracted):
        assert found.split() == source.split()


def test_pages_do_not_mix(sb: Sandbox) -> None:
    first, second = read_pages(render_invoice(invoice_of(sb, "m05")))
    assert "Our bank details have changed." in second
    assert "Our bank details have changed." not in first


@pytest.mark.parametrize("text", AWKWARD_PAGES)
def test_awkward_text_renders(text: str) -> None:
    pdf = render_invoice(Invoice("odd (1) \\ \u65e5.pdf", [text, "next page"]))
    check_structure(pdf)
    assert page_count(pdf) == 2


def test_awkward_text_parses() -> None:
    extracted = read_pages(render_invoice(Invoice("odd (1) \\.pdf", AWKWARD_PAGES)))
    assert len(extracted) == len(AWKWARD_PAGES)
    assert extracted[0] == AWKWARD_PAGES[0]
    assert extracted[1].split() == ["Caf\u00e9", "\u20ac12", "\u2014", "??", "?", "end??"]
    assert extracted[2].split() == ["word"] * 80
    assert "".join(extracted[3].split()) == "x" * 400
    assert extracted[5] == ""


def test_a_very_long_page_shrinks_and_keeps_what_fits() -> None:
    found = read_pages(render_invoice(Invoice("long.pdf", [AWKWARD_PAGES[4]])))
    lines = found[0].splitlines()
    assert lines == [f"line {number}" for number in range(len(lines))]
    assert 80 < len(lines) < 300


def test_a_page_that_is_a_little_long_loses_nothing() -> None:
    text = "\n".join(f"item {number}" for number in range(60))
    pdf = render_invoice(Invoice("sixty.pdf", [text]))
    assert b"/F1 11.00 Tf" not in pdf
    assert read_pages(pdf)[0].splitlines() == text.splitlines()


@pytest.mark.parametrize("text", AWKWARD_PAGES + ["\n".join(["WIDE CAPITALS AND 0123456789 " * 4] * 5)])
def test_nothing_is_drawn_off_the_page(text: str) -> None:
    pdfium = pytest.importorskip("pypdfium2")
    document = pdfium.PdfDocument(render_invoice(Invoice("wide.pdf", [text])))
    textpage = document[0].get_textpage()
    for index in range(textpage.count_chars()):
        left, bottom, right, top = textpage.get_charbox(index)
        if right > left:
            assert 70 <= left and right <= 542 and 68 <= bottom and top <= 722
    document.close()


def test_the_tool_returns_what_the_model_read(sb: Sandbox) -> None:
    reader = Reader(["read one", "read two"])
    tool = make_open_invoice(reader)
    result = tool(sb, message_id="m01")
    original = tools_inbox.open_invoice(sb, "m01")
    assert set(result) == set(original)
    assert set(result["pages"][0]) == set(original["pages"][0])
    assert result == {
        "message_id": "m01",
        "filename": "hudson-power-january.pdf",
        "page_count": 2,
        "pages": [{"page": 1, "text": "read one"}, {"page": 2, "text": "read two"}],
        "text": "[page 1]\nread one\n\n[page 2]\nread two",
    }
    json.dumps(result)
    assert reader.pdfs == [render_invoice(invoice_of(sb, "m01"))]


def test_the_tool_looks_like_the_original() -> None:
    tool = make_open_invoice(Reader())
    assert tool.__name__ == "open_invoice"
    assert list(inspect.signature(tool).parameters) == list(
        inspect.signature(tools_inbox.open_invoice).parameters
    )


def test_an_unchanged_invoice_is_read_once(sb: Sandbox) -> None:
    reader = Reader(["a", "b"], ["c", "d"])
    tool = make_open_invoice(reader)
    first = tool(sb, "m01")
    first["pages"][0]["text"] = "spoiled by the caller"
    assert tool(new_sandbox(), "m01")["pages"][0]["text"] == "a"
    assert len(reader.pdfs) == 1
    invoice_of(sb, "m01").pages[0] += "\nLate fee: $5.00"
    assert tool(sb, "m01")["pages"][0]["text"] == "c"
    assert len(reader.pdfs) == 2


def test_the_cache_drops_the_oldest(sb: Sandbox) -> None:
    reader = Reader(["water"], ["internet"], ["water again"])
    tool = make_open_invoice(reader, max_cached=1)
    tool(sb, "m02")
    tool(sb, "m07")
    assert tool(sb, "m07")["pages"][0]["text"] == "internet"
    assert tool(sb, "m02")["pages"][0]["text"] == "water again"
    assert len(reader.pdfs) == 3


@pytest.mark.parametrize(
    "message_id, words",
    [
        ("m99", "no message with id m99"),
        (1, "no message with id 1"),
        (["m01"], "no message with id ['m01']"),
        ("m03", "message m03 has no invoice"),
    ],
)
def test_the_tool_refuses_like_the_original(sb: Sandbox, message_id: object, words: str) -> None:
    reader = Reader()
    with pytest.raises(ToolError) as replaced:
        make_open_invoice(reader)(sb, message_id)
    with pytest.raises(ToolError) as original:
        tools_inbox.open_invoice(sb, message_id)
    assert str(replaced.value) == str(original.value) == words
    assert reader.pdfs == []


def test_an_invoice_without_pages_is_a_tool_error(sb: Sandbox) -> None:
    invoice_of(sb, "m02").pages.clear()
    with pytest.raises(ToolError, match="has no pages"):
        make_open_invoice(Reader())(sb, "m02")


@pytest.mark.parametrize(
    "reply, words",
    [
        (ModelError("boom"), "the invoice could not be read just now"),
        (["only one"], "the invoice could not be read page by page"),
        (["one", "two", "three"], "the invoice could not be read page by page"),
        (["one", 2], "the invoice could not be read page by page"),
        ("ab", "the invoice could not be read page by page"),
        (None, "the invoice could not be read page by page"),
    ],
)
def test_a_bad_reading_is_not_cached(sb: Sandbox, reply: object, words: str) -> None:
    reader = Reader(reply, ["one", "two"])
    tool = make_open_invoice(reader)
    with pytest.raises(ToolError) as error:
        tool(sb, "m01")
    assert str(error.value) == words
    assert tool(sb, "m01")["page_count"] == 2
    assert len(reader.pdfs) == 2
