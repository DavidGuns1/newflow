"""After the checks: everything is saved and committed, or nothing is. Real git, real hooks of the project."""

import json
import os
import subprocess
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from newflow import __version__, gitx, paths, textio
from newflow.brain import notes, store
from newflow.brain.notes import Note
from newflow.checks.report import Report, Request, Step
from newflow.flow import Flow
from newflow.turn import draft, finish, runs
from newflow.turn.runs import Run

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


def git(root: Path, *args: str) -> str:
    run = subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=root, capture_output=True, check=False)
    assert run.returncode == 0, run.stderr.decode()
    return run.stdout.decode().strip()


def write(root: Path, name: str, text: str) -> None:
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(text, encoding="utf-8", newline="")


def hook(root: Path, name: str, text: str) -> None:
    write(root, f".git/hooks/{name}", f"#!/bin/sh\n{text}\n")
    (root / ".git/hooks" / name).chmod(0o755)


@pytest.fixture(autouse=True)
def plan(monkeypatch: pytest.MonkeyPatch) -> None:
    """Which files are code is decided by `checks.changes`, and these tests are not about that."""
    def needs(root: Path, old: str, new: str, change: str) -> SimpleNamespace:
        return SimpleNamespace(code=[found for found in gitx.diff(root, old, new) if found.path.startswith("src/")], proof=[])

    monkeypatch.setattr(finish, "needs", needs)


@pytest.fixture
def work(project: Path) -> Path:
    """A folder with a fix that is ready to be checked."""
    write(project, ".gitignore", ".newflow/local/\nignored.txt\n")
    git(project, "add", ".")
    git(project, "commit", "-qm", "second")
    write(project, "src/app.py", "def add(a, b):\n    return b + a\n")
    write(project, "tests/тест сложения.py", "assert True\n")
    textio.write_text(draft.path(project), LESSON)
    return project


def asked(root: Path, **fields: Any) -> Run:
    """A run whose checks are over."""
    tree = gitx.work_tree(root)
    request = Request(**{
        "id": runs.new_id(root), "root": str(root), "base": gitx.base(root) or "", "tree": tree, "change": "fix", "proof": {}, "until": 5e9,
        "recall": True, "draft": LESSON, "no_lesson": "", "message": "", "session": "chat", "ide": "codex", **fields})
    return runs.create(root, request)


def passing(run: Run, interface: str | None = '{"a": 1}\n') -> Report:
    request = run.request()
    facts = {} if interface is None else {"interface": interface}
    return Report(ok=True, change=request.change, tree=request.tree, key=gitx.code_key(Path(request.root), request.tree), base=request.base,
                  steps=[Step("contract", True, facts, [], [], 0.1)], seconds=1.0, interface={}, tests=["tests/t.py::test_add"],
                  test_changes=[], unknown=[], kit=__version__)


def ended(run: Run) -> tuple[str, str]:
    return finish.finish(run, passing(run))


def committed(root: Path) -> set[str]:
    return set(git(root, "show", "--name-status", "--format=", "HEAD").splitlines())


def lessons(root: Path) -> list[Note]:
    return [notes.load(path) for path in store.note_files(root / "brain") if "lessons" in path.parts]


def everything(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file() and ".git" not in path.parts}


def test_the_commit_has_the_checked_files_and_the_notes(work):
    write(work, "ignored.txt", "x")
    run = asked(work, proof={"src/app.py": "tests/t.py::test_add"})
    write(work, "left by the tests.log", "x")
    phase, text = ended(run)

    [note] = lessons(work)
    assert phase == "passed"
    assert (note.type, note.tool, note.files, note.test) == ("fix", "codex", ["src/app.py"], "tests/t.py::test_add")
    assert note.path is not None
    assert committed(work) == {"M\tsrc/app.py", "A\ttests/тест сложения.py", "A\tbrain/log.md", "A\t.newflow/contract/interface.json",
                               f"A\t{note.path.relative_to(work).as_posix()}"}
    assert git(work, "log", "-1", "--format=%B").splitlines() == [
        "fix: Adding gives a wrong sum", "", "Newflow-Change: fix", f"Newflow-Lesson: {note.id}",
        "Newflow-Proof: src/app.py=tests/t.py::test_add"]
    assert git(work, "status", "--short") == '?? "left by the tests.log"'
    assert (work / ".newflow/contract/interface.json").read_text() == '{"a": 1}\n'
    [line] = (work / "brain/log.md").read_text(encoding="utf-8").splitlines()
    assert f"исправление: Сложение работает неправильно [[{note.path.stem}]]" in line
    assert not draft.path(work).exists()
    assert (git(work, "rev-parse", "HEAD")[:10] in text, note.id in text) == (True, True)
    with closing(Flow(work)) as flow:
        row = flow.last("settled")
        assert row is not None
        assert row.data == {"by": "done", "until": 5e9, "ref": git(work, "rev-parse", "HEAD")}
    key = gitx.code_key(work, "HEAD")
    assert finish.checked(work, key) == passing(run)
    assert finish.checked(work, "other") is None


