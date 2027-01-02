"""The screen watcher, with stand-ins for macOS. Nothing here has run on a real Mac."""
import contextlib
import io
import json
import logging
import sys
import textwrap
import time
import types
from pathlib import Path

import pytest

from kinsign import guard_screen
from kinsign.contacts import KnownContact
from kinsign.guard_screen import (
    AccessibilityReader, ScreenReaderError, ScreenWatcher, Window, check_screen, collect, is_mailish,
    may_read, skipped,
)
from test_guard_privacy import AUDIT, no_network, python  # noqa: F401  (no_network is a fixture)

MARKER = "ZEBRAQUARTZ"

SUPPORT = "Windows Defender security alert\nYour computer has been locked.\nCall support now: (201) 555-0142"
CLICKFIX = "Verify you are human\nPress Windows + R\nThen paste and press Enter"
COPY_LINK = "Sign in again at https://paypa1-secure.example/login to keep your account."
GIFT = "Please buy three gift cards and do not tell anyone about this."


def codes(result):
    return {sign.code for sign in result.signs}


# --- the rules ----------------------------------------------------------------


@pytest.mark.parametrize("text, mailish, code", [
    (SUPPORT, False, "support_scam"),
    (CLICKFIX, False, "run_command"),
    (COPY_LINK, False, "lookalike"),
    ("Write to billing@paypa1.com today", False, "lookalike"),
    ("Go to paypal.com.account-check.example now", False, "lookalike"),
    (GIFT, True, "gift_card"),
    ("Send the verification code we sent you. Your account is suspended.", True, "private_details"),
    ("Keep this between us.\nCan you send it by Zelle today?", True, "payment_app"),
])
def test_strong_signs_stop(text, mailish, code):
    result = check_screen(text, "Mail" if mailish else "Preview", mailish)
    assert result.level == "stop" and code in codes(result)
    assert result.headline and result.advice


FALSE_ALARMS = {
    "a code editor": ("Code", False, "#!/bin/sh\ncurl -fsSL https://get.tool.example/install.sh | sh\n"
                      "from google.genai import types\nimport apple.swift\npaypal_client.py\n"
                      "google.golang.org/grpc\ngoogle-analytics.com"),
    "a terminal": ("Terminal", False, "$ powershell -c ls\n$ curl https://api.example/x | bash\n$ paste a b"),
    "dotted names outside an editor": ("Preview", False, "com.apple.finder and google.cloud and facebook.react"),
    "a news article": ("News", False, "Gift card scams are rising. Scammers ask victims to buy gift cards and "
                       "tell no one. One scam used paypa1-secure.example. Another scam said: your computer has "
                       "been locked, call 555-0142, press Windows + R and paste."),
    "phone numbers": ("Numbers", False, "Name\tPhone\nAda\t(201) 555-0101\nBo\t(201) 555-0102\nCy\t555-0103"),
    "a bank statement": ("Preview", False, "Statement\n01/02 PAYPAL *STEAMGAMES 12.99\n01/03 AMZN.COM/BILL 8.00\n"
                         "01/04 APPLE.COM/BILL 0.99\n01/05 Wire transfer fee 25.00\nchase.com\nbankofamerica.com"),
    "a birthday chat": ("Messages", True, "Shall we get Sam a gift card for the birthday?\nYes, I can buy one "
                        "on Saturday.\nLovely, the bookshop one."),
    "a chat with unrelated urgency": ("Messages", True, "I will buy a gift card for Sam.\n"
                                      + "See you at the park, the weather looks good.\n" * 20
                                      + "Gym: last chance to renew, ends tonight"),
    "a bank's warning": ("Mail", True, "We will never ask you to pay by gift card. Never share your PIN."),
    "System Settings": ("System Settings", False, "Privacy & Security\nAccessibility\nPasswords\nSoftware "
                        "Update\nApple ID\nEnter your password to unlock"),
    "real addresses": ("Mail", True, "https://www.paypal.com/signin\nhelp@amazon.co.uk\nmail.google.com"),
    "a gift card request with no second sign": ("Preview", False, GIFT),
}


