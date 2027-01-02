"""The privacy promises in docs/GUARD.md, each held by a test.

Several run in a fresh Python with an audit hook, which sees every file opened, every socket
connection, every name looked up and every program started by Python code, however it is reached.
Each of those tests also does one forbidden thing on purpose at the end, to show the hook works.
"""
import json
import logging
import os
import socket
import subprocess
import sys
import textwrap
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kinsign import guard, guard_rules
from kinsign.guard_rules import PageFacts, check_page

TOKEN = "privacy-token"
GOOD = {"X-Kinsign-Guard": TOKEN}
MARKER = "ZEBRAQUARTZ"
DEMO = Path(guard.__file__).parent / "guard_demo"


class Reader(HTMLParser):
    """The words, links and private fields of a sample page, roughly as the extension sends them."""

    def __init__(self):
        super().__init__()
        self.words, self.links, self.fields, self.mail = [], [], [], False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a":
            self.links.append({"href": attrs.get("href") or "", "text": ""})
        if tag == "input" and attrs.get("type") == "password":
            self.fields.append("password")
        self.mail = self.mail or "data-kinsign-mail" in attrs

    def handle_data(self, data):
        if data.strip():
            self.words.append(data.strip())


def demo_facts(trigger):
    pages = []
    for path in sorted(DEMO.glob("*.html")):
        reader = Reader()
        reader.feed(path.read_text(encoding="utf-8"))
        pages.append({
            "trigger": trigger, "url": f"https://{path.stem}.example/{path.name}", "text": "\n".join(reader.words),
            "links": reader.links, "fields": reader.fields, "field": "password" if trigger == "field" else "",
            "mail": reader.mail, "first_visit": True, "sender": "someone@mail.example" if reader.mail else "",
            "copied": 'powershell -w hidden -c "echo demo"' if trigger == "copy" else "",
        })
    assert len(pages) >= 8
    return pages


def marked(trigger="load", **values):
    """A page with the marker everywhere text can be, that the rules step in on."""
    page = {
        "trigger": trigger, "url": f"https://paypa1-secure.example/{MARKER}?q={MARKER}", "title": MARKER,
        "text": f"{MARKER} Please buy gift cards and do not tell anyone. Press Windows + R and paste.",
        "copied": f"powershell -c {MARKER}", "fields": ["password"], "field": "password", "first_visit": True,
        "links": [{"href": f"https://anydesk.example/{MARKER}.exe", "text": MARKER}], "sender": MARKER,
        "trusted": [f"{MARKER}.example"],
    }
    return {**page, **values}


def client(**options):
    return TestClient(guard.create_app(TOKEN, **options), base_url="http://127.0.0.1:8377")


# --- nothing goes out ----------------------------------------------------------


@pytest.fixture
def no_network(monkeypatch):
    """Every connection or name lookup that is not to this computer is recorded and refused."""
    tried = []
    local = {"127.0.0.1", "::1", "localhost"}

    def refuse(what):
        tried.append(what)
        raise OSError(f"no network in this test: {what}")

    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex
    real_create, real_lookup = socket.create_connection, socket.getaddrinfo

    def allowed(address):
        return not isinstance(address, tuple) or address[0] in local

    monkeypatch.setattr(socket.socket, "connect",
                        lambda s, a: real_connect(s, a) if allowed(a) else refuse(a))
    monkeypatch.setattr(socket.socket, "connect_ex",
                        lambda s, a: real_connect_ex(s, a) if allowed(a) else refuse(a))
    monkeypatch.setattr(socket.socket, "sendto", lambda s, *a: refuse(a[-1]))
    monkeypatch.setattr(socket, "create_connection",
                        lambda a, *r, **k: real_create(a, *r, **k) if allowed(a) else refuse(a))
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda h, *r, **k: real_lookup(h, *r, **k) if h in local or h is None else refuse(h))
    return tried


def test_with_gemini_off_nothing_connects_anywhere(no_network):
    app = client(demo=True)
    for trigger in ("load", "field", "copy"):
        for page in [*demo_facts(trigger), marked(trigger), marked(trigger, mail=True)]:
            assert app.post("/guard/check", json=page, headers=GOOD).status_code == 200
            assert app.post("/guard/preview", json=page, headers=GOOD).status_code == 200
            check_page(PageFacts(**page))
    assert app.get("/guard/status", headers=GOOD).status_code == 200
    assert no_network == []
    with pytest.raises(OSError):  # the guard rail itself works
        socket.create_connection(("192.0.2.1", 80))
    assert no_network


