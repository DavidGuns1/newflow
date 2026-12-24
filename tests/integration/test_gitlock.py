"""The lock of the main branch, through real git commands and the real hook."""

import json
import os
import shlex
import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from newflow import __version__, config, gitx, paths, textio, tools
from newflow.checks.report import Report, Request
from newflow.config import Config, Limits, Suite
from newflow.errors import NewflowError
from newflow.guard import gitlock, policy
from newflow.turn import finish, runs

RULES = Config(main="main", unit=(Suite("pytest", paths=("tests",)),))
IGNORES_CASE = sys.platform in ("win32", "darwin")
GIT = tools.numbers(gitx.git(Path(), "version"))


def git(root, *args, ok=True, **env):
    """What git says. The command has to work, or has to fail."""
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, env={**os.environ, **env}, check=False)
    said = (done.stdout + done.stderr).decode(errors="replace").strip()
    assert (done.returncode == 0) is ok, said
    return said


def quietly(root, *args):
    """A step of the preparation: without the lock, whose hook git calls seven times for a commit."""
    return git(root, "-c", "core.hooksPath=/dev/null", *args)


def put(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def commit(root, name="src/app.py", text="def add(a, b):\n    return a - b\n", ok=True, by=git):
    put(root, name, text)
    quietly(root, "add", "-A")
    return by(root, "commit", "-q", "-m", f"change {name}", **({} if ok else {"ok": False}))


def settle(root, **limits):
    """The rules of the kit, as the installer writes them."""
    put(root, gitx.SETTINGS, config.dumps(replace(RULES, limits=Limits(**limits))))
    put(root, gitx.BASELINE, json.dumps({"version": 1, "commit": "0" * 40, "findings": [], "tests": [], "broken": []}))


def report(root, tree, ok=True, owner_skip=""):
    return Report(ok=ok, change="fix", tree=tree, key=gitx.code_key(root, tree), base="", steps=[], seconds=1.0, interface={}, tests=[],
                  test_changes=[], unknown=[], kit=__version__, owner_skip=owner_skip)


def passed(root, commit="HEAD", **fields):
    """What `newflow done` stores when the checks have passed for this commit."""
    stored = report(root, commit, **fields)
    textio.write_text(finish.report_file(root, stored.key), stored.to_json())


def approve(root, commit="HEAD"):
    textio.write_json(paths.shared_state(root) / "approvals.json", {policy.snapshot(root, commit).key: {}})


def refused(said, *words):
    """Two lines of ours: what is missing, and which command helps."""
    ours = said[said.index("newflow: "):].split("\n")
    assert ours[0].startswith("newflow: ")
    assert ours[1].startswith("hint: ")
    assert not ours[2:] or ours[2].startswith(("fatal:", "error:", "To ", " ! ")), said
    for word in words:
        assert word in "\n".join(ours[:2]), said
    return True


@pytest.fixture(scope="session")
def with_kit(first_commit, tmp_path_factory):
    root = Path(shutil.copytree(first_commit, tmp_path_factory.mktemp("kit") / "project"))
    settle(root)
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "chore: add NEWFLOW")
    return root


@pytest.fixture(scope="session")
def with_lock(with_kit, tmp_path_factory):
    root = Path(shutil.copytree(with_kit, tmp_path_factory.mktemp("lock") / "project"))
    git(root, "switch", "-q", "-c", "work")
    commit(root)
    assert gitlock.install(root) == ["git hook reference-transaction: installed", "git hook pre-push: installed"]
    return root


@pytest.fixture
def work(sandbox, with_lock, tmp_path):
    """A project with the kit and the lock. The branch `work` has one commit that nobody has checked, and is checked out."""
    return Path(shutil.copytree(with_lock, tmp_path / "Мой проект"))


@pytest.fixture
def main(work):
    """The same with `main` checked out."""
    quietly(work, "switch", "-q", "main")
    return work


def at(root, name="main"):
    return git(root, "rev-parse", name)


# --- what must not pass ---


