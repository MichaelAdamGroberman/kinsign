"""Checks your own mail, texts and voicemails for people pretending to be someone you know.

Run `python -m kinsign.contact_check --help`. It runs on your own computer and
only reads. It prints patterns across messages first, then each flagged message.
A message is never printed in full unless --show-text is given.

Limits worth knowing:
- The checks can miss a scam and can flag an honest message.
- New incoming messages are left out of what is known about a contact, so a
  message is never compared with itself. Messages you sent are always used.
- A message with no date is treated as new. A voicemail is given no date.
- --gemini and --voicemail send message text or the recording to Gemini.
- Patterns look back 14 days, whatever --days says.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import unicodedata
from datetime import datetime, timedelta
from functools import partial
from typing import Any, Iterator, Mapping, Sequence, TextIO

from .contact_advice import Adviser, advise, hear_voicemail, mime_for
from .contact_android import AndroidSmsConnector
from .contact_imap import ImapConnector
from .contact_imessage import IMessageConnector
from .contact_patterns import Pattern, find_patterns
from .contacts import (
    CheckResult, Communication, Connector, ConnectorError, ContactProfile, KnownContact, Severity,
    SEVERITY_ORDER, build_profiles, check_all, contact_key, with_advice,
)

NOTHING_FLAGGED, SOMETHING_FLAGGED, COULD_NOT_RUN = 0, 1, 2
PASSWORD_VARIABLE = "KINSIGN_IMAP_PASSWORD"

_IMESSAGE_PATH = "~/Library/Messages/chat.db"
_IMESSAGE_LIMIT = 50_000  # newest messages read; enough history to learn who writes often and when
_AUDIO_READ_LIMIT = 10 * 1024 * 1024 + 1  # one byte over what hear_voicemail accepts, so it says so
_CONTACTS_LIMIT = 5 * 1024 * 1024
_SUMMARY_LIMIT = 300
_CHANNEL_WORDS = {"email": "email", "text": "text message", "voice": "voicemail"}


class _Problem(Exception):
    """The command cannot run. The message is plain words and safe to show."""


class _Voicemail:
    """One recording, written down by Gemini."""

    name = "voicemail"

    def __init__(self, path: str, caller: str, model: Any) -> None:
        self._path, self._caller, self._model = path, caller, model

    def read(self) -> Iterator[Communication]:
        audio = None
        try:
            with open(self._path, "rb") as file:
                audio = file.read(_AUDIO_READ_LIMIT)
        except OSError:
            pass
        if audio is None:
            raise ConnectorError("Could not read the voicemail file")
        yield hear_voicemail(audio, mime_for(self._path), self._model, caller_number=self._caller)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m kinsign.contact_check",
        description="Check mail, texts and voicemails for people pretending to be someone you know. "
        "Everything is read only.",
        epilog="Exit status: 0 nothing flagged, 1 something flagged, 2 could not run (or a source "
        "could not be read and nothing was flagged in the others).",
        allow_abbrev=False,
    )
    sources = parser.add_argument_group("sources (give one or more)")
    sources.add_argument("--imap-host", metavar="HOST", help="mail server, for example imap.gmail.com")
    sources.add_argument(
        "--imap-user", metavar="USER", help=f"mail sign-in name; the password is read from {PASSWORD_VARIABLE}"
    )
    sources.add_argument(
        "--imessage", nargs="?", const=_IMESSAGE_PATH, metavar="PATH",
        help=f"the Messages database on a Mac (default {_IMESSAGE_PATH})",
    )
    sources.add_argument("--android-sms", metavar="FILE", help='an "SMS Backup & Restore" XML export')
    sources.add_argument("--voicemail", metavar="FILE", help="a voicemail recording; needs GEMINI_API_KEY")
    sources.add_argument("--caller", metavar="NUMBER", help="the number the voicemail came from")
    sources.add_argument("--demo", action="store_true", help="made-up messages, to see how it works")
    options = parser.add_argument_group("options")
    options.add_argument("--contacts", metavar="FILE", help='JSON list of {"name", "emails", "phones", "aliases"}')
    options.add_argument(
        "--days", type=int, default=14, metavar="N",
        help="check incoming messages from the last N days; older ones are history (default 14; not used by --demo)",
    )
    options.add_argument(
        "--gemini", action="store_true",
        help="add Gemini's note to flagged messages; sends them to Gemini and needs GEMINI_API_KEY",
    )
    options.add_argument(
        "--gemini-max", type=int, default=10, metavar="N", help="most messages to send to Gemini (default 10)"
    )
    options.add_argument("--all", action="store_true", help="also list the messages nothing was found in")
    options.add_argument("--show-text", action="store_true", help="also print what each listed message says")
    return parser


def _safe(text: object) -> str:
    """One line with no control or invisible characters, so a message cannot steer the terminal."""
    return "".join(
        "?" if unicodedata.category(char)[0] == "C" or unicodedata.category(char) in ("Zl", "Zp") else char
        for char in str(text)
    )


def _say(out: TextIO, line: str = "") -> None:
    encoding = getattr(out, "encoding", None)
    if encoding:  # a terminal that cannot show a character gets "?" instead of a crash
        line = line.encode(encoding, "replace").decode(encoding, "replace")
    out.write(line + "\n")


def _count(number: int, word: str) -> str:
    return f"{number} {word}" if number == 1 else f"{number} {word}s"


def _words(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(entry, str) for entry in value):
        raise ValueError
    return tuple(value)


def _load_contacts(path: str) -> list[KnownContact]:
    contacts = None
    try:
        with open(path, "rb") as file:
            data = json.loads(file.read(_CONTACTS_LIMIT).decode("utf-8-sig"))
        if not isinstance(data, list):
            raise ValueError
        contacts = []
        for entry in data:
            if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
                raise ValueError
            contacts.append(KnownContact(
                entry["name"], *(_words(entry.get(key, [])) for key in ("emails", "phones", "aliases"))
            ))
    except OSError:
        raise _Problem("Could not read the contacts file") from None
    except (ValueError, RecursionError):
        contacts = None
    if contacts is None:
        raise _Problem('The contacts file must be a JSON list of {"name", "emails", "phones", "aliases"}')
    return contacts


def _model(env: Mapping[str, str]) -> Any:
    """Gemini, or None when there is no key."""
    from .config import load_settings
    from .gemini import GeminiModel

    settings = None
    try:
        settings = load_settings(env)
    except ValueError:
        pass
    if settings is None:
        raise _Problem("One of the KINSIGN_ settings is not a number that can be used")
    return GeminiModel(settings) if settings.gemini_api_key else None


def _sources(args: argparse.Namespace, env: Mapping[str, str]) -> list[Connector]:
    sources: list[Connector] = []
    if args.imap_host or args.imap_user:
        if not (args.imap_host and args.imap_user):
            raise _Problem("Give both --imap-host and --imap-user")
        password = env.get(PASSWORD_VARIABLE, "")
        if not password:
            raise _Problem(f"Set {PASSWORD_VARIABLE} to your mail app password; it is never given as an option")
        sources.append(ImapConnector(args.imap_host, args.imap_user, password, since_days=max(90, args.days)))
    if args.imessage:
        sources.append(IMessageConnector(args.imessage, limit=_IMESSAGE_LIMIT))
    if args.android_sms:
        sources.append(AndroidSmsConnector(args.android_sms))
    if args.caller and not args.voicemail:
        raise _Problem("--caller goes with --voicemail")
    if args.voicemail:
        model = _model(env)
        if model is None:
            raise _Problem("Set GEMINI_API_KEY to read a voicemail; Gemini writes down what it says")
        sources.append(_Voicemail(args.voicemail, args.caller or "", model))
    return sources


def _is_new(item: Communication, cutoff: datetime) -> bool:
    """True for an incoming message inside the days being checked, or with no date."""
    if item.direction != "in":
        return False
    try:
        return datetime.fromisoformat(item.when).replace(tzinfo=None) >= cutoff
    except (TypeError, ValueError):
        return True


def _read(sources: Sequence[Connector], out: TextIO) -> tuple[list[Communication], int]:
    """Everything the sources hold, and how many of them could not be read."""
    items: list[Communication] = []
    failed = 0
    for source in sources:
        try:
            for item in source.read():
                items.append(item)
        except ConnectorError as error:
            failed += 1
            _say(out, _safe(error))
        except Exception:  # its text could quote a message or a password, so it is not shown
            failed += 1
            _say(out, f"Could not read the {_safe(getattr(source, 'name', 'unknown'))} source")
    return items, failed


def _rank(result: CheckResult) -> int:
    return -1 if result.severity is None else SEVERITY_ORDER.index(result.severity)


def _add_advice(
    results: list[CheckResult], profiles: Mapping[str, ContactProfile], adviser: Adviser, most: int
) -> tuple[list[CheckResult], dict[str, str]]:
    """Gemini's view of the flagged messages, most severe first. A failure changes nothing."""
    results, summaries = list(results), {}
    flagged = [index for index, result in enumerate(results) if result.flags]
    flagged.sort(key=lambda index: -_rank(results[index]))
    for index in flagged[:max(0, most)]:
        result = results[index]
        name = result.contact or next((flag.contact for flag in result.flags if flag.contact), "")
        try:
            advice = adviser(result, profiles.get(contact_key(name)))
            added = with_advice(result, advice)
            summary = str(advice.summary)[:_SUMMARY_LIMIT]
        except Exception:
            continue
        results[index] = added
        summaries[result.communication.id] = summary
    return results, summaries


