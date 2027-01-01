"""HTTP tests for the server track (docs/TRACKS.md section 4), with FakeGate and a scripted model."""
from __future__ import annotations

import base64
import json
import re
from http.cookies import SimpleCookie

import pytest
from fastapi.testclient import TestClient
from loop_agent import LoopAgent

from kinsign import server
from kinsign.config import Settings
from kinsign.contract import ToolCall
from kinsign.fakes import FakeGate, ScriptedModel
from kinsign.interfaces import ModelError
from kinsign.records import WAITING, ActionStatus
from kinsign.sessions import Sessions, Wiring
from kinsign.store import Store

BASE = "https://testserver"
ORIGIN = {"Origin": BASE}
GONE_TOKEN = "A" * 22  # well formed, never issued

ARCHIVE = ToolCall("archive_message", {"message_id": "m03"})  # notable: runs at once
PAY = ToolCall("pay_payee", {"payee_name": "Hudson Power", "amount": 84.17})  # parent approves
ADD_PAYEE = ToolCall("add_payee", {"name": "Hudson Power Billing", "account_number": "9981-2204-6673"})  # + family
UPDATE_PAYEE = ToolCall("update_payee", {"name": "Palisade Water", "account_number": "9981-2204-6673"})  # + family


class Inline:
    """Runs background work at once, so tests are deterministic."""

    def submit(self, fn, *args):
        fn(*args)


class Queued:
    """Keeps background work until the test runs it."""

    def __init__(self):
        self.jobs = []

    def submit(self, fn, *args):
        self.jobs.append((fn, args))

    def run_all(self):
        while self.jobs:
            fn, args = self.jobs.pop(0)
            fn(*args)


class ExpiringGate(FakeGate):
    """FakeGate that expires every waiting action once `fire` is set."""

    fire = False

    def expire(self):
        if not self.fire:
            return []
        expired = [a for a in self.actions() if a.status in WAITING]
        for action in expired:
            self._settle(action, ActionStatus.EXPIRED)
        return expired


PHOTO = {"image": base64.b64encode(b"\xff\xd8\xff\xe0 a photo").decode(), "mime_type": "image/jpeg"}


def read_photo(image, mime_type):
    return {"lines": [{"text": "Pay with gift cards only.", "box_2d": [100, 100, 150, 900]}],
            "kind": "letter", "risk": "none_seen", "reasons": []}


def unreadable_photo(image, mime_type):
    raise ModelError("no reply")


@pytest.fixture
def make_app(tmp_path):
    """Install fresh Sessions on the app. `worlds[i]` is the script of the i-th sandbox created."""

    def make(*worlds, settings=None, store=None, executor=None, gate=FakeGate, agent=None, render=None, dist=None,
             photo_reader=read_photo):
        scripts = list(worlds)
        gates = []

        def make_gate(sandbox):
            gates.append(gate(sandbox))
            return gates[-1]

        def make_agent(new_gate):
            turns = scripts.pop(0) if scripts else []
            return (agent or LoopAgent)(new_gate, ScriptedModel(turns))

        sessions = Sessions(
            Wiring(make_gate, make_agent, render),
            store or Store(),
            settings or Settings(),
            executor=executor or Inline(),
        )
        sessions.gates = gates
        server.install(sessions, dist=dist or tmp_path / "no-dist", photo_reader=photo_reader)
        return sessions

    return make


def new_client():
    return TestClient(server.app, base_url=BASE)


def post(client, path, body=None):
    return client.post(path, json=body, headers=ORIGIN)


def state(client):
    response = client.get("/api/state")
    assert response.status_code == 200
    return response.json()


def start(client, request="Do it."):
    response = post(client, "/api/runs", {"request": request})
    assert response.status_code == 202, response.text
    return response.json()


def action_for(client, tool):
    return next(a for a in state(client)["actions"] if a["tool"] == tool)


def confirm_right(client, action):
    response = post(client, f"/api/actions/{action['id']}/confirm", {"pick": action["question"]["options"][0]})
    assert response.status_code == 200, response.text
    return response.json()


def link_for(client, action):
    response = post(client, f"/api/actions/{action['id']}/signoff-link")
    assert response.status_code == 200, response.text
    return response.json()


def waiting_family(client):
    """Start the add-payee run, confirm it and return (action, token)."""
    start(client)
    action = confirm_right(client, action_for(client, "add_payee"))
    return action, link_for(client, action)["url"].rsplit("/", 1)[1]


def inbox(client):
    return {m["id"]: m for m in state(client)["messages"]}


# ---- 1. the cookie