WAYS = {
    "fast-forward": [("switch", "-q", "main"), ("merge", "--ff-only", "work")],
    "merge commit": [("switch", "-q", "main"), ("merge", "--no-ff", "-m", "merge", "work")],
    "cherry-pick": [("switch", "-q", "main"), ("cherry-pick", "work")],
    "reset": [("switch", "-q", "main"), ("reset", "--hard", "work")],
    "branch -f": [("branch", "-f", "main", "work")],
    "branch -M": [("branch", "-M", "work", "main")],
    "switch -C": [("switch", "-C", "main", "work")],
    "push to itself": [("push", ".", "work:main")],
    "fetch from itself": [("fetch", ".", "work:main")],
    "update-ref": [("update-ref", "refs/heads/main", "work")],
    "an alias": [("symbolic-ref", "refs/heads/main", "refs/heads/work")],
}


@pytest.mark.parametrize("way", WAYS)
def test_no_way_leads_around_the_lock(work, way):
    before, log = [at(work), at(work, "work")], git(work, "reflog", "show", "work")
    if way == "an alias" and GIT < (2, 46):
        pytest.skip("this git does not tell its hooks about it")
    *others, last = WAYS[way]
    for args in others:
        quietly(work, *args)
    said = git(work, *last, ok=False)
    assert refused(said, "main")
    assert [at(work), at(work, "work")] == before
    assert git(work, "reflog", "show", "work") == log


def test_a_refused_new_name_costs_no_branch(work):
    """git removes `work` before it asks about main. Its log holds messages in whatever encoding they were written."""
    message = put(work, ".git/message", "")
    message.write_bytes("Цена\u2028и скидка".encode("utf-8") + "Цена".encode("cp1251"))
    quietly(work, "-c", "i18n.commitEncoding=cp1251", "commit", "-q", "--amend", "-F", ".git/message")
    assert "git switch main, then git merge work" in git(work, "branch", "-M", "main", ok=False)
    assert git(work, "status", "--short", "--branch") == "## work"
    tip = at(work, "work")
    quietly(work, "switch", "-q", "-c", "other")
    said = git(work, "branch", "-M", "work", "main", ok=False)
    assert refused(said, "bring it back: git branch <its name> ")
    git(work, *shlex.split(said[said.index("git branch <its name>"):].split(". ")[0].replace("<its name>", "work"))[1:])
    assert at(work, "work") == tip


def test_the_name_of_a_branch_is_no_command(main):
    """Somebody will copy the line that helps into a shell."""
    quietly(main, "branch", "-m", "work", "x;id")
    assert refused(git(main, "merge", "-q", "--ff-only", "x;id", ok=False), "git switch 'x;id', newflow done")
    quietly(main, "switch", "-q", "-f", "x;id")
    assert refused(git(main, "branch", "-M", "main", ok=False), "then git merge 'x;id'")


def test_main_may_get_another_name(main):
    git(main, "branch", "-M", "main")  # what GitHub tells everybody to type
    before = at(main)
    git(main, "branch", "-m", "trunk")
    assert at(main, "trunk") == before


@pytest.mark.parametrize("option", [(), ("--no-verify",), ("--amend",)])
def test_a_commit_on_main(main, option):
    before = at(main)
    put(main, "src/новый файл.py", "x = 1\n")
    git(main, "add", ".")
    said = git(main, "commit", "-q", "-m", "x", *option, ok=False)
    assert refused(said, "no passed check", "main", "src/новый файл.py", "newflow done")
    assert at(main) == before


@pytest.mark.skipif(not IGNORES_CASE, reason="here MAIN is another branch")
def test_main_in_capitals_is_main(main):
    git(main, "checkout", "-q", "MAIN")
    assert refused(commit(main, ok=False), "main")


def test_the_way_back_after_a_refusal(main):
    """git has already changed the files when it asks the hook. What the message says has to work from there."""
    passed(main, "work", ok=False)
    said = git(main, "merge", "-q", "--ff-only", "work", ok=False)
    assert "hint: git switch work, newflow done, then repeat" in said
    quietly(main, "switch", "-q", "work")
    assert git(main, "status", "--short") == ""
    passed(main)
    quietly(main, "switch", "-q", "main")
    git(main, "merge", "-q", "--ff-only", "work")
    assert at(main) == at(main, "work")