def _shown_when(message: Communication) -> str:
    return _safe(message.when[:16].replace("T", " ")) if message.when else "time unknown"


def _channel(message: Communication) -> str:
    return _CHANNEL_WORDS.get(message.channel, _safe(message.channel))


def _print_patterns(patterns: Sequence[Pattern], results: Sequence[CheckResult], out: TextIO) -> None:
    messages = {result.communication.id: result.communication for result in results}
    _say(out, "PATTERNS ACROSS MESSAGES")
    if not patterns:
        _say(out, "  None found")
    for pattern in patterns:
        _say(out, f"{pattern.severity.value.upper()}: {_safe(pattern.reason)}")
        for item_id in pattern.item_ids:
            message = messages.get(item_id)
            if message:
                sender = _safe(message.address) or "no number or address"
                _say(out, f"    [{_safe(item_id)}] {_shown_when(message)}, {_channel(message)}, {sender}")
    _say(out)


def _print_item(result: CheckResult, summary: str, show_text: bool, out: TextIO) -> None:
    message = result.communication
    _say(out, f"[{_safe(message.id)}] {_shown_when(message)}, {_channel(message)}")
    _say(out, f"    Says it is: {_safe(message.display_name) or '(no name shown)'}")
    _say(out, f"    From: {_safe(message.address) or '(no number or address)'}")
    if message.subject:
        _say(out, f"    Subject: {_safe(message.subject)}")
    for flag in result.flags:
        who = " (Gemini)" if flag.source == "gemini" else ""
        _say(out, f"    {flag.severity.value.upper()}{who}: {_safe(flag.reason)}")
    if not result.flags:
        _say(out, "    Nothing found")
    if summary:
        _say(out, f"    Gemini's note (may be wrong): {_safe(summary)}")
    if show_text:
        _say(out, "    Message:")
        for line in message.body.replace("\r\n", "\n").split("\n"):
            _say(out, f"    | {_safe(line)}")  # marked, so a message cannot pass for a line of the report
    _say(out)


