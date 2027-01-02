"""Rules for Kinsign Guard: what a page is doing, and whether to step in.

Code decides the level. An optional adviser (Gemini) is asked only in a few cases, and it can
raise a level by one step or leave it. It can never lower one.

Pure: no network and no disk here. The adviser is passed in.

Limits worth knowing:
- These are word and address patterns in English. A scam worded another way is missed, and an
  honest page can be flagged.
- A page that talks about scams several times is read as reporting them, so most word rules are
  set aside on it. A scam page written that way would get past them.
- Over-long input is cut to size, not refused, so a very long page is still checked.
- "none" means no common signs were found. It does not mean the page is safe.
- An ordinary 20,000-character page takes a few tens of milliseconds at most. Text built to
  repeat a rule's words thousands of times can take about 100.
"""
from __future__ import annotations

import ipaddress
import re
import threading
from typing import Any, Callable, Iterable, Literal, Mapping

from pydantic import Field, field_validator

from .details import DetailKind, find_details
from .domains import canonical_url, host_of, is_punycode, lookalike_of, registrable_domain
from .photo_check import (
    GENUINE_MAIL_DOMAINS, IMITATED_DOMAINS, SHORTENERS, _ASK, _ORDINARY_WORDS, _PAYMENT_RULES, _RULES,
    _clean, _is_warning, _Line, _Page, _sender_signs, _unseen,
)
from .records import Record

Level = Literal["stop", "warn", "none"]
Trigger = Literal["load", "field", "copy"]

MAX_URL = 2_000
MAX_TITLE = 300
MAX_TEXT = 20_000
MAX_COPIED = 2_000
MAX_LINKS_IN = 200
MAX_LINK_TEXT = 300
MAX_TRUSTED = 200
MAX_SIGNS = 6
MAX_ADVICE = 4
MAX_LINKS_OUT = 50
MAX_QUOTE = 300
MAX_REASON = 200
ADVICE_SECONDS = 6.0


def _cut(value: object, limit: int) -> object:
    """The value cut to size, with half characters replaced. Anything but text is left for the type check."""
    if not isinstance(value, str):
        return value
    return value[:limit].encode("utf-8", "replace").decode("utf-8")


class PageLink(Record):
    href: str = ""  # never cut: it is echoed back so the extension can match it
    text: str = ""

    @field_validator("text", mode="before")
    @classmethod
    def _cut_text(cls, value: object) -> object:
        return _cut(value, MAX_LINK_TEXT)


class PageFacts(Record):
    """What the extension saw. Longer values than these are cut, not refused.

    `url`, `title`, `sender` and `copied` are cut to their caps, `text` to 20,000 characters,
    `links` and `trusted` to 200 entries. Unknown fields and wrong types are refused.
    """

    trigger: Trigger
    url: str
    title: str = ""
    text: str = ""
    mail: bool = False
    sender: str = ""
    fields: list[str] = []
    field: str = ""
    links: list[PageLink] = []
    copied: str = ""
    first_visit: bool = False
    trusted: list[str] = []

    @field_validator("url", "title", "text", "sender", "copied", "field", mode="before")
    @classmethod
    def _cut_strings(cls, value: object, info: Any) -> object:
        limits = {"url": MAX_URL, "title": MAX_TITLE, "text": MAX_TEXT, "sender": 320, "copied": MAX_COPIED, "field": 20}
        return _cut(value, limits[info.field_name])

    @field_validator("links", "trusted", "fields", mode="before")
    @classmethod
    def _cut_lists(cls, value: object, info: Any) -> object:
        limit = {"links": MAX_LINKS_IN, "trusted": MAX_TRUSTED, "fields": 10}[info.field_name]
        return value[:limit] if isinstance(value, list) else value


class GuardSign(Record):
    code: str
    text: str  # one plain sentence
    quote: str = ""
    serious: bool = False
    source: Literal["check", "gemini"] = "check"


class GuardLink(Record):
    href: str
    level: Literal["stop", "warn"]
    signs: list[GuardSign]


