"""`newflow pause` with real git: what it writes down, and that nothing gets lost on the way to a branch and back."""

import subprocess
import sys
import time
from pathlib import Path

import pytest

from newflow import cli, config, gitx, textio
from newflow.brain import store
from newflow.checks.report import Request
from newflow.errors import NewflowError
from newflow.flow import Flow
from newflow.ides import NAMES, Event
from newflow.turn import draft, lock, pause, runs, start
from newflow.turn.runs import Status

WORDS = ("вход работает", "fix the logout", "read src/app.py")
CODE = "def add(a, b):\n    return b + a\n"


def git(root: Path, *args: str, check: bool = True) -> str:
    return subprocess.run(["git", *args], cwd=root, check=check, capture_output=True).stdout.decode().rstrip()


@pytest.fixture
def kit(project: Path) -> Path:
    git(project, "config", "core.autocrlf", "false")
    textio.write_text(project / config.FILE, config.dumps(config.Config()))
    textio.write_text(project / ".gitignore", ".newflow/local/\n.env\n")
    textio.write_text(project / "src/gone.py", "OLD = 1\n")
    git(project, "add", ".")
    git(project, "commit", "-qm", "kit")
    return project


def rows(root: Path, kind: str) -> list:
    flow = Flow(root)
    try:
        return flow.rows(kind)
    finally:
        flow.close()


def edit(root: Path, name: str = "src/app.py", text: str = CODE, ide: str = "claude") -> None:
    textio.write_text(root / name, text)
    flow = Flow(root)
    flow.add("edit", session="чат", ide=ide, path=name)
    flow.close()


def content(root: Path) -> dict[str, bytes]:
    names = [path.relative_to(root) for path in root.rglob("*") if path.is_file()]
    return {name.as_posix(): (root / name).read_bytes() for name in names if name.parts[0] not in (".git", "brain")}


def state(root: Path) -> tuple:
    """Everything that a refused pause must leave alone."""
    notes = {path.name: path.read_text(encoding="utf-8") for path in (root / "brain").rglob("*.md")}
    return git(root, "status", "--porcelain=v2", "--branch"), git(root, "for-each-ref"), content(root), notes, len(rows(root, "settled"))


# --- in the folder ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("ide", NAMES)
def test_a_pause_is_a_record_and_changes_no_file(kit, ide):
    edit(kit, ide=ide)
    before = content(kit), git(kit, "rev-parse", "HEAD")
    text = pause.pause(kit, *WORDS, None)
    [note] = store.open_handoffs(kit)
    assert (note.status, note.branch, note.tool, note.title) == ("open", "main", ide, "fix the logout")
    assert ("вход работает" in note.body, "read src/app.py" in note.body, "- files: src/app.py" in note.body) == (True, True, True)
    assert note.id in text
    assert note.path is not None
    assert note.path.stem in (kit / "brain/log.md").read_text(encoding="utf-8")
    [settled] = rows(kit, "settled")
    assert (settled.data["by"], settled.data["ref"], settled.session, settled.ide) == ("pause", note.id, "чат", ide)
    assert (content(kit), git(kit, "rev-parse", "HEAD")) == before
    flow = Flow(kit)
    assert lock.on_stop(Event(ide, "stop", "чат", str(kit)), flow).block == ""
    flow.close()


def test_everything_that_is_missing_comes_at_once(kit, monkeypatch, capsys):
    before = state(kit)
    monkeypatch.chdir(kit / "src")
    assert cli.main(["pause", "--left", "x", "--did", "  ", "--branch", "a..b"]) == 1
    said = capsys.readouterr().err
    assert ("'a..b' cannot be the name" in said, "--did" in said) == (True, False)  # nobody has edited, so no words are needed
    assert cli.main(["pause", "--left", "x", "--did", "  "]) == 1
    said = capsys.readouterr().err
    assert ("--did, --next missing" in said, "--left" in said) == (True, False)
    assert state(kit) == before


def test_checks_that_are_running_are_stopped(kit):
    """Otherwise they would commit the work that is not finished."""
    request = Request(id=runs.new_id(kit), root=str(kit), base="", tree="", change="fix", proof={}, until=time.time(), recall=True,
                      draft="", no_lesson="x", message="", session="чат", ide="")
    run = runs.create(kit, request)
    sleeper = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    run.write(Status(pid=sleeper.pid, step="unit"))
    pause.pause(kit, *WORDS, None)
    assert (run.status().phase, run.status().seen) == ("stale", True)
    sleeper.communicate(timeout=60)


def test_a_file_that_git_cannot_take(kit):
    """A record must always be possible. Only the way to a branch needs git to take everything."""
    git(kit, "init", "-q", "inner")
    before = state(kit)
    with pytest.raises(NewflowError, match="inner"):
        pause.pause(kit, *WORDS, "wip/x")
    assert state(kit) == before
    pause.pause(kit, *WORDS, None)
    assert "inner" in store.open_handoffs(kit)[0].body


