"""Starting at login, with a stand-in for launchctl. launchctl itself is not run."""
import io
import plistlib
import sys
from pathlib import Path

import pytest

from kinsign import guard, guard_install

LABEL = "example.kinsign.guard"


class Launchctl:
    def __init__(self, *statuses):
        self.commands, self.statuses = [], list(statuses)

    def __call__(self, command):
        self.commands.append(list(command))
        return self.statuses.pop(0) if self.statuses else 0


def run(argv, tmp_path, runner=None, platform="darwin", env=None):
    out, served = io.StringIO(), []
    runner = runner or Launchctl()
    status = guard.main(
        argv, env={"HOME": str(tmp_path), **(env or {})}, out=out, runner=runner, platform=platform,
        serve=lambda app, **options: served.append(options),
    )
    return status, out.getvalue(), runner, served


CODE = str(Path(guard_install.__file__).resolve().parent.parent)  # where the package is, so the agent finds it


def plist(tmp_path):
    return tmp_path / "Library" / "LaunchAgents" / f"{LABEL}.plist"


@pytest.fixture(autouse=True)
def uid(monkeypatch):
    monkeypatch.setattr(guard_install.os, "getuid", lambda: 501)


def test_install_writes_the_agent_and_loads_it(tmp_path):
    status, out, runner, served = run(["--install"], tmp_path)
    assert status == 0 and served == [] and "--show-token" in out
    assert plistlib.loads(plist(tmp_path).read_bytes()) == {
        "Label": LABEL,
        "ProgramArguments": [sys.executable, "-m", "kinsign.guard", "--port", "8377", "--no-token-print"],
        "WorkingDirectory": CODE,
        "EnvironmentVariables": {"PYTHONPATH": CODE},
        "RunAtLoad": True,
        "KeepAlive": True,
        "ProcessType": "Background",
        "StandardOutPath": "/dev/null",
        "StandardErrorPath": "/dev/null",
    }
    assert runner.commands == [["launchctl", "bootstrap", "gui/501", str(plist(tmp_path))]]


def test_install_passes_on_messages_contacts_and_port(tmp_path, monkeypatch):
    (tmp_path / "book.json").write_text('[{"name": "Dana Park", "phones": ["+12015550119"]}]')
    monkeypatch.chdir(tmp_path)
    status, *_ = run(["--install", "--messages", "--contacts", "book.json", "--port", "9000"], tmp_path,
                     env={"KINSIGN_GUARD_TOKEN": "SECRETTOKEN", "GEMINI_API_KEY": "SECRETKEY"})
    assert status == 0
    data = plist(tmp_path).read_bytes()
    assert plistlib.loads(data)["ProgramArguments"][3:] == [
        "--port", "9000", "--no-token-print", "--messages", "--contacts", str(tmp_path / "book.json"),
    ]
    assert b"SECRET" not in data and b"Dana" not in data


def test_installing_again_unloads_the_old_one_first(tmp_path):
    run(["--install"], tmp_path)
    _, _, runner, _ = run(["--install"], tmp_path)
    assert runner.commands == [
        ["launchctl", "bootout", f"gui/501/{LABEL}"],
        ["launchctl", "bootstrap", "gui/501", str(plist(tmp_path))],
    ]


def test_a_failed_load_leaves_nothing_behind(tmp_path):
    status, out, *_ = run(["--install"], tmp_path, Launchctl(5))
    assert status == 2 and "nothing was installed" in out and not plist(tmp_path).exists()


def test_uninstall_unloads_and_removes(tmp_path):
    run(["--install"], tmp_path)
    status, out, runner, served = run(["--uninstall"], tmp_path)
    assert status == 0 and served == [] and not plist(tmp_path).exists()
    assert runner.commands == [["launchctl", "bootout", f"gui/501/{LABEL}"]]
    status, out, *_ = run(["--uninstall"], tmp_path, Launchctl(3))
    assert status == 0 and "log out" in out


@pytest.mark.parametrize("action", ["--install", "--uninstall"])
def test_only_on_a_mac(tmp_path, action):
    status, out, runner, served = run([action], tmp_path, platform="linux")
    assert status == 2 and out == guard_install.NOT_A_MAC + "\n"
    assert runner.commands == [] and served == [] and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("extra", ["--gemini", "--demo"])
def test_install_refuses_gemini_and_demo(tmp_path, extra):
    status, out, runner, served = run(["--install", extra], tmp_path, env={"GEMINI_API_KEY": "SECRETKEY"})
    assert status == 2 and extra in out and "SECRETKEY" not in out
    assert runner.commands == [] and served == [] and list(tmp_path.iterdir()) == []


def test_install_refuses_a_contacts_file_it_cannot_read(tmp_path):
    status, out, runner, _ = run(["--install", "--contacts", str(tmp_path / "none.json")], tmp_path)
    assert status == 2 and "contacts file" in out and runner.commands == [] and not plist(tmp_path).exists()


def test_show_token_prints_it_and_exits(tmp_path):
    status, out, runner, served = run(["--show-token"], tmp_path)
    token = (tmp_path / ".kinsign" / "guard-token").read_text().strip()
    assert (status, out, served, runner.commands) == (0, token + "\n", [], [])


def test_the_installed_helper_does_not_print_the_token(tmp_path):
    status, out, _, served = run(["--port", "8377", "--no-token-print"], tmp_path)
    token = (tmp_path / ".kinsign" / "guard-token").read_text().strip()
    assert status == 0 and served and token not in out


def test_the_installed_arguments_are_ones_the_helper_accepts(tmp_path):
    run(["--install", "--messages", "--messages-every", "60"], tmp_path)
    arguments = plistlib.loads(plist(tmp_path).read_bytes())["ProgramArguments"][3:]
    status, out, _, served = run(arguments, tmp_path)
    assert status == 0 and served and "Watching Messages" in out
