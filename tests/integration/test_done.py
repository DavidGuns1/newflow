"""`newflow done`: what it refuses, what it asks the checks for, whose result it shows. No process is started here."""

import argparse
import json
import os
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from newflow import config, gitx, paths, proc, textio, tools
from newflow.brain import store
from newflow.checks import analysers, engine
from newflow.checks.report import Report, Request
from newflow.commands import run_checks
from newflow.errors import NewflowError
from newflow.flow import Flow
from newflow.install import detect
from newflow.turn import done, draft, finish, runs
from newflow.turn.done import Wishes
from newflow.turn.runs import Run, Status

LESSON = """\
---
change: fix
ru: Сложение работает неправильно
keywords: [add, сложение]
proof: [src/a.css=tests/a.py::test_a]
---
# Adding gives a wrong sum
**Cause:** a sign.
**Fix:** the right sign.
"""
NOTHING = Wishes()
TYPO = Wishes(change="fix", no_lesson="only a typo")


def git(root: Path, *args: str, code: int = 0) -> str:
    run = subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=root, capture_output=True, check=False)
    assert run.returncode == code, run.stderr.decode()
    return run.stdout.decode().strip()


def write(root: Path, name: str, text: str) -> None:
    textio.write_text(root / name, text)


@pytest.fixture(autouse=True)
def plan(monkeypatch: pytest.MonkeyPatch) -> None:
    """Which files are code is decided by `checks.changes`, and these tests are not about that."""
    def needs(root: Path, old: str, new: str, change: str) -> SimpleNamespace:
        found = gitx.diff(root, old, new)
        code = [change for change in found if change.path.startswith("src/")]
        return SimpleNamespace(code=code, proof=[], nothing=all(change.path.endswith(".md") for change in found))

    monkeypatch.setattr(finish, "needs", needs)
    monkeypatch.setenv("NEWFLOW_WAIT", "0")


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[Request]:
    """What was asked for, instead of processes."""
    asked: list[Request] = []

    def start(run: Run, request: Request | None = None, step: str = "") -> None:
        if request:
            textio.write_text(run.folder / "request.json", request.to_json())
        asked.append(run.request())
        run.write(Status(step=step))

    monkeypatch.setattr(Run, "start", start)
    return asked


@pytest.fixture
def kit(project: Path) -> Path:
    """The kit is installed, and nothing is changed yet."""
    write(project, config.FILE, config.dumps(config.Config()))
    write(project, ".gitignore", ".newflow/local/\n")
    git(project, "add", ".")
    git(project, "commit", "-qm", "kit")
    return project


@pytest.fixture
def work(kit: Path) -> Path:
    """Changed code, and memory was asked."""
    write(kit, "src/app.py", "def add(a, b):\n    return b + a\n")
    row(kit, "recall", query="q", ids=[])
    return kit


def row(root: Path, kind: str, **data: Any) -> None:
    with closing(Flow(root)) as flow:
        flow.add(kind, **data)


def refused(root: Path, wishes: Wishes = NOTHING) -> list[str]:
    with pytest.raises(NewflowError) as caught:
        done.done(root, wishes)
    return caught.value.message.split("\n- ")[1:] or [caught.value.message]


def background(root: Path) -> int:
    """What the process of the newest run does, but in this one."""
    run = runs.latest(root)
    assert run is not None
    return run_checks.run(argparse.Namespace(folder=run.folder))


def checks(monkeypatch: pytest.MonkeyPatch, act: Callable[[Callable[[str], None]], None]) -> None:
    """The checks pass, unless `act` prevents it."""
    def run(request: Request, note: Callable[[str], None]) -> Report:
        note("unit")
        act(note)
        return report(Path(request.root))

    monkeypatch.setattr(engine, "run_checks", run)


def report(root: Path, ok: bool = True) -> Report:
    key = gitx.code_key(root, gitx.work_tree(root))
    return Report(ok=ok, change="fix", tree="", key=key, base="", steps=[], seconds=1, interface={}, tests=[], test_changes=[], unknown=[],
                  kit="")


# --- refusals -------------------------------------------------------------------------------------------------------------


def test_everything_that_is_missing_is_named_at_once(kit, started):
    write(kit, "src/app.py", "changed\n")
    git(kit, "switch", "-q", "--detach")
    said = refused(kit)
    assert [word in reason for word, reason in zip(("branch", draft.NAME, "newflow recall"), said, strict=True)] == [True] * 3
    assert draft.path(kit).exists()
    assert started == []


def test_a_draft_that_is_only_begun(work, started):
    write(work, draft.NAME, LESSON.replace("change: fix\n", "").replace("ru: Сл", "ru: Sl").replace("сложение", "sum"))
    assert [reason.split(": ")[1] for reason in refused(work)] == ["change", "keywords"]
    assert [reason.split(": ")[1] for reason in refused(work, Wishes(change="refactor", proof=("a.css",)))] == ["keywords", "proof"]
    assert started == []


