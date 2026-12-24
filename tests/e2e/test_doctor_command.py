"""`newflow doctor` as an AI calls it, with the real programs of this computer."""

import json
import os
import subprocess
import sys
from pathlib import Path

from newflow import config

NEWFLOW = Path(sys.executable).with_name("newflow.exe" if os.name == "nt" else "newflow")


def contents(folder: Path) -> dict[str, bytes]:
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def test_a_project_that_is_not_ready(project):
    settings = config.Config(unit=(config.Suite("pytest", paths=("тесты",)),))
    (project / ".newflow").mkdir()
    (project / ".newflow" / "config.toml").write_text(config.dumps(settings), encoding="utf-8")
    before = contents(project)
    run = subprocess.run([NEWFLOW, "doctor"], cwd=project / "src", capture_output=True, check=False)
    lines = run.stdout.decode().splitlines()
    assert (run.returncode, run.stderr) == (1, b"")
    assert any(line.startswith("fail block       ") for line in lines)
    assert any(line.startswith("warn unit        no test in тесты -> write a simple one there, `newflow show install` ") for line in lines)
    assert contents(project) == before  # it looks and changes nothing

    run = subprocess.run([NEWFLOW, "doctor", "--json"], cwd=project, capture_output=True, check=False)
    assert run.returncode == 1
    assert [check["name"] for check in json.loads(run.stdout.decode())] == [line[5:16].strip() for line in lines]
