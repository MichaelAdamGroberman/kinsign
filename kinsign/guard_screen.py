"""Reads the words in the front window of a Mac and shows one notification when they look dangerous.

The words are read through macOS Accessibility. No screenshot is taken. Password boxes, fields
the person can type a line into, and any text area or editor that has the keyboard are not
read, and password managers are not read at all. The words are held for one check and dropped.
Nothing is written, logged or sent: only a hash of the last window and the names of the last
warnings stay in memory.

Limits worth knowing:
- Never run on a real Mac. The tests use stand-ins for macOS.
- Only words an app offers to Accessibility are seen: not pictures of words, video, most games,
  or apps that offer no text (some apps built on web technology offer none).
- The rules are English word and address patterns. A scam worded another way is missed, and an
  honest window can be flagged.
- A window that mentions scams several times is read as a report about them, unless it is a
  mail or chat app. A scam worded that way would get past.
- A draft in a web-based editor is left out only if the app marks it as editable. A text area
  that has lost the keyboard, such as a note you stopped typing in, is read.
- A real domain that holds a well-known name, and is not on the short list of genuine ones,
  is taken for a copy of it.
"""
from __future__ import annotations

import hashlib
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterable, TextIO

from .contacts import KnownContact
from .details import DetailKind, find_details
from .domains import host_of, lookalike_of, registrable_domain
from .guard_rules import (
    _DESCRIBES, _DESCRIBES_ENOUGH, _GENUINE, MAX_ADVICE, MAX_SIGNS, GuardResult, GuardSign,
    _advice, _page_of, _run_command, _sign, _support_scam, _word_signs,
)
from .guard_watch import Notifier, _one_line, notify
from .photo_check import _EMAIL, _ORDINARY_WORDS, IMITATED_DOMAINS

DEFAULT_SECONDS = 5.0
REPEAT_SECONDS = 600.0
MAX_CHARS = 20_000
MAX_NODES = 3_000
MAX_DEPTH = 40
MAX_SECONDS = 0.5
_MAX_HOSTS = 50
_STRETCH = 600  # two word signs must be this close: a window shows many unrelated things

# --- which apps ---------------------------------------------------------------

# Password managers and the system's own password screens. Matched on the start of the bundle id.
_PRIVATE_APPS = (
    "com.1password.", "com.agilebits.", "com.bitwarden.", "com.lastpass.", "com.dashlane.",
    "com.callpod.", "com.keepersecurity.", "com.apple.passwords", "com.apple.keychainaccess",
    "com.apple.loginwindow", "com.apple.securityagent",
)
# Where the helper's own notification can show (it is sent with osascript).
_OWN_APPS = ("com.apple.notificationcenterui", "com.apple.usernotificationcenter", "com.apple.scripteditor2")

_MAIL_BUNDLES = (
    "com.apple.mail", "com.apple.mobilesms", "com.apple.ichat", "com.microsoft.outlook",
    "net.whatsapp.whatsapp", "ru.keepcoder.telegram", "org.telegram.desktop",
    "org.whispersystems.signal-desktop", "com.tinyspeck.slackmacgap", "com.microsoft.teams",
    "com.microsoft.teams2", "com.hnc.discord", "com.facebook.archon",
)
_MAIL_NAMES = frozenset(
    "mail,messages,outlook,microsoft outlook,whatsapp,telegram,signal,slack,teams,microsoft teams,"
    "discord,messenger".split(",")
)
# Code and terminals are full of dotted names that are not addresses.
_CODE_NAMES = frozenset(
    "terminal,iterm2,warp,code,visual studio code,cursor,xcode,pycharm,intellij idea,webstorm,"
    "android studio,sublime text,zed".split(",")
)


def skipped(bundle_id: str, covered: Iterable[str] = ()) -> bool:
    """True for a window that is not to be read. An app that does not say what it is is not read."""
    bundle = bundle_id.lower()
    return (
        not bundle
        or bundle.startswith(_PRIVATE_APPS)
        or bundle in _OWN_APPS
        or bundle in {value.lower() for value in covered}
    )


def is_mailish(bundle_id: str, app_name: str) -> bool:
    return bundle_id.lower() in _MAIL_BUNDLES or app_name.strip().lower() in _MAIL_NAMES


# --- the rules ----------------------------------------------------------------

# Endings under which a bare name in running text is read as a web address. "google.cloud" in
# code and "report.pdf" are not.
_ENDINGS = frozenset(
    "com net org info biz co us uk io app online site shop store support help live top xyz click "
    "link ru cn tk secure example".split()
)
_PUBLIC_MAIL = frozenset(
    "gmail.com googlemail.com yahoo.com hotmail.com outlook.com live.com msn.com aol.com icloud.com "
    "me.com mac.com comcast.net verizon.net att.net proton.me protonmail.com gmx.com".split()
)