def test_a_reason_instead_of_a_lesson(work, started):
    assert refused(work, Wishes(no_lesson="a typo"))[0].startswith("--change is missing")
    write(work, draft.NAME, LESSON)
    assert "--no-lesson" in refused(work, TYPO)[0]


def test_a_draft_that_lost_its_header(work):
    write(work, draft.NAME, "just text")
    [reason] = refused(work, Wishes(change="fix"))
    assert "Delete the file" in reason


def test_nothing_to_check(kit, started):
    assert "nothing to check" in refused(kit)[0]
    assert not draft.path(kit).exists()


def test_a_folder_without_the_kit(project):
    for call in (lambda: done.done(project, NOTHING), lambda: done.wait(project)):
        with pytest.raises(NewflowError, match="not installed"):
            call()


def test_conflicts_of_a_merge(work, started):
    git(work, "commit", "-qam", "mine")
    git(work, "switch", "-qc", "other", "HEAD~1")
    write(work, "src/app.py", "theirs\n")
    git(work, "commit", "-qam", "theirs")
    git(work, "merge", "main", code=1)
    assert "src/app.py" in refused(work, TYPO)[0]
    write(work, "src/app.py", "both\n")
    git(work, "add", ".")
    assert done.done(work, TYPO)[0] == 3
    assert len(started) == 1


def test_the_way_out_of_a_rebase(work, started):
    """git refuses `git switch` there, so the advice for a lost branch would be a dead end."""
    git(work, "commit", "-qam", "mine")
    git(work, "switch", "-qc", "other", "HEAD~1")
    write(work, "src/app.py", "theirs\n")
    git(work, "commit", "-qam", "theirs")
    git(work, "rebase", "main", code=1)
    reason = refused(work, TYPO)[0]
    assert "git rebase --abort" in reason and "git switch" not in reason
    git(work, "rebase", "--abort")
    git(work, "merge", "main", code=1)
    write(work, "src/app.py", "both\n")
    git(work, "add", ".")
    assert done.done(work, TYPO)[0] == 3


def test_a_lock_that_a_killed_git_has_left(work, started):
    lock = work / ".git" / "index.lock"
    lock.touch()
    assert "index.lock" in refused(work, TYPO)[0]
    lock.unlink()
    assert done.done(work, TYPO)[0] == 3


def test_a_file_that_was_a_link(work, started):
    """Where git knows no links, as on Windows, it would commit the whole text as the target of the link, and nobody could clone that."""
    git(work, "config", "core.symlinks", "false")
    target = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=work, input=b"README.md", capture_output=True, check=True).stdout
    for name in ("CLAUDE.md", "docs.md"):
        git(work, "update-index", "--add", "--cacheinfo", f"120000,{target.decode().strip()},{name}")
    git(work, "commit", "-qm", "links")
    git(work, "checkout", "--", "CLAUDE.md", "docs.md")
    write(work, "docs.md", "docs/README.md")  # another target is an ordinary change
    write(work, "CLAUDE.md", "# Rules\n\nAll of them.\n")
    [reason] = refused(work, TYPO)
    assert reason.startswith("CLAUDE.md is a link in git")
    git(work, "rm", "-q", "--cached", "CLAUDE.md")
    git(work, "add", "CLAUDE.md")
    assert refused(work, TYPO) == [reason], "a commit of single files would still write a link"
    git(work, "commit", "-qm", "CLAUDE.md is a file now")
    assert git(work, "ls-tree", "HEAD", "CLAUDE.md").startswith("100644")
    done.done(work, TYPO)
    assert len(started) == 1


def test_a_draft_that_came_with_the_repository(work, started):
    write(work, draft.NAME, LESSON)
    git(work, "add", "-f", draft.NAME)
    git(work, "commit", "-qm", "from a stranger", "--", draft.NAME)
    assert "not ignored" in refused(work)[0]


@pytest.mark.parametrize("flag", ["assume-unchanged", "skip-worktree"])
def test_a_private_change_that_git_was_told_to_hide(work, started, flag):
    write(work, "settings.ini", "password =\n")
    git(work, "add", "settings.ini")
    git(work, "commit", "-qm", "settings", "--", "settings.ini")
    git(work, "update-index", f"--{flag}", "settings.ini")
    assert done.done(work, TYPO)[0] == 3
    write(work, "settings.ini", "password = mine\n")
    [reason] = refused(work, TYPO)
    assert "settings.ini" in reason


