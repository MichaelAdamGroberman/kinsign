"""The helper's door: token, origin, host and what it serves. Nothing here touches the network."""
import io
import stat
import threading

import pytest
from fastapi.testclient import TestClient

from kinsign import guard

TOKEN = "test-token"
GOOD = {"X-Kinsign-Guard": TOKEN}
PAGE = {"trigger": "load", "url": "https://shop.example/", "text": "Please pay by gift card today."}


def client(**options):
    return TestClient(guard.create_app(TOKEN, **options), base_url="http://127.0.0.1:8377")


def test_status():
    assert client().get("/guard/status", headers=GOOD).json() == {
        "ok": True, "version": 1, "gemini": False, "messages": False, "mail": False, "screen": False,
    }


def test_check():
    reply = client().post("/guard/check", json=PAGE, headers=GOOD)
    assert reply.status_code == 200 and reply.json()["level"] == "warn"
    assert reply.json()["domain"] == "shop.example"


@pytest.mark.parametrize("headers", [{}, {"X-Kinsign-Guard": "wrong"}, {"X-Kinsign-Guard": ""}])
def test_token_is_needed(headers):
    assert client().get("/guard/status", headers=headers).status_code == 403
    assert client().post("/guard/check", json=PAGE, headers=headers).status_code == 403


@pytest.mark.parametrize(
    "origin, status",
    [("chrome-extension://abcdef", 200), ("https://evil.example", 403), ("null", 403), ("http://127.0.0.1:8377", 403)],
)
def test_origin(origin, status):
    assert client().get("/guard/status", headers={**GOOD, "Origin": origin}).status_code == status


@pytest.mark.parametrize(
    "host, status",
    [("127.0.0.1:8377", 200), ("localhost:8377", 200), ("127.0.0.1", 403), ("rebind.example:8377", 403),
     ("127.0.0.1:9999", 403)],
)
def test_host(host, status):
    assert client().get("/guard/status", headers={**GOOD, "Host": host}).status_code == status


def test_options_is_refused_and_no_cors_headers_are_sent():
    reply = client().options("/guard/check", headers={**GOOD, "Origin": "chrome-extension://abcdef"})
    assert reply.status_code == 403
    for reply in (reply, client().get("/guard/status", headers={**GOOD, "Origin": "chrome-extension://abcdef"})):
        assert not [name for name in reply.headers if name.startswith("access-control")]


@pytest.mark.parametrize(
    "body", [b"not json", b"[]", b"{}", b'{"trigger":"load","url":"x","extra":1}', b"[" * 100_000]
)
def test_bad_input_is_refused_without_repeating_it(body):
    reply = client().post("/guard/check", content=body, headers=GOOD)
    assert reply.status_code == 422 and "extra" not in reply.text


def test_too_large_a_body():
    reply = client().post("/guard/check", content=b"x" * (guard.MAX_BODY_BYTES + 1), headers=GOOD)
    assert reply.status_code == 413


def test_half_a_character_does_not_break_the_reply():
    body = b'{"trigger":"load","url":"https://a.example/","text":"Please pay by gift card today \\ud83d"}'
    assert client().post("/guard/check", content=body, headers=GOOD).status_code == 200


def test_demo_pages_only_with_demo():
    assert client().get("/demo/shop.html").status_code == 403
    assert client().get("/demo/shop.html", headers=GOOD).status_code == 404
    demo = client(demo=True)
    for name in ("", "index.html", "support.html", "verify.html", "mail.html", "login.html", "remote.html",
                 "shop.html", "article.html"):
        reply = demo.get(f"/demo/{name}")
        assert reply.status_code == 200 and "Made-up sample page" in reply.text
    # A browser pointed at a look-alike name can still load the samples, but not ask for checks.
    elsewhere = {"Host": "paypa1-secure.example:8377"}
    assert demo.get("/demo/login.html", headers=elsewhere).status_code == 200
    assert demo.get("/guard/status", headers={**GOOD, **elsewhere}).status_code == 403
    assert demo.get("/demo/..%2Fguard.py").status_code == 404
    assert demo.get("/demo/%2E%2E/guard/status").status_code in (403, 404)
    assert demo.post("/demo/shop.html").status_code == 403


class Model:
    def __init__(self):
        self.asked = []

    def ask_json(self, content, schema, system="", longest=None):
        self.asked.append((content, longest))
        return {"suspicious": True, "reason": "It asks for an unusual payment.", "quote": "pay by gift card"}


def test_gemini_through_the_app():
    model = Model()
    app = client(advisor=guard.gemini_advisor(model))
    assert app.get("/guard/status", headers=GOOD).json()["gemini"] is True
    page = {**PAGE, "url": "https://shop.example/pay?session=SECRET123"}
    assert app.post("/guard/check", json=page, headers=GOOD).json()["level"] == "stop"
    ((content, longest),) = model.asked
    assert "SECRET123" not in content[0]["text"] and longest == 6.0


def run(argv, env):
    out, served = io.StringIO(), []
    status = guard.main(argv, env=env, out=out, serve=lambda app, **options: served.append(options))
    return status, out.getvalue(), served