# --- to a branch and back ---------------------------------------------------------------------------------------------------


def much_work(root: Path) -> None:
    (root / "src/app.py").write_bytes(CODE.replace("\n", "\r\n").encode())
    (root / "src/новый файл.py").write_bytes(b"x = 1\n")
    (root / "src/gone.py").unlink()
    (root / "logo.png").write_bytes(bytes(range(256)))
    (root / "empty.txt").write_bytes(b"")
    (root / "staged.txt").write_bytes(b"first\n")
    git(root, "add", "staged.txt")
    (root / "staged.txt").write_bytes(b"second, without a line end")
    (root / ".env").write_bytes(b"NAME=value\n")


def test_what_must_not_get_into_git_does_not_go_to_a_branch(kit):
    """The folder would lose the passwords that the program needs, and the branch may be pushed."""
    git(kit, "init", "-q", "inner")
    textio.write_text(kit / "inner/a.py", "x = 1\n")
    git(kit / "inner", "add", ".")
    git(kit / "inner", "commit", "-qm", "theirs")
    textio.write_text(kit / "api/prod.env", "DB_PASSWORD=lena1987\n")
    before = state(kit)
    with pytest.raises(NewflowError) as caught:
        pause.pause(kit, *WORDS, "wip/x")
    assert "api/prod.env: " in caught.value.message and "inner is a git repository" in caught.value.message
    assert state(kit) == before
    assert "Saved as" in pause.pause(kit, *WORDS, None), "a record is always possible"


def test_every_byte_comes_back(kit):
    committed = content(kit) | {".env": b"NAME=value\n"}
    head = git(kit, "rev-parse", "HEAD")
    much_work(kit)
    before = content(kit)
    text = pause.pause(kit, *WORDS, "wip/вход")

    assert "`git switch wip/вход`" in text
    assert "Still different" not in text
    assert content(kit) == committed
    assert (git(kit, "status", "--porcelain"), git(kit, "branch", "--show-current"), git(kit, "rev-parse", "HEAD")) == ("", "main", head)
    flow = Flow(kit)
    assert "wip/вход" in start.summary(kit, flow)
    assert store.open_handoffs(kit) == []

    git(kit, "switch", "-q", "wip/вход")
    assert content(kit) == before
    [note] = store.open_handoffs(kit)
    assert (note.branch, "- came from: main" in note.body) == ("wip/вход", True)
    assert "fix the logout" in start.summary(kit, flow)
    assert "Put aside" not in start.summary(kit, flow)
    flow.close()


def test_the_name_that_we_choose(kit):
    names = []
    for left in ("Fix the LOGOUT button!", "fix the logout button", "починить выход"):
        edit(kit)
        pause.pause(kit, "a", left, "b", "")
        names += [name for name in git(kit, "for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads/wip").split() if name not in names]
    assert names[:2] == ["wip/fix-the-logout-button", "wip/fix-the-logout-button-2"]
    assert names[2].startswith("wip/20")


def test_without_words_only_when_nobody_has_edited(kit):
    edit(kit)
    with pytest.raises(NewflowError, match="--did, --left, --next missing"):
        pause.pause(kit, "", "", "", "")
    pause.pause(kit, *WORDS, None)
    pause.pause(kit, "", "", "", "")  # the note is there already, and moves with the work
    assert (git(kit, "status", "--porcelain"), store.open_handoffs(kit)) == ("", [])
    git(kit, "switch", "-q", "wip/fix-the-logout")
    assert [(note.title, note.branch) for note in store.open_handoffs(kit)] == [("fix the logout", "wip/fix-the-logout")]
    git(kit, "switch", "-q", "main")

    textio.write_text(kit / "of the owner.txt", "x\n")
    pause.pause(kit, "", "", "", "wip/owner")
    git(kit, "switch", "-q", "wip/owner")
    [note] = store.open_handoffs(kit)
    assert (note.status, "of the owner.txt" in note.body) == ("draft", True)


def test_the_lesson_goes_with_the_work(kit):
    """The next change in this folder must not be recorded with it."""
    edit(kit)
    textio.write_text(draft.path(kit), "---\nchange: fix\n---\n# Logout was forgotten\n")
    pause.pause(kit, *WORDS, "wip/x")
    assert not draft.path(kit).exists()
    git(kit, "switch", "-q", "wip/x")
    assert "# Logout was forgotten" in store.open_handoffs(kit)[0].body