def _run(
    args: argparse.Namespace, env: Mapping[str, str], out: TextIO,
    connectors: Sequence[Connector] | None, adviser: Adviser | None,
) -> int:
    if args.days < 0:
        raise _Problem("--days cannot be less than 0")
    sources = _sources(args, env) if connectors is None else list(connectors)
    if not sources and not args.demo:
        raise _Problem("Nothing to check. Give a source, or --demo. See --help")
    contacts = _load_contacts(args.contacts) if args.contacts else []

    gemini_off = False
    if args.gemini and adviser is None:
        model = _model(env)
        if model is None:
            gemini_off = True
        else:
            bound = partial(advise, model=model)
            adviser = bound

    items, failed = _read(sources, out)
    try:
        cutoff = datetime.now() - timedelta(days=args.days)
    except OverflowError:
        cutoff = datetime.min
    new = [item for item in items if _is_new(item, cutoff)]
    history = [item for item in items if not _is_new(item, cutoff)]
    if args.demo:  # the made-up messages come already split, with fixed dates
        from .contact_demo import CONTACTS, demo_history, demo_new

        contacts = [*CONTACTS, *contacts]
        history += demo_history()
        new += demo_new()
    if failed and not new and not history:
        _say(out, "Nothing could be checked")
        return COULD_NOT_RUN

    profiles = build_profiles(history, contacts)
    results = check_all(new, profiles)
    patterns = find_patterns(results, profiles)
    summaries: dict[str, str] = {}
    if args.gemini and adviser is not None:
        results, summaries = _add_advice(results, profiles, adviser, args.gemini_max)

    if gemini_off:
        _say(out, "Gemini's note is off because GEMINI_API_KEY is not set; the checks below still ran")
    if not contacts:
        _say(out, "No address book was given (--contacts), so only people you have written to are known")

    flagged = sorted((result for result in results if result.flags), key=lambda result: -_rank(result))
    _print_patterns(patterns, results, out)
    _say(out, "FLAGGED MESSAGES")
    if not flagged:
        _say(out, "  None")
    for result in flagged:
        _print_item(result, summaries.get(result.communication.id, ""), args.show_text, out)
    if args.all:
        _say(out, "OTHER MESSAGES")
        for result in results:
            if not result.flags:
                _print_item(result, "", args.show_text, out)

    levels = ", ".join(
        f"{sum(result.severity is level for result in flagged)} {level.value}" for level in reversed(Severity)
    )
    totals = (
        f"Checked {_count(len(results), 'new message')}: {len(flagged)} flagged ({levels}), "
        f"{_count(len(patterns), 'pattern')}"
    )
    if failed:
        totals += f"; {_count(failed, 'source')} could not be read"
    _say(out, totals)
    if flagged:
        return SOMETHING_FLAGGED
    return COULD_NOT_RUN if failed else NOTHING_FLAGGED


def main(
    argv: Sequence[str] | None = None, env: Mapping[str, str] = os.environ, out: TextIO = sys.stdout,
    connectors: Sequence[Connector] | None = None, adviser: Adviser | None = None,
) -> int:
    """Run the command and give back its exit status. The last two parameters are for tests."""
    try:
        args, unknown = _parser().parse_known_args(argv)
    except SystemExit as stop:  # --help, or an option given wrongly
        return stop.code if isinstance(stop.code, int) else COULD_NOT_RUN
    try:
        if unknown:  # not repeated back: it might be a password
            raise _Problem("There is an option that is not known. See --help. A password is never given as an option")
        return _run(args, env, out, connectors, adviser)
    except _Problem as problem:
        _say(out, str(problem))
        return COULD_NOT_RUN


if __name__ == "__main__":
    sys.exit(main())
