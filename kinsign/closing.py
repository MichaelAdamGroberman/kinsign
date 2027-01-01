"""Cleans the assistant's closing message so a person can read it as plain words.

The model is asked for plain words but does not always give them. Code removes
Markdown marks and internal ids such as m01, naming a message by who sent it.
This only changes how the message reads; it decides nothing. Pure functions.
"""
from __future__ import annotations

import re
import unicodedata

from .sandbox import Sandbox

_FENCE = re.compile(r"^[ \t]*(?:```+|~~~+)[ \t]*[\w+-]*[ \t]*(?:\n|$)", re.MULTILINE)
_HEADING = re.compile(r"^(?:[ \t]*#+)+[ \t]*", re.MULTILINE)
_LIST_MARK = re.compile(r"^[ \t]*[*+•-][ \t]+", re.MULTILINE)
_LINK = re.compile(r"\[([^\]\n]*)\]\(([^()\s]*)\)")
_EMPHASIS = (
    re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*"),
    re.compile(r"(?<!\w)__(?=\S)(.+?)(?<=\S)__(?!\w)"),
    re.compile(r"\*(?=\S)([^*\n]+?)(?<=\S)\*"),
    re.compile(r"(?<!\w)_(?=\S)([^\n]+?)(?<=\S)_(?!\w)"),
)
# Words the model puts in front of an id, as in "message m06"; they are replaced with it.
_LEAD = r"(?i:(?:the|messages?|emails?|texts?|items?|appointments?|id)[ \t]+)"
_BRACKETS = re.compile(r"(?P<space>[ \t]*)\((?P<inside>[^()\n]*)\)")
_ID_SHAPE = r"[a-z]{1,3}\d{1,3}"  # an id the sandbox no longer holds, when written as `m09`
_DELETED = "a message"  # it is gone, so who sent it is no longer known


def plain_closing(text: object, sandbox: Sandbox | None = None) -> str:
    """The closing message with no Markdown and no internal ids. Never raises."""
    if not isinstance(text, str):
        return ""
    try:
        return _plain(text, sandbox)
    except Exception:  # a message that reads badly is better than a run that breaks
        return re.sub(r"[*#`]", "", text)


def _names(sandbox: Sandbox | None) -> dict[str, str]:
    """What to say in place of each id the sandbox has handed out."""
    if sandbox is None:
        return {}
    names = {message_id: _DELETED for message_id in sandbox.deleted}
    for message in list(sandbox.messages.values()):
        what = "email" if message.kind == "email" else "text"
        names[message.id] = f"the {what} from {message.sender}"
    for appointment in list(sandbox.appointments.values()):
        names[appointment.id] = f'the "{appointment.title}" appointment'
    return names


def _without_ids(text: str, names: dict[str, str]) -> str:
    def is_id(item: str) -> bool:
        item = item.strip().strip("*_").strip()
        if re.fullmatch(rf"`{_ID_SHAPE}`", item):
            return True
        return re.sub(rf"^{_LEAD}+", "", item).strip("`") in names

    def brackets(match: re.Match[str]) -> str:
        items = re.split(r"[,;]", match["inside"])
        kept = [item.strip() for item in items if not is_id(item)]
        if len(kept) == len(items):
            return match[0]
        return f"{match['space']}({', '.join(kept)})" if any(kept) else ""

    text = _BRACKETS.sub(brackets, text)
    if names:
        ids = "|".join(re.escape(i) for i in sorted(names, key=len, reverse=True))
        # Not part of a longer word or of an address such as m01@x.example.
        token = re.compile(
            rf"(?P<lead>\b{_LEAD}+)?`?(?<![A-Za-z0-9@./-])(?<![A-Za-z0-9]_)(?P<id>{ids})"
            r"(?![A-Za-z0-9@-]|_[A-Za-z0-9]|\.[A-Za-z0-9])`?"
        )

        def named(match: re.Match[str]) -> str:
            name = names[match["id"]]
            start = (match["lead"] or "")[:1]
            before = match.string[: match.start()].rstrip(" \t*_")
            opens = start.isupper() or not before or before[-1] in ".!?\n"
            return name[0].upper() + name[1:] if opens else name

        text = token.sub(named, text)
    return re.sub(rf"[ \t]*\([ \t]*`{_ID_SHAPE}`[ \t]*\)|`{_ID_SHAPE}`", "", text)


def _plain(text: str, sandbox: Sandbox | None) -> str:
    text = text.replace("\t", " ")
    text = "".join(c for c in text if c == "\n" or not unicodedata.category(c).startswith("C"))
    text = _FENCE.sub("", text)
    text = _without_ids(text, _names(sandbox))
    text = _HEADING.sub("", text)
    text = _LIST_MARK.sub("- ", text)
    text = _LINK.sub(r"\1 (\2)", text)
    for pattern in _EMPHASIS:
        text = pattern.sub(r"\1", text)
    text = re.sub(r"[*`]", "", text)
    text = re.sub(r"\([ \t]*\)", "", text)
    text = re.sub(r"[ \t]+(?=[:,.)])", "", text)
    text = re.sub(r"\([ \t]+", "(", text)
    text = re.sub(r" {2,}", " ", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    text = _HEADING.sub("", text)  # a mark that was hidden inside emphasis
    return re.sub(r"\n{3,}", "\n\n", text).strip()