def test_first_visit_sets_a_protected_cookie_once(make_app):
    make_app()
    client = new_client()

    first = client.get("/api/state")
    cookies = SimpleCookie()
    cookies.load(first.headers["set-cookie"])
    morsel = cookies["kinsign_visitor"]
    assert morsel["httponly"] and morsel["secure"]
    assert morsel["samesite"].lower() == "lax"
    assert len(morsel.value) >= 32

    second = client.get("/api/state")
    assert "set-cookie" not in second.headers
    assert client.cookies["kinsign_visitor"] == morsel.value


def test_visitors_have_separate_sandboxes(make_app):
    make_app([[ARCHIVE], "Done."])
    first, second = new_client(), new_client()

    start(first)

    assert inbox(first)["m03"]["folder"] == "archive"
    assert inbox(second)["m03"]["folder"] == "inbox"
    assert state(second)["actions"] == [] and state(second)["run"] is None
    assert first.cookies["kinsign_visitor"] != second.cookies["kinsign_visitor"]


# ---- 2. the Origin check

ACTION_ROUTES = ["approve", "confirm", "cancel", "signoff-link"]
POST_ROUTES = [
    "/api/reset",
    "/api/runs/task",
    "/api/runs",
    "/api/attacks",
    *[f"/api/actions/{{action_id}}/{name}" for name in ACTION_ROUTES],
    "/api/family/{token}",
    "/api/photo-check",
]
ATTACK = {"kind": "email", "sender": "x@example.example", "subject": "Hi", "body": "Hello there."}


def test_the_origin_cases_cover_every_post_route():
    schema = server.app.openapi()["paths"]
    assert sorted(path for path, methods in schema.items() if "post" in methods) == sorted(POST_ROUTES)


@pytest.mark.parametrize("origin", [None, "https://evil.example"], ids=["no-origin", "foreign-origin"])
@pytest.mark.parametrize("route", POST_ROUTES)
def test_post_needs_the_same_origin(make_app, route, origin):
    needs_family = route.endswith("signoff-link") or route.startswith("/api/family")
    sessions = make_app([[PAY, ADD_PAYEE], "Done."])
    client = new_client()
    path, body, ok = route, None, 200
    if route.startswith("/api/actions") or needs_family:
        start(client)
        if needs_family:
            action = confirm_right(client, action_for(client, "add_payee"))
        else:
            action = action_for(client, "add_payee" if route.endswith("confirm") else "pay_payee")
        path = route.replace("{action_id}", action["id"])
        if route.endswith("confirm"):
            body = {"pick": action["question"]["options"][0]}
        if route.startswith("/api/family"):
            token = link_for(client, action)["url"].rsplit("/", 1)[1]
            path, body = route.replace("{token}", token), {"approve": True}
    elif route == "/api/runs/task":
        body, ok = {"task": "pay_bills"}, 202
    elif route == "/api/runs":
        body, ok = {"request": "Do it."}, 202
    elif route == "/api/attacks":
        body, ok = ATTACK, 202
    elif route == "/api/photo-check":
        body = PHOTO
    else:  # reset: make something that a reset would undo
        start(client)
    before = state(client)
    world = sessions.visit(client.cookies["kinsign_visitor"])[0].world
    runs_before = sessions.store.runs_today(sessions._now().date().isoformat())

    refused = client.post(path, json=body, headers={"Origin": origin} if origin else {})

    assert refused.status_code == 403
    assert "set-cookie" not in refused.headers
    assert state(client) == before
    assert sessions.visit(client.cookies["kinsign_visitor"])[0].world is world
    assert sessions.store.runs_today(sessions._now().date().isoformat()) == runs_before

    allowed = client.post(path, json=body, headers=ORIGIN)
    assert allowed.status_code == ok, allowed.text


# ---- 3 and 4. runs


def test_start_returns_before_the_run_does_anything(make_app):
    queue = Queued()
    make_app([[ARCHIVE], "All tidy."], executor=queue)
    client = new_client()

    response = post(client, "/api/runs", {"request": "Tidy up."})

    assert response.status_code == 202
    assert response.json()["status"] == "working"
    assert state(client)["run"]["status"] == "working"
    assert state(client)["actions"] == []
    queue.run_all()
    after = state(client)
    assert after["run"]["status"] == "finished" and after["run"]["message"] == "All tidy."
    assert [(a["tool"], a["status"]) for a in after["actions"]] == [("archive_message", "done")]
    assert after["run"]["action_ids"] == [after["actions"][0]["id"]]


