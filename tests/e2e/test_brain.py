"""The installed command looks after the notes of a project whose path has a space and Russian letters."""

import os
import subprocess
import sys
from pathlib import Path

from newflow.brain import store
from newflow.brain.notes import Note

NEWFLOW = Path(sys.executable).with_name("newflow.exe" if os.name == "nt" else "newflow")


def test_brain_check(project):
    path = store.save(project, Note(title="Кнопка оплаты", files=["src/удалён.css"]))
    run = subprocess.run([NEWFLOW, "brain", "check"], cwd=project, capture_output=True, check=False)
    assert run.returncode == 0, run.stderr.decode()
    assert run.stdout.decode().splitlines() == [f"brain/lessons/{path.name}: files that no longer exist: src/удалён.css"]