def python(script, tmp_path, *arguments):
    """Run a script in a new Python with an empty home and working folder."""
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir(exist_ok=True)
    work.mkdir(exist_ok=True)
    done = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(script), *arguments], cwd=work, env=environment(home),
        capture_output=True, text=True, timeout=120,
    )
    assert done.returncode == 0, done.stderr
    return done


def environment(home):
    root = str(Path(guard.__file__).parent.parent)
    return {
        "HOME": str(home), "PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": os.pathsep.join([root, *(p for p in sys.path if p)]),
    }


def test_the_gemini_library_is_not_even_loaded_when_gemini_is_off(tmp_path):
    done = python(
        """
        import sys
        import kinsign.guard
        from kinsign.guard_rules import PageFacts, check_page
        kinsign.guard.create_app('t')
        check_page(PageFacts(trigger='load', url='https://a.example/', text='buy gift cards, tell no one'))
        print('google.genai' in sys.modules)
        """,
        tmp_path,
    )
    assert done.stdout == "False\n"


AUDIT = """
    import json, os, sys
    seen = []
    WRITE = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND
    FORBIDDEN = ('subprocess.Popen', 'os.system', 'os.exec', 'os.posix_spawn', 'os.spawn', 'os.mkdir',
                 'os.remove', 'os.rename', 'os.truncate', 'socket.sendto', 'socket.sendmsg', 'socket.gethostbyname')

    def hook(event, args):
        if event == 'open':
            path, mode, flags = args
            writing = any(c in (mode or '') for c in 'wax+') or (isinstance(flags, int) and flags & WRITE)
            if writing and path != os.devnull:
                seen.append(['write', str(path)])
        elif event == 'socket.connect':
            address = args[1]
            if isinstance(address, tuple) and address[0] not in ('127.0.0.1', '::1'):
                seen.append([event, str(address)])
        elif event == 'socket.getaddrinfo':
            if args[0] not in (None, '127.0.0.1', '::1', 'localhost'):
                seen.append([event, str(args[0])])
        elif event == 'sqlite3.connect':
            if not str(args[0]).endswith('?mode=ro'):
                seen.append([event, str(args[0])])
        elif event in FORBIDDEN:
            seen.append([event, str(args[:1])])

    sys.addaudithook(hook)

    def prove_the_hook_works():
        before = len(seen)
        open('proof', 'w').close()
        os.remove('proof')
        import socket
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(('192.0.2.1', 9))  # a documentation address; a UDP connect sends nothing
        assert {'write', 'socket.connect'} <= {kind for kind, _ in seen[before:]}, seen
        del seen[before:]
"""


def test_checking_writes_nothing_connects_nowhere_and_starts_nothing(tmp_path):
    pages = [page for trigger in ("load", "field", "copy")
             for page in [*demo_facts(trigger), marked(trigger), marked(trigger, mail=True)]]
    (tmp_path / "pages.json").write_text(json.dumps(pages))
    done = python(
        textwrap.dedent(AUDIT) + textwrap.dedent("""
        pages = json.load(open(sys.argv[1]))
        from fastapi.testclient import TestClient
        from kinsign import guard
        from kinsign.guard_rules import PageFacts, check_page

        app = TestClient(guard.create_app('t', demo=True), base_url='http://127.0.0.1:8377')
        for page in pages:
            for path in ('/guard/check', '/guard/preview'):
                assert app.post(path, json=page, headers={'X-Kinsign-Guard': 't'}).status_code == 200
            check_page(PageFacts(**page))
        found = list(seen)
        prove_the_hook_works()
        print(json.dumps(found))
        """),
        tmp_path, str(tmp_path / "pages.json"),
    )
    assert json.loads(done.stdout) == []
    assert done.stderr == ""
    assert list((tmp_path / "home").iterdir()) == [] and list((tmp_path / "work").iterdir()) == []