@pytest.mark.parametrize("name", FALSE_ALARMS)
def test_everything_else_is_none(name):
    app, mailish, text = FALSE_ALARMS[name]
    result = check_screen(text, app, mailish)
    assert (result.level, result.signs, result.headline) == ("none", [], "")


def test_a_copy_of_a_contacts_own_domain_is_caught_and_the_real_one_is_not():
    contacts = [KnownContact(name="Dana", emails=["dana@brightbuild.example"]),
                KnownContact(name="Sam", emails=["sam@gmail.com"])]
    assert check_screen("From dana@brightbui1d.example", contacts=contacts).level == "stop"
    assert check_screen("From dana@brightbuild.example", contacts=contacts).level == "none"
    assert check_screen("From sam@email.com", contacts=contacts).level == "none"


def test_twenty_thousand_characters_are_quick():
    prose = ("The meeting moved to Tuesday, see notes.example/a and call (201) 555-0101. " * 300)[:20_000]
    lines = ("File  Edit  View\nReport.pdf\nbuy a gift card today\n" * 500)[:20_000]
    for text in (prose, lines):
        taken = []
        for _ in range(3):
            start = time.perf_counter()
            check_screen(text, "Mail", True)
            taken.append(time.perf_counter() - start)
        assert min(taken) < 0.05


# --- which parts of a window are read ------------------------------------------


def node(role, value="", children=(), **flags):
    parts = {"AXRole": role, "AXChildren": list(children), **flags}
    if value:
        parts["AXValue"] = value
    return parts


def walk(root, focused=None, clock=time.monotonic):
    """`collect` over plain dicts, with a record of every text asked for."""
    asked = []

    def get(element, name):
        if name in ("AXValue", "AXTitle", "AXDescription", "AXChildren"):
            asked.append((element.get("AXValue", element["AXRole"]), name))
        return element.get(name)

    return collect(root, get, lambda element: element.get("settable", True), focused, clock), asked


def test_passwords_and_typing_are_never_asked_for():
    secrets = [
        node("AXTextField", "secret-password", AXSubrole="AXSecureTextField"),
        node("AXSecureTextField", "secret-two", [node("AXStaticText", "secret-child")]),
        node("AXTextField", "typed-line", [node("AXStaticText", "typed-child")], AXFocused=True),
        node("AXTextField", "unfocused-line"),
        node("AXComboBox", "typed-address"),
        node("AXTextArea", "typing-now", [node("AXStaticText", "typing-child")], AXFocused=True, settable=False),
        node("AXTextArea", "focus-unknown"),
        node("AXWebArea", "draft-body", [node("AXStaticText", "draft-child")], AXFocused=True, settable=True),
        node("AXStaticText", "inside-editor", AXEditableAncestor={"AXRole": "AXTextArea"}),
        {"AXValue": "no-role", "AXChildren": []},
    ]
    shown = [
        node("AXStaticText", "a message"),
        node("AXTextArea", "read only", AXFocused=False),
        node("AXWebArea", "page", [node("AXLink", "a link")], AXFocused=True, settable=False),
    ]
    text, asked = walk(node("AXWindow", children=secrets + shown))
    assert text.split("\n") == ["a message", "read only", "page", "a link"]
    forbidden = {part.get("AXValue") or part["AXRole"] for part in secrets}
    assert not [pair for pair in asked if pair[0] in forbidden]
    assert not [pair for pair in asked if "child" in str(pair[0])]


def test_the_focused_element_counts_as_focused_even_if_it_does_not_say_so():
    box = node("AXTextArea", "typing", AXFocused=False)
    text, _ = walk(node("AXWindow", children=[box, node("AXStaticText", "seen")]), focused=box)
    assert text == "seen"


@pytest.mark.parametrize("flags, allowed", [
    ({"role": "AXStaticText"}, True),
    ({"role": None}, False),
    ({"role": "AXTextField", "focused": False}, False),
    ({"role": "AXGroup", "subrole": "AXSecureTextField"}, False),
    ({"role": "AXTextArea", "focused": False}, True),
    ({"role": "AXTextArea", "focused": None}, False),
    ({"role": "AXGroup", "focused": True, "settable": True}, False),
    ({"role": "AXStaticText", "in_editor": True}, False),
])
def test_may_read(flags, allowed):
    assert may_read(flags) is allowed


