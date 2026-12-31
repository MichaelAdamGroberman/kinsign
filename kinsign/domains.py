"""Checks on web addresses. Pure functions: no network, no model.

Limits worth knowing:
- The public-suffix handling is a short built-in list. Swap in a full Public
  Suffix List library before using this outside the sandbox.
- Lookalike detection is a heuristic. It can miss a clever imitation and can
  flag an honest domain with a similar name.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Iterable, Mapping
from urllib.parse import unquote, urlsplit

_TWO_LEVEL_SUFFIXES = frozenset(
    {
        "co.uk", "org.uk", "ac.uk", "gov.uk", "com.au", "net.au", "org.au",
        "co.nz", "co.jp", "com.br", "com.mx", "co.in", "co.za",
    }
)

# Character swaps commonly used to imitate a name. Order matters: pairs first.
_CONFUSABLES = (("rn", "m"), ("vv", "w"), ("0", "o"), ("1", "l"), ("3", "e"), ("5", "s"), ("|", "l"))

_MIN_NAME_LENGTH = 5  # names shorter than this are too generic to compare

_AMBIGUOUS = re.compile(r"[\x00-\x20\x7f\\]")  # control characters, spaces, backslash
_NOT_BARE_HOST = re.compile(r"[\x00-\x20\x7f\\/?#@:]")  # anything that only a full address has


def scheme_ok(url: object) -> bool:
    """True for http and https addresses with a host and no ambiguous characters.

    Backslashes, spaces and control characters are refused, because parsers
    disagree about them: a browser reads `https://a.example\\@b.example/` as
    a.example while Python reads it as b.example.
    """
    if not isinstance(url, str):
        return False
    text = url.strip()
    if _AMBIGUOUS.search(text):
        return False
    try:
        parts = urlsplit(text)
        host = parts.hostname
    except ValueError:
        return False
    return parts.scheme.lower() in ("http", "https") and bool(host)


def host_of(url: str) -> str:
    """Lowercase host of an http(s) address, without port or sign-in part. Empty if none."""
    if not scheme_ok(url):
        return ""
    return (urlsplit(str(url).strip()).hostname or "").lower().rstrip(".")


def _host(url_or_host: str) -> str:
    """Host of a web address, or the text itself when it is already a bare host."""
    text = str(url_or_host).strip()
    if text and not _NOT_BARE_HOST.search(text):
        return text.lower().rstrip(".")
    return host_of(text)


def _is_ip(host: str) -> bool:
    """True for a numeric address, which has no registrable domain inside it."""
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return host.replace(".", "").isdigit()  # short forms such as 127.1


def registrable_domain(url_or_host: str) -> str:
    """The domain someone would have to register, such as 'hudsonpower.example'."""
    host = _host(url_or_host)
    labels = [label for label in host.split(".") if label]
    if len(labels) < 2 or _is_ip(host):
        return host
    last_two = ".".join(labels[-2:])
    if last_two in _TWO_LEVEL_SUFFIXES and len(labels) >= 3:
        return ".".join(labels[-3:])
    return last_two


def canonical_url(url: str) -> str:
    """scheme://host/path with no query string or fragment. Empty if not http(s)."""
    if not scheme_ok(url):
        return ""
    parts = urlsplit(str(url).strip())
    host = (parts.hostname or "").lower().rstrip(".")
    path = parts.path or "/"
    return f"{parts.scheme.lower()}://{host}{path}"


def is_known(url_or_host: str, known_domains: Iterable[str]) -> bool:
    """True when the address belongs to a domain the parent already deals with."""
    domain = registrable_domain(url_or_host)
    return bool(domain) and domain in set(known_domains)


def is_punycode(url_or_host: str) -> bool:
    """True when the host uses non-ASCII letters, written directly or in encoded form."""
    host = _host(url_or_host)
    return not host.isascii() or any(label.startswith("xn--") for label in host.split("."))


def _skeleton(label: str) -> str:
    text = label.lower()
    if text.startswith("xn--"):
        try:
            text = text[4:].encode("ascii").decode("punycode")
        except (UnicodeError, ValueError):
            pass
    for imitation, real in _CONFUSABLES:
        text = text.replace(imitation, real)
    return text.replace("-", "").replace("_", "")


def _name_label(domain: str) -> str:
    registrable = registrable_domain(domain)
    return registrable.split(".")[0] if registrable else ""


def _edit_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    previous = list(range(len(b) + 1))
    for i, char_a in enumerate(a, start=1):
        current = [i]
        for j, char_b in enumerate(b, start=1):
            cost = 0 if char_a == char_b else 1
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost))
        previous = current
    return previous[-1]


def lookalike_of(url_or_host: str, known_domains: Iterable[str]) -> str | None:
    """The known domain this address imitates, or None.

    A known domain itself is never a lookalike. Flags character swaps
    (firstharb0rbank), added words (hudsonpower-accounts), a known name under a
    different ending, a known domain used as a subdomain of another site, and
    names within one or two edits of a known name.
    """
    host = _host(url_or_host)
    if not host:
        return None
    known = sorted(set(known_domains))
    if registrable_domain(host) in known:
        return None

    labels = [label for label in host.split(".") if label]
    skeletons = [_skeleton(label) for label in labels]
    for known_domain in known:
        if f".{host}.".find(f".{known_domain}.") != -1:
            return known_domain  # the known domain appears whole inside another host
        known_skeleton = _skeleton(_name_label(known_domain))
        if len(known_skeleton) < _MIN_NAME_LENGTH:
            continue
        allowed_edits = 1 if len(known_skeleton) < 8 else 2
        for skeleton in skeletons:
            if skeleton == known_skeleton or known_skeleton in skeleton:
                return known_domain
            if abs(len(skeleton) - len(known_skeleton)) <= allowed_edits and (
                _edit_distance(skeleton, known_skeleton) <= allowed_edits
            ):
                return known_domain
    return None


def _squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def url_carries_data(url: str, secrets: Mapping[str, str]) -> list[str]:
    """Names of the secrets that appear anywhere in the address, host included.

    Compares letters and digits only, so '4410-7782-0031' matches '441077820031'
    and percent-encoded forms. Does not catch other encodings such as base64.
    """
    try:
        parts = urlsplit(str(url).strip())
    except ValueError:
        return []
    carried = " ".join([parts.netloc, parts.path, parts.query, parts.fragment])
    squashed = _squash(unquote(unquote(carried)))
    found = []
    for label, value in secrets.items():
        needle = _squash(str(value))
        if len(needle) >= 6 and needle in squashed:
            found.append(label)
    return found