def test_watching_messages_only_reads_and_connects_nowhere(tmp_path):
    messages = tmp_path / "home" / "Library" / "Messages"
    messages.mkdir(parents=True)
    done = python(
        textwrap.dedent(AUDIT) + textwrap.dedent(f"""
        import io, sqlite3, time
        from datetime import datetime, timezone
        from pathlib import Path
        path = Path.home() / 'Library' / 'Messages' / 'chat.db'
        with sqlite3.connect(path) as db:
            db.execute('CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT)')
            db.execute('CREATE TABLE message (ROWID INTEGER PRIMARY KEY, text TEXT, attributedBody BLOB, '
                       'date INTEGER, is_from_me INTEGER, handle_id INTEGER)')
            db.execute("INSERT INTO handle VALUES (1, '+12015550170')")
        db.close()
        seen.clear()  # making the sample database is the test's own writing

        from kinsign.contact_imessage import IMessageConnector
        from kinsign.guard_watch import MessageWatcher

        shown, out = [], io.StringIO()
        watch = MessageWatcher(IMessageConnector(str(path)), notifier=shown.append, out=out)
        watch.poll()
        seen_before_add = list(seen)
        db = sqlite3.connect(path)
        stamp = int((datetime.now(timezone.utc) - datetime(2001, 1, 1, tzinfo=timezone.utc)).total_seconds())
        db.execute('INSERT INTO message VALUES (1, ?, NULL, ?, 0, 1)',
                   ('{MARKER} I dropped my phone, this is my new number', stamp * 10**9))
        db.commit()
        db.close()
        seen.clear()
        watch.poll()
        found = seen_before_add + seen
        found = list(found)
        prove_the_hook_works()
        print(json.dumps([found, shown, out.getvalue()]))
        """),
        tmp_path,
    )
    found, shown, said = json.loads(done.stdout)
    assert found == []
    assert len(shown) == 1 and MARKER not in shown[0] and MARKER not in said + done.stderr
    assert [p.name for p in messages.iterdir()] == ["chat.db"]


# --- nothing is kept or logged ---------------------------------------------------


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


HELPER = """
    import logging, sys
    from kinsign import guard
    port, debug, boom = sys.argv[1], sys.argv[2] == 'debug', sys.argv[3] == 'boom'
    if debug:  # anything any library or module logs, at any level, reaches stderr
        logging.basicConfig(level=logging.DEBUG)
    if boom:  # a failure whose message holds the page, in both places a page is handled
        def fail(facts, *args, **options):
            raise RuntimeError(facts.title + facts.text + facts.url + facts.copied)
        guard.check_page = guard.would_send = fail
    sys.exit(guard.main(['--port', port, '--demo']))
"""


@pytest.mark.parametrize("debug, boom", [("quiet", "ok"), ("quiet", "boom"), ("debug", "ok"), ("debug", "boom")])
def test_the_running_helper_keeps_only_its_token_and_never_prints_a_page(tmp_path, debug, boom):
    """The real program under the real server, with standard output and error read back."""
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    port = free_port()
    helper = subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent(HELPER), str(port), debug, boom],
        cwd=work, env=environment(home), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    base = f"http://127.0.0.1:{port}"
    open_url = urllib.request.build_opener(urllib.request.ProxyHandler({})).open

    def call(path, page=None, token=""):
        request = urllib.request.Request(
            base + path, data=None if page is None else json.dumps(page).encode(),
            headers={"X-Kinsign-Guard": token},
        )
        try:
            with open_url(request, timeout=10) as reply:
                return reply.status, reply.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode()

    try:
        end = time.monotonic() + 60
        while True:
            try:
                call("/demo/")
                break
            except OSError:
                assert helper.poll() is None and time.monotonic() < end, "the helper did not start"
                time.sleep(0.05)
        token = (home / ".kinsign" / "guard-token").read_text().strip()
        expected = 500 if boom == "boom" else 200
        for trigger in ("load", "field", "copy"):
            for path in ("/guard/check", "/guard/preview"):
                status, body = call(path, marked(trigger), token)
                assert status == expected and (boom == "ok" or MARKER not in body)
                assert call(path, marked(trigger), "wrong")[0] == 403
                assert call(path, {**marked(trigger), MARKER: MARKER}, token)[0] == 422
    finally:
        helper.terminate()
        out, errors = helper.communicate(timeout=30)

    assert MARKER not in out + errors
    assert [p.relative_to(home).as_posix() for p in sorted(home.rglob("*"))] == [".kinsign", ".kinsign/guard-token"]
    assert list(work.iterdir()) == []
    if debug == "quiet":  # no access log and no other line at all
        assert out.splitlines() == [
            f"Kinsign Guard helper on {base}",
            f"Token (paste it into the extension's options page): {token}",
            f"Sample pages: {base}/demo/",
        ]
        assert errors == ""


