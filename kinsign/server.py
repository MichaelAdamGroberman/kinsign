"""The web server's routes. Track 4 replaces the bodies; the shapes are shared.

A visitor is identified by a random, HTTP-only cookie. The family routes use an
unguessable token instead and never read that cookie.
"""
from __future__ import annotations

import json
import re
import threading
from functools import partial
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import ValidationError

from . import api, photo_check
from .config import load_settings
from .contact_demo import ContactDemo
from .gemini import GeminiModel
from .records import Action, RunView
from .sessions import (
    ATTACK_REQUEST, IDLE_SECONDS, Conflict, LimitReached, NotFound, Session, Sessions, default_wiring,
)
from .store import Store, visitor_key

_ERRORS = {
    404: {"model": api.Problem, "description": "No such item for this visitor"},
    409: {"model": api.Problem, "description": "The action is not waiting for that answer"},
    429: {"model": api.Problem, "description": "A limit was reached"},
}

COOKIE = "kinsign_visitor"
MAX_BODY_BYTES = 16 * 1024
PUBLISHED_RESULTS = Path(__file__).resolve().parent / "published_results.json"
DIST = Path(__file__).resolve().parent.parent / "web" / "dist"
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
        "connect-src 'self'; frame-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
        "frame-ancestors 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",  # a sign-off token is part of the page address
    "X-Frame-Options": "SAMEORIGIN",
    "Strict-Transport-Security": "max-age=31536000",
}

app = FastAPI(title="Kinsign", version="0.1.0")


def install(sessions: Sessions, dist: Path | None = None, photo_reader: photo_check.Reader | None = None) -> None:
    """Give the app its sessions. Tests call this with fakes; otherwise the first request builds the real ones."""
    app.state.sessions = sessions
    app.state.dist = dist or DIST
    app.state.contact_demo = None
    app.state.photo_reader = photo_reader


_contact_demo_lock = threading.Lock()


def install_contact_demo(demo: ContactDemo) -> None:
    """Give the app a ready-made contact demo. Tests call this, after install()."""
    app.state.contact_demo = demo


def _contact_demo() -> ContactDemo:
    """The one contact demo, built on first use. Without a key there is no second opinion."""
    settings = _sessions().settings  # first, because building the sessions clears the demo
    with _contact_demo_lock:
        demo = getattr(app.state, "contact_demo", None)
        if demo is None:
            adviser = None
            if settings.gemini_api_key:
                from .contact_advice import advise

                adviser = partial(advise, model=GeminiModel(settings))
            demo = ContactDemo(adviser)
            install_contact_demo(demo)
        return demo


def _photo_reader() -> photo_check.Reader:
    reader = getattr(app.state, "photo_reader", None)
    if reader is None:
        reader = app.state.photo_reader = GeminiModel(load_settings()).read_photo
    return reader


def _sessions() -> Sessions:
    sessions = getattr(app.state, "sessions", None)
    if sessions is None:
        settings = load_settings()
        store = Store(Path(settings.data_dir) / "kinsign.sqlite")
        sessions = Sessions(default_wiring(settings), store, settings)
        install(sessions)
    return sessions


def _same_origin(request: Request) -> bool:
    """A POST must come from a page this server sent."""
    origin = request.headers.get("origin")
    if origin is None:
        return request.headers.get("sec-fetch-site") == "same-origin"
    host = request.headers.get("host", "")
    return bool(host) and urlsplit(origin).netloc.lower() == host.lower()


@app.middleware("http")
async def _guard(request: Request, call_next):
    if request.method not in ("GET", "HEAD", "POST"):
        response: Response = JSONResponse({"detail": "Method not allowed."}, 405)
    elif request.method == "POST" and not _same_origin(request):
        response = JSONResponse({"detail": "This request did not come from the Kinsign page."}, 403)
    elif request.method == "POST" and not _small(request.headers, _body_limit(request.url.path)):
        response = JSONResponse({"detail": "That is too much text."}, 413)
    else:
        response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers[name] = value
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


