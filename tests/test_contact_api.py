"""HTTP tests for the contact check route."""
from __future__ import annotations

from functools import partial

from test_contact_demo import FLAGS, codes, remark
from test_server import Inline, make_app, new_client  # noqa: F401  (make_app is a fixture)

from kinsign import api, server
from kinsign.config import Settings
from kinsign.contact_demo import ContactDemo


def get(client):
    response = client.get("/api/contact-check")
    assert response.status_code == 200, response.text
    return response


def view(client):
    return api.ContactCheck.model_validate(get(client).json())


def test_the_check_is_shown_without_a_cookie(make_app):  # noqa: F811
    make_app()
    client = new_client()

    response = get(client)
    found = api.ContactCheck.model_validate(response.json())

    assert "set-cookie" not in response.headers
    assert response.headers["cache-control"] == "no-store"
    for name, value in server.SECURITY_HEADERS.items():
        assert response.headers[name] == value
    assert found.advice_status == "unavailable"
    assert codes(found) == FLAGS


def test_the_demo_is_built_once_and_cleared_by_a_new_install(make_app):  # noqa: F811
    make_app()
    get(new_client())
    first = server.app.state.contact_demo
    get(new_client())

    assert server.app.state.contact_demo is first
    make_app()
    assert server.app.state.contact_demo is None


def test_with_a_key_the_route_binds_an_adviser(make_app, monkeypatch):  # noqa: F811
    import sys
    import types

    asked = []
    fake = types.ModuleType("kinsign.contact_advice")
    fake.advise = lambda result, profile, model: asked.append(model) or remark(result, profile)
    monkeypatch.setitem(sys.modules, "kinsign.contact_advice", fake)
    monkeypatch.setattr("kinsign.contact_demo.ThreadPoolExecutor", lambda max_workers: Inline())
    make_app(settings=Settings(gemini_api_key="not-a-real-key"))

    found = view(new_client())

    assert found.advice_status == "ready"
    assert asked and type(asked[0]).__name__ == "GeminiModel"


def test_advice_is_added_and_every_code_flag_stays(make_app):  # noqa: F811
    make_app()
    server.install_contact_demo(ContactDemo(remark, Inline()))

    found = view(new_client())

    assert found.advice_status == "ready"
    for item in found.items:
        assert [f.code for f in item.flags if f.source == "code"] == FLAGS[item.id]
        assert bool(item.advice) == bool(FLAGS[item.id])
    assert any(f.source == "gemini" for item in found.items for f in item.flags)


def test_a_failing_adviser_leaves_the_results_as_they_were(make_app):  # noqa: F811
    def broken(result, profile, why):
        raise RuntimeError(why)

    make_app()
    server.install_contact_demo(ContactDemo(partial(broken, why="no model"), Inline()))

    found = view(new_client())

    assert found.advice_status == "ready"
    assert codes(found) == FLAGS
    assert all(item.advice == "" for item in found.items)


def test_the_check_adds_no_post_route():
    paths = server.app.openapi()["paths"]

    assert list(paths["/api/contact-check"]) == ["get"]