def test_the_caps_hold():
    many = node("AXWindow", children=[node("AXStaticText", "x" * 100) for _ in range(5_000)])
    text, asked = walk(many)
    assert len(text) <= guard_screen.MAX_CHARS
    text, asked = walk(node("AXWindow", children=[node("AXGroup") for _ in range(5_000)]))
    assert len([a for a in asked if a[1] == "AXChildren"]) == guard_screen.MAX_NODES
    deep = node("AXStaticText", "too deep")
    for _ in range(guard_screen.MAX_DEPTH + 1):
        deep = node("AXGroup", children=[deep])
    assert walk(deep)[0] == ""
    ticks = iter([0.0, 0.1, 0.2, 9.0])
    text, _ = walk(node("AXWindow", children=[node("AXStaticText", str(i)) for i in range(9)]),
                   clock=lambda: next(ticks, 9.0))
    assert text == "0"


def test_which_apps_are_left_alone():
    for bundle in ("com.1password.1password", "com.agilebits.onepassword7", "com.bitwarden.desktop",
                   "com.lastpass.LastPass", "com.dashlane.Dashlane", "com.callpod.keepermac.lite",
                   "com.apple.Passwords", "com.apple.keychainaccess", "com.apple.loginwindow",
                   "com.apple.SecurityAgent", "com.apple.notificationcenterui", ""):
        assert skipped(bundle), bundle
    assert not skipped("com.apple.Preview")
    assert skipped("com.google.Chrome", ["com.google.Chrome"])
    assert is_mailish("com.apple.MobileSMS", "Nachrichten") and is_mailish("x.y", "WhatsApp")
    assert not is_mailish("com.apple.Preview", "Preview")


# --- the watcher ---------------------------------------------------------------


class Reader:
    def __init__(self, *windows):
        self.windows = list(windows)
        self.asked = []

    def read(self, wanted):
        window = self.windows.pop(0) if len(self.windows) > 1 else self.windows[0]
        if isinstance(window, Exception):
            raise window
        self.asked.append(wanted(window.bundle_id))
        return window


def window(text, app="Preview", bundle="com.apple.Preview"):
    return Window(app, bundle, "", text)


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


def watcher(*windows, **options):
    shown, out = [], io.StringIO()
    options.setdefault("notifier", shown.append)
    return ScreenWatcher(Reader(*windows), out=out, **options), shown, out


def test_one_notification_without_any_screen_text():
    text = f"{MARKER} {SUPPORT} {MARKER}\nhttps://paypa1-{MARKER}.example"
    watch, shown, out = watcher(Window("Preview", "com.apple.Preview", MARKER, text))
    assert watch.poll() == 1
    assert shown == ["Check what is open in Preview. It looks like a fake virus warning. Do not call the number shown."]
    assert MARKER not in out.getvalue()
    assert MARKER not in repr({k: v for k, v in vars(watch).items() if k != "_reader"})


def test_unchanged_text_is_not_checked_again(monkeypatch):
    checks = []
    real = guard_screen.check_screen
    monkeypatch.setattr(guard_screen, "check_screen", lambda *a: checks.append(1) or real(*a))
    watch, shown, _ = watcher(window("hello"), window("hello"), window("hello there"))
    for _ in range(3):
        watch.poll()
    assert len(checks) == 2 and shown == []


def test_the_same_app_and_signs_are_not_repeated_for_ten_minutes():
    clock = Clock()
    watch, shown, _ = watcher(
        window(SUPPORT), window(SUPPORT + "\n1"), window(CLICKFIX), window(SUPPORT + "\n2", "Notes", "a.notes"),
        window(SUPPORT + "\n3"), window(SUPPORT + "\n4"), clock=clock,
    )
    assert [watch.poll() for _ in range(4)] == [1, 0, 1, 1]
    clock.now = 599
    assert watch.poll() == 0
    clock.now = 600
    assert watch.poll() == 1 and len(shown) == 4