# The words a notification may use. Fixed, so that nothing from the screen can be in one.
_REASONS = {
    "support_scam": "It looks like a fake virus warning. Do not call the number shown.",
    "run_command": "It asks you to paste and run a command. Do not do it.",
    "lookalike": "An address there looks like a copy of a real one.",
    "gift_card": "It asks for payment by gift card.",
    "wire": "It asks for money by wire or money order.",
    "crypto": "It asks for payment in cryptocurrency.",
    "payment_app": "It asks for money through a payment app.",
    "secrecy": "It tells you not to check with anyone.",
    "private_details": "It asks for a password, code or card number.",
}
_HEADLINES = {
    "support_scam": "This looks like a fake virus warning. Do not call the number.",
    "run_command": "Something on the screen is telling you to run a command. Do not do it.",
    "lookalike": "An address on the screen looks like a copy of a real one.",
}
_HEADLINE = "There are signs of a scam on the screen."


def _written_addresses(text: str) -> list[tuple[str, str]]:
    """(host, as written) for each web and email address in the words."""
    found: dict[str, str] = {}
    for match in _EMAIL.finditer(text):
        found.setdefault(match[1].lower(), match.group())
    for detail in find_details(text):
        if detail.kind is not DetailKind.LINK:
            continue
        written = detail.value
        marked = written.lower().startswith(("http://", "https://", "www."))
        host = host_of(written if "://" in written else f"https://{written}")
        if host and (marked or host.rpartition(".")[2] in _ENDINGS):
            found.setdefault(host, written)
    return list(found.items())[:_MAX_HOSTS]


def _lookalike(text: str, contacts: Iterable[KnownContact]) -> GuardSign | None:
    own = {registrable_domain(email.rpartition("@")[2].lower()) for c in contacts for email in c.emails}
    own.discard("")
    # Real addresses, and the domains the person's contacts write from, are never copies.
    vouched = own | _GENUINE | set(IMITATED_DOMAINS)
    # A look-alike of a free mail provider's name is too often another honest provider.
    known = sorted({*IMITATED_DOMAINS, *(own - _PUBLIC_MAIL)})
    for host, written in _written_addresses(text):
        if registrable_domain(host) in vouched:
            continue
        imitates = lookalike_of(_ORDINARY_WORDS.sub("x", host), known)
        if imitates:
            return _sign("lookalike", written, True, f"This address looks like {imitates} but is not")
    return None


def _close_signs(text: str) -> dict[str, GuardSign]:
    """A serious word sign with another beside it, in the same stretch of lines."""
    lines = text.split("\n")
    start = 0
    while start < len(lines):
        end, size, half = start, 0, 0
        while end < len(lines) and size < _STRETCH:
            size += len(lines[end]) + 1
            end += 1
            if not half and size >= _STRETCH // 2:
                half = end
        words = _word_signs(_page_of("\n".join(lines[start:end]), False), False)
        if len(words) >= 2 and any(sign.serious for sign in words.values()):
            return words
        if end >= len(lines):
            break
        start = half or end  # stretches overlap, so a pair is not cut apart
    return {}


def check_screen(
    text: str, app_name: str = "", mailish: bool = False, contacts: Iterable[KnownContact] = (),
) -> GuardResult:
    """Judge the words of one window: "stop" or "none", nothing in between.

    A screen holds far more than a web page, so only strong signs count. "none" does not mean
    the window is safe. Pure: nothing is kept, written or sent.
    """
    text = text[:MAX_CHARS].encode("utf-8", "replace").decode("utf-8")
    page = _page_of(text, False)
    reporting = not mailish and len(_DESCRIBES.findall(page.text)) >= _DESCRIBES_ENOUGH

    signs: list[GuardSign] = []
    if not reporting:
        signs = [s for s in (_support_scam(page), _run_command(page)) if s]
        if app_name.strip().lower() not in _CODE_NAMES:
            copy = _lookalike(page.text, tuple(contacts))
            if copy:
                signs.append(copy)
    if mailish:
        words = _word_signs(page, False)
        if len(words) >= 2 and any(sign.serious for sign in words.values()):
            signs.extend(_close_signs(text).values())

    if not signs:
        return GuardResult(level="none")
    signs = sorted(signs, key=lambda s: not s.serious)[:MAX_SIGNS]
    codes = {s.code for s in signs}
    return GuardResult(
        level="stop",
        headline=next((_HEADLINES[code] for code in _HEADLINES if code in codes), _HEADLINE),
        signs=signs,
        advice=_advice(codes, "stop", "load", mailish)[:MAX_ADVICE],
    )


