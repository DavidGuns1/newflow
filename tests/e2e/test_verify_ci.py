"""`newflow verify --ci` as GitHub Actions starts it: a process of its own, in a clone of its own."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from newflow import config, gitx
from newflow.config import Config

NEWFLOW = Path(sys.executable).with_name("newflow.exe" if os.name == "nt" else "newflow")
GREEN, RED = "## NEWFLOW: проверка пройдена", "## NEWFLOW: проверка не пройдена"
KEY = "ghp_" + "aB3dE6gH9jK2mN5pQ8sT1vW4yZ7012345678"


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, check=True).stdout.decode().strip()


def commit(root, name, text):
    (root / name).parent.mkdir(exist_ok=True)
    (root / name).write_text(text, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "x")
    return git(root, "rev-parse", "HEAD")


def pushed(root, tmp_path, before):
    """The exit code, the page, and what the process has printed."""
    event, summary = tmp_path / "event.json", tmp_path / "summary.md"
    event.write_text(json.dumps({"ref": "refs/heads/main", "before": before}), encoding="utf-8")
    env = {**os.environ, "GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": "push", "GITHUB_EVENT_PATH": str(event),
           "GITHUB_SHA": git(root, "rev-parse", "HEAD"), "GITHUB_STEP_SUMMARY": str(summary)}
    answer = subprocess.run([NEWFLOW, "verify", "--ci"], cwd=root, env=env, capture_output=True, check=False)
    return answer.returncode, summary.read_text(encoding="utf-8"), answer.stdout.decode().replace("\r\n", "\n"), answer.stderr.decode()


def test_only_github_can_ask(project):
    answer = subprocess.run([NEWFLOW, "verify", "--ci"], cwd=project, capture_output=True, check=False)
    assert answer.returncode == 1
    assert answer.stderr.decode().startswith("newflow: `newflow verify --ci` works only in GitHub Actions")


def test_the_page_says_why_nothing_was_checked(project, tmp_path):
    before = commit(project, gitx.SETTINGS, config.dumps(Config(main="main")))
    commit(project, "Прочти.md", "Привет\n")
    git(tmp_path, "clone", "-q", "--depth=1", project.as_uri(), "clone")
    code, page, out, err = pushed(tmp_path / "clone", tmp_path, before)
    assert (code, err) == (1, "")
    assert page.startswith(RED) and "this clone is shallow" in page and page.strip() in out


@pytest.mark.network
def test_a_text_is_searched_for_keys_and_nothing_else(project, tmp_path):
    """By gitleaks itself. The next commit has taken the key out, but it is still there for whoever opens the first one."""
    before = commit(project, gitx.SETTINGS, config.dumps(Config(main="main")))
    leak = commit(project, "Прочти.md", f"token = '{KEY}'\n")
    after = commit(project, "Прочти.md", "Привет\n")
    code, page, out, err = pushed(project, tmp_path, before)
    assert (code, err) == (1, "")
    assert page.startswith(RED) and page.strip() in out
    assert f"github-pat in Прочти.md:1, for .gitleaksignore: {leak}:Прочти.md:github-pat:1" in page
    assert KEY not in page + out
    commit(project, "Прочти.md", "Здравствуйте\n")
    code, page, out, err = pushed(project, tmp_path, after)
    assert (code, err) == (0, "")
    assert page.startswith(GREEN) and page.strip() in out