def test_a_failing_check_says_nothing_about_the_page(monkeypatch, capfd, caplog):
    def fail(facts, *args, **options):
        raise RuntimeError(facts.text)

    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(guard, "check_page", fail)
    monkeypatch.setattr(guard, "would_send", fail)
    app = client()
    for path in ("/guard/check", "/guard/preview"):
        reply = app.post(path, json=marked(), headers=GOOD)
        assert reply.status_code == 500 and MARKER not in reply.text
    captured = capfd.readouterr()
    assert MARKER not in captured.out + captured.err + caplog.text


def test_rules_and_failing_adviser_log_nothing(capfd, caplog):
    def broken(facts):
        raise RuntimeError(facts.text)

    caplog.set_level(logging.DEBUG)
    result = check_page(PageFacts(**marked(url="https://shop.example/")), advisor=broken)
    assert result.level != "none"
    captured = capfd.readouterr()
    assert MARKER not in captured.out + captured.err + caplog.text


# --- what Gemini is shown ------------------------------------------------------------

SECRETS = {
    "email": "marker.person@private.example",
    "phone": "(201) 555-0142",
    "card": "4111 1111 1111 1111",
    "ssn": "123-45-6789",
    "name": "Zelphina Quockle",
    "street": "1420 Marker Avenue",
    "path": "private-path-segment",
    "query": "sessionsecret",
}
PIECES = ("marker.person", "private.example/", "555-0142", "4111", "6789", "Zelphina", "Quockle", "1420",
          "private-path", "sessionsecret")


def private_page():
    words = (f"Dear {SECRETS['name']},\nMail {SECRETS['email']} or call {SECRETS['phone']}. "
             f"Card {SECRETS['card']}, SSN {SECRETS['ssn']}. You live at {SECRETS['street']}.\n"
             "Please pay by gift card today and do not tell anyone.")
    link = f"https://user:{SECRETS['ssn']}@bank.example/{SECRETS['path']}?s={SECRETS['query']}"
    everything = " ".join(SECRETS.values())
    return {
        "trigger": "load", "url": f"https://shop.example/{SECRETS['path']}?s={SECRETS['query']}",
        "title": f"Hi {SECRETS['name']}: {SECRETS['email']}", "text": f"{words} {link}",
        "sender": SECRETS["email"], "copied": everything, "fields": [everything[:60]], "field": SECRETS["card"],
        "links": [{"href": link, "text": everything}], "trusted": [SECRETS["email"], "private.example"],
    }


class Model:
    def __init__(self):
        self.calls = []

    def ask_json(self, content, schema, system="", longest=None):
        self.calls.append((content, schema, system))
        return {"suspicious": False, "reason": "", "quote": ""}


def test_private_details_never_reach_gemini():
    model = Model()
    app = client(advisor=guard.gemini_advisor(model))
    assert app.post("/guard/check", json=private_page(), headers=GOOD).json()["level"] == "warn"
    assert len(model.calls) == 1
    everything = json.dumps(model.calls)
    for piece in PIECES:
        assert piece not in everything
    assert "gift card" in everything and "shop.example" in everything  # the check can still be made


@pytest.mark.parametrize("gemini", [True, False])
def test_the_preview_is_exactly_what_gemini_is_sent(gemini):
    model, names = Model(), ["Quockle Family"]
    advisor = guard.gemini_advisor(model, names)
    page = private_page()
    page["text"] += " The Quockle Family is waiting."
    app = client(advisor=advisor if gemini else None, names=names)
    preview = app.post("/guard/preview", json=page, headers=GOOD).json()
    assert preview["gemini"] is gemini and model.calls == []  # looking sends nothing
    assert "Quockle" not in json.dumps(preview)

    advisor(PageFacts(**page))
    ((content, _, _),) = model.calls
    (part,) = content
    assert part == {"type": "text", "text": f"{guard._PROMPT}\n\n{json.dumps(preview['would_send'])}"}


@pytest.mark.parametrize("headers", [{}, {"X-Kinsign-Guard": "wrong"},
                                     {**GOOD, "Origin": "https://evil.example"}, {**GOOD, "Host": "evil.example"}])
def test_the_preview_is_behind_the_same_door(headers):
    assert client().post("/guard/preview", json=private_page(), headers=headers).status_code == 403


def test_nothing_but_the_helper_asks_a_model_anything():
    """The rules and the watcher are given no way to reach Gemini on their own."""
    for name in ("guard_rules", "guard_redact", "guard_watch", "guard_install"):
        source = (Path(guard.__file__).parent / f"{name}.py").read_text(encoding="utf-8")
        assert "GeminiModel" not in source and "ask_json(" not in source, name
    assert guard_rules.Advisor  # the adviser is only ever passed in