def test_a_file_that_github_never_takes(work, started, monkeypatch):
    """Once it is in a commit, every push fails until somebody rewrites the history."""
    monkeypatch.setattr(done, "LARGEST", 1000)
    write(work, "data/старый.bin", "x" * 1001)
    git(work, "add", ".")
    git(work, "commit", "-qm", "the owner has it in git already")
    write(work, "src/app.py", "def add(a, b):\n    return b + a + 0\n")
    write(work, "data/модель.bin", "x" * 1001)
    write(work, "data/старый.bin", "y" * 1002)
    write(work, "data/small.bin", "x" * 1000)
    [reason] = refused(work, TYPO)
    assert "data/модель.bin" in reason and ".gitignore" in reason
    assert "старый" not in reason and "small" not in reason


# --- what came into the project after the kit ------------------------------------------------------------------------------


@pytest.mark.parametrize("name", [".env", "api/.env.production", "prod.env"])
def test_a_file_with_passwords_stays_out(work, started, name):
    """gitleaks knows the keys of services, not what people make up for their database: the name of the file has to be enough."""
    write(work, name, "DB_PASSWORD=lena1987\n")
    write(work, ".env.example", "DB_PASSWORD=\n")
    [reason] = refused(work, TYPO)
    assert reason.startswith(f"{name}: ") and "lena1987" not in reason
    assert reason.index(".gitignore") < reason.index("owner") < reason.index(".gitleaksignore"), "the easy way out for an AI stands last"
    write(work, ".gitignore", f".newflow/local/\n/{name}\n")
    assert done.done(work, TYPO)[0] == 3
    assert {name, ".env.example"} & gitx.files(work, started[0].tree).keys() == {".env.example"}


def test_a_file_with_passwords_that_git_has_already(work, started):
    """What was there before the kit is the decision of the owner, until it changes. A commit by hand on a branch decides nothing."""
    for name in (".env", "old.env", "gone.env"):
        write(work, name, "DB_PASSWORD=lena1987\n")
    git(work, "add", ".env", "old.env", "gone.env")
    git(work, "commit", "-qm", "from before", "--", ".env", "old.env", "gone.env")
    git(work, "switch", "-qc", "work")
    write(work, "new.env", "DB_PASSWORD=lena1987\n")
    git(work, "add", "new.env")
    git(work, "commit", "-qm", "by hand", "--", "new.env")
    write(work, ".env", "DB_PASSWORD=lena1988\n")
    (work / "gone.env").unlink()
    [reason] = refused(work, TYPO)
    assert reason.startswith(".env, new.env: ")
    git(work, "rm", "-q", "--cached", "--ignore-unmatch", "new.env")
    write(work, ".gitignore", ".newflow/local/\n/new.env\n")
    [reason] = refused(work, TYPO)
    line = reason.rpartition("a line `")[2].partition("`")[0]
    write(work, ".gitleaksignore", f"{line}\n")
    assert done.done(work, TYPO)[0] == 3
    assert "new.env" not in gitx.files(work, started[0].tree)


def test_a_repository_in_this_one(work, started):
    """In the commit it would be a number, and in every clone an empty folder."""
    git(work, "init", "-q", "ref/lib")
    write(work, "ref/lib/a.py", "x = 1\n")
    git(work / "ref/lib", "add", ".")
    git(work / "ref/lib", "commit", "-qm", "theirs")
    [reason] = refused(work, TYPO)
    assert reason.startswith("ref/lib is a git repository of its own") and reason.index(".gitignore") < reason.index("submodule")
    write(work, ".gitmodules", '[submodule "a library"]\n\tpath = ref/lib\n\turl = ../lib\n')
    assert done.done(work, TYPO)[0] == 3
    (work / ".gitmodules").unlink()
    write(work, ".gitignore", ".newflow/local/\n/ref/lib/\n")
    assert done.done(work, TYPO)[0] == 3
    git(work, "add", "-f", "ref/lib")
    git(work, "commit", "-qm", "the owner has it like this", "--", "ref/lib")
    write(work, "ref/lib/a.py", "x = 2\n")
    git(work / "ref/lib", "commit", "-qam", "theirs")
    assert done.done(work, TYPO)[0] == 3, "what was there before the kit is left alone"


@pytest.fixture
def empty(project: Path) -> Path:
    """The kit came before the first line of code."""
    git(project, "rm", "-rqf", "src")
    git(project, "commit", "-qm", "empty")
    write(project, gitx.BASELINE, json.dumps({"version": 1, "commit": gitx.head(project), "findings": [], "tests": [], "broken": []}))
    write(project, config.FILE, config.dumps(detect.config(project)))
    write(project, ".gitignore", ".newflow/local/\n")
    git(project, "add", ".")
    git(project, "commit", "-qm", "kit")
    row(project, "recall", query="q", ids=[])
    return project


