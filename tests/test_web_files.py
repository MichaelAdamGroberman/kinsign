"""The files the screens are built from must match the Python models."""
import runpy
from pathlib import Path

SCRIPT = Path(__file__).parent.parent / "scripts" / "write_web_files.py"


def test_web_files_are_current():
    for path, text in runpy.run_path(str(SCRIPT))["files"]().items():
        assert path.exists() and path.read_text() == text, f"run scripts/write_web_files.py: {path.name}"
