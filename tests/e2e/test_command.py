"""The installed `newflow` command itself."""

import os
import subprocess
import sys
from pathlib import Path

from newflow import __version__

NEWFLOW = Path(sys.executable).with_name("newflow.exe" if os.name == "nt" else "newflow")


def newflow(cwd: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run([NEWFLOW, *args], cwd=cwd, capture_output=True, check=False)


def test_the_command_answers_in_a_folder_with_a_russian_name(project):
    assert newflow(project, "--version").stdout.split() == [b"newflow", __version__.encode()]
    wrong = newflow(project, "установи")
    assert wrong.returncode == 2
    assert "newflow: unknown command: установи" in wrong.stderr.decode()
    assert "run-checks" in wrong.stderr.decode()