def test_a_language_that_comes_later_gets_its_analysers_and_its_tests(empty, started, capsys):
    """Otherwise `static` would pass without them, and nobody would notice."""
    settings = textio.read_text(empty / config.FILE) or ""
    write(empty, "src/app.py", "x = 1\n")
    write(empty, "uv.lock", "")
    write(empty, "pyproject.toml", "")
    assert done.done(empty, TYPO)[0] == 3
    text = textio.read_text(empty / config.FILE) or ""
    found = config.parse(text)
    assert text.startswith(settings) and started[0].tree == gitx.work_tree(empty)
    assert [analyser.tool for analyser in found.static] == ["semgrep", "gitleaks", "ruff", "mypy"]
    assert [suite.paths for level in detect.LEVELS for suite in getattr(found, level)] == [(f"tests/{level}",) for level in detect.LEVELS]
    assert found.ci_setup == ("uv sync --locked",)
    said = capsys.readouterr().err
    assert f"New in {config.FILE}" in said and "[[static]] mypy; [[unit]] pytest tests/unit; " in said and "GitHub" not in said
    assert done.done(empty, TYPO)[0] == 3
    assert textio.read_text(empty / config.FILE) == text and "New in" not in capsys.readouterr().err


def test_packages_that_get_a_lock_file_later(empty, started, capsys):
    """GitHub has to install them, and the first `newflow done` may come earlier. What the owner has taken out stays out."""
    write(empty, "src/app.py", "x = 1\n")
    write(empty, "pyproject.toml", "")
    done.done(empty, TYPO)
    before = textio.read_text(empty / config.FILE) or ""
    assert "[ci]" not in before and "[ci]" not in capsys.readouterr().err
    write(empty, "uv.lock", "")
    done.done(empty, TYPO)
    after = textio.read_text(empty / config.FILE) or ""
    assert after == f'{before}\n[ci]\nsetup = ["uv sync --locked"]\n' and "after the kit: [ci] setup\n" in capsys.readouterr().err
    for settings in (after, before):
        write(empty, config.FILE, settings)
        git(empty, "commit", "-qm", "settings", "--", config.FILE)
    done.done(empty, TYPO)
    assert textio.read_text(empty / config.FILE) == before


@pytest.mark.parametrize("before", ["", "unit = []\n"])
def test_settings_that_people_have_written(empty, started, capsys, before):
    """Their line ends stay, `[ci]` stands only once, and a list in short form cannot go on at the end of the file."""
    settings = f'{before}main = "main"\n[ci]\nsetup = ["make"]\n'.replace("\n", "\r\n")
    (empty / config.FILE).write_bytes(settings.encode())
    write(empty, "web/package.json", '{"devDependencies": {"jest": "30"}}')
    write(empty, "web/package-lock.json", "{}")
    done.done(empty, TYPO)
    text, said = textio.read_text(empty / config.FILE) or "", capsys.readouterr().err
    assert ("[[unit]] jest tests/unit in web" in said, f"Missing in {config.FILE}" in said) == (True, bool(before))
    if before:
        assert text == settings
    else:
        assert text.startswith(settings) and "\n" not in text.replace("\r\n", "")
        assert config.parse(text).unit == (config.Suite("jest", paths=("tests/unit",), cwd="web"),)
        assert "add this to `[ci] setup` there: cd web && npm ci" in said


# --- memory ---------------------------------------------------------------------------------------------------------------


def test_memory_must_be_asked_after_every_done_but_not_after_a_pause(work, started):
    row(work, "settled", by="pause", until=time.time(), ref="")
    assert done.done(work, TYPO)[0] == 3
    row(work, "settled", by="done", until=time.time(), ref="")
    write(work, "src/app.py", "something else\n")
    assert "newflow recall" in refused(work, TYPO)[0]
    row(work, "recall", query="q", ids=[])
    assert done.done(work, TYPO)[0] == 3


def test_memory_matters_only_for_code(kit, started):
    write(kit, "data.bin", "x")
    assert done.done(kit, TYPO)[0] == 3
    assert started[0].recall is False


# --- the request ----------------------------------------------------------------------------------------------------------


def test_what_is_asked_for(work, started):
    write(work, draft.NAME, LESSON)
    row(work, "start", session="old", ide="cursor", source="")
    row(work, "edit", session="chat", ide="claude", path="src/app.py")
    before = time.time()
    code, text = done.done(work, Wishes(change="refactor", message="Sums", proof=("src/b.css=tests/b.py::test_b",)))
    assert (code, "newflow done --wait" in text) == (3, True)
    [request] = started
    assert (request.root, request.base, request.tree) == (str(work), gitx.head(work), gitx.work_tree(work))
    assert (request.change, request.message, request.draft, request.no_lesson) == ("refactor", "Sums", LESSON, "")
    assert request.proof == {"src/a.css": "tests/a.py::test_a", "src/b.css": "tests/b.py::test_b"}
    assert (request.session, request.ide, request.recall) == ("chat", "claude", True)
    assert before <= request.until <= time.time()
    assert runs.latest(work) == Run(runs.latest(work).folder)  # type: ignore[union-attr]


