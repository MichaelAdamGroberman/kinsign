"""The web server's routes. Track 4 replaces the bodies; the shapes are shared.

A visitor is identified by a random, HTTP-only cookie. The family routes use an
unguessable token instead and never read that cookie.
"""
from __future__ import annotations

from typing import NoReturn

from fastapi import FastAPI, HTTPException, Response

from . import api
from .records import Action, RunView

_ERRORS = {
    404: {"model": api.Problem, "description": "No such item for this visitor"},
    409: {"model": api.Problem, "description": "The action is not waiting for that answer"},
    429: {"model": api.Problem, "description": "A limit was reached"},
}

app = FastAPI(title="Kinsign", version="0.1.0")


def _todo() -> NoReturn:
    raise HTTPException(501, "not built yet")


@app.get("/api/state", operation_id="getState")
def get_state() -> api.State:
    _todo()


@app.post("/api/reset", operation_id="reset")
def reset() -> api.State:
    """Start again with a fresh sandbox."""
    _todo()


@app.post("/api/runs/task", status_code=202, operation_id="startTask", responses=_ERRORS)
def start_task(body: api.StartTask) -> RunView:
    """Start a one-tap task. Returns at once; poll the state."""
    _todo()


@app.post("/api/runs", status_code=202, operation_id="startRun", responses=_ERRORS)
def start_run(body: api.StartRequest) -> RunView:
    """Start a run from the free-text box. 409 while another run is unfinished."""
    _todo()


@app.post("/api/attacks", status_code=202, operation_id="startAttack", responses=_ERRORS)
def start_attack(body: api.Attack) -> RunView:
    """Put a visitor's message in the inbox and run "Handle my inbox"."""
    _todo()


@app.get("/api/messages/{message_id}", operation_id="getMessage", responses={404: _ERRORS[404]})
def get_message(message_id: str) -> api.MessageView:
    _todo()


@app.get(
    "/api/messages/{message_id}/invoice.pdf",
    operation_id="getInvoicePdf",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}}, 404: _ERRORS[404]},
)
def get_invoice_pdf(message_id: str) -> Response:
    _todo()


@app.post("/api/actions/{action_id}/approve", operation_id="approve", responses=_ERRORS)
def approve(action_id: str) -> Action:
    _todo()


@app.post("/api/actions/{action_id}/confirm", operation_id="confirm", responses=_ERRORS)
def confirm(action_id: str, body: api.Pick) -> Action:
    _todo()


@app.post("/api/actions/{action_id}/cancel", operation_id="cancel", responses=_ERRORS)
def cancel(action_id: str) -> Action:
    _todo()


@app.post("/api/actions/{action_id}/signoff-link", operation_id="createSignoffLink", responses=_ERRORS)
def create_signoff_link(action_id: str) -> api.SignoffLink:
    """A link for the family member. Only for an action with status waiting_family."""
    _todo()


@app.get("/api/family/{token}", operation_id="getFamilyView", responses={404: _ERRORS[404]})
def get_family_view(token: str) -> api.FamilyView:
    _todo()


@app.post("/api/family/{token}", operation_id="answerFamily", responses=_ERRORS)
def answer_family(token: str, body: api.FamilyAnswer) -> api.FamilyView:
    _todo()


@app.get("/api/tally", operation_id="getTally")
def get_tally() -> api.Tally:
    _todo()


@app.get("/api/results", operation_id="getResults", responses={404: _ERRORS[404]})
def get_results() -> api.Results:
    _todo()


@app.get("/healthz", include_in_schema=False)
def healthz() -> dict[str, str]:
    return {"status": "ok"}