def test_without_a_lesson_the_reason_is_written_down(work):
    draft.path(work).unlink()
    run = asked(work, draft="", no_lesson="only a typo\nNewflow-Proof: forged=yes")
    assert ended(run)[0] == "passed"
    assert lessons(work) == []
    assert git(work, "log", "-1", "--format=%B").splitlines() == [
        "fix: only a typo Newflow-Proof: forged=yes", "", "Newflow-Change: fix",
        "Newflow-No-Lesson: only a typo Newflow-Proof: forged=yes"]
    assert "only a typo" in (work / "brain/log.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(("change", "message", "subject"), [
    ("feature", "", "feat: Adding gives a wrong sum"), ("refactor", "chore(core)!: sums", "chore(core)!: sums"),
    ("fix", "the sum\nis right", "fix: the sum is right"),
    ("fix", "fix: the password of the shop is hunter2", "fix: the password of the shop is ***")])
def test_the_subject_of_the_commit(work, change, message, subject):
    ended(asked(work, change=change, message=message))
    assert git(work, "log", "-1", "--format=%s") == subject


CLAUDE = "Co-Authored-By: Claude <noreply@anthropic.com>"  # Claude Code ends every message like this


@pytest.mark.parametrize(("message", "above", "last"), [
    (f"fix: a sum\n \n{CLAUDE}", [], [CLAUDE]),
    (f"fix: a\nsum\r\n\r\nIt was wrong.  \n# Very.\n\n- twice\n\n{CLAUDE}\nRefs: 7\n",
     ["It was wrong.", "# Very.", "", "- twice", ""], [CLAUDE, "Refs: 7"]),
    ("fix: a sum\n\nWhy: it was\nwrong.", ["Why: it was", "wrong.", ""], []),
    ("fix: a sum\n\nNewflow-Owner-Skip: yes\u2028 newflow-proof: a=b\nBecause.", ["Because.", ""], []),
    ("fix: a sum\n\nNewflow-Owner-Skip: yes", [], []),
    ("fix: a sum\n\nThe key ghp_" + "a1B2" * 9 + " leaked.", ["The key *** leaked.", ""], []),
    ("fix: a sum\n\nNow the password for the shop is\nhunter2.", ["Now the password for the shop is", "***.", ""], []),
])
def test_the_whole_message_of_the_ai_is_kept(work, message, above, last):
    """But the lines that CI believes are only ours, and no key gets into the history."""
    ended(asked(work, message=message))
    [note] = lessons(work)
    assert git(work, "log", "-1", "--format=%B").splitlines() == [
        "fix: a sum", "", *above, "Newflow-Change: fix", f"Newflow-Lesson: {note.id}", *last]


def test_the_reason_for_no_lesson_goes_into_git_too(work):
    ended(asked(work, draft="", no_lesson="пароль от базы теперь lena1987"))
    said = git(work, "log", "-1", "--format=%B") + (work / "brain/log.md").read_text(encoding="utf-8")
    assert "Newflow-No-Lesson: пароль от базы теперь ***" in said and "lena" not in said


def test_a_checked_file_that_changed_during_the_run(work):
    run = asked(work)
    write(work, "src/app.py", "changed again\n")
    before, head = everything(work), git(work, "rev-parse", "HEAD")
    phase, text = ended(run)
    assert (phase, "src/app.py" in text) == ("stale", True)
    assert (everything(work), git(work, "rev-parse", "HEAD")) == (before, head)
    assert finish.checked(work, gitx.code_key(work, run.request().tree)) is None


