"""`newflow done` with its real process in the background, also when that is killed. Only the checks are a fake."""

import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path

import pytest

from newflow import config, gitx, paths, proc, textio
from newflow.brain import store
from newflow.flow import Flow
from newflow.turn import draft, runs

NEWFLOW = Path(sys.executable).with_name("newflow.exe" if os.name == "nt" else "newflow")
FAKE = '''
import os
import time
from pathlib import Path

from newflow import gitx
from newflow.checks import engine
from newflow.checks.report import Report, Step

told = Path(os.environ["FAKE_CHECKS"])
commit = gitx.commit


def stay(place):
    end = time.monotonic() + 100
    while told.read_text() == place and time.monotonic() < end:
        told.with_name("reached").write_text(place)
        time.sleep(0.05)


def run_checks(request, note):
    note("unit")
    with told.with_name("times").open("a") as file:
        file.write("x")
    stay("checks")
    wish = told.read_text()
    if wish == "break":
        raise RuntimeError("boom")
    if wish == "die":
        print("out of memory", flush=True)
        os._exit(9)
    ok = wish != "fail"
    step = Step("unit", ok, {}, [] if ok else ["test_add: 3 is not 4"], [], 0.1)
    return Report(ok, request.change, request.tree, "", request.base, [step], 0.1, {}, [], [], [], "")


def slow_commit(*args):
    stay("before the commit")
    made = commit(*args)
    stay("after the commit")
    return made


engine.run_checks, gitx.commit = run_checks, slow_commit
'''
LESSON = """\
---
change: fix
ru: Сложение работает неправильно
keywords: [add, сложение]
---
# Adding gives a wrong sum
**Cause:** a sign.
**Fix:** the right sign.
"""


@pytest.fixture
def work(project: Path) -> Path:
    """The kit is installed, the code is changed, memory was asked, and the lesson is written."""
    textio.write_text(project / config.FILE, config.dumps(config.Config()))
    textio.write_text(project / ".gitignore", ".newflow/local/\n")
    git(project, "add", ".")
    git(project, "commit", "-qm", "kit")
    textio.write_text(project / "src/app.py", "def add(a, b):\n    return b + a\n")
    textio.write_text(project / draft.NAME, LESSON)
    with closing(Flow(project)) as flow:
        flow.add("recall", query="q", ids=[])
    return project


@pytest.fixture
def tell(work: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[str], None]]:
    """What the fake has to do from now on: pass, fail, break, die, or stay at a place."""
    textio.write_text(tmp_path / "fake/sitecustomize.py", FAKE)
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "fake"))
    monkeypatch.setenv("FAKE_CHECKS", str(tmp_path / "told"))
    yield (tmp_path / "told").write_text
    stop(work)


def stop(root: Path) -> None:
    """End what this test has left running."""
    for file in (paths.project_state(root) / "runs").glob("*"):
        status = runs.Run(file).status()
        if status.phase == "running" and status.pid:
            proc.kill_tree(status.pid)


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, check=True).stdout.decode().strip()