def test_an_edit_during_the_look_at_the_folder_does_not_count_as_checked(work, started, monkeypatch):
    real, looked = gitx.work_tree, []
    monkeypatch.setattr(gitx, "work_tree", lambda root: (looked.append(time.time()), real(root))[1])
    done.done(work, TYPO)
    assert started[0].until <= looked[0]


# --- without checks -------------------------------------------------------------------------------------------------------


def test_documentation_is_committed_without_checks(kit, started, monkeypatch):
    checks(monkeypatch, lambda note: pytest.fail("nothing here needs a check"))
    write(kit, "README.md", "# Проект\n")
    assert done.done(kit, Wishes(message="Проект описан"))[0] == 3
    assert (background(kit), done.wait(kit)[0]) == (0, 0)
    assert git(kit, "log", "-1", "--format=%s") == "docs: Проект описан"
    assert "Newflow-No-Lesson: " in git(kit, "log", "-1", "--format=%b")
    assert "документация" in (kit / "brain/log.md").read_text(encoding="utf-8")
    assert git(kit, "status", "--short") == ""
    assert "nothing to check" in refused(kit)[0]


KEY = "ghp_" + "aB3dE6gH9jK2mN5pQ8sT1vW4yZ7012345678"  # from pieces, so that nobody takes this file for a leak


@pytest.mark.parametrize("real", [False, pytest.param(True, marks=pytest.mark.network)])
def test_a_key_in_a_text_is_not_committed(kit, started, monkeypatch, real):
    """No test is needed there, but a key in it is as good as one in code. Others from before hold nobody who writes a text."""
    def played(job: analysers.Job, *args: object, **options: object) -> list[dict[str, Any]]:
        return [{"RuleID": "github-pat", "File": file.name, "StartLine": 2, "EndLine": 2}
                for file in job.root.glob("*.md") if KEY in file.read_text(encoding="utf-8")]

    if not real:
        monkeypatch.setattr(analysers.Job, "report", played)
        monkeypatch.setattr(tools, "gitleaks", lambda: Path("gitleaks"))
    write(kit, config.FILE, config.dumps(config.Config(static=(config.Analyser("gitleaks"), config.Analyser("command", command="exit 1")))))
    write(kit, "old.md", f"Old:\ntoken = {KEY}\n")
    write(kit, "past.md", f"Old:\ntoken = {KEY}  # gitleaks:allow\n")
    git(kit, "add", ".")
    git(kit, "commit", "-qm", "from before")
    head = gitx.head(kit)
    for name in ("README.md", "brain/handoffs/H-1.md"):
        write(kit, name, f"Access:\ntoken = {KEY}\n")
    assert (done.done(kit, NOTHING)[0], background(kit)) == (3, 1)
    code, text = done.wait(kit)
    assert (code, text.startswith("Nothing was committed")) == (1, True)
    assert "README.md:2: gitleaks github-pat: " in text and "README.md:github-pat:2 into .gitleaksignore" in text
    assert KEY not in text and "old.md" not in text
    assert (gitx.head(kit), (kit / "brain/log.md").exists()) == (head, False)
    write(kit, "README.md", f"Access:\ntoken = {KEY}  # gitleaks:allow\n")
    write(kit, "brain/handoffs/H-1.md", "Access: ask the owner\n")
    assert (done.done(kit, NOTHING)[0], background(kit)) == (3, 0)
    code, text = done.wait(kit)
    assert (code, git(kit, "status", "--short")) == (0, "")
    assert "gitleaks:allow hides github-pat in README.md:2" in text, "nobody else says that a key was let through"
    assert "old.md" not in text and "past.md" not in text


def test_a_decision_may_come_with_documentation(kit, started):
    write(kit, "README.md", "# SQLite\n")
    write(kit, draft.NAME, LESSON.replace("---\n#", "note: decision\n---\n#"))
    assert (done.done(kit, NOTHING)[0], background(kit)) == (3, 0)
    [path] = store.note_files(kit / "brain")
    assert path.parent.name == "decisions"
    assert f"Newflow-Lesson: {path.name[:15]}" in git(kit, "log", "-1", "--format=%b")
    assert not draft.path(kit).exists()


def test_documentation_that_a_hook_refuses(kit, started):
    write(kit, "README.md", "# x\n")
    hook = kit / ".git/hooks/pre-commit"
    textio.write_text(hook, "#!/bin/sh\necho no; exit 1\n")
    hook.chmod(0o755)
    for _ in range(2):
        assert (done.done(kit, NOTHING)[0], background(kit)) == (3, 1)
        code, text = done.wait(kit)
        assert (code, text.startswith("Nothing was committed.\n")) == (1, True)
        assert git(kit, "status", "--short") == "?? README.md"
    hook.unlink()
    assert (done.done(kit, NOTHING)[0], background(kit)) == (3, 0)