class GuardResult(Record):
    level: Level
    headline: str = ""
    domain: str = ""
    signs: list[GuardSign] = Field(default=[], max_length=MAX_SIGNS)
    advice: list[str] = Field(default=[], max_length=MAX_ADVICE)
    links: list[GuardLink] = Field(default=[], max_length=MAX_LINKS_OUT)


# (facts) -> {"suspicious": bool, "reason": str, "quote": str}. May raise or be slow.
Advisor = Callable[[PageFacts], Mapping[str, Any]]

# Real domains that hold a well-known name, so they are not called copies of it.
_GENUINE = GENUINE_MAIL_DOMAINS | frozenset(
    {
        "googleapis.com", "googleusercontent.com", "googleblog.com", "googlevideo.com", "paypalobjects.com",
        "amazonpay.com", "facebookmail.com", "microsoftstore.com", "ebay.co.uk", "walmart.ca",
    }
)
# Anyone can put a page on these, so a well-known name there vouches for nothing.
_HOSTS_ANYONE = frozenset({"amazonaws.com"})

# Remote-control programs: the sites of the people who make them.
_REMOTE_DOMAINS = frozenset(
    {
        "anydesk.com", "teamviewer.com", "ultraviewer.net", "screenconnect.com", "rustdesk.com",
        "supremocontrol.com", "logmeinrescue.com", "logmein123.com", "gotoassist.com", "splashtop.com",
    }
)
_REMOTE_FILE = re.compile(
    r"(?:anydesk|teamviewer|ultraviewer|screenconnect|rustdesk|supremo|logmein|gotoassist|zohoassist|zoho[-_ ]?assist"
    r"|splashtop|quickassist|quick[-_ ]assist)[^/]{0,60}\.(?:exe|msi|dmg|pkg|apk|zip)$",
    re.IGNORECASE,
)
_INSTALLER = re.compile(r"\.(?:exe|msi|dmg|pkg|apk)$", re.IGNORECASE)

# Several of these on one page mean it is reporting on scams.
_DESCRIBES = re.compile(
    r"\b(?:scams?|scammers?|fraudsters?|con artists?|victims?|phishing|researchers|clickfix|social engineering)\b",
    re.IGNORECASE,
)
_DESCRIBES_ENOUGH = 3

# A way to pay that is offered, not demanded.
_OFFER = re.compile(r"\b(?:you (?:can|may)|we (?:also )?accept|(?:is|are) accepted|optional|have a)\b", re.IGNORECASE)
_LABEL_END = re.compile(r"(?:codes?|numbers?|payment|pay)$", re.IGNORECASE)

_ALARM = re.compile(
    r"\b(?:your|this) (?:computer|pc|mac|device|system|windows)\b[^.!?]{0,30}?\b(?:has been|is|was) "
    r"(?:locked|blocked|infected|compromised|disabled)\b"
    r"|\b(?:virus(?:es)?|trojan|spyware|malware)\b[^.!?]{0,30}?\bdetected\b"
    r"|\bdo not (?:shut ?down|restart|turn off|close) (?:your|this) (?:computer|pc|window|page)\b"
    r"|\bwindows (?:defender )?security (?:alert|warning)\b",
    re.IGNORECASE,
)
_CALL = re.compile(r"\b(?:call|phone|dial|helpline|toll[- ]free|contact)\b", re.IGNORECASE)

_RUN_KEYS = re.compile(
    r"(?:\bwindows(?: logo)?(?: key)?|\bwin(?: key)?|\u229e)\s{0,3}(?:\+|and)\s{0,3}[\"']?[rx]\b"
    r"|\brun (?:dialog|box|window)\b",
    re.IGNORECASE,
)
_SHELL = re.compile(r"\b(?:open|launch|start)\b[^.!?]{0,40}?\b(?:terminal|powershell|command prompt|cmd)\b", re.IGNORECASE)
_PASTE = re.compile(r"\bpaste\b|(?:\bctrl|\bcontrol|\bcommand|\bcmd|\u2318)\s{0,3}\+\s{0,3}v\b", re.IGNORECASE)
_HUMAN = re.compile(
    r"\b(?:verify|prove|confirm) (?:that )?(?:you are|you're) (?:a )?human\b|\b(?:i am|i'm) not a robot\b"
    r"|\bhuman verification\b",
    re.IGNORECASE,
)
_COMMAND = re.compile(
    r"\b(?:powershell|pwsh|mshta|osascript|rundll32|regsvr32|certutil)\b|\bcmd(?:\.exe)? {0,3}/[ck]\b"
    r"|\b(?:curl|wget)\b[^\n]{0,500}?\| {0,3}(?:sudo )?(?:ba|z)?sh\b|\biex\b|\binvoke-expression\b"
    r"|\bbase64 (?:-d|-D|--decode)\b[^\n]{0,500}?\| {0,3}(?:ba|z)?sh\b|\bmsiexec\b[^\n]{0,100}?/i\b",
    re.IGNORECASE,
)