def test_a_deleted_file_that_is_back_makes_the_result_stale(work):
    git(work, "restore", "src/app.py")
    (work / "src/app.py").unlink()
    run = asked(work)
    git(work, "restore", "src/app.py")
    assert ended(run)[0] == "stale"


def test_notes_that_change_during_the_run_do_not_matter(work):
    write(work, "brain/log.md", "- one\r\n")
    run = asked(work)
    write(work, "brain/log.md", "- one\r\n- by another chat\r\n")
    assert ended(run)[0] == "passed"
    assert (work / "brain/log.md").read_bytes().count(b"\r\n") == 3
    assert git(work, "status", "--short") == ""


def old_notes(root: Path) -> tuple[Note, Note, Path]:
    """Two old lessons, committed, and unfinished work that is not."""
    helped, wrong = Note(title="It helped", ru="Помог"), Note(title="It is wrong", ru="Неверный")
    for note in (helped, wrong):
        store.save(root, note)
    git(root, "add", "brain")
    git(root, "commit", "-qm", "notes")
    handoff = store.handoff(root, did="half", left="the rest", next="go on", facts={"branch": "main"}, draft=False)
    os.utime(handoff, (1, 1))
    return helped, wrong, handoff


def test_old_lessons_and_handoffs_are_part_of_the_commit(work):
    helped, wrong, handoff = old_notes(work)
    text = LESSON.replace("---\n#", f"helped: [{helped.id}]\nsupersedes: {wrong.id}\n---\n#")
    textio.write_text(draft.path(work), text)
    run = asked(work, draft=text, until=1000.0)
    later = store.handoff(work, did="another chat", left="x", next="y", facts={}, draft=False)  # paused while the checks were running
    ahead = store.handoff(work, did="and long ago", left="x", next="y", facts={}, draft=False)  # and the clock was set back since
    os.utime(ahead, (time.time() + 3600,) * 2)
    assert ended(run)[0] == "passed"
    note = next(note for note in lessons(work) if note.supersedes)
    found = {note.id: note for note in lessons(work)}
    assert (found[helped.id].helped, found[wrong.id].status, found[wrong.id].superseded_by) == (1, "outdated", note.id)
    assert [notes.load(path).status for path in (handoff, later, ahead)] == ["closed", "open", "closed"]
    assert git(work, "status", "--short") == ""


def test_a_pause_on_a_branch_that_is_not_done_stays_open(work):
    """Notes that are kept out of git stay in the folder when the work moves to a branch."""
    git(work, "branch", "merged")
    git(work, "update-ref", "refs/heads/later", git(work, "commit-tree", "-m", "wip", "-p", "HEAD", "HEAD^{tree}"))
    paused = {}
    for branch in ("main", "later", "merged", "gone", ""):
        paused[branch] = store.handoff(work, did="half", left=f"rest of {branch}", next="go on", facts={"branch": branch}, draft=False)
        os.utime(paused[branch], (1, 1))
    assert ended(asked(work))[0] == "passed"
    assert {branch: notes.load(path).status for branch, path in paused.items()} == {
        "main": "closed", "later": "open", "merged": "closed", "gone": "closed", "": "closed"}


def test_a_refusal_by_a_hook_of_the_project_leaves_everything_as_it_was(work):
    helped, wrong, _ = old_notes(work)
    text = LESSON.replace("---\n#", f"scope: general\nhelped: [{helped.id}]\nsupersedes: {wrong.id}\n---\n#")
    textio.write_text(draft.path(work), text)
    write(work, ".newflow/config.toml", "")
    hook(work, "pre-commit", "echo 'линтер: ошибка'\nexit 1")
    before, status, general = everything(work), git(work, "status", "--short"), everything(paths.brain_home())
    run = asked(work, draft=text)
    phase, said = ended(run)
    assert phase == "failed"
    assert "линтер: ошибка" in said
    assert (everything(work), git(work, "status", "--short"), everything(paths.brain_home())) == (before, status, general)
    with closing(Flow(work)) as flow:
        assert flow.rows("settled") == []

    (work / ".git/hooks/pre-commit").unlink()
    assert ended(run)[0] == "passed"  # the same run again
    assert [note.title for note in lessons(work)].count("Adding gives a wrong sum") == 1
    assert len(everything(paths.brain_home())) == len(general) + 1


REWRITE = "printf '# formatted\\n' >> src/app.py\ngit add src/app.py"