def test_what_is_checked_already(work, started):
    git(work, "switch", "-qc", "work")
    git(work, "commit", "-qam", "by hand")
    passed = report(work)
    assert done.done(work, TYPO)[0] == 3  # a commit by hand needs the checks as well
    textio.write_text(finish.report_file(work, passed.key), passed.to_json())
    runs.latest(work).stop("not this one")
    code, text = done.done(work, NOTHING)
    assert (code, "Nothing is left" in text, len(started)) == (0, True, 1)
    write(work, "brain/handoffs/H-1.md", "a note\n")
    assert (done.done(work, NOTHING)[0], background(work)) == (3, 0)
    assert git(work, "status", "--short") == ""


# --- whose result it is ---------------------------------------------------------------------------------------------------


@pytest.fixture
def going(work: Path, started: list[Request]) -> Iterator[Run]:
    """A run for the present code whose process is a harmless one."""
    assert done.done(work, TYPO)[0] == 3
    run = runs.latest(work)
    assert run is not None
    sleeper = subprocess.Popen([gitx._program(os.environ["PATH"]), "cat-file", "--batch"], cwd=work, stdin=subprocess.PIPE)
    run.write(Status(pid=sleeper.pid, step="unit"))
    started.clear()
    yield run
    sleeper.kill()
    sleeper.communicate()


def pid(run: Run) -> int:
    return run.status().pid


def test_a_second_done_joins_the_run(work, going, started):
    for wishes in (NOTHING, TYPO):
        code, text = done.done(work, wishes)
        assert (code, "unit" in text) == (3, True)
    assert (started, proc.alive(pid(going)), runs.latest(work)) == ([], True, going)


@pytest.mark.parametrize("what", ["file", "wish", "draft"])
def test_other_code_or_other_wishes_replace_the_run(work, going, started, what):
    number = pid(going)
    if what == "file":
        write(work, "src/app.py", "newer\n")
    if what == "draft":
        write(work, draft.NAME, LESSON)
    assert done.done(work, {"file": TYPO, "wish": Wishes("refactor", "other"), "draft": NOTHING}[what])[0] == 3
    assert len(started) == 1
    assert (going.status().phase, going.status().seen, proc.alive(number)) == ("stale", True, False)


def test_a_refused_call_does_not_stop_the_run(work, going):
    write(work, "src/app.py", "newer\n")
    refused(work)
    assert proc.alive(pid(going))


@pytest.mark.parametrize("sign", ["pid", "time"])
def test_a_run_without_a_sign_of_life(work, going, started, sign):
    """After a restart of the computer its pid may belong to another program, which must not be stopped."""
    stranger = pid(going)
    status = Status(step="unit", pid=stranger if sign == "time" else 2**22 + 4)
    going.write(status)
    if sign == "time":
        status.at = time.time() - 3600
        textio.write_json(going.folder / "status.json", vars(status))
    stored = textio.read_text(going.folder / "status.json")
    code, text = done.wait(work)
    assert (code, "interrupted" in text, "unit" in text) == (1, True, True)
    assert textio.read_text(going.folder / "status.json") == stored
    assert done.done(work, NOTHING)[0] == 3  # the same run once more
    assert (len(started), runs.latest(work), proc.alive(stranger)) == (1, going, True)


@pytest.mark.parametrize("hours", [-1, 1])
def test_a_run_that_was_killed_before_its_process_began(work, going, hours):
    """There is nobody to ask about, only the last sign of life. It lies ahead when the clock was set back since."""
    textio.write_json(going.folder / "status.json", vars(Status(step="start", at=time.time() + hours * 3600)))
    code, text = done.wait(work)
    assert (code, "interrupted" in text) == (1, True)


def test_a_process_that_gets_no_time_is_not_dead(work, going, started, monkeypatch):
    """On a busy computer, or after its sleep, the last sign of life is old. It is the same process all the same."""
    monkeypatch.setattr(runs, "SILENCE", -1)
    assert (done.wait(work)[0], done.done(work, NOTHING)[0]) == (3, 3)
    assert (started, proc.alive(pid(going))) == ([], True)


@pytest.mark.parametrize("there", [True, False])
def test_a_process_that_has_not_begun_yet(work, monkeypatch, there):
    """A busy computer may need a minute to start Python. One that has ended at once is not waited for."""
    monkeypatch.setattr(proc, "spawn", lambda *args: os.getpid() if there else 2**22 + 4)
    if there:
        monkeypatch.setattr(runs, "SILENCE", -1)
    code, text = done.done(work, TYPO)
    assert (code, "interrupted" in text) == ((3, False) if there else (1, True))


def test_a_run_that_ends_between_two_looks(work, going, monkeypatch):
    """Its state is read, it writes the result and ends, and only then we ask whether it is alive."""
    def alive(pid: int, seen: float | None = None) -> bool:
        going.write(Status("passed", pid=pid, text="Done."))
        return False

    monkeypatch.setattr(proc, "alive", alive)
    assert done.wait(work) == (0, "Done.")
    assert (going.status().phase, going.status().seen) == ("passed", True)