def test_main_binds_this_computer_only_and_logs_no_requests(tmp_path):
    status, out, served = run(["--port", "8399"], {"HOME": str(tmp_path), "KINSIGN_GUARD_TOKEN": "t"})
    assert status == 0 and "t" in out
    assert served == [{"host": "127.0.0.1", "port": 8399, "access_log": False, "log_level": "warning"}]
    assert not (tmp_path / ".kinsign").exists()


def test_main_makes_and_keeps_a_token(tmp_path):
    env = {"HOME": str(tmp_path)}
    _, first, _ = run([], env)
    path = tmp_path / ".kinsign" / "guard-token"
    token = path.read_text().strip()
    assert len(token) >= 24 and token in first
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    _, second, _ = run([], env)
    assert token in second


def test_main_gemini_needs_a_key(tmp_path):
    status, out, served = run(["--gemini"], {"HOME": str(tmp_path)})
    assert status == 2 and "GEMINI_API_KEY" in out and served == []


def test_the_app_needs_a_token():
    with pytest.raises(ValueError):
        guard.create_app("")


def test_preview_with_gemini_off():
    reply = client().post("/guard/preview", json=PAGE, headers=GOOD).json()
    assert reply == {
        "gemini": False,
        "would_send": {
            "address": "https://shop.example", "title": "", "is_email_message": False, "private_fields": [],
            "visible_words": "Please pay by gift card today.",
        },
    }


@pytest.mark.parametrize("body, status", [(b"not json", 422), (b"x" * (guard.MAX_BODY_BYTES + 1), 413)])
def test_preview_refuses_bad_input(body, status):
    assert client().post("/guard/preview", content=body, headers=GOOD).status_code == status


def test_a_link_with_half_a_character_is_a_plain_failure_or_an_answer():
    body = (b'{"trigger":"load","url":"https://a.example/",'
            b'"links":[{"href":"https://anydesk.example/\\ud83d.exe"}]}')
    assert client().post("/guard/check", content=body, headers=GOOD).status_code in (200, 500)


def test_status_says_whether_messages_are_watched():
    class Watcher:
        watching = True
        reading = frozenset({"Mail"})

    class Screen:
        watching = True

    status = client(watcher=Watcher(), screen=Screen()).get("/guard/status", headers=GOOD).json()
    assert (status["messages"], status["mail"], status["screen"]) == (False, True, True)


def test_main_starts_mail_and_screen_watching_and_leaves_chrome_to_the_extension(tmp_path):
    out, made = io.StringIO(), {}

    class Screen:
        watching = False

        def __init__(self, **options):
            made.update(options)

        def start(self):
            made["started"] = True

        def stop(self):
            made["stopped"] = True

    def serve(app, **options):
        from fastapi.testclient import TestClient

        web = TestClient(app, base_url="http://127.0.0.1:8377")
        made["before"] = tuple(made["covered"]())
        token = (tmp_path / ".kinsign" / "guard-token").read_text().strip()
        web.post("/guard/check", headers={"X-Kinsign-Guard": token}, json={"trigger": "load", "url": "https://a.example/"})
        made["after"] = tuple(made["covered"]())

    code = guard.main(["--mail", "--screen"], env={"HOME": str(tmp_path)}, out=out, serve=serve, screen_watcher=Screen)
    assert code == 0 and made["started"] and made["stopped"]
    assert made["before"] == () and made["after"] == ("com.google.Chrome",)
    assert "Watching Mail on this computer" in out.getvalue() and "No picture of the screen" in out.getvalue()


def test_install_passes_on_mail_and_screen(tmp_path):
    args = guard._parser().parse_args(["--install", "--mail", "--screen"])
    assert guard._agent_arguments(args) == ["--port", "8377", "--no-token-print", "--mail", "--screen"]


def test_main_runs_the_watcher_while_serving(tmp_path):
    out, seen = io.StringIO(), []

    def serve(app, **options):
        seen.extend(t.name for t in threading.enumerate())

    env = {"HOME": str(tmp_path), "KINSIGN_GUARD_TOKEN": "t"}
    assert guard.main(["--messages"], env=env, out=out, serve=serve) == 0
    assert "kinsign-messages" in seen
    assert "kinsign-messages" not in [t.name for t in threading.enumerate()]
    assert "Watching Messages" in out.getvalue()
    assert list(tmp_path.iterdir()) == []  # a missing database is not made


def test_main_leaves_the_names_in_the_contacts_file_out_of_the_preview(tmp_path):
    (tmp_path / "book.json").write_text('[{"name": "Zelphina Quockle", "aliases": ["Zelly"]}]')
    apps = []
    env = {"HOME": str(tmp_path), "KINSIGN_GUARD_TOKEN": TOKEN}
    guard.main(["--contacts", str(tmp_path / "book.json")], env=env, out=io.StringIO(),
               serve=lambda app, **options: apps.append(app))
    app = TestClient(apps[0], base_url="http://127.0.0.1:8377")
    page = {**PAGE, "text": "zelly asked Zelphina Quockle."}
    sent = app.post("/guard/preview", json=page, headers=GOOD).json()["would_send"]
    assert sent["visible_words"] == "[name] asked [name]."


@pytest.mark.parametrize("value", ["1", "nan", "soon", "100000"])
def test_main_refuses_a_silly_message_interval(tmp_path, value):
    status, _, served = run(["--messages", "--messages-every", value], {"HOME": str(tmp_path)})
    assert status == 2 and served == []