@pytest.mark.parametrize("branch", ["main", "work"])
def test_a_hook_that_rewrites_files_gets_nothing_committed(work, branch):
    git(work, "switch", "-qC", branch)
    hook(work, "pre-commit", f"grep -q formatted src/app.py || {{ {REWRITE}; }}".replace("\n", "; "))
    head, before = git(work, "rev-parse", "HEAD"), everything(work)
    phase, text = ended(asked(work))
    assert (phase, "hook" in text, "src/app.py" in text) == ("failed", True, True)
    assert git(work, "rev-parse", "HEAD") == head
    assert everything(work) == {**before, "src/app.py": before["src/app.py"] + b"# formatted\n"}
    assert git(work, "diff", "--cached", "--name-only") == ""
    assert ended(asked(work))[0] == "passed"  # now the hook has nothing to do
    assert git(work, "status", "--short") == ""


def test_the_very_first_commit_can_be_taken_back(sandbox, tmp_path):
    root = tmp_path / "новый"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    write(root, "src/app.py", "a = 1\n")
    hook(root, "pre-commit", REWRITE)
    assert ended(asked(root))[0] == "failed"
    assert gitx.head(root) is None
    (root / ".git/hooks/pre-commit").unlink()
    assert ended(asked(root))[0] == "passed"


@pytest.mark.parametrize("rewrites", [False, True])
def test_a_merge_stays_a_merge(work, rewrites):
    git(work, "stash", "-qu")
    git(work, "switch", "-qc", "other")
    write(work, "theirs.py", "t = 1\n")
    git(work, "add", ".")
    git(work, "commit", "-qm", "theirs")
    git(work, "switch", "-q", "main")
    git(work, "stash", "pop", "-q")
    git(work, "commit", "-qam", "mine")
    git(work, "merge", "-q", "--no-commit", "other")
    if rewrites:
        hook(work, "pre-merge-commit", "exit 0")
        hook(work, "pre-commit", REWRITE)
        assert ended(asked(work))[0] == "failed"
        (work / ".git/hooks/pre-commit").unlink()
        assert lessons(work) == []
    assert ended(asked(work))[0] == "passed"
    assert len(git(work, "log", "-1", "--format=%P").split()) == 2
    assert git(work, "status", "--short") == ""


def test_a_clean_folder_gets_its_report_and_a_commit_with_the_lesson_only(work):
    git(work, "switch", "-qc", "work")
    git(work, "add", ".")
    git(work, "commit", "-qm", "by hand")
    assert ended(asked(work))[0] == "passed"
    assert {line.partition("\t")[2].partition("/")[0] for line in committed(work)} == {"brain", ".newflow"}
    assert lessons(work)[0].files == ["src/app.py"]


def test_notes_outside_of_git(work):
    write(work, ".gitignore", "brain/\n.newflow/\n")
    assert ended(asked(work))[0] == "passed"
    assert {line.partition("\t")[2] for line in committed(work)} == {".gitignore", "src/app.py", "tests/тест сложения.py"}
    assert len(lessons(work)) == 1
    phase, text = ended(asked(work, draft="", no_lesson="again"))  # there is nothing left for a commit
    assert (phase, "nothing" in text.lower()) == ("passed", True)


def test_a_draft_for_the_next_work_stays(work):
    run = asked(work)
    textio.write_text(draft.path(work), LESSON + "more\n")
    assert ended(run)[0] == "passed"
    assert draft.path(work).read_text(encoding="utf-8") == LESSON + "more\n"


def test_notes_behind_a_link_are_an_answer_and_no_crash(work, tmp_path):
    (tmp_path / "outside").mkdir()
    link(work / "brain", tmp_path / "outside")
    git(work, "config", "core.symlinks", "true")
    phase, text = ended(asked(work))
    assert (phase, "link" in text) == ("failed", True)
    assert list((tmp_path / "outside").iterdir()) == []


def link(place: Path, target: Path) -> None:
    try:
        place.symlink_to(target, target_is_directory=True)
    except OSError:
        subprocess.run(["cmd", "/c", "mklink", "/J", str(place), str(target)], check=True, capture_output=True)


# --- killed in the middle ----------------------------------------------------------------------------------------------


class Killed(BaseException):
    """Nothing that runs after it may help: `_undo` is switched off as well."""