# --- which parts of a window are read ------------------------------------------

_SECURE = "AXSecureTextField"
# One-line inputs, whether or not they have the keyboard: nothing in them is read.
_INPUTS = frozenset({"AXTextField", "AXComboBox"})
_TEXT_ROLES = frozenset({"AXStaticText", "AXTextArea", "AXLink", "AXCell", "AXWebArea", "AXHeading"})
_TEXT_ATTRIBUTES = ("AXValue", "AXTitle", "AXDescription")

# (element, attribute name) -> its value, or None
Get = Callable[[Any, str], Any]


def may_read(node: dict[str, Any]) -> bool:
    """Whether a part of a window, and everything inside it, may be read.

    `node` holds "role", "subrole", "focused" (True, False or None for unknown), "settable"
    (its value can be changed) and "in_editor" (it is inside editable web content).
    What cannot be told is not read.
    """
    role = node.get("role")
    if not isinstance(role, str) or not role:
        return False
    if _SECURE in (role, node.get("subrole")) or role in _INPUTS:
        return False
    if node.get("in_editor"):
        return False
    focused = node.get("focused")
    if role == "AXTextArea":
        return focused is False  # a text area with the keyboard is where the person types
    return not (focused and node.get("settable"))


def collect(
    root: Any, get: Get, settable: Callable[[Any], bool], focused: Any = None,
    clock: Callable[[], float] = time.monotonic,
) -> str:
    """The readable words under `root`, one piece to a line, within the caps.

    Only the role and the flags of a part are asked for until `may_read` has passed it.
    """
    deadline = clock() + MAX_SECONDS
    pieces: list[str] = []
    size = nodes = 0
    waiting = [(root, 0)]
    while waiting and nodes < MAX_NODES and size < MAX_CHARS and clock() < deadline:
        element, depth = waiting.pop()
        nodes += 1
        has_focus = get(element, "AXFocused")
        if focused is not None and element == focused:
            has_focus = True
        node = {
            "role": get(element, "AXRole"),
            "subrole": get(element, "AXSubrole"),
            "focused": None if has_focus is None else bool(has_focus),
            "in_editor": get(element, "AXEditableAncestor") is not None,
        }
        node["settable"] = bool(node["focused"]) and settable(element)
        if not may_read(node):
            continue
        if node["role"] in _TEXT_ROLES:
            seen: list[str] = []
            for name in _TEXT_ATTRIBUTES:
                value = get(element, name)
                if isinstance(value, str) and value.strip() and value not in seen:
                    seen.append(value)
                    pieces.append(value[:MAX_CHARS - size])
                    size += len(pieces[-1]) + 1
                    if size >= MAX_CHARS:
                        break
        if depth < MAX_DEPTH:
            children = get(element, "AXChildren")
            if children:
                waiting.extend((child, depth + 1) for child in reversed(list(children)[:MAX_NODES]))
    return "\n".join(pieces)[:MAX_CHARS]


# --- the real reader -----------------------------------------------------------


@dataclass(frozen=True)
class Window:
    app_name: str
    bundle_id: str
    title: str = ""
    text: str = ""


class ScreenReaderError(Exception):
    """The screen cannot be read. The message is fixed text and safe to show."""