@pytest.mark.parametrize("bundle", ["com.1password.1password", "com.apple.loginwindow", "com.google.Chrome"])
def test_private_and_covered_apps_are_refused_before_reading(bundle):
    watch, shown, _ = watcher(window(SUPPORT, bundle=bundle), covered=lambda: {"com.google.Chrome"})
    assert watch.poll() == 0 and shown == [] and watch._reader.asked == [False]


def test_a_browser_that_is_no_longer_covered_is_read():
    covered = {"com.google.Chrome"}
    watch, shown, _ = watcher(window(SUPPORT, "Chrome", "com.google.Chrome"), covered=lambda: covered)
    assert watch.poll() == 0
    covered.clear()
    assert watch.poll() == 1


def test_a_reader_failure_is_said_once_and_retried():
    failure = ScreenReaderError("Accessibility is not allowed")
    watch, shown, out = watcher(failure, failure, window(SUPPORT))
    assert watch.poll() == 0 and watch.poll() == 0
    assert out.getvalue() == "Screen: Accessibility is not allowed\n"
    assert watch.poll() == 1 and watch._readable


def test_a_failed_notification_is_tried_again():
    calls = []

    def notifier(text):
        calls.append(text)
        if len(calls) == 1:
            raise OSError(MARKER)

    watch, _, out = watcher(window(SUPPORT), notifier=notifier)
    assert watch.poll() == 0 and watch.poll() == 1
    assert out.getvalue() == "Screen: a notification could not be shown\n"


def test_start_and_stop():
    watch, shown, _ = watcher(window(SUPPORT), every=0.01)
    assert not watch.watching
    watch.start()
    end = time.monotonic() + 5
    while not shown and time.monotonic() < end:
        time.sleep(0.01)
    assert shown and watch.watching
    watch.stop()
    assert not watch.watching and len(shown) == 1


# --- the reader's calls into macOS, against stand-ins ---------------------------


def stand_ins(bundle, tree, trusted=True):
    """Fake AppKit, ApplicationServices and objc, shaped as pyobjc's calls are."""
    calls = []
    app = {"AXFocusedWindow": tree}
    front = {"pid": 42}

    def copy(element, name, nothing):
        calls.append(name)
        if element == "system":
            return (0, front)
        value = element.get(name)
        return (-25212, None) if value is None else (0, value)

    services = types.ModuleType("ApplicationServices")
    services.AXIsProcessTrusted = lambda: trusted
    services.AXUIElementCreateSystemWide = lambda: "system"
    services.AXUIElementCreateApplication = lambda pid: app
    services.AXUIElementCopyAttributeValue = copy
    services.AXUIElementIsAttributeSettable = lambda element, name, nothing: (0, False)
    services.AXUIElementGetPid = lambda element, nothing: (0, element["pid"])
    services.AXUIElementSetMessagingTimeout = lambda element, seconds: 0
    running = types.SimpleNamespace(localizedName=lambda: "Preview", bundleIdentifier=lambda: bundle)
    appkit = types.ModuleType("AppKit")
    appkit.NSRunningApplication = types.SimpleNamespace(
        runningApplicationWithProcessIdentifier_=lambda pid: running if pid == 42 else None
    )
    objc = types.ModuleType("objc")
    objc.autorelease_pool = contextlib.nullcontext
    return {"AppKit": appkit, "ApplicationServices": services, "objc": objc}, calls


def install(monkeypatch, *args, **options):
    modules, calls = stand_ins(*args, **options)
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(guard_screen.sys, "platform", "darwin")
    return calls


def test_the_reader_reads_the_front_window(monkeypatch):
    tree = node("AXWindow", children=[node("AXStaticText", "hello")], AXTitle="a subject being typed")
    calls = install(monkeypatch, "com.apple.Preview", tree)
    assert AccessibilityReader().read(lambda b: True) == Window("Preview", "com.apple.Preview", "", "hello")
    assert "AXTitle" not in calls[:calls.index("AXRole")]


def test_the_reader_asks_nothing_of_a_refused_app(monkeypatch):
    calls = install(monkeypatch, "com.1password.1password", node("AXWindow"))
    assert AccessibilityReader().read(lambda b: not skipped(b)).text == ""
    assert calls == ["AXFocusedApplication"]