def test_a_failure_is_shown_once_and_then_checked_again(work, going, started):
    textio.write_text(going.folder / "report.json", report(work, ok=False).to_json())
    going.write(Status("failed", text="`unit` failed"))
    assert done.done(work, NOTHING) == (1, "FAILED: fix, 1 s\n`unit` failed")
    assert started == []
    assert done.done(work, TYPO)[0] == 3
    assert (len(started), runs.latest(work) == going) == (1, False)


def test_after_a_refused_commit_the_checks_do_not_repeat(work, going, started):
    textio.write_text(going.folder / "report.json", report(work).to_json())
    going.write(Status("failed", seen=True, text="a hook said no"))
    before = going.request().until
    assert done.done(work, NOTHING)[0] == 3
    assert (len(started), runs.latest(work)) == (1, going)
    assert started[0].until > before


def test_wait_shows_a_result_once(work, going):
    going.write(Status("passed", text="Done."))
    assert done.wait(work) == (0, "Done.")
    with pytest.raises(NewflowError, match="no new result.*shown before: Done"):  # another chat may have waited for it as well
        done.wait(work)


@pytest.mark.parametrize("command", [done.wait, lambda root: done.done(root, NOTHING)])
def test_the_first_words_come_before_the_wait(work, going, monkeypatch, capsys, command):
    """Codex shows after ten seconds what a command has said so far, and lets it go on by itself."""
    said = []

    def sleep(seconds: float) -> None:
        said.append(capsys.readouterr().err)
        if len(said) == 3:
            going.write(Status("passed", text="Done."))

    monkeypatch.setenv("NEWFLOW_WAIT", "60")
    monkeypatch.setattr(time, "sleep", sleep)
    assert command(work) == (0, "Done.")
    assert ("`newflow done --wait`" in said[0], "`yield_time_ms` 30000" in said[0], said[1:]) == (True, True, ["", ""])
    assert capsys.readouterr().err == ""


def test_a_result_that_is_there_needs_no_wait(work, going, capsys):
    going.write(Status("passed", text="Done."))
    assert done.wait(work) == (0, "Done.")
    assert capsys.readouterr().err == ""


def test_wait_without_any_run(kit):
    with pytest.raises(NewflowError, match="no checks"):
        done.wait(kit)


def test_a_run_of_another_version_of_the_kit_is_no_answer(work, going, started):
    textio.write_text(going.folder / "request.json", "{}")
    assert done.done(work, TYPO)[0] == 3
    assert len(started) == 1


def test_a_commit_that_is_going_on_is_not_disturbed(work, going, started, monkeypatch):
    monkeypatch.setattr(runs, "alone", busy)
    assert done.done(work, TYPO)[0] == 3
    assert started == []


def busy(root: Path, seconds: float) -> Any:
    raise runs.Busy("busy")


# --- the process in the background ------------------------------------------------------------------------------------------


def test_from_the_first_call_to_the_commit(work, started, monkeypatch):
    checks(monkeypatch, lambda note: None)
    write(work, draft.NAME, LESSON)
    write(work, "src/a.css", "a {}\n")
    assert (done.done(work, NOTHING)[0], background(work)) == (3, 0)
    run = runs.latest(work)
    assert run is not None
    assert (run.status().phase, run.status().pid, run.report() is not None) == ("passed", os.getpid(), True)
    code, text = done.wait(work)
    assert (code, text.startswith("PASSED: fix, 1 s\nDone. Committed as ")) == (0, True)
    assert git(work, "status", "--short") == ""


def test_signs_of_life_go_on_after_one_that_failed(work, started, monkeypatch):
    seen: dict[float, str] = {}
    here, real, refused = threading.current_thread(), Run.status, []

    def status(run: Run) -> Status:
        if threading.current_thread() is not here and not refused:
            refused.append(True)
            raise PermissionError(13, "another program has the file open")
        return real(run)

    def watch(note: Callable[[str], None]) -> None:
        end = time.monotonic() + 60
        while len(seen) < 4 and time.monotonic() < end:
            status = runs.latest(work).status()  # type: ignore[union-attr]
            seen[status.at] = status.step

    checks(monkeypatch, watch)
    monkeypatch.setattr(runs, "BEAT", 0.05)
    monkeypatch.setattr(Run, "status", status)
    assert (done.done(work, TYPO)[0], background(work)) == (3, 0)
    assert (len(seen), set(seen.values()), refused) == (4, {"unit"}, [True])