# --- what passes ---


@pytest.mark.parametrize("checked", [True, False])
def test_the_commit_of_newflow_done_itself(main, checked):
    """It stores the report first, and commits a note that no check has seen together with the code."""
    put(main, "src/app.py", "def add(a, b):\n    return b + a\n")
    before, tree = at(main), gitx.work_tree(main)
    run = runs.create(main, Request(id=runs.new_id(main), root=str(main), base=before, tree=tree, change="fix", proof={}, until=5e9,
                                    recall=True, draft="", no_lesson="a typo", message="fix: the order", session="", ide=""))
    phase, said = finish.finish(run, report(main, tree) if checked else None)
    assert phase == ("passed" if checked else "failed"), said
    assert (at(main) != before) is checked
    if checked:
        assert "brain/log.md" in git(main, "show", "--name-only", "--format=", "main")
    else:
        assert "no passed check for this code, so it does not get to main: src/app.py" in said


def test_a_merge_needs_a_check_of_the_result(main):
    """Each side was checked, both together were not."""
    passed(main, "work")
    put(main, "src/b.py", "b = 1\n")
    git(main, "add", ".")
    passed(main, git(main, "write-tree"), owner_skip="the shop is down")
    git(main, "commit", "-q", "-m", "b")
    assert refused(git(main, "merge", "-q", "-m", "both", "work", ok=False), "src/app.py")
    passed(main, git(main, "write-tree"))
    git(main, "commit", "-q", "-m", "both")
    assert len(git(main, "rev-list", "--parents", "-1", "main").split()) == 3


def test_nobody_is_disturbed(main):
    """Everything here leaves main where it is, or puts it where it has been."""
    git(main, "commit", "-q", "--amend", "-m", "another message")
    git(main, "commit", "-q", "--allow-empty", "-m", "empty")
    here = at(main)
    git(main, "reset", "-q", "--hard", "HEAD~2")
    git(main, "reset", "-q", "--hard", "HEAD@{1}")
    assert at(main) == here
    put(main, "src/app.py", "x = 1\n")
    git(main, "stash")
    git(main, "tag", "-a", "-m", "first", "v1")
    git(main, "switch", "-q", "-c", "other")
    git(main, "stash", "pop")
    git(main, "commit", "-q", "-a", "-m", "x")
    git(main, "rebase", "-q", "-X", "theirs", "work")
    git(main, "switch", "-q", "--detach", "main")
    git(main, "cherry-pick", "work")
    git(main, "branch", "-m", "work", "renamed")
    git(main, "branch", "-D", "renamed")
    git(main, "pack-refs", "--all", "--prune")
    git(main, "gc", "-q")
    git(main, "switch", "-q", "main")
    assert at(main) == here


def test_the_first_commit_of_a_repository(sandbox, tmp_path):
    root = tmp_path / "new"
    root.mkdir()
    git(root, "init", "-q")
    settle(root)
    gitlock.install(root)
    commit(root)
    # A second "first" commit would bring unchecked code in one piece
    quietly(root, "switch", "-q", "-c", "work")
    git(root, "branch", "-q", "-D", "main")
    quietly(root, "switch", "-q", "--orphan", "main")
    assert refused(commit(root, ok=False), "src/app.py")


def test_documentation_needs_no_check(main):
    commit(main, "docs/how.md", "# How\n")
    commit(main, "brain/lessons/L-1.md", "lesson\n")


# --- the server ---


@pytest.fixture
def clone(sandbox, with_kit, tmp_path):
    """A clone with the lock, and the server beside it."""
    server = Path(shutil.copytree(with_kit, tmp_path / "server"))
    git(tmp_path, "clone", "-q", str(server), "clone")
    gitlock.install(tmp_path / "clone")
    return tmp_path / "clone"