class AccessibilityReader:
    """The front window of a Mac, through Accessibility. It only reads and never acts.

    Needs the `mac` extra (pyobjc). Not tried on a real Mac.
    """

    def __init__(self) -> None:
        self._modules: tuple[Any, Any, Any] | None = None

    def _load(self) -> tuple[Any, Any, Any]:
        if self._modules is None:
            if sys.platform != "darwin":
                raise ScreenReaderError("Reading the screen works only on a Mac")
            try:
                import AppKit
                import ApplicationServices
                import objc
            except ImportError:
                raise ScreenReaderError('Reading the screen needs pyobjc. Run: pip install -e ".[mac]"') from None
            self._modules = (AppKit, ApplicationServices, objc)
        return self._modules

    def read(self, wanted: Callable[[str], bool]) -> Window | None:
        """The front window, or None if there is none.

        `wanted(bundle_id)` is asked first. For an app it refuses, no window, title or word is read.
        """
        appkit, services, objc = self._load()
        with objc.autorelease_pool():
            if not services.AXIsProcessTrusted():
                raise ScreenReaderError(
                    "Accessibility is not allowed. Allow this program in System Settings > "
                    "Privacy & Security > Accessibility"
                )

            def get(element: Any, name: str) -> Any:
                error, value = services.AXUIElementCopyAttributeValue(element, name, None)
                return value if error == 0 else None

            def settable(element: Any) -> bool:
                error, answer = services.AXUIElementIsAttributeSettable(element, "AXValue", None)
                return bool(answer) if error == 0 else True

            pid = self._front_pid(appkit, services, get)
            running = None if pid is None else (
                appkit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
            )
            if running is None:
                return None
            name = str(running.localizedName() or "")
            bundle = str(running.bundleIdentifier() or "")
            if not wanted(bundle):
                return Window(name, bundle)
            app = services.AXUIElementCreateApplication(pid)
            services.AXUIElementSetMessagingTimeout(app, 0.25)  # a hung app must not hold the check
            window = get(app, "AXFocusedWindow")
            if window is None:
                return None
            # The window's title is not asked for: a draft's title is the subject being typed.
            return Window(name, bundle, "", collect(window, get, settable, get(app, "AXFocusedUIElement")))

    @staticmethod
    def _front_pid(appkit: Any, services: Any, get: Get) -> int | None:
        """The process in front.

        Accessibility is asked first. NSWorkspace only catches up when the main run loop turns,
        which a background helper's does not, so it is the second choice.
        """
        front = get(services.AXUIElementCreateSystemWide(), "AXFocusedApplication")
        if front is not None:
            error, pid = services.AXUIElementGetPid(front, None)
            if error == 0:
                return pid
        running = appkit.NSWorkspace.sharedWorkspace().frontmostApplication()
        return None if running is None else running.processIdentifier()


# --- the watcher ---------------------------------------------------------------


class ScreenWatcher:
    """Looks at the front window every few seconds and warns once about a dangerous one."""

    def __init__(
        self, reader: Any = None, notifier: Notifier = notify, every: float = DEFAULT_SECONDS,
        out: TextIO = sys.stdout, covered: Callable[[], Iterable[str]] = tuple,
        contacts: Iterable[KnownContact] = (), clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._reader = reader or AccessibilityReader()
        self._notifier = notifier
        self._every = every
        self._out = out
        self._covered = covered
        self._contacts = tuple(contacts)
        self._clock = clock
        self._last = b""  # a hash of the last window checked, never its words
        self._warned: dict[tuple[str, tuple[str, ...]], float] = {}
        self._readable = False
        self._said: set[str] = set()
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def watching(self) -> bool:
        """True while the thread runs and its last read worked."""
        return self._readable and self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="kinsign-screen", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stopping.set()
        if self._thread is not None:
            self._thread.join(15)

    def _loop(self) -> None:
        while not self._stopping.is_set():
            self.poll()
            self._stopping.wait(self._every)

    def _say_once(self, line: str) -> None:
        if line in self._said:
            return
        self._said.add(line)
        try:
            self._out.write(line + "\n")
            self._out.flush()
        except (OSError, ValueError):
            pass

    def poll(self) -> int:
        """One look. Gives back the number of notifications shown. Never raises."""
        try:
            return self._look()
        except ScreenReaderError as error:
            self._readable = False
            self._say_once(f"Screen: {error}")
        except Exception:  # its text could quote the screen, so it is not shown
            self._readable = False
            self._say_once("Screen: the check failed")
        return 0

    def _look(self) -> int:
        covered = tuple(self._covered())
        window = self._reader.read(lambda bundle: not skipped(bundle, covered))
        self._readable = True
        if window is None or skipped(window.bundle_id, covered):
            return 0
        text = f"{window.title}\n{window.text[:MAX_CHARS]}"
        mark = hashlib.sha256(f"{window.bundle_id}\n{text}".encode("utf-8", "replace")).digest()
        if mark == self._last:
            return 0
        result = check_screen(
            text, window.app_name, is_mailish(window.bundle_id, window.app_name), self._contacts
        )
        if result.level != "stop":
            self._last = mark
            return 0

        now = self._clock()
        self._warned = {key: when for key, when in self._warned.items() if now - when < REPEAT_SECONDS}
        key = (window.bundle_id, tuple(sorted({sign.code for sign in result.signs})))
        if key in self._warned:
            self._last = mark
            return 0
        app = _one_line(window.app_name, 60) or "an app"
        reason = next((_REASONS[s.code] for s in result.signs if s.code in _REASONS), _HEADLINE)
        try:
            self._notifier(f"Check what is open in {app}. {reason}")
        except Exception:  # the same window is tried again next time
            self._say_once("Screen: a notification could not be shown")
            return 0
        self._last = mark
        self._warned[key] = now
        return 1