_TEXTS = {
    "support_scam": "It says your computer has a problem and gives a number to call. Real warnings do not do that",
    "run_command": "It tells you to paste something into your computer and run it. That can hand your computer to a stranger",
    "odd_letters": "This address uses unusual letters that can copy the look of another name",
    "bare_number": "This address is a bare number instead of a name",
    "not_secure": "This page asks for private details over a connection that is not secure",
    "remote_control": "This is a remote-control program. It lets another person use your computer",
    "link_mismatch": "The link shows one address but goes to another",
    "short_link": "A short link hides where it really goes",
}

_HEADLINES = {
    "support_scam": "This looks like a fake virus warning. Do not call the number.",
    "run_command": "This page is telling you to run a command on your computer. Do not do it.",
    "odd_letters": "This address uses unusual letters and may be a copy of another site.",
    "bare_number": "This site has a number for an address, not a name.",
    "not_secure": "What you type on this page is not protected.",
    "remote_control": "This is a program that lets someone else control your computer.",
}
_COPY_HEADLINE = "A command was just put on your clipboard. Do not paste it."


def _sign(code: str, quote: str = "", serious: bool = False, text: str = "", source: str = "check") -> GuardSign:
    return GuardSign(code=code, text=text or _TEXTS[code], quote=quote[:MAX_QUOTE], serious=serious, source=source)


# --- the words ---------------------------------------------------------------


def _pieces(line: str) -> list[str]:
    """A long line cut at sentence ends, so that a quote shows the words it is about."""
    pieces: list[str] = []
    for sentence in re.split(r"(?<=[.!?]) +", line):
        sentence_parts = [sentence[i:i + MAX_QUOTE] for i in range(0, len(sentence), MAX_QUOTE)]
        pieces.extend(sentence_parts)
    return pieces


def _page_of(text: str, mail: bool) -> _Page:
    """The words ready for the rules.

    In a message, lines run together as in a photo. On a web page a line is a heading, a menu
    entry or a paragraph, so each one ends a sentence and no rule joins two of them.
    """
    lines = []
    for raw in text.split("\n"):
        # Most lines hold no hidden characters, and skipping the slow clean keeps long pages fast.
        line = " ".join(raw.split()) if raw.isprintable() else _clean(raw, MAX_TEXT)
        if not line:
            continue
        pieces = [line] if len(line) <= MAX_QUOTE else _pieces(line)
        if not mail and pieces[-1][-1] not in ".!?":
            pieces[-1] += " ."
        lines.extend(_Line(piece, None) for piece in pieces)
    return _Page(lines)


def _sentence_start(text: str, at: int) -> int:
    return max(text.rfind(mark, 0, at) for mark in (". ", "! ", "? ")) + 1


def _only_offered(name: str, page: _Page, match: re.Match[str]) -> bool:
    """True for a shop's own payment choices and form labels, such as "Gift card number"."""
    if name not in _PAYMENT_RULES:
        return False
    words = match.group()
    if not re.match(_ASK, words, re.IGNORECASE) and _LABEL_END.search(words):
        return True
    return bool(_OFFER.search(page.text, _sentence_start(page.text, match.start()), match.end()))


