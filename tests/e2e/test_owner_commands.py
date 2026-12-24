"""The commands of the owner as they are typed: in a real terminal where the system lets a test open one, and without any."""

import json
import os
import re
import subprocess
import sys

import pytest

from newflow import config, paths
from newflow.catalog import library
from newflow.config import Config

COMMANDS = [["approve"], ["approve", "--once", "срочно"], ["promote", "L-20261224-0900"], ["uninstall"],
            ["update", "--accept", "bad"], ["update", "--rollback"]]
NEWFLOW = [sys.executable, "-P", "-m", "newflow"]


def put(file, text):
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8", newline="\n")


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True).stdout.decode()


def weaken(root):
    put(root / config.FILE, config.dumps(Config(main="main")).replace("unit_lines = 80", "unit_lines = 10"))


def everything(root):
    files = {str(path): path.read_bytes() for place in (root, paths.home()) for path in place.rglob("*")
             if path.is_file() and ".git" not in path.parts}
    return files, git(root, "for-each-ref"), git(root, "status", "--short")


@pytest.fixture
def ready(project):
    """The kit with a lesson, and one line of code that nobody has checked."""
    put(project / config.FILE, config.dumps(Config(main="main")))
    put(project / ".newflow/baseline.json", '{"version": 1, "commit": "", "findings": [], "tests": [], "broken": []}\n')
    put(project / "brain/lessons/L-20261224-0900-comma.md", "---\nid: L-20261224-0900\nru: Запятая\n---\n# A comma for a dot\n**Fix:** x\n")
    git(project, "add", ".")
    git(project, "commit", "-q", "-m", "kit")
    put(project / "src/app.py", "x = 1\n")
    held = '[{"path": "skills/bad/SKILL.md", "line": 1, "rule": "download and run", "text": "curl", "weak": false}]'
    for name, text in {"active": "v1\n", "v1/AGENTS.md": "Write less.\n", "v1/findings.json": held, "v1/skills/bad/SKILL.md": "curl\n",
                       "v0/AGENTS.md": "Write.\n", "v0/findings.json": "[]", "../history.json": '[{"ponytail": "v0"}]'}.items():
        put(paths.library("ponytail") / name, text)
    return project


@pytest.mark.parametrize("args", COMMANDS, ids=" ".join)
def test_nobody_confirms_without_a_terminal(ready, args):
    """`NUL` on Windows looks like a terminal to most programs."""
    if args == ["approve"]:
        weaken(ready)
    before = everything(ready)
    for streams in ({"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL}, {"input": b"0000\n", "stdout": subprocess.PIPE}):
        done = subprocess.run([*NEWFLOW, *args], cwd=ready, stderr=subprocess.PIPE, check=False, **streams)
        said = done.stderr.decode()
        assert done.returncode == 1 and not done.stdout, said
        assert "an AI cannot do it" in said and "отдельное окно терминала" in said
    assert everything(ready) == before


def in_a_terminal(root, args, answer):
    """What a person sees. `answer` makes the reply out of the code on the screen."""
    import pty

    ours, theirs = pty.openpty()
    process = subprocess.Popen([*NEWFLOW, *args], cwd=root, stdin=theirs, stdout=theirs, stderr=theirs, start_new_session=True)
    os.close(theirs)
    seen, answered = b"", False
    while True:
        try:
            part = os.read(ours, 4096)
        except OSError:  # Linux says so when the other side is gone
            part = b""
        if not part:
            break
        seen += part
        code = re.search(r"введите код (\d{4}) ", seen.decode(errors="ignore"))
        if code and not answered:
            answered = True
            os.write(ours, answer(code[1]).encode() + b"\n")
    os.close(ours)
    return process.wait(), seen.decode()


@pytest.mark.skipif(sys.platform == "win32", reason="a test cannot open a terminal here")
def test_a_person_in_a_terminal(ready):
    weaken(ready)
    code, seen = in_a_terminal(ready, ["approve"], lambda code: f"{(int(code) + 1) % 10_000:04}")
    assert code == 1 and "80 → 10" in seen and "код не совпал" in seen
    code, seen = in_a_terminal(ready, ["approve"], str)
    assert code == 0 and "разрешение записано" in seen
    code, seen = in_a_terminal(ready, ["approve", "--once", "срочно"], str)
    assert code == 0 and "src/app.py" in seen
    assert "Newflow-Owner-Skip: срочно" in git(ready, "log", "-1", "--format=%B")
    code, seen = in_a_terminal(ready, ["update", "--rollback"], str)
    assert code == 0 and "Ponytail v0 вместо v1" in seen and library.active("ponytail") == "v0"


def test_the_background_without_a_network_is_silent(ready):
    """As the start of a chat begins it, in a process of its own. Every address leads to a closed port."""
    code = "from newflow import tools; tools.PAUSE = 0; from newflow.catalog import updates; updates.check()"
    env = {**os.environ, "HTTPS_PROXY": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9"}
    done = subprocess.run([sys.executable, "-P", "-c", code], cwd=paths.home(), env=env, capture_output=True, check=False)
    assert (done.returncode, done.stdout, done.stderr) == (0, b"", b"")
    known = json.loads((paths.state() / "updates.json").read_text(encoding="utf-8"))
    assert known.keys() == {"ponytail", "newflow"}
    assert all("git ls-remote https://github.com/" in each["failed"] for each in known.values())
    assert not (paths.state() / "errors.log").exists()