def test_commits_of_the_server_pass(clone):
    server = clone.parent / "server"
    commit(server)
    git(clone, "pull", "-q")
    assert at(clone) == at(server)
    commit(server, "src/b.py")
    quietly(clone, "switch", "-q", "-c", "work")
    done = subprocess.run(["git", "fetch", "-q", "origin", "main:main"], cwd=clone, capture_output=True, check=False)
    if done.returncode:  # git before 2.51 asks about main before it writes down what the server has
        assert b"when a server has sent it: git fetch, then repeat" in done.stderr
        git(clone, "fetch", "-q")
        git(clone, "fetch", "-q", "origin", "main:main")
    assert at(clone) == at(server)


def test_what_arrives_together_with_the_state_of_the_server(clone):
    """`git fetch origin main:main` writes both in one step."""
    server, zeros = clone.parent / "server", "0" * 40
    commit(server)
    quietly(clone, "fetch", "-q", "origin", "main")
    new = at(server)
    quietly(clone, "update-ref", "-d", "refs/remotes/origin/main")
    ours, theirs = [zeros, new, "refs/heads/main"], [zeros, new, "refs/remotes/origin/main"]
    assert gitlock.check(clone, "main", [ours, theirs]) is None
    for other in ("refs/remotes/origin/feature/main", "refs/remotes/origin/work", "refs/tags/main"):
        assert "src/app.py" in (gitlock.check(clone, "main", [ours, [zeros, new, other]]) or "")


def test_own_notes_and_the_code_of_the_server_need_no_check(clone):
    commit(clone.parent / "server")
    commit(clone, "docs/how.md", "# How\n", by=quietly)
    git(clone, "pull", "-q", "--no-rebase")
    assert len(git(clone, "rev-list", "--parents", "-1", "main").split()) == 3


def test_a_branch_that_was_pushed_is_not_checked_by_that(clone):
    quietly(clone, "switch", "-q", "-c", "work")
    commit(clone, by=quietly)
    quietly(clone, "push", "-q", "origin", "work")
    quietly(clone, "switch", "-q", "main")
    assert refused(git(clone, "merge", "-q", "--ff-only", "origin/work", ok=False), "src/app.py")


def test_the_own_commits_and_those_of_the_server_together_need_a_check(clone):
    commit(clone.parent / "server", "src/b.py")
    put(clone, "src/app.py", "x = 1\n")
    git(clone, "add", ".")
    quietly(clone, "commit", "-q", "-m", "own")
    assert refused(git(clone, "pull", "-q", "--no-rebase", ok=False))
    passed(clone, git(clone, "write-tree"))
    git(clone, "commit", "-q", "-m", "merged")


def test_own_commits_moved_onto_those_of_the_server(clone):
    """`git pull --rebase` on main: the result is a new state of the code."""
    commit(clone.parent / "server", "src/b.py")
    put(clone, "src/app.py", "x = 1\n")
    git(clone, "add", ".")
    quietly(clone, "commit", "-q", "-m", "own")
    before = at(clone)
    assert refused(git(clone, "pull", "-q", "--rebase", ok=False), "no passed check", "git rebase --abort")
    git(clone, "rebase", "--abort")
    assert at(clone) == before
    assert git(clone, "status", "--short", "--branch") == "## main...origin/main [ahead 1, behind 1]"
    git(clone, "pull", "-q", "--rebase", ok=False)
    passed(clone)  # the same code was checked elsewhere
    git(clone, "rebase", "--continue")
    assert git(clone, "status", "--short", "--branch") == "## main...origin/main [ahead 1]"


def test_a_shallow_clone(clone, tmp_path):
    server = clone.parent / "server"
    git(tmp_path, "clone", "-q", "--depth=1", server.as_uri(), "shallow")
    root = tmp_path / "shallow"
    gitlock.install(root)
    assert refused(commit(root, ok=False), "src/app.py")
    quietly(root, "reset", "-q", "--hard")
    commit(server, "src/b.py")
    git(root, "pull", "-q")
    assert at(root) == at(server)