def killed(monkeypatch: pytest.MonkeyPatch, run: Run, at: str) -> None:
    real = gitx.commit

    def commit(*args: Any) -> str:
        if at == "after the commit":
            real(*args)
        raise Killed

    with monkeypatch.context() as patch:
        patch.setattr(gitx, "commit", commit)
        patch.setattr(finish, "_undo", lambda *args: None)
        if at == "in the middle of the notes":
            patch.setattr(store, "log", lambda *args: commit())
        with pytest.raises(Killed):
            ended(run)


@pytest.mark.parametrize("at", ["in the middle of the notes", "between note and commit"])
def test_a_kill_before_the_commit_is_undone(work, monkeypatch, at):
    helped, _, handoff = old_notes(work)
    text = LESSON.replace("---\n#", f"helped: [{helped.id}]\n---\n#")
    textio.write_text(draft.path(work), text)
    before = everything(work)
    run = asked(work, draft=text)
    killed(monkeypatch, run, at)
    assert len(lessons(work)) == 3

    finish.recover(work)
    assert everything(work) == before
    finish.recover(work)  # nothing left to do
    assert ended(run)[0] == "passed"
    found = lessons(work)
    assert (len(found), {note.id: note.helped for note in found}[helped.id], notes.load(handoff).status) == (3, 1, "closed")
    assert len((work / "brain/log.md").read_text(encoding="utf-8").splitlines()) == 1
    assert git(work, "status", "--short") == ""


def test_what_others_wrote_after_the_kill_stays(work, monkeypatch):
    write(work, "brain/log.md", "- one\n")
    killed(monkeypatch, asked(work), "between note and commit")
    store.log(work, "пауза другого чата")
    finish.recover(work)
    assert "пауза другого чата" in (work / "brain/log.md").read_text(encoding="utf-8")
    assert lessons(work) == []


def test_a_kill_after_the_commit_is_completed(work, monkeypatch):
    run = asked(work)
    killed(monkeypatch, run, "after the commit")
    assert draft.path(work).exists()
    finish.recover(work)
    status = run.status()
    assert (status.phase, status.seen, git(work, "rev-parse", "HEAD")[:10] in status.text) == ("passed", False, True)
    assert not draft.path(work).exists()
    assert len(lessons(work)) == 1
    with closing(Flow(work)) as flow:
        assert len(flow.rows("settled")) == 1


# --- failures ------------------------------------------------------------------------------------------------------------


def broken(run: Run, level: str) -> str:
    report = passing(run)
    report.ok = False
    report.steps = [Step("static", True, {}, [], [], 1.0), Step(level, False, {}, ["tests/t.py::test_add: 3 != 4"], [], 1.0)]
    return finish.failed(run, report)


def test_the_third_failure_of_one_level_in_a_row_ends_the_attempts(work):
    run = asked(work, until=1000.0)
    for level in ("unit", "unit", "e2e", "unit", "unit"):
        assert "stop" not in broken(run, level).lower()
        assert store.open_handoffs(work) == []
    text = broken(run, "unit")
    [handoff] = store.open_handoffs(work)
    assert ("stop" in text.lower(), "owner" in text, handoff.id in text) == (True, True, True)
    assert (handoff.status, handoff.branch, handoff.tool) == ("draft", "main", "codex")
    for fact in ("passed: static", "failed: unit", "not reached: integration, contract, proof, e2e, mutation", "test_add: 3 != 4"):
        assert fact in handoff.body
    with closing(Flow(work)) as flow:
        row = flow.last("settled")
        assert row is not None
        assert row.data == {"by": "draft", "until": 1000.0, "ref": handoff.id}
    assert draft.path(work).exists()
    assert "stop" not in broken(run, "unit").lower()  # the count begins again


def test_reports_that_nobody_asks_for_any_more_go(work):
    """Every `done` leaves one, and each holds the whole interface of the project."""
    old, young = (finish.report_file(work, name) for name in ("old", "young"))
    for file, days in ((old, 91), (young, 89)):
        textio.write_text(file, "{}")
        os.utime(file, (time.time() - days * 86_400,) * 2)
    run = asked(work)
    assert ended(run)[0] == "passed"
    assert (old.exists(), young.exists(), finish.checked(work, passing(run).key) is None) == (False, True, False)


def test_a_report_of_another_version_is_none(work):
    textio.write_text(finish.report_file(work, "key"), json.dumps({"ok": True}))
    assert finish.checked(work, "key") is None
