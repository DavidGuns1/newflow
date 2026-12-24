"""From a task to the text of a role with the installed command, in a project whose path has a space and Russian letters."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from newflow import paths

NEWFLOW = Path(sys.executable).with_name("newflow.exe" if os.name == "nt" else "newflow")
ROLE = "---\nname: planner\ndescription: Plans large features — step by step\ntools: Read, Grep\n---\n\n# Планировщик ✓\nPlan.\n"


def newflow(cwd: Path, *args: str) -> tuple[int, str, str]:
    run = subprocess.run([NEWFLOW, *args], cwd=cwd, capture_output=True, check=False)
    return run.returncode, *(stream.decode().replace("\r\n", "\n") for stream in (run.stdout, run.stderr))


@pytest.fixture
def role(project) -> Path:
    for name in ("ecc", "ponytail"):
        folder = paths.library(name) / "v1.0.0"
        folder.mkdir(parents=True)
        (folder / "findings.json").write_text(json.dumps([]), encoding="utf-8")
        (paths.library(name) / "active").write_text("v1.0.0\n", encoding="utf-8")
    path = paths.library("ecc") / "v1.0.0" / "agents" / "planner.md"
    path.parent.mkdir()
    path.write_text(ROLE, encoding="utf-8", newline="\n")
    return path


def test_a_task_leads_to_the_text_of_a_role(project, role):
    assert newflow(project, "find", "plan a large feature") == (
        0, "agent planner (read-only): Plans large features — step by step\n", "")
    assert newflow(project, "show", "planner") == (0, f"folder: {role.parent}\n\n{ROLE}", "")
    assert newflow(project, "map") == (0, "agent (1):\nplanner\n", "")
    assert newflow(project, "show", "nobody")[0] == 1
    assert (paths.state() / "catalog.db").is_file()
    assert not (paths.state() / "errors.log").exists()


@pytest.mark.parametrize(("name", "title"), [
    ("flow", "# How to run a large task\n"), ("install", "# What is left to do after `newflow install`\n")])
def test_our_own_texts(project, name, title):
    code, out, err = newflow(project, "show", name)
    assert (code, err) == (0, "")
    assert out.startswith(title)