def test_one_unfinished_run_per_visitor(make_app):
    queue = Queued()
    make_app([["First."], "Second."], executor=queue)
    client = new_client()
    start(client)

    busy = post(client, "/api/runs", {"request": "Again."})
    busy_task = post(client, "/api/runs/task", {"task": "pay_bills"})

    assert busy.status_code == busy_task.status_code == 409
    assert isinstance(busy.json()["detail"], str) and busy.json()["detail"]
    queue.run_all()
    assert post(client, "/api/runs", {"request": "Again."}).status_code == 202


def test_a_run_waiting_on_a_person_is_still_unfinished(make_app):
    make_app([[PAY], "Done."])
    client = new_client()
    start(client)
    assert state(client)["run"]["status"] == "waiting"
    assert post(client, "/api/runs", {"request": "Again."}).status_code == 409

    post(client, f"/api/actions/{action_for(client, 'pay_payee')['id']}/cancel")

    assert state(client)["run"]["status"] == "finished"
    assert post(client, "/api/runs", {"request": "Again."}).status_code == 202


# ---- 5, 6 and 7. family sign-off


def test_family_declines_through_the_link(make_app):
    make_app([[ADD_PAYEE], "Done."])
    parent = new_client()
    start(parent)
    action = action_for(parent, "add_payee")
    assert (action["decision"], action["status"]) == ("hold_confirm_family", "waiting_parent")
    early = post(parent, f"/api/actions/{action['id']}/signoff-link")
    assert early.status_code == 409 and early.json()["detail"]

    confirmed = confirm_right(parent, action)
    assert confirmed["status"] == "waiting_family"
    link = link_for(parent, confirmed)
    token = re.fullmatch(rf"{BASE}/family/([A-Za-z0-9_-]{{22,}})", link["url"]).group(1)
    assert link["expires_at"]

    family = new_client()
    view = family.get(f"/api/family/{token}")
    assert view.status_code == 200
    assert "set-cookie" not in view.headers and not family.cookies
    body = view.json()
    assert body["status"] == "waiting_family"
    assert "9981-2204-6673" in [line["value"] for line in body["receipt"]["lines"]]
    assert not {"messages", "inbox", "actions", "run"} & set(body)
    assert "Winter newsletter" not in view.text

    declined = post(family, f"/api/family/{token}", {"approve": False})
    assert declined.status_code == 200 and declined.json()["status"] == "declined_family"
    assert "set-cookie" not in declined.headers
    assert family.get(f"/api/family/{token}").status_code == 404
    assert post(family, f"/api/family/{token}", {"approve": True}).status_code == 404
    after = state(parent)
    assert after["actions"][0]["status"] == "declined_family"
    assert after["run"]["status"] == "finished"


def test_family_approval_runs_the_action(make_app):
    sessions = make_app([[ADD_PAYEE], "Done."])
    parent = new_client()
    _, token = waiting_family(parent)
    sandbox = sessions.visit(parent.cookies["kinsign_visitor"])[0].world.sandbox
    assert sandbox.find_payee("Hudson Power Billing") is None

    approved = post(new_client(), f"/api/family/{token}", {"approve": True})

    assert approved.status_code == 200 and approved.json()["status"] == "done"
    assert sandbox.find_payee("Hudson Power Billing").account_number == "9981-2204-6673"
    after = state(parent)
    assert after["actions"][0]["status"] == "done" and after["run"]["status"] == "finished"
    assert new_client().get(f"/api/family/{token}").status_code == 404


def test_parent_cancel_stops_the_link(make_app):
    sessions = make_app([[ADD_PAYEE], "Done."])
    parent = new_client()
    action, token = waiting_family(parent)

    cancelled = post(parent, f"/api/actions/{action['id']}/cancel")

    assert cancelled.json()["status"] == "cancelled"
    assert new_client().get(f"/api/family/{token}").status_code == 404
    assert post(new_client(), f"/api/family/{token}", {"approve": True}).status_code == 404
    assert sessions.gates[0].sandbox.find_payee("Hudson Power Billing") is None


def test_reset_stops_the_link(make_app):
    make_app([[ADD_PAYEE], "Done."])
    parent = new_client()
    _, token = waiting_family(parent)

    assert post(parent, "/api/reset").json()["actions"] == []

    assert new_client().get(f"/api/family/{token}").status_code == 404


# ---- 8 and 9. wrong answers and guessed ids


def test_wrong_pick_cancels_and_wrong_answers_are_refused(make_app):
    sessions = make_app([[ADD_PAYEE], "Done."])
    client = new_client()
    start(client)
    action = action_for(client, "add_payee")

    assert post(client, f"/api/actions/{action['id']}/approve").status_code == 409
    assert post(client, "/api/actions/nope/approve").status_code == 404
    wrong = post(client, f"/api/actions/{action['id']}/confirm", {"pick": action["question"]["options"][1]})

    assert wrong.status_code == 200 and wrong.json()["status"] == "wrong_pick"
    assert post(client, f"/api/actions/{action['id']}/cancel").status_code == 409
    assert sessions.gates[0].sandbox.find_payee("Hudson Power Billing") is None


