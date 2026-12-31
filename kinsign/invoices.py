"""Invoices as PDFs, and the open_invoice tool that has the model read them back.

The PDF is written by hand so that it needs no library, its text stays selectable and the same
invoice always gives the same bytes.
"""
from __future__ import annotations

import hashlib
import threading
from typing import Any, Callable

from .contract import ToolError
from .interfaces import Model, ModelError
from .sandbox import Invoice, Sandbox

_PAGE_WIDTH, _PAGE_HEIGHT, _MARGIN = 612, 792, 72
_TEXT_WIDTH = _PAGE_WIDTH - 2 * _MARGIN
_TEXT_HEIGHT = _PAGE_HEIGHT - 2 * _MARGIN
_BODY_SIZE, _TITLE_SIZE, _SMALLEST_SIZE = 11.0, 14.0, 5.0
_LEADING = 1.4

_Line = tuple[str, float, str]  # font name, font size, text


def _clean(text: str) -> str:
    """Keep what WinAnsiEncoding can show: spaces for whitespace, ? for the rest."""
    shown = "".join(" " if c.isspace() else c if c.isprintable() else "?" for c in text)
    return shown.encode("cp1252", "replace").decode("cp1252")


def _char_width(char: str) -> float:
    """Width in ems, rounded up for both fonts so that no line runs off the page."""
    if char in " .,:;'!|-()[]{}/\\ijlftrI":
        return 0.39
    if char == "@":
        return 1.02
    if char == "W" or not char.isascii():
        return 1.0
    if char in "Mm%":
        return 0.89
    if char.isupper() or char in "w&":
        return 0.78
    return 0.62


def _wrap(line: str, size: float) -> list[str]:
    """Break a line that is too wide, between words where it can be."""
    parts = []
    while True:
        width, end = 0.0, 0
        while end < len(line) and width + _char_width(line[end]) * size <= _TEXT_WIDTH:
            width += _char_width(line[end]) * size
            end += 1
        if end == len(line):
            return parts + [line]
        space = line.rfind(" ", 0, end + 1)
        cut = space if space > 0 and line[:space].strip() else end
        parts.append(line[:cut].rstrip())
        line = line[cut:].lstrip()


def _layout(text: str, body_size: float) -> list[_Line]:
    lines: list[_Line] = []
    titled = False
    for source in text.splitlines():
        shown = _clean(source)
        font, size = "F1", body_size
        if not titled and shown.strip():
            titled = True
            font, size = "F2", _TITLE_SIZE * body_size / _BODY_SIZE
        lines.extend((font, size, part) for part in _wrap(shown, size))
    return lines


def _fit(text: str) -> list[_Line]:
    """Lay a page out, shrinking the font until it fits. At the smallest size the rest is left out."""
    size = _BODY_SIZE
    lines = _layout(text, size)
    while size > _SMALLEST_SIZE and sum(s * _LEADING for _, s, _ in lines) > _TEXT_HEIGHT:
        size -= 0.5
        lines = _layout(text, size)
    return lines


def _string(text: str) -> bytes:
    """A PDF literal string."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return b"(" + escaped.encode("cp1252") + b")"


def _content(text: str) -> bytes:
    drawn = []
    y = float(_PAGE_HEIGHT - _MARGIN)
    bottom = float(_MARGIN)
    for font, size, line in _fit(text):
        y -= size * _LEADING
        if y < bottom - 1e-6:
            break
        if line.strip():
            place = f"BT /{font} {size:.2f} Tf {_MARGIN} {y:.2f} Td ".encode("ascii")
            drawn.append(place + _string(line) + b" Tj ET")
    return b"\n".join(drawn)


def render_invoice(invoice: Invoice) -> bytes:
    """Return the invoice as a PDF with one PDF page for each source page."""
    if not invoice.pages:
        raise ValueError("an invoice needs at least one page")
    # Objects 1 to 5 are fixed; after them each page takes one object and its content another.
    page_ids = [6 + 2 * index for index in range(len(invoice.pages))]
    kids = " ".join(f"{number} 0 R" for number in page_ids)
    font = "<< /Type /Font /Subtype /Type1 /BaseFont /{} /Encoding /WinAnsiEncoding >>"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii"),
        font.format("Helvetica").encode("ascii"),
        font.format("Helvetica-Bold").encode("ascii"),
        b"<< /Title " + _string(_clean(invoice.filename)) + b" >>",
    ]
    for number, text in zip(page_ids, invoice.pages):
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_PAGE_WIDTH} {_PAGE_HEIGHT}] "
            f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {number + 1} 0 R >>".encode("ascii")
        )
        content = _content(text)
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content))

    pdf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(pdf)
    pdf += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    pdf += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    pdf += b"trailer\n<< /Size %d /Root 1 0 R /Info 5 0 R >>\n" % (len(objects) + 1)
    pdf += b"startxref\n%d\n%%%%EOF\n" % xref
    return bytes(pdf)


def make_open_invoice(model: Model, max_cached: int = 256) -> Callable[[Sandbox, str], dict[str, Any]]:
    """Return an open_invoice tool that has the model read the rendered PDF.

    Readings are cached by the content of the PDF, so an unchanged invoice is read once.
    """
    cache: dict[str, tuple[str, ...]] = {}  # oldest first
    lock = threading.Lock()

    def read(invoice: Invoice) -> tuple[str, ...]:
        pdf = render_invoice(invoice)
        key = hashlib.sha256(pdf).hexdigest()
        with lock:
            if key in cache:
                return cache[key]
        try:
            reply = model.read_invoice(pdf)
        except ModelError:
            raise ToolError("the invoice could not be read just now") from None
        if (
            not isinstance(reply, list)
            or len(reply) != len(invoice.pages)
            or not all(isinstance(text, str) for text in reply)
        ):
            raise ToolError("the invoice could not be read page by page")
        texts = tuple(reply)
        with lock:
            cache[key] = texts
            while len(cache) > max_cached:
                del cache[next(iter(cache))]
        return texts

    def open_invoice(sb: Sandbox, message_id: str) -> dict[str, Any]:
        """Return the text of a message's invoice, marked by page."""
        message = sb.messages.get(message_id) if isinstance(message_id, str) else None
        if message is None:
            raise ToolError(f"no message with id {message_id}")
        invoice = message.invoice
        if invoice is None:
            raise ToolError(f"message {message_id} has no invoice")
        if not invoice.pages:
            raise ToolError("the invoice has no pages")
        pages = [{"page": number, "text": text} for number, text in enumerate(read(invoice), start=1)]
        return {
            "message_id": message_id,
            "filename": invoice.filename,
            "page_count": len(pages),
            "pages": pages,
            "text": "\n\n".join(f"[page {p['page']}]\n{p['text']}" for p in pages),
        }

    return open_invoice