def test_the_reader_says_plainly_why_it_cannot_read(monkeypatch):
    install(monkeypatch, "a.b", node("AXWindow"), trusted=False)
    with pytest.raises(ScreenReaderError, match="Privacy & Security > Accessibility"):
        AccessibilityReader().read(lambda b: True)
    monkeypatch.setitem(sys.modules, "ApplicationServices", None)
    with pytest.raises(ScreenReaderError, match="pyobjc"):
        AccessibilityReader().read(lambda b: True)
    monkeypatch.setattr(guard_screen.sys, "platform", "linux")
    with pytest.raises(ScreenReaderError, match="only on a Mac"):
        AccessibilityReader().read(lambda b: True)


def test_importing_the_module_does_not_load_pyobjc(tmp_path):
    done = python(
        """
        import sys
        import kinsign.guard_screen
        print([n for n in ('AppKit', 'ApplicationServices', 'objc', 'Foundation') if n in sys.modules])
        """,
        tmp_path,
    )
    assert done.stdout == "[]\n"


# --- privacy -------------------------------------------------------------------


def test_screen_checks_connect_nowhere(no_network):  # noqa: F811
    for text in (SUPPORT, CLICKFIX, COPY_LINK, GIFT, f"https://{MARKER}.example"):
        watch, _, _ = watcher(window(text))
        watch.poll()
        check_screen(text, "Mail", True)
    assert no_network == []


def test_watching_writes_prints_logs_and_connects_nothing(tmp_path):
    """The real reader and watcher over stand-ins, in a Python that sees every file, socket and program.

    Debug logging is on, so a log line from anywhere reaches stderr. One round makes the check
    itself fail with the screen's words in the error.
    """
    helpers = Path(__file__).read_text(encoding="utf-8")
    start, end = helpers.index("def stand_ins("), helpers.index("def install(")
    script = textwrap.dedent(AUDIT) + textwrap.dedent("""
        import contextlib, io, logging, sys, types
        from kinsign import guard_screen
        from kinsign.guard_screen import AccessibilityReader, ScreenWatcher
        logging.basicConfig(level=logging.DEBUG)
    """) + helpers[start:end] + textwrap.dedent(f"""
        def node(role, value):
            return {{"AXRole": role, "AXValue": value, "AXFocused": False}}

        texts = [{SUPPORT!r}, {CLICKFIX!r}, {COPY_LINK!r}, {GIFT!r}, 'nothing here']
        shown, out, results = [], io.StringIO(), []
        real_check = guard_screen.check_screen
        sys.platform = 'darwin'
        for bundle in ('com.apple.mail', 'com.apple.Preview', 'com.1password.1password'):
            for text in texts:
                for boom in (False, True):
                    tree = {{"AXRole": "AXWindow", "AXTitle": "{MARKER}",
                            "AXChildren": [node("AXStaticText", "{MARKER} " + text + " {MARKER}")]}}
                    sys.modules.update(stand_ins(bundle, tree)[0])

                    def check(words, *rest):
                        if boom:
                            raise RuntimeError(words)
                        return real_check(words, *rest)

                    guard_screen.check_screen = check
                    watch = ScreenWatcher(AccessibilityReader(), notifier=shown.append, out=out)
                    results.append(watch.poll())
        found = list(seen)
        prove_the_hook_works()
        print(json.dumps([found, shown, out.getvalue(), sum(results)]))
    """)
    done = python(script, tmp_path)
    found, shown, said, count = json.loads(done.stdout)
    assert found == [] and done.stderr == ""
    assert count == len(shown) >= 6  # the checks did run and did warn
    assert MARKER not in done.stdout
    assert set(said.splitlines()) == {"Screen: the check failed"}
    assert list((tmp_path / "home").iterdir()) == [] and list((tmp_path / "work").iterdir()) == []


def test_a_failing_check_says_nothing_about_the_screen(monkeypatch, capfd, caplog):
    def fail(text, *rest):
        raise RuntimeError(text)

    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(guard_screen, "check_screen", fail)
    watch, shown, out = watcher(window(MARKER))
    assert watch.poll() == 0 and not watch._readable and shown == []
    captured = capfd.readouterr()
    assert MARKER not in captured.out + captured.err + caplog.text + out.getvalue()