def begin(root: Path, *args: str, wait: str = "100") -> "subprocess.Popen[bytes]":
    # Not proc.run: that would end the process in the background together with the command
    return subprocess.Popen([NEWFLOW, "done", *args], cwd=root, env={**os.environ, "NEWFLOW_WAIT": wait}, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def end(command: "subprocess.Popen[bytes]") -> tuple[int | None, str]:
    out, errors = command.communicate(timeout=110)
    return command.returncode, (out + errors).decode()


def reach(tmp_path: Path, place: str) -> None:
    last = time.monotonic() + 100
    while not ((file := tmp_path / "reached").exists() and file.read_text() == place):
        assert time.monotonic() < last, f"the process has not come to the place {place!r}"
        time.sleep(0.05)


def left(root: Path) -> tuple[int, int, bool, str]:
    """Commits after "kit", lessons, whether the draft is there, what is not committed."""
    return (int(git(root, "rev-list", "--count", "HEAD")) - 2, len(store.note_files(root / "brain")), draft.path(root).exists(),
            git(root, "status", "--short"))


def times(tmp_path: Path) -> int:
    return len((tmp_path / "times").read_text())


BEFORE, AFTER = (0, 0, True, "M src/app.py"), (1, 1, False, "")


def test_the_checks_pass(work, tell):
    tell("pass")
    code, text = end(begin(work))
    assert (code, "Done. Committed as " in text) == (0, True)
    assert left(work) == AFTER
    [note] = store.note_files(work / "brain")
    assert git(work, "log", "-1", "--format=%s%n%(trailers)") == (
        f"fix: Adding gives a wrong sum\nNewflow-Change: fix\nNewflow-Lesson: {store.notes.load(note).id}")
    code, text = end(begin(work))
    assert (code, "nothing to check" in text) == (1, True)


def test_documentation_needs_no_checks(work, tell, tmp_path):
    git(work, "checkout", "-q", "src/app.py")
    draft.path(work).unlink()
    textio.write_text(work / "README.md", "# Sums\n")
    tell("fail")
    code, text = end(begin(work, "--message", "How to add"))
    assert (code, "Done. Committed as " in text, (tmp_path / "times").exists()) == (0, True, False)
    assert (left(work), git(work, "log", "-1", "--format=%s")) == ((1, 0, False, ""), "docs: How to add")


def test_the_checks_fail(work, tell):
    tell("fail")
    code, text = end(begin(work))
    assert (code, "test_add: 3 is not 4" in text, "`unit` failed" in text) == (1, True, True)
    assert left(work) == BEFORE


@pytest.mark.parametrize(("how", "said"), [("break", "RuntimeError: boom"), ("die", "interrupted at `unit`")])
def test_the_checks_crash(work, tell, how, said):
    tell(how)
    code, text = end(begin(work))
    assert (code, said in text, "out of memory" in text) == (1, True, how == "die")
    assert left(work) == BEFORE
    tell("pass")
    assert end(begin(work))[0] == 0
    assert left(work) == AFTER


@pytest.mark.parametrize(("place", "commits", "lessons", "checked"), [
    ("checks", 0, 0, 2), ("before the commit", 0, 1, 1), ("after the commit", 1, 1, 1)])
def test_a_process_that_is_killed_leaves_nothing_half_done(work, tell, tmp_path, place, commits, lessons, checked):
    tell(place)
    assert end(begin(work, wait="0"))[0] == 3
    reach(tmp_path, place)
    assert left(work)[:3] == (commits, lessons, True)
    run = runs.latest(work)
    assert run is not None
    proc.kill_tree(run.status().pid)
    tell("pass")
    code, text = end(begin(work))
    assert (code, "Done. Committed as " in text) == (0, True)
    assert (left(work), times(tmp_path), runs.latest(work)) == (AFTER, checked, run)
    assert (work / "brain/log.md").read_text(encoding="utf-8").count("готово") == 1


def test_chats_that_finish_at_the_same_time_share_one_run(work, tell, tmp_path):
    tell("checks")
    for code, text in [end(chat) for chat in [begin(work, wait="0") for _ in range(3)]]:
        assert (code, "--wait" in text, "locked" in text) == (3, True, False)
    assert left(work) == BEFORE
    tell("pass")
    assert end(begin(work, "--wait"))[0] == 0
    assert (left(work), times(tmp_path)) == (AFTER, 1)
    assert len(list((paths.project_state(work) / "runs").iterdir())) == 1


def test_an_edit_during_the_checks(work, tell, tmp_path):
    """Another chat goes on working: what it has written now is not checked, so nothing is committed."""
    tell("checks")
    assert end(begin(work, wait="0"))[0] == 3
    reach(tmp_path, "checks")
    textio.write_text(work / "src/app.py", "def add(a, b):\n    return 4\n")
    tell("pass")
    code, text = end(begin(work, "--wait"))
    assert (code, "src/app.py" in text) == (1, True)
    assert left(work) == BEFORE
    assert gitx.head(work) == git(work, "rev-parse", "main")