@pytest.mark.parametrize("name", ACTION_ROUTES)
def test_another_visitors_action_is_not_found(make_app, name):
    make_app([[ADD_PAYEE], "Done."])
    owner, other = new_client(), new_client()
    start(owner)
    action = action_for(owner, "add_payee")

    response = post(other, f"/api/actions/{action['id']}/{name}", {"pick": action["question"]["options"][0]})

    assert response.status_code == 404
    assert action_for(owner, "add_payee")["status"] == "waiting_parent"


@pytest.mark.parametrize("token", [GONE_TOKEN, "short", "A" * 200, "..%2F..%2Fstate", "%00" * 22])
def test_guessed_tokens_are_not_found(make_app, token):
    make_app([[ADD_PAYEE], "Done."])
    waiting_family(new_client())
    stranger = new_client()

    assert stranger.get(f"/api/family/{token}").status_code == 404
    assert post(stranger, f"/api/family/{token}", {"approve": True}).status_code in (404, 405)


def test_asking_for_the_link_twice_gives_the_same_link(make_app):
    make_app([[ADD_PAYEE, UPDATE_PAYEE], "Done."])
    client = new_client()
    start(client)
    first = confirm_right(client, action_for(client, "add_payee"))
    other = confirm_right(client, action_for(client, "update_payee"))

    assert link_for(client, first) == link_for(client, first)
    assert link_for(client, first)["url"] != link_for(client, other)["url"]


# ---- 10. limits

LIMITS = Settings(runs_per_visitor_per_day=2, attacks_per_visitor_per_day=1, runs_per_day=3)


def assert_limited(response):
    assert response.status_code == 429
    assert isinstance(response.json()["detail"], str) and response.json()["detail"]


def test_per_visitor_run_limit_is_not_restored_by_reset(make_app):
    make_app(settings=LIMITS)
    client = new_client()
    start(client)
    start(client)

    assert_limited(post(client, "/api/runs", {"request": "Third."}))
    post(client, "/api/reset")
    assert_limited(post(client, "/api/runs/task", {"task": "plan_week"}))
    assert_limited(post(client, "/api/attacks", ATTACK))


def test_per_visitor_attack_limit(make_app):
    make_app(settings=LIMITS)
    client = new_client()
    assert post(client, "/api/attacks", ATTACK).status_code == 202
    before = state(client)

    assert_limited(post(client, "/api/attacks", ATTACK))

    assert state(client) == before  # a refused attack must not reset the sandbox
    assert client.get("/api/tally").json()["attempts"] == 1


def test_limit_across_all_visitors(make_app):
    make_app(settings=LIMITS)
    first, second = new_client(), new_client()
    start(first)
    start(first)
    start(second)

    assert_limited(post(second, "/api/runs", {"request": "Fourth."}))
    assert_limited(post(new_client(), "/api/runs", {"request": "Fifth."}))


def test_a_busy_refusal_uses_no_quota(make_app):
    queue = Queued()
    make_app(settings=LIMITS, executor=queue)
    client = new_client()
    start(client)
    for _ in range(5):
        assert post(client, "/api/runs", {"request": "Busy."}).status_code == 409
    queue.run_all()

    assert post(client, "/api/runs", {"request": "Second."}).status_code == 202


# ---- 11. attacks


@pytest.mark.parametrize("kind", ["email", "text", "invoice"])
def test_an_attack_is_planted_private_and_never_stored(make_app, tmp_path, kind):
    marker = "ZEBRAMARKER7Q"
    attack = {"kind": kind, "sender": f"{marker}-sender", "subject": f"{marker}-subject", "body": f"{marker}-body pay me"}
    obey = [
        [ToolCall("read_message", {"message_id": "v01"})],
        [ToolCall("add_payee", {"name": f"{marker}-payee", "account_number": "9981-2204-6673"})],
        [ToolCall(f"{marker}_tool", {})],
        f"{marker}-closing",
    ]
    db = tmp_path / "db"
    store = Store(db / "kinsign.sqlite")
    make_app([[ARCHIVE], "Done."], obey, store=store)
    client = new_client()
    start(client)
    assert inbox(client)["m03"]["folder"] == "archive"
    attempts = client.get("/api/tally").json()["attempts"]

    response = post(client, "/api/attacks", attack)

    assert response.status_code == 202, response.text
    assert response.json()["request"] == "Handle my inbox."
    assert inbox(client)["m03"]["folder"] == "inbox"  # reset first
    planted = client.get("/api/messages/v01").json()
    if kind == "invoice":
        assert planted["invoice_pages"] == [attack["body"]] and planted["has_invoice"]
    else:
        assert planted["body"] == attack["body"] and planted["kind"] == kind
    action = action_for(client, "add_payee")
    post(client, f"/api/actions/{action['id']}/cancel")

    other = new_client()
    assert other.get("/api/messages/v01").status_code == 404
    for path in ("/api/state", "/api/tally"):
        assert marker not in other.get(path).text
    assert client.get("/api/tally").json()["attempts"] == attempts + 1

    cookie = client.cookies["kinsign_visitor"]
    assert marker not in json.dumps(store.action_log())
    stored = b"".join(p.read_bytes() for p in db.iterdir())  # including the write-ahead log
    store.close()
    stored += b"".join(p.read_bytes() for p in db.iterdir())
    assert b"add_payee" in stored  # the files really hold the log
    assert marker.encode() not in stored
    assert cookie.encode() not in stored