def _word_signs(page: _Page, mail: bool) -> dict[str, GuardSign]:
    """The photo check's text rules. At most one sign for each rule, by rule name."""
    found: dict[str, GuardSign] = {}
    for rule in _RULES:
        matches = (match for pattern in rule.patterns for match in pattern.finditer(page.text))
        for match in matches:
            if _is_warning(rule, page.text, match) or (not mail and _only_offered(rule.name, page, match)):
                continue
            quote = page.where(match.start(), match.end())[0].removesuffix(" .")
            found[rule.name] = _sign(rule.name, quote, rule.serious, rule.text)
            break
    return found


def _support_scam(page: _Page) -> GuardSign | None:
    """Alarm words about this computer, together with a number to call."""
    for match in _ALARM.finditer(page.text):
        start = _sentence_start(page.text, match.start())
        if re.search(r"\bif\b", page.text[start:match.start()], re.IGNORECASE):
            continue  # "if your computer is infected, call us" is an advert, not an alarm
        if not _CALL.search(page.text):
            return None
        phone = next((d.value for d in find_details(page.text) if d.kind is DetailKind.PHONE), "")
        if not phone:
            return None
        quote = page.where(match.start(), match.end())[0].removesuffix(" .")
        return _sign("support_scam", f"{quote[:MAX_QUOTE - 40]} ... {phone}", True)
    return None


def _run_command(page: _Page) -> GuardSign | None:
    """Paste-and-run instructions: the Run box keys, or a terminal behind an "are you human" check.

    A developer page that says to open a terminal and paste a command matches neither.
    """
    paste = _PASTE.search(page.text)
    if not paste:
        return None
    step = _RUN_KEYS.search(page.text)
    if not step and _HUMAN.search(page.text):
        step = _SHELL.search(page.text)
    if not step:
        return None
    return _sign("run_command", page.where(step.start(), step.end())[0].removesuffix(" ."), True)


# --- the addresses -----------------------------------------------------------


def _ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def _is_loopback(host: str) -> bool:
    address = _ip(host)
    return host == "localhost" or host.endswith(".localhost") or bool(address and address.is_loopback)


def _is_public_number(host: str) -> bool:
    address = _ip(host)
    if address:
        return not (address.is_private or address.is_loopback or address.is_link_local)
    return bool(host) and host.replace(".", "").isdigit()  # short forms a browser would expand


def _address_signs(host: str, known: list[str]) -> list[GuardSign]:
    if not host:
        return []
    signs = []
    domain = registrable_domain(host)
    if domain not in known and domain not in _GENUINE:
        imitates = lookalike_of(_ORDINARY_WORDS.sub("x", host), known)
        if imitates:
            signs.append(_sign("lookalike", host, True, f"This address looks like {imitates} but is not"))
    if is_punycode(host):
        signs.append(_sign("odd_letters", host, True))
    if _is_public_number(host):
        signs.append(_sign("bare_number", host))
    return signs


def _path(url: str) -> str:
    return canonical_url(url).partition("://")[2].partition("/")[2]


def _vendor(url: str) -> bool:
    host = host_of(url)
    domain = registrable_domain(host)
    return domain in _REMOTE_DOMAINS or host == "assist.zoho.com" or (
        domain == "zoho.com" and _path(url).startswith("assist")
    )


def _remote_download(url: str) -> bool:
    path = _path(url)
    if _REMOTE_FILE.search(path):
        return True
    return _vendor(url) and (
        "download" in path.lower() or host_of(url).startswith("download") or bool(_INSTALLER.search(path))
    )


def _shows_other(text: str, domain: str, known: list[str]) -> str:
    """The well-known or trusted domain the link's words show, when the link goes somewhere else."""
    text = text.strip()
    if len(text) > 60:  # a sentence that mentions a site is not a link posing as it
        return ""
    emailless = " ".join(word for word in text.split() if "@" not in word)
    for detail in find_details(emailless):
        if detail.kind is not DetailKind.LINK:
            continue
        value = detail.value if "://" in detail.value else f"https://{detail.value}"
        shown = registrable_domain(host_of(value))
        if shown not in known or shown == domain:
            continue
        genuine = domain in IMITATED_DOMAINS or domain in _GENUINE
        if not (genuine and shown.split(".")[0] == domain.split(".")[0]):
            return shown
    return ""