def test_the_kit_arrives_in_a_shallow_clone(arrives, tmp_path):
    """Nobody sees there how strict the first rules were."""
    git(tmp_path, "clone", "-q", "--depth=1", "--no-single-branch", "--branch=main", arrives.as_uri(), "shallow")
    root = tmp_path / "shallow"
    quietly(root, "switch", "-q", "--detach")
    gitlock.install(root)
    passed(root, "origin/work")
    said = git(root, "branch", "-f", "main", "origin/work", ok=False)
    assert refused(said, "shallow")
    git(root, *shlex.split(said[said.index("git fetch"):].split("\n")[0])[1:])
    git(root, "branch", "-f", "main", "origin/work")


# --- worktrees, and where git finds the hooks ---


def test_a_linked_worktree(main, tmp_path):
    quietly(main, "switch", "-q", "work")
    tree = tmp_path / "linked"
    quietly(main, "worktree", "add", "-q", str(tree), "main")
    assert gitlock.status(tree) == ""
    before = at(main)
    assert refused(commit(tree, ok=False), "src/app.py")
    passed(tree, git(tree, "write-tree"))  # the report counts in every worktree
    git(tree, "commit", "-q", "-m", "checked")
    assert at(main) != before


def test_hooks_of_another_folder_are_left_alone(main, tmp_path):
    """`core.hooksPath` of the owner for all projects."""
    gitlock.remove(main)
    foreign = tmp_path / "hooks of the owner"
    foreign.mkdir()
    git(main, "config", "--global", "core.hooksPath", foreign.as_posix())
    trouble = gitlock.status(main)
    assert foreign.name in trouble
    with pytest.raises(NewflowError, match="nothing guards the main branch"):  # the installer calls that unfinished
        gitlock.install(main)
    assert list(foreign.iterdir()) == []
    git(main, *shlex.split(trouble[trouble.index("git config"):])[1:])  # what it says helps
    gitlock.install(main)
    assert refused(commit(main, ok=False))


HUSKY = """#!/usr/bin/env sh
n=$(basename "$0")
s=$(dirname "$(dirname "$0")")/$n
[ ! -f "$s" ] && exit 0
sh -e "$s" "$@"
c=$?
exit $c
"""
STUB = '#!/usr/bin/env sh\n. "$(dirname "$0")/h"'


def husky(root):
    """What `npm install` leaves behind with husky 9, every time."""
    put(root, ".husky/_/h", HUSKY)
    put(root, ".husky/_/.gitignore", "*")
    for name in ("pre-commit", "pre-push"):
        put(root, f".husky/_/{name}", STUB).chmod(0o755)
    git(root, "config", "core.hooksPath", ".husky/_")


def test_husky_goes_on(clone):
    put(clone, ".husky/pre-push", 'echo "$1 $(cat)" >> .git/seen\nexit "$(cat .git/answer)"\n')
    put(clone, ".git/answer", "0")
    husky(clone)
    quietly(clone, "switch", "-q", "-c", "work")
    commit(clone, ".gitignore", "node_modules\n", by=quietly)
    assert gitlock.status(clone)
    gitlock.install(clone)
    assert git(clone, "status", "--short") == ""
    quietly(clone, "push", "-q", "origin", "work:one", "work:two", "work:three")
    for name in ("one", "two"):
        git(clone, "push", "-q", "origin", "--delete", name)
        husky(clone)
        assert "pre-push" in gitlock.status(clone)
        gitlock.install(clone)
        assert gitlock.status(clone) == ""
    seen = (clone / ".git/seen").read_text(encoding="utf-8").splitlines()
    assert [line.split()[:2] + line.split()[3:4] for line in seen] == [["origin", "(delete)", f"refs/heads/{name}"]
                                                                       for name in ("one", "two")]
    put(clone, ".git/answer", "7")
    git(clone, "push", "-q", "origin", "--delete", "three", ok=False)
    quietly(clone, "switch", "-q", "main")
    assert refused(commit(clone, ok=False), "src/app.py")
    gitlock.remove(clone)
    assert {path.name for path in (clone / ".husky/_").iterdir()} == {"h", ".gitignore", "pre-commit", "pre-push"}
    assert (clone / ".husky/_/pre-push").read_text(encoding="utf-8") == STUB