def test_no_hook_of_the_project_runs(kit):
    for name in ("pre-commit", "post-commit", "commit-msg", "post-checkout", "reference-transaction", "post-index-change"):
        hook = kit / ".git/hooks" / name
        hook.write_bytes(f"#!/bin/sh\necho x > '{(kit / 'ran.txt').as_posix()}'\nexit 1\n".encode())
        hook.chmod(0o755)
    edit(kit)
    pause.pause(kit, *WORDS, "wip/x")
    assert not (kit / "ran.txt").exists()


def test_git_does_not_know_its_user(kit, tmp_path, monkeypatch):
    (tmp_path / "empty").write_bytes(b"")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "empty"))
    edit(kit)
    pause.pause(kit, *WORDS, "wip/x")
    assert git(kit, "log", "-1", "--format=%an <%ae>|%s", "wip/x") == "NEWFLOW <newflow@localhost>|wip: fix the logout"


# --- what stands in the way -------------------------------------------------------------------------------------------------


def conflict(root: Path) -> None:
    git(root, "switch", "-qc", "other")
    textio.write_text(root / "src/app.py", "x = 1\n")
    git(root, "commit", "-qam", "other")
    git(root, "switch", "-q", "main")
    textio.write_text(root / "src/app.py", "x = 2\n")


def merge(root: Path) -> None:
    conflict(root)
    git(root, "commit", "-qam", "main")
    git(root, "merge", "other", check=False)


def rebase(root: Path) -> None:
    conflict(root)
    git(root, "commit", "-qam", "main")
    git(root, "rebase", "other", check=False)


def stash(root: Path) -> None:
    conflict(root)
    git(root, "stash", "-q")
    git(root, "merge", "-q", "other")
    git(root, "stash", "pop", check=False)


def kit_is_new(root: Path) -> None:
    git(root, "rm", "-q", "--cached", config.FILE)
    git(root, "commit", "-qm", "without the kit")


@pytest.mark.parametrize(("prepare", "name", "said"), [
    (merge, "wip/x", "a merge is not finished"),
    (rebase, "wip/x", "a rebase is not finished"),
    (stash, "wip/x", "open conflicts"),
    (lambda root: git(root, "switch", "-q", "--detach"), "wip/x", "no branch is checked out"),
    (kit_is_new, "wip/x", "files of NEWFLOW are not committed"),
    (lambda root: None, "main", "there is a branch main already"),
    (lambda root: None, "a..b", "'a..b' cannot be the name"),
    (lambda root: None, "-x", "'-x' cannot be the name"),
], ids=["merge", "rebase", "stash", "detached", "new kit", "taken", "no name", "option"])
def test_a_refusal_changes_nothing(kit, prepare, name, said):
    prepare(kit)
    textio.write_text(kit / "new.txt", "x\n")
    before = state(kit)
    with pytest.raises(NewflowError, match=said):
        pause.pause(kit, *WORDS, name)
    assert state(kit) == before


def test_there_is_nothing_to_put_aside(kit):
    with pytest.raises(NewflowError, match="nothing to put aside"):
        pause.pause(kit, "", "", "", "")


def test_before_the_first_commit(sandbox, tmp_path):
    root = tmp_path / "new"
    textio.write_text(root / config.FILE, config.dumps(config.Config()))
    git(root, "init", "-q", "-b", "main")
    with pytest.raises(NewflowError, match="there is no commit yet"):
        pause.pause(root, *WORDS, "")
    pause.pause(root, *WORDS, None)


def test_git_refuses_the_branch_at_the_last_moment(kit):
    """There is a branch `wip`, so there can be no `wip/x`. Only the notes have changed until then, and they are put back."""
    edit(kit)
    pause.pause(kit, "a", "earlier", "b", None)
    textio.write_text(draft.path(kit), "---\nchange: fix\n---\n# Lesson\n")
    git(kit, "branch", "wip")
    git(kit, "add", "src/app.py")
    before = state(kit)
    with pytest.raises(NewflowError, match="wip"):
        pause.pause(kit, *WORDS, "wip/x")
    assert state(kit) == before


def test_a_file_that_changes_meanwhile_is_not_lost(kit, monkeypatch):
    real = pause._back

    def later(root: Path, name: str, here: str) -> str:
        textio.write_text(root / "src/app.py", "newer = 1\n")
        return real(root, name, here)

    edit(kit)
    monkeypatch.setattr(pause, "_back", later)
    with pytest.raises(NewflowError, match="everything is saved on the branch wip/x") as refused:
        pause.pause(kit, *WORDS, "wip/x")
    assert "git switch -q main" in refused.value.hint
    assert (kit / "src/app.py").read_text(encoding="utf-8") == "newer = 1\n"
    assert git(kit, "show", "wip/x:src/app.py") == CODE.rstrip()
    assert len(rows(kit, "settled")) == 1
    assert gitx.branch(kit) == "wip/x"