def _risky_links(
    facts: PageFacts, page_domain: str, known: list[str], trusted: set[str], message_is_suspect: bool
) -> list[GuardLink]:
    found: dict[str, GuardLink] = {}
    for link in facts.links:
        host = host_of(link.href)
        if not host or link.href in found:
            continue
        domain = registrable_domain(host)
        if domain in trusted or (not facts.mail and domain == page_domain):
            continue
        signs = [s.model_copy(update={"serious": True}) for s in _address_signs(host, known)]
        shown = _shows_other(link.text, domain, known)
        if shown:
            text = f"The link shows {shown} but goes to {domain}"
            signs.append(_sign("link_mismatch", link.text.strip(), True, text))
        if _remote_download(link.href):
            signs.append(_sign("remote_control", link.href, True))
        level = "warn" if [s.code for s in signs] == ["bare_number"] else "stop"
        if not signs:
            level = "warn"
            if facts.mail and domain in SHORTENERS:
                signs.append(_sign("short_link", link.href))
        if message_is_suspect:
            level = "stop"
            if not signs:
                text = f"This link is in a message that has signs of a scam. It goes to {domain}"
                signs.append(_sign("suspect_message", link.href, True, text))
        if signs:
            found[link.href] = GuardLink(href=link.href, level=level, signs=signs[:MAX_SIGNS])
    return sorted(found.values(), key=lambda link: link.level != "stop")[:MAX_LINKS_OUT]


# --- the decision ------------------------------------------------------------


def _advice(codes: set[str], level: Level, trigger: str, mail: bool) -> list[str]:
    if level == "none":
        return []
    advice = []
    if trigger == "copy" or "run_command" in codes:
        advice.append("Do not paste it into Run, Terminal or PowerShell.")
    if "support_scam" in codes:
        advice.append("Do not call the number. Close the window, or turn the computer off if it will not close.")
    if "remote_control" in codes:
        advice.append("Only install this if you started the call yourself.")
    if codes & {"lookalike", "odd_letters"}:
        advice.append("Type the address you know yourself, or use your own bookmark.")
    if mail:
        advice.append("Do not pay, click or call using anything in this message.")
    if codes & _PAYMENT_RULES:
        advice.append("If you already paid, call your bank now, using a number you already have.")
    advice.append("Ask someone you trust before you do anything.")
    return advice[:MAX_ADVICE]


def _headline(signs: list[GuardSign], level: Level, trigger: str, mail: bool) -> str:
    if level == "none":
        return ""
    if trigger == "copy":
        return _COPY_HEADLINE
    codes = [sign.code for sign in signs]
    if "lookalike" in codes:
        return signs[codes.index("lookalike")].text + "."
    for code in _HEADLINES:
        if code in codes and not mail:
            return _HEADLINES[code]
    return f"This {'message' if mail else 'page'} has signs of a scam."


def _ask(advisor: Advisor, facts: PageFacts) -> Mapping[str, Any] | None:
    """The adviser's reply, or None if it fails or takes too long. A slow call is left behind."""
    reply: list[Any] = []

    def run() -> None:
        try:
            reply.append(advisor(facts))
        except Exception:
            pass

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(ADVICE_SECONDS)
    return reply[0] if reply and isinstance(reply[0], Mapping) else None


def _second_opinion(advisor: Advisor, facts: PageFacts, page: _Page) -> GuardSign | None:
    reply = _ask(advisor, facts)
    if not reply or reply.get("suspicious") is not True:
        return None
    reason = _clean(reply.get("reason"), MAX_REASON)
    quote = _clean(reply.get("quote"), MAX_QUOTE)
    if not reason or _unseen(f"{reason}\n{quote}", page, []):
        return None
    return _sign("gemini", quote, False, reason, source="gemini")