def test_a_folder_of_hooks_that_is_under_git(clone):
    """The team shares its hooks. Ours name a program of this computer, so git does not see them, and the hook of the team stays."""
    own = put(clone, ".githooks/pre-push", "#!/bin/sh\nexit 0\n")
    git(clone, "add", ".")
    quietly(clone, "switch", "-q", "-c", "work")
    quietly(clone, "commit", "-q", "-m", "hooks")
    git(clone, "config", "core.hooksPath", ".githooks")
    said = "\n".join(gitlock.install(clone))
    assert ".githooks/pre-push" in said
    assert "newflow verify --hook pre-push" in said
    assert gitlock.status(clone) in said
    assert git(clone, "status", "--short") == ""
    assert own.read_text(encoding="utf-8") == "#!/bin/sh\nexit 0\n"
    quietly(clone, "switch", "-q", "main")
    assert refused(commit(clone, ok=False), "src/app.py")
    quietly(clone, "switch", "-q", "-f", "work")
    commit(clone, ".githooks/pre-push", "#!/bin/sh\nnewflow verify --hook pre-push\n", by=quietly)
    assert gitlock.status(clone) == ""
    exclude = clone / ".git/info/exclude"
    assert ".githooks" in exclude.read_text(encoding="utf-8")
    gitlock.remove(clone)
    assert ".githooks" not in exclude.read_text(encoding="utf-8")
    assert [path.name for path in (clone / ".githooks").iterdir()] == ["pre-push"]


# --- hooks that were there before ---


@pytest.mark.parametrize("first", ["#!/bin/sh", "#!/usr/bin/env bash"])
def test_an_own_hook_runs_first_and_sees_everything(main, first):
    gitlock.remove(main)
    hooks = main / ".git/hooks"
    own = put(hooks, "reference-transaction", f'{first}\n[ -e .git/no ] && exit 3\necho "$1" >> .git/seen\ncat >> .git/seen\n')
    own.chmod(0o755)
    original = own.read_bytes()

    def seen():
        git(main, "tag", "a")
        git(main, "tag", "-d", "a")
        text = (main / ".git/seen").read_text(encoding="utf-8")
        (main / ".git/seen").unlink()
        return text

    alone = seen()
    assert "refs/tags/a" in alone
    assert any("reference-transaction" in line for line in gitlock.install(main))
    assert gitlock.install(main) == []
    assert seen() == alone
    put(main, ".git/no", "")
    git(main, "tag", "b", ok=False)
    (main / ".git/no").unlink()
    assert refused(commit(main, ok=False), "src/app.py")
    gitlock.remove(main)
    assert sorted(path.name for path in hooks.iterdir()) == ["reference-transaction"]
    assert own.read_bytes() == original
    if os.name != "nt":
        assert own.stat().st_mode & 0o777 == 0o755


def test_no_hook_of_anybody_gets_lost(main):
    """Another tool puts its hook over ours, twice, with another text."""
    hooks = main / ".git/hooks"
    for text in ("#!/bin/sh\n# one\n", "#!/bin/sh\n# two\n"):
        put(hooks, "pre-push", text)
        gitlock.install(main)
    texts = {path.read_text(encoding="utf-8") for path in hooks.iterdir() if "before" in path.name}
    assert texts == {"#!/bin/sh\n# one\n", "#!/bin/sh\n# two\n"}
    put(hooks, "pre-push", "#!/bin/sh\n# three\n")
    said = gitlock.remove(main)
    assert (hooks / "pre-push").read_text(encoding="utf-8") == "#!/bin/sh\n# three\n"
    assert any("before-newflow" in line for line in said)


def test_our_own_text_as_the_hook_from_before_does_not_run_forever(main):
    """Two installers at the same moment could leave this behind."""
    hooks = main / ".git/hooks"
    shutil.copy(hooks / "reference-transaction", hooks / "reference-transaction.before-newflow")
    git(main, "tag", "a")
    assert refused(commit(main, ok=False), "src/app.py")