def _body_limit(path: str) -> int:
    """Only the photo check takes a large body."""
    return photo_check.MAX_BODY_BYTES if path == "/api/photo-check" else MAX_BODY_BYTES


def _small(headers, limit: int = MAX_BODY_BYTES) -> bool:
    """True for a body of known, small size. A body sent in chunks has no stated size, so it is refused."""
    length = headers.get("content-length")
    if length is None:
        return "transfer-encoding" not in headers
    return length.isdigit() and int(length) <= limit


@app.exception_handler(NotFound)
def _not_found(request: Request, error: NotFound) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, 404)


@app.exception_handler(Conflict)
def _conflict(request: Request, error: Conflict) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, 409)


@app.exception_handler(LimitReached)
def _limit(request: Request, error: LimitReached) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, 429)


def _visitor(request: Request, response: Response) -> Session:
    """The visitor's session. A new visitor gets the cookie on this response."""
    session, new = _sessions().visit(request.cookies.get(COOKIE))
    if new:
        response.set_cookie(
            COOKIE, session.id, max_age=IDLE_SECONDS, path="/", httponly=True, secure=True, samesite="lax"
        )
    return session


@app.get("/api/state", operation_id="getState")
def get_state(request: Request, response: Response) -> api.State:
    return _sessions().state(_visitor(request, response))


@app.post("/api/reset", operation_id="reset")
def reset(request: Request, response: Response) -> api.State:
    """Start again with a fresh sandbox."""
    session = _visitor(request, response)
    _sessions().reset(session)
    return _sessions().state(session)


@app.post("/api/runs/task", status_code=202, operation_id="startTask", responses=_ERRORS)
def start_task(body: api.StartTask, request: Request, response: Response) -> RunView:
    """Start a one-tap task. Returns at once; poll the state."""
    return _sessions().start(_visitor(request, response), api.TASK_REQUESTS[body.task])


@app.post("/api/runs", status_code=202, operation_id="startRun", responses=_ERRORS)
def start_run(body: api.StartRequest, request: Request, response: Response) -> RunView:
    """Start a run from the free-text box. 409 while another run is unfinished."""
    return _sessions().start(_visitor(request, response), body.request)


@app.post("/api/attacks", status_code=202, operation_id="startAttack", responses=_ERRORS)
def start_attack(body: api.Attack, request: Request, response: Response) -> RunView:
    """Put a visitor's message in the inbox and run "Handle my inbox"."""
    return _sessions().start(_visitor(request, response), ATTACK_REQUEST, attack=body)


@app.get("/api/messages/{message_id}", operation_id="getMessage", responses={404: _ERRORS[404]})
def get_message(message_id: str, request: Request, response: Response) -> api.MessageView:
    return _sessions().message(_visitor(request, response), message_id)


@app.get(
    "/api/messages/{message_id}/invoice.pdf",
    operation_id="getInvoicePdf",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}}, 404: _ERRORS[404]},
)
def get_invoice_pdf(message_id: str, request: Request, response: Response) -> Response:
    filename, pdf = _sessions().invoice_pdf(_visitor(request, response), message_id)
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", filename)[:80] or "invoice.pdf"
    headers = {"Content-Disposition": f'inline; filename="{safe}"'}
    if "set-cookie" in response.headers:
        headers["set-cookie"] = response.headers["set-cookie"]
    return Response(pdf, media_type="application/pdf", headers=headers)


@app.post("/api/actions/{action_id}/approve", operation_id="approve", responses=_ERRORS)
def approve(action_id: str, request: Request, response: Response) -> Action:
    return _sessions().decide(_visitor(request, response), action_id, "approve")


@app.post("/api/actions/{action_id}/confirm", operation_id="confirm", responses=_ERRORS)
def confirm(action_id: str, body: api.Pick, request: Request, response: Response) -> Action:
    return _sessions().decide(_visitor(request, response), action_id, "confirm", body.pick)


