"""Starts the Kinsign Guard helper at login on a Mac, as a launchd agent for this person only.

Limits worth knowing:
- macOS only. Not tried on a real Mac: the tests use a stand-in for launchctl.
- The agent runs the Python that installed it. If that Python or this folder moves, install again.
- The agent does not get this shell's environment. It uses the token kept in
  ~/.kinsign/guard-token, not KINSIGN_GUARD_TOKEN.
- Its output goes to /dev/null, so it keeps no log.
- Gemini cannot be installed this way, because the key would have to be stored.
"""
from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Sequence, TextIO

LABEL = "example.kinsign.guard"
NOT_A_MAC = "Starting at login works on macOS only. Run python -m kinsign.guard yourself here."

Runner = Callable[[Sequence[str]], int]


def run_launchctl(command: Sequence[str]) -> int:
    """The command's exit status. Its output is not shown."""
    try:
        return subprocess.run(
            list(command), check=False, timeout=30,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ).returncode
    except (OSError, subprocess.SubprocessError):
        return 1


_CODE = str(Path(__file__).resolve().parent.parent)  # the folder that holds the kinsign package


def plist_path(home: Path) -> Path:
    return home / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def agent(arguments: Sequence[str]) -> dict[str, Any]:
    """The launchd description. `arguments` follow `python -m kinsign.guard`."""
    return {
        "Label": LABEL,
        "ProgramArguments": [sys.executable, "-m", "kinsign.guard", *arguments],
        # launchd starts in "/", and Python 3.13 skips an editable install's hidden .pth file on a
        # Mac, so without these the agent cannot find this package and restarts for ever.
        "WorkingDirectory": _CODE,
        "EnvironmentVariables": {"PYTHONPATH": _CODE},
        "RunAtLoad": True,
        "KeepAlive": True,
        "ProcessType": "Background",
        "StandardOutPath": "/dev/null",
        "StandardErrorPath": "/dev/null",
    }


def _domain(uid: int | None) -> str:
    return f"gui/{os.getuid() if uid is None else uid}"


def _say(out: TextIO, line: str) -> None:
    out.write(line + "\n")


def install(
    arguments: Sequence[str], home: Path, out: TextIO, runner: Runner = run_launchctl,
    platform: str = sys.platform, uid: int | None = None,
) -> int:
    """Write the agent and load it. 0 when it is loaded, 2 when not."""
    if platform != "darwin":
        _say(out, NOT_A_MAC)
        return 2
    path = plist_path(home)
    domain = _domain(uid)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():  # an earlier install is unloaded first, or launchctl refuses the new one
            runner(["launchctl", "bootout", f"{domain}/{LABEL}"])
        path.write_bytes(plistlib.dumps(agent(arguments)))
        path.chmod(0o644)
    except OSError:
        _say(out, f"Could not write {path}")
        return 2
    if runner(["launchctl", "bootstrap", domain, str(path)]) != 0:
        try:
            path.unlink()  # so that it does not half exist and start at the next login
        except OSError:
            pass
        _say(out, "launchctl could not load the helper, so nothing was installed. Try again.")
        return 2
    _say(out, "Kinsign Guard is installed and starts when you log in.")
    _say(out, "For the token the extension needs, run: python -m kinsign.guard --show-token")
    return 0


def uninstall(
    home: Path, out: TextIO, runner: Runner = run_launchctl, platform: str = sys.platform, uid: int | None = None,
) -> int:
    """Unload the agent and remove its file. The token file is left."""
    if platform != "darwin":
        _say(out, NOT_A_MAC)
        return 2
    path = plist_path(home)
    unloaded = runner(["launchctl", "bootout", f"{_domain(uid)}/{LABEL}"]) == 0
    try:
        path.unlink(missing_ok=True)
    except OSError:
        _say(out, f"Could not remove {path}")
        return 2
    if unloaded:
        _say(out, "Kinsign Guard is stopped and no longer starts at login.")
    else:
        _say(out, "It no longer starts at login. launchctl did not stop a running one; if there is one, log out to end it.")
    return 0