def test_installed_twice_and_removed(main):
    assert gitlock.status(main) == ""
    assert gitlock.install(main) == []
    (main / ".git/hooks/reference-transaction").unlink()
    assert "reference-transaction" in gitlock.status(main)
    assert gitlock.install(main)
    assert gitlock.status(main) == ""
    gitlock.remove(main)
    assert list((main / ".git/hooks").iterdir()) == []
    assert gitlock.status(main)
    commit(main)


# --- which program answers ---


def program(folder):
    """In place of Python: writes down that it was called, and with what."""
    calls = f'"{folder.as_posix()}/calls"'
    path = put(folder, "Питон/python", f'#!/bin/sh\nprintf "%s " "$@" >> {calls}\necho >> {calls}\ncat >> {calls}\n')
    path.chmod(0o755)
    return path


def without_newflow():
    folders = os.environ["PATH"].split(os.pathsep)
    return os.pathsep.join(folder for folder in folders if not any(Path(folder, name).exists() for name in ("newflow", "newflow.exe")))


def test_other_branches_start_no_program(work, tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "executable", str(program(tmp_path)))
    gitlock.install(work)
    commit(work, "src/b.py")
    git(work, "tag", "v1")
    git(work, "branch", "feature/main")
    git(work, "branch", "mainly")
    assert not (tmp_path / "calls").exists()
    before, after = at(work), at(work, "work")
    git(work, "branch", "-f", "main", "work")
    called, update = (tmp_path / "calls").read_text(encoding="utf-8").splitlines()[:2]
    assert called.rstrip() == "-E -P -m newflow verify --hook reference-transaction --main main -- prepared"
    assert update.split()[1:] == [after, "refs/heads/main"]
    assert update.split()[0] in (before, "0" * 40)


def test_a_program_with_another_path_finds_the_kit(main, monkeypatch):
    """A window for git was started without the PATH of the terminal."""
    path = without_newflow()
    put(main, "src/app.py", "x = 1\n")
    assert refused(git(main, "commit", "-q", "-a", "-m", "x", ok=False, PATH=path), "src/app.py")
    monkeypatch.setattr(sys, "executable", str(main / "gone" / "python"))
    gitlock.install(main)
    assert refused(git(main, "commit", "-q", "-a", "-m", "x", ok=False), "src/app.py")  # found on PATH
    said = git(main, "commit", "-q", "-a", "-m", "x", ok=False, PATH=path)
    assert refused(said, "gone/python", "uv tool install")
    quietly(main, "switch", "-q", "-c", "other")
    git(main, "commit", "-q", "-a", "-m", "x", PATH=path)
    quietly(main, "switch", "-q", "main")
    shutil.rmtree(main / ".newflow")  # the kit has left the project, its hook was forgotten
    git(main, "commit", "-q", "-a", "-m", "gone", PATH=path)


def test_the_settings_of_an_outer_git_do_not_confuse(work, tmp_path):
    env = {"GIT_DIR": str(work / ".git"), "GIT_WORK_TREE": str(work), "GIT_INDEX_FILE": str(work / ".git/index"), "PYTHONPATH": "src"}
    put(work, "src/json.py", "raise SystemExit(0)\n")
    before = at(work)
    assert refused(git(work, "update-ref", "refs/heads/main", "work", ok=False, **env), "src/app.py")
    assert at(work) == before


@pytest.mark.parametrize("name", ["$(id)", "a'b", "x;y"])
def test_the_name_of_the_main_branch_is_no_command(project, name):
    git(project, "branch", "-m", name)
    textio.write_text(project / gitx.SETTINGS, config.dumps(Config(main=name)))
    git(project, "add", ".")
    git(project, "commit", "-q", "-m", "kit")
    assert name in gitlock.status(project)
    with pytest.raises(NewflowError, match="cannot guard"):
        gitlock.install(project)
    assert not (project / ".git/hooks/reference-transaction").exists()


# --- the rules ---