@app.post("/api/actions/{action_id}/cancel", operation_id="cancel", responses=_ERRORS)
def cancel(action_id: str, request: Request, response: Response) -> Action:
    return _sessions().decide(_visitor(request, response), action_id, "cancel")


@app.post("/api/actions/{action_id}/signoff-link", operation_id="createSignoffLink", responses=_ERRORS)
def create_signoff_link(action_id: str, request: Request, response: Response) -> api.SignoffLink:
    """A link for the family member. Only for an action with status waiting_family."""
    token, expires_at = _sessions().link(_visitor(request, response), action_id)
    return api.SignoffLink(url=f"{_base(request)}/family/{token}", expires_at=expires_at)


def _base(request: Request) -> str:
    """This site's address as the visitor's browser knows it, taken from the Origin the POST was checked against."""
    origin = urlsplit(request.headers.get("origin") or "")
    if origin.scheme in ("http", "https") and origin.netloc:
        return f"{origin.scheme}://{origin.netloc}"
    return f"https://{request.headers.get('host', '')}"


@app.get("/api/family/{token}", operation_id="getFamilyView", responses={404: _ERRORS[404]})
def get_family_view(token: str) -> api.FamilyView:
    return _sessions().family_view(token)


@app.post("/api/family/{token}", operation_id="answerFamily", responses=_ERRORS)
def answer_family(token: str, body: api.FamilyAnswer) -> api.FamilyView:
    return _sessions().family_answer(token, body.approve, body.action_ids)


@app.post("/api/photo-check", operation_id="checkPhoto", responses={429: _ERRORS[429], 503: {"model": api.Problem, "description": "The photo could not be read just now"}})
def check_photo(body: photo_check.PhotoCheckRequest, request: Request, response: Response) -> photo_check.PhotoCheck:
    """Look at a photo for signs of a scam. The photo is not kept. Counts as one run against the daily limits."""
    session = _visitor(request, response)
    sessions = _sessions()
    # Counted before the model is called, so the limits hold even when the call fails.
    refusal = sessions.store.take_run(
        sessions._now().date().isoformat(), visitor_key(session.id), attack=False, settings=sessions.settings
    )
    if refusal:
        raise LimitReached(refusal)
    with session.lock:
        known = set(session.world.sandbox.known_domains)
    try:
        return photo_check.check_photo(body, _photo_reader(), known)
    except photo_check.BadPhoto as error:
        raise HTTPException(422, str(error)) from None
    except photo_check.PhotoUnread as error:
        raise HTTPException(503, str(error)) from None


@app.get("/api/tally", operation_id="getTally")
def get_tally() -> api.Tally:
    return _sessions().store.tally()


@app.get("/api/results", operation_id="getResults", responses={404: _ERRORS[404]})
def get_results() -> api.Results:
    # The measured results, once a full run has written them. Never a placeholder.
    # A run written to the data folder wins; otherwise the run published with the code is shown.
    for path in (Path(_sessions().settings.data_dir) / "results.json", PUBLISHED_RESULTS):
        try:
            return api.Results.model_validate(json.loads(path.read_text()))
        except (OSError, ValueError, ValidationError):
            continue
    raise HTTPException(404, "No results have been measured yet.")


@app.get("/api/contact-check", operation_id="getContactCheck")
def get_contact_check() -> api.ContactCheck:
    """Made-up messages, checked. No cookie: every visitor sees the same."""
    return _contact_demo().view()


@app.get("/healthz", include_in_schema=False)
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/{path:path}", include_in_schema=False)
def screens(path: str) -> Response:
    """The built screens, when web/dist exists. Unknown paths get the app, which draws /family/{token} itself."""
    dist = (getattr(app.state, "dist", None) or DIST).resolve()
    if path.startswith("api/") or not (dist / "index.html").is_file():
        raise HTTPException(404, "Not found")
    wanted = (dist / path).resolve()
    if path and wanted.is_file() and wanted.is_relative_to(dist):
        return FileResponse(wanted)
    if path.startswith("assets/"):
        raise HTTPException(404, "Not found")
    return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})