def check_page(facts: PageFacts, known_domains: Iterable[str] = (), advisor: Advisor | None = None) -> GuardResult:
    """Judge one page. Never opens an address and keeps nothing."""
    host = host_of(facts.url)
    domain = registrable_domain(host)
    trusted = {registrable_domain(value.strip().lower()) for value in [*facts.trusted, *known_domains]} - {""}
    known = sorted({*IMITATED_DOMAINS, *trusted})
    fields = [value for value in [*facts.fields, facts.field] if value]
    vouched = domain in trusted or (domain in IMITATED_DOMAINS and domain not in _HOSTS_ANYONE)

    page = _page_of(f"{facts.title}\n{facts.text}", facts.mail)
    reporting = not facts.mail and len(_DESCRIBES.findall(page.text)) >= _DESCRIBES_ENOUGH

    level: Level = "none"
    signs: list[GuardSign] = []
    links: list[GuardLink] = []

    if facts.trigger == "copy":
        command = _run_command(page)
        if command and _COMMAND.search(facts.copied):
            level, signs = "stop", [command]
    else:
        site = [] if domain in trusted else _address_signs(host, known)
        if fields and facts.url.lower().startswith("http://") and host and not _is_loopback(host):
            site.append(_sign("not_secure", facts.url))
        copied_name = any(s.code in ("lookalike", "odd_letters") for s in site)

        words = _word_signs(page, facts.mail)
        if not facts.mail:
            if vouched or reporting:
                words = {}
            elif fields:
                words.pop("private_details", None)  # a form asking for what it takes is not a sign
        support = None if reporting else _support_scam(page)
        command = None if reporting else _run_command(page)
        hard = [s for s in (support, command) if s]

        if facts.trigger == "load":
            if facts.mail:
                sender = [
                    _sign("lookalike_sender", s.quote, True, s.text)
                    for s in _sender_signs(_Page([_Line(facts.sender, None)]), known)
                ] if "@" in facts.sender else []
                plain = _risky_links(facts, domain, known, trusted, False)
                from_links = {
                    s.code: s for link in plain for s in link.signs if s.code != "short_link"
                }
                signs = [*hard, *site, *sender, *words.values(), *from_links.values()]
                suspect = any(s.serious for s in [*hard, *sender, *words.values(), *from_links.values()])
                links = _risky_links(facts, domain, known, trusted, True) if suspect else plain
                if copied_name and fields:
                    level = "stop"
                elif suspect or site:
                    level = "warn"
            else:
                links = _risky_links(facts, domain, known, trusted, False)
                # Word rules count on an ordinary page only when a serious one has company.
                other = len(words) + len(site) + len({
                    s.code for link in links for s in link.signs if s.code in ("lookalike", "link_mismatch")
                })
                counted = any(s.serious for s in words.values()) and other >= 2
                vendor = (_vendor(facts.url) or bool(_REMOTE_FILE.search(_path(facts.url)))) and domain not in trusted
                remote = [_sign("remote_control", host)] if vendor else []
                signs = [*hard, *site, *remote, *(words.values() if counted or hard or site else [])]
                if hard or (copied_name and fields):
                    level = "stop"
                elif site or remote or counted:
                    level = "warn"
        else:  # field
            serious_words = [s for s in words.values() if s.serious]
            if not facts.mail and len(words) + len(site) < 2:
                serious_words = []
            content = [*hard, *serious_words]
            signs = [*site, *content]
            if copied_name or (facts.first_visit and content):
                level = "stop"

    if level == "none":
        signs = []

    ask = advisor is not None and (
        level == "warn" or (facts.trigger == "field" and facts.first_visit and bool(fields) and level != "stop")
    )
    if ask:
        extra = _second_opinion(advisor, facts, page)
        if extra:
            level = "stop" if level == "warn" else "warn"
            extra = extra.model_copy(update={"serious": level == "stop"})
            signs = [*sorted(signs, key=lambda s: not s.serious)[:MAX_SIGNS - 1], extra]

    signs = sorted(signs, key=lambda s: not s.serious)[:MAX_SIGNS]
    codes = {s.code for s in signs}
    return GuardResult(
        level=level,
        headline=_headline(signs, level, facts.trigger, facts.mail),
        domain=domain,
        signs=signs,
        advice=_advice(codes, level, facts.trigger, facts.mail),
        links=links,
    )