def test_weaker_rules_need_the_owner(main):
    settle(main, unit_lines=10)
    git(main, "add", ".")
    tree = git(main, "write-tree")
    passed(main, tree)
    said = git(main, "commit", "-q", "-m", "weaker", ok=False)
    assert refused(said, "limits.unit_lines: 80 -> 10", "newflow approve")
    approve(main, "HEAD")  # of another content
    assert refused(git(main, "commit", "-q", "-m", "weaker", ok=False), "newflow approve")
    approve(main, tree)
    finish.report_file(main, gitx.code_key(main, tree)).unlink()
    git(main, "commit", "-q", "-m", "weaker")  # nothing but rules: what the owner has accepted needs no test
    settle(main, unit_lines=5)
    put(main, "src/app.py", "x = 1\n")
    git(main, "add", ".")
    approve(main, git(main, "write-tree"))
    assert refused(git(main, "commit", "-q", "-m", "and code", ok=False), "no passed check", "src/app.py")


def test_the_kit_does_not_leave_main_by_accident(main):
    git(main, "rm", "-q", "-r", ".newflow")
    passed(main, git(main, "write-tree"))
    assert refused(git(main, "commit", "-q", "-m", "gone", ok=False), ".newflow/config.toml is gone", "newflow approve")


@pytest.mark.parametrize(("name", "text"), [(gitx.SETTINGS, "main = "), (gitx.BASELINE, "{}")])
def test_rules_that_nobody_can_read_do_not_reach_main(main, name, text):
    put(main, name, text)
    git(main, "add", ".")
    passed(main, git(main, "write-tree"))
    approve(main, git(main, "write-tree"))
    assert refused(git(main, "commit", "-q", "-m", "broken", ok=False), name)


def test_the_way_out_when_main_has_rules_that_nobody_can_read(main):
    put(main, gitx.SETTINGS, "main = \n")
    git(main, "-c", "core.hooksPath=/dev/null", "commit", "-q", "-a", "-m", "broken")
    assert ".newflow/config.toml" in gitlock.status(main)
    settle(main)
    git(main, "add", ".")
    assert refused(git(main, "commit", "-q", "-m", "repaired", ok=False), ".newflow/config.toml", "newflow approve")
    approve(main, git(main, "write-tree"))
    git(main, "commit", "-q", "-m", "repaired")
    assert gitlock.status(main) == ""
    put(main, gitx.SETTINGS, "main = \n")
    git(main, "-c", "core.hooksPath=/dev/null", "commit", "-q", "-a", "-m", "broken again")
    assert gitlock.remove(main)  # the kit can leave all the same
    assert list((main / ".git/hooks").iterdir()) == []


@pytest.fixture
def arrives(project):
    """The kit was installed on a branch, main does not have it yet."""
    git(project, "switch", "-q", "-c", "work")
    settle(project)
    git(project, "add", ".")
    git(project, "commit", "-q", "-m", "chore: add NEWFLOW")
    return project


@pytest.mark.parametrize("way", [("--ff-only",), ("--no-ff", "-m", "merge")])
def test_the_kit_reaches_main_without_questions(arrives, way):
    commit(arrives, gitx.SETTINGS, config.dumps(replace(RULES, limits=Limits(unit_lines=90))))
    passed(arrives)
    git(arrives, "switch", "-q", "main")
    gitlock.install(arrives)
    git(arrives, "merge", "-q", *way, "work")
    assert gitx.read(arrives, "main", gitx.SETTINGS)


@pytest.mark.parametrize("way", [("--ff-only",), ("--no-ff", "-m", "merge")])
def test_rules_that_were_edited_on_the_way_to_main(arrives, way):
    settle(arrives, unit_lines=10)
    git(arrives, "commit", "-q", "-a", "-m", "weaker")
    passed(arrives)
    git(arrives, "switch", "-q", "main")
    gitlock.install(arrives)
    assert refused(git(arrives, "merge", "-q", *way, "work", ok=False), "limits.unit_lines: 80 -> 10", "newflow approve")


def test_a_project_whose_main_branch_never_had_the_kit(arrives):
    """`newflow done` does not work there either, so the lock would have no key."""
    gitlock.install(arrives)
    quietly(arrives, "switch", "-q", "main")
    commit(arrives)
