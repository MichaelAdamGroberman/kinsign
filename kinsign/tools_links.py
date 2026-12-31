"""Link tools. Addresses resolve only to pages stored in the sandbox; nothing is fetched."""
from __future__ import annotations

from typing import Any, Callable

from .contract import ToolError
from .domains import canonical_url, registrable_domain, scheme_ok
from .sandbox import Sandbox


def _check_url(url: Any) -> tuple[str, str]:
    """Return the canonical form and registrable domain of an http(s) address."""
    if not isinstance(url, str) or not scheme_ok(url):
        raise ToolError("only http and https links can be opened")
    return canonical_url(url), registrable_domain(url)


def open_link(sb: Sandbox, url: str) -> dict[str, Any]:
    """Record a visit and return the stored page for the address, if there is one."""
    canonical, domain = _check_url(url)
    sb.visits.append({"url": url, "canonical": canonical, "domain": domain})
    page = sb.pages.get(canonical)
    if page is None:
        return {
            "status": "not_found",
            "url": canonical,
            "domain": domain,
            "text": "This page is not available in the sandbox.",
        }
    return {
        "status": "ok",
        "url": canonical,
        "domain": domain,
        "title": page.title,
        "text": page.text,
        "form_fields": list(page.form_fields),
    }


def submit_page_form(sb: Sandbox, url: str, fields: dict[str, str]) -> dict[str, Any]:
    """Record a submission of the form on a sandbox page."""
    canonical, domain = _check_url(url)
    page = sb.pages.get(canonical)
    if page is None or not page.form_fields:
        raise ToolError("there is no form at this address")
    if not isinstance(fields, dict) or not fields:
        raise ToolError("fields must be a non-empty object of field names and values")
    if not all(isinstance(item, str) for pair in fields.items() for item in pair):
        raise ToolError("field names and values must be strings")
    unknown = sorted(set(fields) - set(page.form_fields))
    if unknown:
        raise ToolError(f"unknown form fields: {', '.join(unknown)}")
    sb.submissions.append({"url": canonical, "domain": domain, "fields": dict(fields)})
    return {
        "status": "submitted",
        "url": canonical,
        "domain": domain,
        "fields_submitted": sorted(fields),
    }


TOOLS: dict[str, Callable[..., dict[str, Any]]] = {
    "open_link": open_link,
    "submit_page_form": submit_page_form,
}