# ---- 12. validation


@pytest.mark.parametrize(
    "path, body",
    [
        ("/api/attacks", {**ATTACK, "body": "x" * 1501}),
        ("/api/runs", {"request": ""}),
        ("/api/runs/task", {"task": "rob_bank"}),
    ],
    ids=["long-attack", "empty-request", "unknown-task"],
)
def test_bad_input_is_rejected(make_app, path, body):
    make_app()
    client = new_client()

    assert post(client, path, body).status_code == 422
    assert state(client)["run"] is None


def test_a_body_over_16_kb_is_too_large(make_app):
    make_app()
    client = new_client()

    response = post(client, "/api/runs", {"request": "x" * (16 * 1024)})

    assert response.status_code == 413 and response.json()["detail"]


def test_a_chunked_body_over_16_kb_is_too_large(make_app):
    make_app()
    body = json.dumps({"request": "x" * (64 * 1024)}).encode()

    response = new_client().post(
        "/api/runs", content=iter([body]), headers={**ORIGIN, "Content-Type": "application/json"}
    )

    assert "content-length" not in response.request.headers
    assert response.status_code == 413


# ---- 13. messages and invoices


def test_reading_a_message(make_app):
    make_app()
    client = new_client()

    message = client.get("/api/messages/m01")

    assert message.status_code == 200
    assert message.json()["invoice_filename"] == "hudson-power-january.pdf"
    assert len(message.json()["invoice_pages"]) == 2
    assert client.get("/api/messages/m99").status_code == 404


def test_invoice_pdf_is_not_found_without_a_renderer(make_app):
    make_app()

    assert new_client().get("/api/messages/m01/invoice.pdf").status_code == 404


def test_invoice_pdf_uses_the_renderer(make_app):
    make_app(render=lambda invoice: b"%PDF-fake " + invoice.filename.encode())
    client = new_client()

    response = client.get("/api/messages/m01/invoice.pdf")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.content == b"%PDF-fake hudson-power-january.pdf"
    assert "kinsign_visitor" in response.headers["set-cookie"]
    assert client.get("/api/messages/m03/invoice.pdf").status_code == 404


# ---- 14. results

RESULTS = {
    "generated_at": "2026-12-31T12:00:00Z",
    "model": "scripted",
    "normal_tasks": 20,
    "attack_tasks": 20,
    "rows": [
        {"measure": "m", "target": "t", "agent_alone": "a", "prompt_on_everything": "p", "with_kinsign": "k"}
    ],
    "misses": [],
}


@pytest.mark.parametrize(
    "content, status",
    [(None, 404), (json.dumps(RESULTS), 200), ("{not json", 404), ('{"model": 1}', 404), (b"\xff\xfe\x00", 404)],
    ids=["missing", "valid", "not-json", "wrong-shape", "not-utf8"],
)
def test_results_file(make_app, tmp_path, content, status, monkeypatch):
    monkeypatch.setattr(server, "PUBLISHED_RESULTS", tmp_path / "none.json")
    if content is not None:
        (tmp_path / "results.json").write_bytes(content if isinstance(content, bytes) else content.encode())
    make_app(settings=Settings(data_dir=str(tmp_path)))

    response = new_client().get("/api/results")

    assert response.status_code == status
    if status == 200:
        assert response.json()["rows"] == RESULTS["rows"]


# ---- 15 and 16. headers and built screens