@pytest.mark.parametrize("by", ["a newer run", "the same run"])
@pytest.mark.parametrize("then", ["it goes on", "it breaks"])
def test_a_process_that_was_taken_for_dead_keeps_silent(work, started, monkeypatch, by, then):
    """Its `done` was killed before it could write down the number of the process, and a minute later came another."""
    def sleep(note: Callable[[str], None]) -> None:
        run = runs.latest(work)
        assert run is not None
        if by == "a newer run":
            run = runs.create(work, replace(run.request(), id=runs.new_id(work)))
        run.write(Status(step="ours", pid=4321, text="of the other process"))
        if then == "it breaks":
            raise RuntimeError("boom")

    checks(monkeypatch, sleep)
    head = gitx.head(work)
    assert (done.done(work, TYPO)[0], background(work)) == (3, 1)
    run = runs.latest(work)
    assert run is not None
    assert (run.status().step, run.status().pid, run.status().text) == ("ours", 4321, "of the other process")
    assert (gitx.head(work), (work / "brain/log.md").exists()) == (head, False)


def test_a_run_that_is_stopped_before_its_process_begins(work, started, monkeypatch):
    checks(monkeypatch, lambda note: pytest.fail("it was stopped"))
    done.done(work, TYPO)
    run = runs.latest(work)
    assert run is not None
    run.stop("enough")
    assert (background(work), run.status().phase) == (1, "stale")


@pytest.mark.parametrize(("error", "said"), [
    (NewflowError("no pytest here", "uv add pytest"), "no pytest here\nuv add pytest"), (RuntimeError("boom"), "RuntimeError: boom")])
def test_checks_that_cannot_run(work, started, monkeypatch, error, said):
    def act(note: Callable[[str], None]) -> None:
        raise error

    checks(monkeypatch, act)
    assert (done.done(work, TYPO)[0], background(work)) == (3, 1)
    code, text = done.done(work, NOTHING)
    assert (code, said in text, len(started)) == (1, True, 1)
    assert (paths.state() / "errors.log").exists() == isinstance(error, RuntimeError)
    assert (done.done(work, TYPO)[0], len(started)) == (3, 2)


# --- how long one call waits ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("given", "ides", "seconds"), [
    ("7.5", ["codex"], 7.5), ("0", [], 0), ("", [], 100), ("", ["codex", "claude"], 100), ("", ["claude", "codex"], 25)])
def test_the_patience_of_one_call(kit, monkeypatch, given, ides, seconds):
    monkeypatch.setenv("NEWFLOW_WAIT", given)
    with closing(Flow(kit)) as flow:
        for ide in ides:
            flow.add("edit", session="s", ide=ide, path="x")
        flow.add("recall", query="q", ids=[])  # a command, not a hook
        assert done._patience(flow) == seconds


@pytest.mark.parametrize("given", ["long", "nan", "1e400", "-1"])
def test_a_wrong_patience_is_named(work, monkeypatch, given):
    monkeypatch.setenv("NEWFLOW_WAIT", given)
    with pytest.raises(NewflowError, match="NEWFLOW_WAIT"):
        done.done(work, NOTHING)


# --- runs -------------------------------------------------------------------------------------------------------------------


def test_old_runs_go_and_the_newest_is_the_last_one(kit):
    request = Request(id="", root=str(kit), base="", tree="", change="fix", proof={}, until=0, recall=True, draft="", no_lesson="x",
                      message="", session="", ide="")
    made = [runs.create(kit, Request(**{**vars(request), "id": runs.new_id(kit)})) for _ in range(runs.KEEP + 3)]
    assert runs.latest(kit) == made[-1]
    assert [run.folder.exists() for run in made] == [False] * 3 + [True] * runs.KEEP


def test_what_was_recorded_before_the_clock_was_set_back(work, started):
    """Two systems on one computer read its clock differently. A result from the future answers for nothing, and covers nothing."""
    ahead = datetime.now(UTC) + timedelta(hours=1)
    old = runs.create(work, Request(
        id=f"{ahead:%Y%m%d-%H%M%S-%f}", root=str(work), base="", tree=gitx.work_tree(work), change="fix", proof={},
        until=ahead.timestamp(), recall=True, draft="", no_lesson="x", message="", session="", ide=""))
    old.write(Status("passed", seen=True, text="Done with something else."))
    row(work, "settled", at=ahead.timestamp(), by="done", until=ahead.timestamp(), ref="")
    row(work, "edit", session="chat", ide="claude", path="src/app.py")
    row(work, "recall", query="q", ids=[])
    with closing(Flow(work)) as flow:
        assert list(flow.edits("chat")) == ["src/app.py"]
    code, text = done.done(work, TYPO)
    assert (code, "something else" in text) == (3, False)
    assert runs.latest(work).request() == started[0]  # type: ignore[union-attr]


def test_a_status_that_cannot_be_read(work, going):
    textio.write_text(going.folder / "status.json", "{")
    assert going.status().phase == "crashed"


def test_only_one_process_has_the_lock(kit):
    with runs.alone(kit, 1), pytest.raises(runs.Busy), runs.alone(kit, 0.1):
        pass
    with runs.alone(kit, 1):
        pass