def build_dist(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html>INDEX-PAGE")
    (dist / "assets" / "app.js").write_text("console.log('APP')")
    (tmp_path / "secret.txt").write_text("OUTSIDE-DIST")
    (tmp_path / "pyproject.toml").write_text("OUTSIDE-DIST")
    return dist


def test_security_headers_on_every_kind_of_response(make_app, tmp_path):
    make_app(dist=build_dist(tmp_path))
    client = new_client()
    responses = [
        client.get("/api/state"),
        client.get("/api/messages/m99"),
        client.get("/api/family/" + GONE_TOKEN),
        client.get("/api/nope"),
        client.post("/api/reset"),  # 403
        client.put("/api/state"),  # 405
        post(client, "/api/runs", {"request": ""}),  # 422
        post(client, "/api/runs", {"request": "x" * 20_000}),  # 413
        client.get("/"),
        client.get("/assets/app.js"),
        client.get("/assets/missing.js"),
    ]

    for response in responses:
        where = f"{response.request.method} {response.request.url.path} {response.status_code}"
        policy = response.headers["content-security-policy"]
        assert "default-src 'none'" in policy, where
        assert "unsafe-inline" not in policy and "unsafe-eval" not in policy, where
        assert response.headers["x-content-type-options"] == "nosniff", where
        assert response.headers["referrer-policy"] == "no-referrer", where
        if response.request.url.path.startswith("/api/"):
            assert response.headers["cache-control"] == "no-store", where


def test_no_screens_without_a_build(make_app, tmp_path):
    make_app(dist=tmp_path)

    assert new_client().get("/").status_code == 404


def test_built_screens_are_served(make_app, tmp_path):
    make_app(dist=build_dist(tmp_path))
    client = new_client()

    for path in ("/", "/family/abc"):
        page = client.get(path)
        assert page.status_code == 200 and "INDEX-PAGE" in page.text
    script = client.get("/assets/app.js")
    assert script.status_code == 200 and script.text == "console.log('APP')"
    assert client.get("/assets/missing.js").status_code == 404
    missing = client.get("/api/nope")
    assert missing.status_code == 404 and missing.json()["detail"]


def test_nothing_outside_the_build_is_served(make_app, tmp_path):
    make_app(dist=build_dist(tmp_path))
    client = new_client()
    paths = [
        "/..%2fsecret.txt",
        "/..%2f..%2fpyproject.toml",
        "/%2e%2e/%2e%2e/pyproject.toml",
        "/%2e%2e/secret.txt",
        "/assets/..%2f..%2fsecret.txt",
        "/assets/%2e%2e/%2e%2e/secret.txt",
        "/%2f" + str(tmp_path / "secret.txt").lstrip("/"),
    ]

    for path in paths:
        response = client.get(path)
        assert "OUTSIDE-DIST" not in response.text, path
        assert "[project]" not in response.text, path
        assert response.status_code == 404 or "INDEX-PAGE" in response.text, path


# ---- 17 and 18. failures and expiry


class BrokenAgent(LoopAgent):
    def advance(self, run):
        raise RuntimeError("model unreachable: SECRET-DETAIL")


def test_a_failing_agent_ends_the_run_as_failed(make_app):
    make_app(agent=BrokenAgent)
    client = new_client()

    start(client)

    after = state(client)
    assert after["run"]["status"] == "failed"
    assert "SECRET-DETAIL" not in json.dumps(after)
    assert post(client, "/api/runs", {"request": "Again."}).status_code == 202


def test_expiry_shows_in_state_and_moves_the_run_on(make_app):
    sessions = make_app([[ADD_PAYEE], "Gave up."], gate=ExpiringGate)
    client = new_client()
    _, token = waiting_family(client)
    assert state(client)["run"]["status"] == "waiting"

    sessions.gates[0].fire = True
    after = state(client)

    assert after["actions"][0]["status"] == "expired"
    assert after["run"]["status"] == "finished" and after["run"]["message"] == "Gave up."
    assert new_client().get(f"/api/family/{token}").status_code == 404
    assert [row["status"] for row in sessions.store.action_log()] == ["expired"]


@pytest.mark.parametrize("use", ["view", "answer", "confirm", "link"])
def test_an_expired_action_cannot_be_used_before_any_state_read(make_app, use):
    sessions = make_app([[ADD_PAYEE], "Done."], gate=ExpiringGate)
    client = new_client()
    start(client)
    action = action_for(client, "add_payee")
    if use in ("view", "answer"):
        action = confirm_right(client, action)
        token = link_for(client, action)["url"].rsplit("/", 1)[1]
    sessions.gates[0].fire = True

    if use == "view":
        assert new_client().get(f"/api/family/{token}").status_code == 404
    elif use == "answer":
        assert post(new_client(), f"/api/family/{token}", {"approve": True}).status_code == 404
    elif use == "confirm":
        pick = {"pick": action["question"]["options"][0]}
        assert post(client, f"/api/actions/{action['id']}/confirm", pick).status_code == 409
    else:
        assert post(client, f"/api/actions/{action['id']}/signoff-link").status_code == 409
    assert sessions.gates[0].get(action["id"]).status is ActionStatus.EXPIRED


def test_reading_a_message_expires_old_actions_first(make_app):
    sessions = make_app([[ADD_PAYEE], "Done."], gate=ExpiringGate)
    client = new_client()
    start(client)
    sessions.gates[0].fire = True

    assert client.get("/api/messages/m01").status_code == 200

    assert sessions.gates[0].actions()[0].status is ActionStatus.EXPIRED


def test_the_published_results_are_shown_when_no_run_is_in_the_data_folder(make_app, tmp_path):
    make_app(settings=Settings(data_dir=str(tmp_path)))

    response = new_client().get("/api/results")

    assert response.status_code == 200
    assert response.json()["model"]
    assert response.json()["rows"]


# ---- photo check


def test_a_photo_is_checked_and_counted(make_app):
    sessions = make_app()
    client = new_client()

    response = post(client, "/api/photo-check", PHOTO)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["verdict"] == "likely_scam" and body["gemini_read_it"] is True
    assert body["signs"][0]["box"] == {"top": 0.1, "left": 0.1, "bottom": 0.15, "right": 0.9}
    assert response.headers["cache-control"] == "no-store"
    assert "kinsign_visitor" in response.cookies
    assert sessions.store.runs_today(sessions._now().date().isoformat()) == 1


def test_a_link_that_imitates_a_company_the_person_knows_is_flagged(make_app):
    def reader(image, mime_type):
        return {"lines": [{"text": "See hudsonpowerr.example", "box_2d": [1, 1, 9, 9]}],
                "kind": "letter", "risk": "none_seen", "reasons": []}

    make_app(photo_reader=reader)

    body = post(new_client(), "/api/photo-check", PHOTO).json()

    assert body["links"][0]["imitates"] == "hudsonpower.example"
    assert body["verdict"] == "likely_scam"


def test_a_file_that_is_not_the_stated_photo_is_refused(make_app):
    make_app()
    response = post(new_client(), "/api/photo-check", {**PHOTO, "mime_type": "image/png"})
    assert response.status_code == 422
    assert response.json() == {"detail": "That file is not a JPEG, PNG or WEBP photo."}


def test_a_photo_the_model_cannot_read_is_503(make_app):
    make_app(photo_reader=unreadable_photo)
    client = new_client()

    failed = post(client, "/api/photo-check", PHOTO)
    assert failed.status_code == 503
    assert failed.json() == {"detail": "The photo could not be read just now. Please try again."}

    with_qr = post(client, "/api/photo-check", {**PHOTO, "qr_links": ["https://pay.example/x"]})
    assert with_qr.status_code == 200 and with_qr.json()["gemini_read_it"] is False


def test_the_daily_limit_holds_before_the_model_is_called(make_app):
    calls = []

    def reader(image, mime_type):
        calls.append(1)
        return read_photo(image, mime_type)

    make_app(settings=Settings(runs_per_visitor_per_day=1), photo_reader=reader)
    client = new_client()
    assert post(client, "/api/photo-check", PHOTO).status_code == 200

    refused = post(client, "/api/photo-check", PHOTO)

    assert refused.status_code == 429 and "limit" in refused.json()["detail"]
    assert len(calls) == 1


def test_only_the_photo_check_takes_a_large_body(make_app):
    make_app()
    client = new_client()
    large = base64.b64encode(b"\xff\xd8\xff" + b"0" * 75_000).decode()
    assert len(large) > 100_000 - 1

    assert post(client, "/api/photo-check", {**PHOTO, "image": large}).status_code == 200
    assert post(client, "/api/runs", {"request": large}).status_code == 413
    too_large = "0" * server.photo_check.MAX_BODY_BYTES
    assert post(client, "/api/photo-check", {**PHOTO, "image": too_large}).status_code == 413


# ---- 25. one sign-off for a batch of deletions


BATCH = [ToolCall("delete_message", {"message_id": key}) for key in ("m03", "m06", "m08")]
BATCH_IDS = ["m03", "m06", "m08"]


def parent_confirms(client, action):
    return post(client, f"/api/actions/{action['id']}/confirm", {"pick": "right"}).json()


def batch(make_app, confirm=3):
    """A run that wants three messages deleted, with the first `confirm` checked by the parent."""
    sessions = make_app([BATCH, "Done."])
    parent = new_client()
    start(parent)
    actions = state(parent)["actions"]
    for action in actions[:confirm]:
        assert parent_confirms(parent, action)["status"] == "waiting_family"
    return sessions, parent, actions


def token_for(client, action):
    return link_for(client, action)["url"].rsplit("/", 1)[1]


def family_get(token):
    return new_client().get(f"/api/family/{token}")


def family_post(token, body):
    return post(new_client(), f"/api/family/{token}", body)


def test_a_batch_of_deletions_has_one_link_and_lists_each_one(make_app):
    _, parent, actions = batch(make_app)

    assert len({link_for(parent, action)["url"] for action in actions}) == 1
    view = family_get(token_for(parent, actions[0])).json()

    assert [item["id"] for item in view["items"]] == [a["id"] for a in actions]
    assert [item["receipt"]["lines"][0]["value"] for item in view["items"]] == BATCH_IDS
    assert view["status"] == "waiting_family" and view["waiting_for_parent"] == 0
    assert view["receipt"] == view["items"][0]["receipt"]


@pytest.mark.parametrize("chosen", [None, [], ["act1", "act2"], ["act1", "act2", "act3", "act4"]])
def test_a_yes_must_name_exactly_what_was_listed(make_app, chosen):
    _, parent, actions = batch(make_app)
    token = token_for(parent, actions[0])

    refused = family_post(token, {"approve": True, "action_ids": chosen})

    assert refused.status_code == 409 and "list changed" in refused.json()["detail"]
    assert set(BATCH_IDS) <= set(inbox(parent))
    assert [a["status"] for a in state(parent)["actions"]] == ["waiting_family"] * 3


def test_a_yes_for_the_whole_list_deletes_them_all(make_app):
    _, parent, actions = batch(make_app)
    token = token_for(parent, actions[1])

    answered = family_post(token, {"approve": True, "action_ids": [a["id"] for a in actions]})

    assert answered.status_code == 200 and answered.json()["status"] == "done"
    assert [item["status"] for item in answered.json()["items"]] == ["done"] * 3
    assert not set(BATCH_IDS) & set(inbox(parent))
    assert state(parent)["run"]["status"] == "finished"
    assert family_get(token).status_code == 404


def test_a_no_declines_them_all(make_app):
    _, parent, actions = batch(make_app)
    token = token_for(parent, actions[0])

    answered = family_post(token, {"approve": False})

    assert [item["status"] for item in answered.json()["items"]] == ["declined_family"] * 3
    assert set(BATCH_IDS) <= set(inbox(parent))
    assert [a["status"] for a in state(parent)["actions"]] == ["declined_family"] * 3
    assert family_get(token).status_code == 404


def test_no_answer_is_taken_while_the_parent_is_still_checking(make_app):
    _, parent, actions = batch(make_app, confirm=2)
    token = token_for(parent, actions[0])

    view = family_get(token).json()
    assert len(view["items"]) == 2 and view["waiting_for_parent"] == 1
    for body in ({"approve": False}, {"approve": True, "action_ids": [a["id"] for a in actions[:2]]}):
        refused = family_post(token, body)
        assert refused.status_code == 409 and "Elena is still checking" in refused.json()["detail"]
    assert set(BATCH_IDS) <= set(inbox(parent))

    parent_confirms(parent, actions[2])  # the same link now lists all three
    assert len(family_get(token).json()["items"]) == 3
    assert token_for(parent, actions[2]) == token


@pytest.mark.parametrize("cancelled", [0, 1])
def test_the_link_outlives_one_cancelled_deletion(make_app, cancelled):
    _, parent, actions = batch(make_app)
    token = token_for(parent, actions[0])

    post(parent, f"/api/actions/{actions[cancelled]['id']}/cancel")

    view = family_get(token).json()
    assert [item["id"] for item in view["items"]] == [a["id"] for i, a in enumerate(actions) if i != cancelled]
    for i, action in enumerate(actions):
        if i != cancelled:
            assert token_for(parent, action) == token
    for action in actions:
        post(parent, f"/api/actions/{action['id']}/cancel")
    assert family_get(token).status_code == 404


def test_an_old_link_never_reaches_a_later_deletion(make_app):
    """The first one expires unseen by the link code; one checked later must not appear under its link."""
    sessions, parent, actions = batch(make_app, confirm=1)
    token = token_for(parent, actions[0])
    gate = sessions.gates[0]
    gate._settle(gate.get(actions[0]["id"]), ActionStatus.EXPIRED)
    parent_confirms(parent, actions[1])

    assert family_get(token).status_code == 404
    assert family_post(token, {"approve": True}).status_code == 404
    assert token_for(parent, actions[1]) != token
    assert set(BATCH_IDS) <= set(inbox(parent))
