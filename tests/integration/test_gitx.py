"""Questions to git and commits, in real repositories. The project of the fixture has a space and Russian letters in its path."""

import hashlib
import json
import os
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from newflow import config, gitx, proc, tools
from newflow.errors import NewflowError
from newflow.gitx import FileDiff

WINDOWS = os.name == "nt"
posix_only = pytest.mark.skipif(WINDOWS, reason="Windows does not allow such names")


def git(root: Path, *args: str, code: int = 0, env: dict[str, str] | None = None) -> str:
    """Git as the owner would call it, independent of the code under test."""
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, encoding="utf-8", check=False, env={**os.environ, **(env or {})})
    assert done.returncode == code, done.stdout + done.stderr
    return done.stdout.strip()


def write(root: Path, path: str, content: str | bytes) -> None:
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(content.encode() if isinstance(content, str) else content)


def save(root: Path, message: str = "next") -> str:
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", message)
    return git(root, "rev-parse", "HEAD")


def script(root: Path, path: str, text: str) -> None:
    write(root, path, f"#!/bin/sh\n{text}\n")
    (root / path).chmod(0o755)


def blob(content: str | bytes) -> str:
    data = content.encode() if isinstance(content, str) else content
    return hashlib.sha1(b"blob %d\0%b" % (len(data), data)).hexdigest()


APP = "def add(a, b):\n    return a + b\n"  # src/app.py of the fixture, which on Windows has other line ends
CONFIG, BASELINE = ".newflow/config.toml", ".newflow/baseline.json"


def kit(root: Path, main: str = "", before: str = "", language: str = "ru") -> dict[str, str]:
    """Write both protected files, as the installer does."""
    rules = {CONFIG: config.dumps(config.Config(main=main, language=language)),
             BASELINE: json.dumps({"version": 1, "commit": before, "findings": [], "tests": []})}
    for path, text in rules.items():
        write(root, path, text)
    return rules


def counting(root: Path) -> dict[str, str | None]:
    return {path: gitx.ruled(root, path) for path in (CONFIG, BASELINE)}


@pytest.fixture
def empty(sandbox: Path, tmp_path: Path) -> Path:
    """A repository without a commit."""
    root = tmp_path / "пусто"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    return root


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """Grows with every program that is started."""
    programs: list[object] = []
    real = subprocess.Popen.__init__

    def counted(self, *args, **kwargs):
        programs.append(args)
        real(self, *args, **kwargs)

    monkeypatch.setattr(subprocess.Popen, "__init__", counted)
    return programs


# --- git, try_git ------------------------------------------------------------------------------------------------------


def test_git_gives_the_answer_without_the_last_line_break(project):
    write(project, "заметка.txt", "x")
    save(project, "Первая строка\n\nвторая")
    assert gitx.git(project, "log", "-1", "--format=%B") == "Первая строка\n\nвторая\n"
    assert gitx.git(project, "ls-files", "-z") == "src/app.py\0заметка.txt\0"


def test_git_takes_input_and_environment(project):
    assert gitx.git(project, "hash-object", "--stdin", input="привет\n") == blob("привет\n")
    first = git(project, "rev-parse", "HEAD")
    many = gitx.git(project, "cat-file", "--batch-check", input=f"{first}\n" * 5_000)  # more than a pipe holds, in both directions
    assert len(many.splitlines()) == 5_000
    assert gitx.git(project, "var", "GIT_AUTHOR_IDENT", env={"GIT_AUTHOR_NAME": "Имя"}).startswith("Имя <")


def test_git_fails_with_the_words_of_git(project):
    with pytest.raises(NewflowError, match="no-such-branch"):
        gitx.git(project, "switch", "no-such-branch")
    assert gitx.try_git(project, "switch", "no-such-branch") is None
    assert gitx.try_git(project, "rev-parse", "--is-inside-work-tree") == "true"


def test_a_missing_git_is_an_error_for_both(project, monkeypatch):
    monkeypatch.setenv("PATH", str(project))
    for ask in (gitx.git, gitx.try_git):
        with pytest.raises(NewflowError, match="git"):
            ask(project, "--version")


def test_the_repository_of_a_hook_is_not_the_one_we_are_asked_about(project, empty, monkeypatch):
    monkeypatch.setenv("GIT_DIR", str(empty / ".git"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(empty / "index"))
    assert gitx.head(project) == git(project, "rev-parse", "HEAD", env={"GIT_DIR": str(project / ".git")})


@pytest.mark.skipif(not WINDOWS, reason="only Windows opens a window for a console")
@pytest.mark.parametrize("flags", [0x00000008, 0x08000000], ids=["without a console", "with a hidden console"])
def test_no_console_window_appears(project, flags):
    code = textwrap.dedent("""
        import sys
        from pathlib import Path
        from newflow import gitx
        ask = "import ctypes; print(ctypes.windll.kernel32.GetConsoleWindow())"
        print(gitx.git(Path(sys.argv[1]), "-c", f"alias.window=!'{sys.executable}' -c '{ask}'", "window"))
    """)
    # python.exe of .venv only starts this one, which without a console would open one before our code begins
    real = sys._base_executable
    env = {**os.environ, "PYTHONPATH": str(Path(gitx.__file__).parents[1])}
    done = subprocess.run([real, "-c", code, str(project)], capture_output=True, text=True, creationflags=flags, env=env, check=False)
    assert (done.stdout.split(), done.stderr) == (["0"], "")


# --- head, branch, main_branch, base -----------------------------------------------------------------------------------


def test_head_and_branch(project):
    first = git(project, "rev-parse", "HEAD")
    assert (gitx.head(project), gitx.branch(project)) == (first, "main")
    git(project, "switch", "-qc", "работа/один")
    assert gitx.branch(project) == "работа/один"
    git(project, "switch", "-q", "--detach")
    assert (gitx.head(project), gitx.branch(project)) == (first, None)


def test_a_repository_without_commits(empty):
    assert (gitx.head(empty), gitx.branch(empty), gitx.main_branch(empty), gitx.base(empty)) == (None, "main", "main", None)


def test_a_folder_without_a_repository_is_an_error_and_not_an_empty_answer(sandbox, tmp_path):
    for ask in (gitx.head, gitx.branch, gitx.base, gitx.work_tree):
        with pytest.raises(NewflowError, match="not a git repository"):
            ask(tmp_path)


def test_main_branch(project):
    git(project, "branch", "-m", "trunk")
    assert gitx.main_branch(project) == "trunk"  # the only one there is
    git(project, "branch", "master")
    assert gitx.main_branch(project) == "master"
    git(project, "branch", "main")
    assert gitx.main_branch(project) == "main"
    git(project, "update-ref", "refs/remotes/origin/develop/next", "HEAD")
    git(project, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop/next")
    assert gitx.main_branch(project) == "develop/next"
    write(project, ".newflow/config.toml", config.dumps(config.Config(main="релиз")))
    assert gitx.main_branch(project) == "релиз"


def test_main_branch_that_exists_only_on_the_server(project):
    git(project, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(project, "switch", "-qc", "feature")
    git(project, "branch", "-D", "main")
    assert gitx.main_branch(project) == "main"
    old = git(project, "rev-parse", "HEAD")
    write(project, "new.py", "x = 1\n")
    save(project)
    assert gitx.base(project) == old


def test_base_on_main_is_the_last_commit(project):
    write(project, "a.py", "a = 1\n")
    last = save(project)
    write(project, "b.py", "not committed\n")
    assert gitx.base(project) == last


def test_base_on_a_branch_is_where_it_left_main(project):
    fork = git(project, "rev-parse", "HEAD")
    git(project, "switch", "-qc", "feature")
    write(project, "a.py", "a = 1\n")
    save(project)
    assert gitx.base(project) == fork
    git(project, "switch", "-q", "main")
    write(project, "b.py", "b = 1\n")
    save(project, "main moves ahead")
    git(project, "switch", "-q", "feature")
    assert gitx.base(project) == fork
    git(project, "switch", "-q", "--detach")
    assert gitx.base(project) == fork


def test_commits_that_the_server_already_has_on_main_are_old(project):
    """Somebody fetched, did not pull, and started a branch from origin/main."""
    git(project, "switch", "-q", "--detach")
    write(project, "colleague.py", "x = 1\n")
    on_server = save(project, "by a colleague")
    git(project, "update-ref", "refs/remotes/origin/main", on_server)
    git(project, "switch", "-qc", "feature")
    write(project, "mine.py", "y = 1\n")
    save(project)
    assert gitx.base(project) == on_server


def test_what_was_there_before_the_installation_is_old(project):
    git(project, "switch", "-qc", "feature")
    write(project, "before.py", "x = 1\n")
    before = save(project, "work before the kit")
    write(project, ".newflow/baseline.json", json.dumps({"version": 1, "commit": before, "findings": [], "tests": []}))
    save(project, "the kit")
    write(project, "after.py", "y = 1\n")
    save(project, "work with the kit")
    assert gitx.base(project) == before


def test_the_last_commit_before_the_installation(project):
    assert gitx.before_installation(project) is None
    first = git(project, "rev-parse", "HEAD")
    for commit, said in ((first, first), ("", ""), ("1" * 40, None), ("main", None)):  # the third one: of a history that was cut off
        write(project, ".newflow/baseline.json", json.dumps({"version": 1, "commit": commit, "findings": [], "tests": []}))
        assert gitx.before_installation(project) == said


def test_a_baseline_commit_that_is_not_between_main_and_head_does_not_count(project):
    first = git(project, "rev-parse", "HEAD")
    write(project, "a.py", "a = 1\n")
    fork = save(project)
    git(project, "switch", "-qc", "other")
    write(project, "o.py", "o = 1\n")
    other = save(project)
    git(project, "switch", "-qc", "feature", "main")
    write(project, "f.py", "f = 1\n")
    save(project)
    for commit in (first, other, "", "f" * 40, "--help"):  # too old, elsewhere, none, unknown, no commit at all
        write(project, ".newflow/baseline.json", json.dumps({"version": 1, "commit": commit}))
        assert gitx.base(project) == fork, commit


@pytest.mark.parametrize("text", ["{", "[]", "{}"])
def test_a_damaged_baseline_is_named(project, text):
    write(project, ".newflow/baseline.json", text)
    with pytest.raises(NewflowError, match=r"baseline\.json"):
        gitx.base(project)


def test_a_main_branch_that_does_not_exist_is_an_error(project):
    write(project, CONFIG, config.dumps(config.Config(main="mian")))
    for committed in (False, True):
        if committed:
            save(project)
        for ask in (gitx.base, counting):
            with pytest.raises(NewflowError, match="mian"):
                ask(project)


def test_unrelated_histories_have_no_base(project):
    git(project, "switch", "-q", "--orphan", "alone")
    write(project, "a.py", "a = 1\n")
    save(project)
    assert gitx.base(project) is None


# --- the rules that count ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("committed", [False, True], ids=["in the working folder", "in a commit of the branch"])
def test_edited_rules_do_not_make_new_code_old(project, committed):
    """One line, `main` or `commit`, would let everything pass."""
    rules = kit(project)
    fork = save(project, "the kit")
    git(project, "switch", "-qc", "feature")
    write(project, "new.py", "x = 1\n")
    new = save(project)
    for edited in ({"main": "feature"}, {"before": new}):
        kit(project, **edited)
        if committed:
            save(project, "other rules")
        assert (gitx.main_branch(project), gitx.base(project)) == ("main", fork)
        assert counting(project) == rules


def test_a_protected_file_that_main_does_not_have_does_not_count(project):
    write(project, CONFIG, "")
    fork = save(project, "the kit")
    git(project, "switch", "-qc", "feature")
    write(project, "new.py", "x = 1\n")
    write(project, BASELINE, json.dumps({"commit": save(project)}))
    assert (gitx.base(project), counting(project)) == (fork, {CONFIG: "", BASELINE: None})
    save(project, "a list of old errors")
    assert (gitx.base(project), counting(project)) == (fork, {CONFIG: "", BASELINE: None})


def test_until_the_kit_is_on_main_its_first_commit_counts(project):
    git(project, "switch", "-qc", "feature")
    write(project, "before.py", "x = 1\n")
    before = save(project, "work before the kit")
    rules = kit(project, before=before)
    save(project, "the kit")
    write(project, "after.py", "y = 1\n")
    after = save(project)

    kit(project, main="feature", before=after)
    assert (gitx.main_branch(project), gitx.base(project), counting(project)) == ("main", before, rules)
    save(project, "other rules")
    assert (gitx.main_branch(project), gitx.base(project), counting(project)) == ("main", before, rules)
    git(project, "rm", "-rqf", ".newflow")
    git(project, "commit", "-qm", "no rules")
    assert (gitx.main_branch(project), gitx.base(project), counting(project)) == ("main", before, rules)
    kit(project, main="feature", before=after)
    save(project, "added again")
    assert (gitx.main_branch(project), gitx.base(project), counting(project)) == ("main", before, rules)


def test_a_merge_does_not_make_edited_rules_the_first_ones(project):
    """A branch with edited rules goes into one that does not have the kit yet, as into main."""
    git(project, "switch", "-qc", "feature")
    rules = kit(project)
    save(project, "the kit")
    kit(project, main="feature", language="en")
    save(project, "other rules")
    git(project, "switch", "-qc", "release", "main")
    git(project, "merge", "-q", "--no-ff", "--no-commit", "feature")
    assert (gitx.main_branch(project), counting(project)) == ("main", rules)
    git(project, "commit", "-qm", "merge")
    assert (gitx.main_branch(project), counting(project)) == ("main", rules)


@pytest.mark.parametrize("year", [1990, 2099])
def test_two_installations_that_were_merged_are_an_error_that_names_both(project, year):
    """Neither a date, which anybody can set, nor the result of the merge says which of them counts."""
    git(project, "switch", "-qc", "feature")
    kit(project)
    first = save(project, "the kit")
    git(project, "switch", "-q", "--orphan", "elsewhere")
    kit(project, main="feature")
    git(project, "add", "-A")
    git(project, "commit", "-qm", "another one", env={"GIT_COMMITTER_DATE": f"{year}-01-01T00:00:00Z"})
    second = git(project, "rev-parse", "HEAD")
    kit(project, main="feature", language="en")
    save(project, "edited there")
    git(project, "switch", "-q", "feature")
    git(project, "merge", "-q", "--allow-unrelated-histories", "-X", "theirs", "-m", "merge", "elsewhere")
    for ask in (gitx.main_branch, gitx.base, counting):
        with pytest.raises(NewflowError) as error:
            ask(project)
        assert first[:12] in error.value.message
        assert second[:12] in error.value.message


def test_the_same_installation_on_two_branches_is_no_contradiction(project):
    git(project, "switch", "-qc", "feature")
    rules = kit(project)
    save(project, "the kit")
    git(project, "switch", "-qc", "other", "main")
    write(project, "other.py", "x = 1\n")
    save(project)
    git(project, "cherry-pick", "feature")
    for language in ("ru", "en"):  # the second edit starts from rules that are not the first ones any more
        kit(project, main="other", language=language)
        save(project, "other rules")
    git(project, "switch", "-q", "feature")
    write(project, "mine.py", "y = 1\n")
    save(project)
    git(project, "merge", "-q", "-X", "theirs", "-m", "merge", "other")
    assert 'main = "other"' in (project / CONFIG).read_text()
    assert (gitx.main_branch(project), counting(project)) == ("main", rules)


def test_rules_of_an_earlier_installation_do_not_count(project):
    kit(project, main="gone")
    save(project, "the kit")
    git(project, "rm", "-rqf", ".newflow")
    git(project, "commit", "-qm", "without the kit")
    git(project, "switch", "-qc", "feature")
    rules = kit(project)
    save(project, "the kit again")
    assert (gitx.main_branch(project), counting(project)) == ("main", rules)


def test_a_branch_keeps_the_rules_it_got_from_main_when_main_loses_the_kit(project):
    kit(project, language="en")
    save(project, "the kit")
    rules = kit(project)
    fork = save(project, "other rules, approved")
    git(project, "branch", "feature")
    git(project, "rm", "-rqf", ".newflow")
    git(project, "commit", "-qm", "without the kit")
    git(project, "switch", "-q", "feature")
    write(project, "new.py", "x = 1\n")
    new = save(project)
    for change in ("nothing", "edited", "edited in a commit", "deleted in a commit"):
        if change.startswith("edited"):
            kit(project, main="feature", before=new)
        if change.startswith("deleted"):
            git(project, "rm", "-rqf", ".newflow")
        if change.endswith("commit"):
            git(project, "add", "-A")
            git(project, "commit", "-qm", change)
        assert (change, gitx.main_branch(project), gitx.base(project)) == (change, "main", fork)
        assert counting(project) == rules


def test_a_new_installation_on_main_counts_before_it_is_committed(project):
    kit(project, main="gone")
    save(project, "the kit")
    git(project, "rm", "-rqf", ".newflow")
    git(project, "commit", "-qm", "without the kit")
    rules = kit(project)
    assert (gitx.main_branch(project), counting(project)) == ("main", rules)


def test_a_shallow_clone_is_strict_or_says_what_is_missing(project, tmp_path):
    """Where its history is cut off, everything looks as if one commit had brought it."""
    git(tmp_path, "clone", "-q", "--depth=1", project.as_uri(), "before the kit")
    rules = kit(project)
    save(project, "the kit")
    git(project, "switch", "-qc", "feature")
    kit(project, main="feature")
    write(project, "new.py", "x = 1\n")
    save(project, "other rules")
    git(project, "switch", "-q", "main")  # as on a server: a clone takes this one for the main branch

    git(tmp_path, "clone", "-q", "--depth=1", "--branch=main", project.as_uri(), "of main")
    clone = tmp_path / "of main"
    kit(clone, main="feature")
    assert (gitx.main_branch(clone), gitx.base(clone), counting(clone)) == ("main", git(clone, "rev-parse", "HEAD"), rules)
    git(clone, "fetch", "-q", "--depth=1", "origin", "feature")
    git(clone, "checkout", "-qf", "FETCH_HEAD")
    assert (gitx.main_branch(clone), gitx.base(clone), counting(clone)) == ("main", None, rules)  # no base: everything is new

    git(tmp_path, "clone", "-q", "--depth=1", "--branch=feature", project.as_uri(), "of a branch")
    for ask in (gitx.main_branch, gitx.base, counting):
        for name in ("before the kit", "of a branch"):
            with pytest.raises(NewflowError, match="shallow") as error:
                ask(tmp_path / name)
    git(tmp_path / "of a branch", *error.value.hint.split()[1:])
    assert (gitx.main_branch(tmp_path / "of a branch"), counting(tmp_path / "of a branch")) == ("main", rules)
    assert gitx.base(tmp_path / "of a branch") == git(project, "rev-parse", "main")


def test_rules_that_were_never_committed_count_as_they_lie_there(project, empty):
    for root in (project, empty):
        assert counting(root) == {CONFIG: None, BASELINE: None}
        rules = kit(root, main="main")
        assert (gitx.main_branch(root), counting(root)) == ("main", rules)


def test_ruled_from_a_given_commit(project):
    kit(project, main="nowhere")
    first = save(project)
    kit(project)
    save(project)
    assert 'main = "nowhere"' in (gitx.ruled(project, CONFIG, first) or "")
    assert gitx.ruled(project, CONFIG, f"{first}^") is None
    with pytest.raises(NewflowError):
        gitx.ruled(project, CONFIG, "1" * 40)


def test_the_newer_main_branch_counts_the_one_here_or_the_one_on_the_server(project):
    old = kit(project)
    first = save(project)
    new = kit(project, language="en")
    second = save(project)
    git(project, "update-ref", "refs/remotes/origin/main", first)
    assert counting(project) == new  # the owner has not pushed yet
    git(project, "update-ref", "refs/remotes/origin/main", second)
    git(project, "reset", "-q", "--hard", first)
    assert counting(project) == new  # fetched, but not pulled
    write(project, "a.py", "a = 1\n")
    save(project)
    assert counting(project) == old  # both went on

    git(project, "reset", "-q", "--hard", f"{first}^")
    write(project, "a.py", "a = 1\n")
    save(project)
    assert counting(project) == new  # both went on, and only the server has the kit


def test_the_rules_on_main_can_name_another_main_branch(project):
    kit(project, main="develop")
    save(project)
    git(project, "switch", "-qc", "develop")
    rules = kit(project, main="develop", language="en")
    fork = save(project)
    git(project, "switch", "-qc", "feature")
    kit(project, main="feature")
    save(project)
    assert (gitx.main_branch(project), gitx.base(project), counting(project)) == ("develop", fork, rules)


@pytest.mark.parametrize("on_server", [False, True])
def test_a_main_branch_with_a_name_of_its_own(project, on_server):
    """Git cannot guess it, so the first commit of the kit says it; or the server does."""
    git(project, "branch", "-m", "trunk")
    rules = kit(project, main="" if on_server else "trunk")
    fork = save(project)
    if on_server:
        git(project, "update-ref", "refs/remotes/origin/trunk", fork)
        git(project, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
    git(project, "switch", "-qc", "feature")
    write(project, "new.py", "x = 1\n")
    kit(project, main="feature", before=save(project))
    save(project)
    assert (gitx.main_branch(project), gitx.base(project), counting(project)) == ("trunk", fork, rules)


@pytest.mark.parametrize("content", [b"\xff", b"{"], ids=["not a text", "not JSON"])
def test_a_damaged_file_on_main_is_named(project, content):
    kit(project)
    write(project, BASELINE, content)
    save(project)
    kit(project)  # what lies in the working folder does not help
    with pytest.raises(NewflowError, match=r"baseline\.json"):
        gitx.base(project)


def test_the_main_branch_takes_at_most_three_calls_of_git(project, started):
    """The hooks of the git lock ask for it every time."""
    kit(project)
    save(project)
    git(project, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(project, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    git(project, "switch", "-qc", "feature")
    gitx._close_reader()
    started.clear()
    assert gitx.main_branch(project) == "main"
    assert len(started) <= 3


def test_replaced_commits_and_an_invented_history_do_not_count(project):
    fork = git(project, "rev-parse", "HEAD")
    git(project, "switch", "-qc", "feature")
    write(project, "new.py", "x = 1\n")
    new = save(project)
    git(project, "switch", "-q", "main")
    write(project, "b.py", "b = 1\n")
    main = save(project, "main moves ahead")
    git(project, "switch", "-q", "feature")
    git(project, "replace", "--graft", main, fork, new)
    assert git(project, "merge-base", "HEAD", "main") == new  # what git says by itself: everything is old
    assert gitx.base(project) == fork
    git(project, "replace", "-d", main)
    write(project, ".git/info/grafts", f"{main} {fork} {new}\n")
    assert git(project, "merge-base", "HEAD", "main") == new
    assert gitx.base(project) == fork


# --- work_tree ---------------------------------------------------------------------------------------------------------


def test_work_tree_has_untracked_and_changed_files_and_no_ignored_ones(project):
    write(project, ".gitignore", "*.log\n/build/\n")
    write(project, "новая папка/файл один.txt", "привет\n")
    write(project, "src/app.py", APP + "# more\n")
    write(project, "debug.log", "x")
    write(project, "build/out.js", "x")
    assert gitx.files(project, gitx.work_tree(project)) == {
        ".gitignore": blob("*.log\n/build/\n"),
        "новая папка/файл один.txt": blob("привет\n"),
        "src/app.py": blob(APP + "# more\n"),
    }


def test_work_tree_is_the_tree_a_commit_would_have(project):
    write(project, "src/b.py", "b = 1\n")
    (project / "src" / "app.py").unlink()
    tree = gitx.work_tree(project)
    save(project)
    assert tree == git(project, "rev-parse", "HEAD^{tree}")


def test_work_tree_touches_neither_index_nor_files(project):
    write(project, "staged.py", "s = 1\n")
    git(project, "add", "staged.py")
    write(project, "staged.py", "s = 2\n")
    write(project, "new.py", "n = 1\n")
    index = project / ".git" / "index"
    before = (index.read_bytes(), index.stat().st_mtime_ns, git(project, "--no-optional-locks", "status", "--porcelain"))
    (project / ".git" / "index.lock").write_text("")  # another git command is at work
    tree = gitx.work_tree(project)
    assert (project / ".git" / "index.lock").exists()
    (project / ".git" / "index.lock").unlink()
    assert (index.read_bytes(), index.stat().st_mtime_ns, git(project, "--no-optional-locks", "status", "--porcelain")) == before
    assert gitx.files(project, tree)["staged.py"] == blob("s = 2\n")


def test_work_tree_leaves_nothing_in_the_temp_folder(project, tmp_path, monkeypatch):
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(temp))
    gitx.work_tree(project)
    assert list(temp.iterdir()) == []


@pytest.mark.parametrize("flagged", [False, True])
def test_work_tree_sees_a_change_of_the_same_size_in_the_same_moment(project, flagged, monkeypatch):
    """Git trusts size and time of a file only when its index is younger than the file, so the copy must have the time of the index."""
    file, index, moment = project / "same.py", project / ".git" / "index", 1_700_000_000 * 10**9
    # this other time, which nobody can set, gives most changes away on POSIX
    monkeypatch.setattr(gitx, "OUR_INDEX", (*gitx.OUR_INDEX, "-c", "core.trustCtime=false"))
    write(project, "same.py", "x = 1\n")
    os.utime(file, ns=(moment, moment))
    git(project, "add", "same.py")
    write(project, "same.py", "x = 2\n")
    if flagged:  # then the copy of the index is written once more before git compares
        git(project, "update-index", "--assume-unchanged", "src/app.py")
    for changed in (file, index):
        os.utime(changed, ns=(moment, moment))
    assert gitx.files(project, gitx.work_tree(project))["same.py"] == blob("x = 2\n")


@pytest.mark.skipif(WINDOWS, reason="Windows keeps no time of a change that a program cannot set")
def test_work_tree_sees_a_change_whose_time_was_put_back(project):
    """Of the same size as well, and with settings that make git content with that."""
    git(project, "config", "core.trustCtime", "false")
    git(project, "config", "core.checkStat", "minimal")
    file = project / "same.py"
    write(project, "same.py", "x = 1\n")
    save(project)
    before = file.stat()
    while int(file.stat().st_ctime) == int(before.st_ctime):  # git compares whole seconds
        time.sleep(0.05)
        write(project, "same.py", "x = 2\n")
    os.utime(file, ns=(before.st_atime_ns, before.st_mtime_ns))
    later = before.st_mtime_ns + 5 * 10**9
    os.utime(project / ".git" / "index", ns=(later, later))
    assert git(project, "--no-optional-locks", "status", "--porcelain") == ""  # git by itself does not see it
    assert gitx.files(project, gitx.work_tree(project))["same.py"] == blob("x = 2\n")


def test_work_tree_without_commits(empty):
    assert gitx.files(empty, gitx.work_tree(empty)) == {}
    write(empty, "a.py", "a = 1\n")
    assert gitx.files(empty, gitx.work_tree(empty)) == {"a.py": blob("a = 1\n")}


def test_work_tree_during_a_conflict_has_the_file_as_it_lies_there(project):
    git(project, "switch", "-qc", "other")
    write(project, "src/app.py", "other\n")
    save(project)
    git(project, "switch", "-q", "main")
    write(project, "src/app.py", "main\n")
    save(project)
    git(project, "merge", "other", code=1)
    lies = (project / "src" / "app.py").read_bytes()
    assert b"<<<<<<<" in lies
    assert gitx.files(project, gitx.work_tree(project)) == {"src/app.py": blob(lies)}


def test_work_tree_of_a_linked_worktree_is_its_own(project, tmp_path):
    git(project, "worktree", "add", "-q", "-b", "side", str(tmp_path / "рядом"))
    write(tmp_path / "рядом", "side.py", "s = 1\n")
    write(project, "main.py", "m = 1\n")
    assert set(gitx.files(project, gitx.work_tree(tmp_path / "рядом"))) == {"src/app.py", "side.py"}
    assert set(gitx.files(project, gitx.work_tree(project))) == {"src/app.py", "main.py"}


def test_work_tree_is_the_same_through_another_name_of_the_folder(project, tmp_path):
    other = tmp_path / "другое имя"
    if WINDOWS:
        subprocess.run(["cmd", "/c", "mklink", "/J", str(other), str(project)], check=True, capture_output=True)
    else:
        other.symlink_to(project, target_is_directory=True)
    write(project, "a.py", "a = 1\n")
    assert gitx.work_tree(other) == gitx.work_tree(project)
    assert gitx.commit(other, "through the other name", ["a.py"]) == gitx.head(project)
    assert gitx.read(other, "HEAD", "a.py") == b"a = 1\n"


def test_parallel_calls_do_not_disturb_each_other(project):
    """On Windows git fails when two processes store the same new object at the same moment."""
    trees: list[str] = []
    for turn in range(3):
        for number in range(40):
            write(project, f"{turn}/f{number}.py", f"x = {turn}, {number}\n")
        trees.clear()
        threads = [threading.Thread(target=lambda: trees.append(gitx.work_tree(project))) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert len(trees) == 4
        assert len(set(trees)) == 1


def test_strict_line_end_settings_do_not_stop_work_tree(project):
    git(project, "config", "core.autocrlf", "input")
    git(project, "config", "core.safecrlf", "true")
    write(project, "mixed.txt", "a\r\nb\n")
    assert gitx.files(project, gitx.work_tree(project))["mixed.txt"] == blob("a\nb\n")


def test_a_sparse_checkout(project):
    """Git refuses to add files outside of the part that is checked out, and says so with a failure."""
    write(project, "docs/one.md", "1\n")
    write(project, "docs/two.md", "2\n")
    save(project)
    git(project, "sparse-checkout", "set", "src")
    assert not (project / "docs").exists()
    write(project, "src/new.py", "n = 1\n")
    write(project, "docs/one.md", "changed\n")
    write(project, "docs/new.md", "new\n")
    tree = gitx.work_tree(project)
    assert {change.path: change.status for change in gitx.diff(project, "HEAD", tree)} == {
        "docs/new.md": "A", "docs/one.md": "M", "src/new.py": "A"}
    if tools.numbers(git(project, "version")) < (2, 36):  # it keeps the flag of a file that came back, see the test below
        with pytest.raises(NewflowError, match="docs/one.md"):
            gitx.commit(project, "sparse", ["docs/one.md"])
        git(project, "update-index", "--no-skip-worktree", "docs/one.md")
    gitx.commit(project, "sparse", ["docs/new.md", "docs/one.md", "src/new.py"])
    assert git(project, "rev-parse", "HEAD^{tree}") == tree


FLAGS = ("--assume-unchanged", "--skip-worktree")


@pytest.mark.parametrize("flags", [FLAGS[:1], FLAGS[1:], FLAGS], ids=" ".join)
def test_a_file_that_git_was_told_not_to_look_at(project, flags):
    names = ("edited файл.py", "deleted.py", "same.py")
    for name in names:
        write(project, name, "x = 1\n")
    save(project)
    for flag in flags:
        git(project, "update-index", flag, *names)
    write(project, names[0], "x = 2\n")
    (project / names[1]).unlink()
    index = (project / ".git" / "index").read_bytes()
    (project / "sub").mkdir()
    for folder in (project, project / "sub"):
        assert gitx.files(project, gitx.work_tree(folder)) == {
            "src/app.py": git(project, "rev-parse", "HEAD:src/app.py"), names[0]: blob("x = 2\n"), names[2]: blob("x = 1\n")}
    assert (project / ".git" / "index").read_bytes() == index


def test_the_setting_with_which_git_flags_every_file_by_itself(project):
    git(project, "config", "core.ignoreStat", "true")
    write(project, "a.py", "a = 1\n")
    save(project)
    assert "h a.py" in git(project, "ls-files", "-v")
    write(project, "a.py", "a = 2\n")
    assert gitx.files(project, gitx.work_tree(project))["a.py"] == blob("a = 2\n")


@pytest.mark.parametrize("cone", ["--cone", "--no-cone"])
@pytest.mark.parametrize("by_itself", [True, False], ids=["", "git before 2.36"])
def test_flags_in_a_sparse_checkout(project, cone, by_itself):
    """Since 2.36 git drops the flag of a file that is there although it lies outside of the chosen part; this setting stops it."""
    for path in ("docs/written.md", "docs/left out.md", "src/a.py", "src/b.py"):
        write(project, path, "1\n")
    save(project)
    git(project, "sparse-checkout", "set", cone, "src")
    git(project, "config", "sparse.expectFilesOutsideOfPatterns", str(not by_itself))
    for path in ("docs/written.md", "src/a.py", "src/b.py"):
        write(project, path, "2\n")
    git(project, "update-index", "--assume-unchanged", "src/a.py")
    git(project, "update-index", "--skip-worktree", "src/b.py")
    assert {change.path: change.status for change in gitx.diff(project, "HEAD", gitx.work_tree(project))} == {
        "docs/written.md": "M", "src/a.py": "M", "src/b.py": "M"}


def test_a_program_that_tells_git_which_files_changed_is_not_asked(project):
    script(project, ".git/lies", "printf 'token\\0'")  # nothing did
    git(project, "config", "core.fsmonitor", ".git/lies")
    git(project, "status")
    git(project, "status")
    write(project, "src/app.py", "changed\n")
    assert git(project, "status", "--porcelain") == ""  # git believes it
    assert gitx.files(project, gitx.work_tree(project)) == {"src/app.py": blob("changed\n")}


def test_no_hook_of_the_project_runs_on_the_copy_of_the_index(project):
    script(project, ".git/hooks/post-index-change", "test -e .git/ran || { touch .git/ran; git reset -q; }")
    write(project, "src/app.py", "changed\n")
    assert gitx.files(project, gitx.work_tree(project)) == {"src/app.py": blob("changed\n")}
    assert not (project / ".git" / "ran").exists()


def test_a_setting_that_takes_the_working_folder_away_from_git_is_an_error(project, tmp_path):
    other = tmp_path / "другая папка"
    other.mkdir()
    write(project, "new.py", "x = 1\n")
    for name, value in {"core.worktree": other.as_posix(), "core.bare": "true"}.items():
        git(project, "config", name, value)
        for ask in (gitx.work_tree, lambda root: gitx.commit(root, "x", ["new.py"])):
            with pytest.raises(NewflowError, match=r"core\.worktree.*core\.bare|must be run in a work tree"):
                ask(project)
        git(project, "config", "--unset", name)
    git(project, "config", "core.bare", "false")
    git(project, "config", "core.worktree", project.as_posix())
    assert "new.py" in gitx.files(project, gitx.work_tree(project))


def test_a_file_that_git_cannot_read_is_named(project):
    (project / "nested").mkdir()
    git(project / "nested", "init", "-q")  # a repository without a commit: git refuses to add it
    with pytest.raises(NewflowError, match="nested"):
        gitx.work_tree(project)


@pytest.mark.skipif(not WINDOWS, reason="an ordinary name elsewhere")
def test_a_file_with_the_name_of_a_device_does_not_stop_work_tree(project):
    """`command >nul` in Git Bash leaves it behind. Git on Windows can neither read nor store it."""
    left = [Path(f"\\\\?\\{project}\\{path}") for path in ("nul", "src\\NUL")]
    for file in left:
        file.write_text("x")
    write(project, "annul.py", "a = 1\n")
    (project / "sub").mkdir()
    for folder in (project, project / "sub"):
        assert set(gitx.files(project, gitx.work_tree(folder))) == {"src/app.py", "annul.py"}
    for file in left:
        file.unlink()  # without this prefix hardly any program can


# --- files, read -------------------------------------------------------------------------------------------------------


def test_files_and_read(project):
    before = (project / "src" / "app.py").read_bytes()
    contents = {"src/app.py": b"changed\n", "Русское имя.txt": b"\xff\0binary\r\n", "empty": b"",
                "a b/[id]/page.tsx": b"no last line break", "missing": b"looks like an answer of git missing\n"}
    for path, content in contents.items():
        write(project, path, content)
    tree = gitx.work_tree(project)
    assert gitx.files(project, tree) == {path: blob(content) for path, content in contents.items()}
    assert {path: gitx.read(project, tree, path) for path in contents} == contents
    assert [gitx.read(project, tree, path) for path in ("src", "no such", "src/app.py/x", "a b")] == [None] * 4
    assert gitx.read(project, "HEAD", "empty") is None
    assert gitx.read(project, "HEAD", "src/app.py") == before


def test_git_is_asked_once_about_the_same_content(project, started):
    first = gitx.head(project)
    write(project, "b.py", "x = 1\n")
    tree = gitx.work_tree(project)
    started.clear()
    for _ in range(2):  # whoever got the first answer may do with it what they want
        gitx.files(project, tree).clear()
        gitx.diff(project, first, tree).clear()
    assert len(started) == 2
    assert ([diff.path for diff in gitx.diff(project, first, tree)], {*gitx.files(project, tree)}) == (["b.py"], {"b.py", "src/app.py"})


def test_a_name_is_looked_up_every_time(project):
    """HEAD is another commit a moment later."""
    assert (gitx.diff(project, "HEAD", gitx.work_tree(project)), {*gitx.files(project, "HEAD")}) == ([], {"src/app.py"})
    write(project, "b.py", "x = 1\n")
    save(project)
    assert [diff.path for diff in gitx.diff(project, "HEAD~1", "HEAD")] == ["b.py"]
    write(project, "c.py", "x = 1\n")
    save(project)
    assert [diff.path for diff in gitx.diff(project, "HEAD~1", "HEAD")] == ["c.py"]
    assert {*gitx.files(project, "HEAD")} == {"b.py", "c.py", "src/app.py"}


def test_nothing_stands_for_an_empty_tree(project):
    """A request in a repository without commits has the base ""."""
    assert gitx.files(project, "") == {}
    assert gitx.read(project, "", "src/app.py") is None
    for name in ("HEAD", gitx.head(project)):
        assert gitx.diff(project, "", name) == [FileDiff("src/app.py", None, "A", frozenset({1, 2}), 0, False)]


def test_an_unknown_tree_is_an_error_and_not_a_missing_file(project):
    for ask in (lambda tree: gitx.files(project, tree), lambda tree: gitx.read(project, tree, "src/app.py"),
                lambda tree: gitx.diff(project, tree, "HEAD")):
        with pytest.raises(NewflowError):
            ask("1" * 40)


def test_read_in_a_loop_starts_one_process(project, started):
    contents = {f"f{number}.py": f"x = {number}\n".encode() * number for number in range(200)}
    for path, content in contents.items():
        write(project, path, content)
    tree = gitx.work_tree(project)
    started.clear()
    assert {path: gitx.read(project, tree, path) for path in contents} == contents
    assert len(started) <= 1


def test_read_follows_the_repository_and_new_objects(project, empty):
    write(empty, "a.py", "a = 1\n")
    tree = gitx.work_tree(empty)
    assert gitx.read(project, "HEAD", "src/app.py") == (project / "src" / "app.py").read_bytes()
    assert gitx.read(empty, tree, "a.py") == b"a = 1\n"
    write(project, "src/app.py", "new\n")
    save(project)
    assert gitx.read(project, "HEAD", "src/app.py") == b"new\n"


def test_read_from_several_threads(project):
    contents = {f"f{number}.py": bytes([65 + number]) * 50_000 for number in range(8)}
    for path, content in contents.items():
        write(project, path, content)
    tree = gitx.work_tree(project)
    wrong = []

    def work(path: str) -> None:
        for _ in range(20):
            if gitx.read(project, tree, path) != contents[path]:
                wrong.append(path)

    threads = [threading.Thread(target=work, args=[path]) for path in contents]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert wrong == []


def test_an_interrupted_read_does_not_spoil_the_next_one(project, monkeypatch):
    write(project, "b.py", "b = 1\n")
    tree = gitx.work_tree(project)
    assert gitx.read(project, tree, "b.py") == b"b = 1\n"

    def interrupted(size: str) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(gitx, "int", interrupted, raising=False)  # after the question, before the answer was taken
    with pytest.raises(KeyboardInterrupt):
        gitx.read(project, tree, "src/app.py")
    monkeypatch.undo()
    assert gitx.read(project, tree, "b.py") == b"b = 1\n"


def test_read_goes_on_when_its_git_was_stopped(project, monkeypatch):
    content = (project / "src" / "app.py").read_bytes()
    assert gitx.read(project, "HEAD", "src/app.py") == content
    assert gitx._reader
    proc.kill_tree(gitx._reader[1].pid)  # the `git` of Windows may only start another one, which does the work
    gitx._reader[1].wait()
    assert gitx.read(project, "HEAD", "src/app.py") == content

    proc.kill_tree(gitx._reader[1].pid)
    gitx._reader[1].wait()
    monkeypatch.setattr(subprocess.Popen, "poll", lambda self: None)  # it ended a moment later, in the middle of the question
    with pytest.raises(NewflowError, match=r"git ended .*src/app\.py"):
        gitx.read(project, "HEAD", "src/app.py")
    monkeypatch.undo()
    assert gitx.read(project, "HEAD", "src/app.py") == content


def test_half_an_answer_is_not_taken_for_the_file(project, monkeypatch):
    dying = subprocess.Popen([sys.executable, "-c", "print('0' * 40, 'blob 100'); print('the first bytes')"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    monkeypatch.setattr(gitx, "_reader", (project, dying))
    with pytest.raises(NewflowError, match="git ended"):
        gitx.read(project, "HEAD", "src/app.py")


def test_read_outside_a_repository_is_an_error(sandbox, tmp_path):
    with pytest.raises(NewflowError, match="not a git repository"):
        gitx.read(tmp_path, "HEAD", "src/app.py")


@posix_only
def test_names_with_line_breaks_and_quotes(project):
    names = ["line\nbreak.py", 'quo"te.py', "tab\t.py", " space ", "end\r", "back\\slash.py", "-dash", ":(top)x"]
    for number, name in enumerate(names):
        write(project, name, f"x = {number}\n")
    tree = gitx.work_tree(project)
    assert set(gitx.files(project, tree)) == {*names, "src/app.py"}
    assert [gitx.read(project, tree, name) for name in names] == [f"x = {number}\n".encode() for number in range(len(names))]
    assert {change.path for change in gitx.diff(project, "HEAD", tree)} == set(names)
    gitx.commit(project, "strange names", names)
    assert git(project, "status", "--porcelain") == ""


@posix_only
def test_a_name_that_is_not_utf8_survives_the_way_there_and_back(project):
    if sys.platform == "darwin":
        pytest.skip("macOS allows UTF-8 names only")
    name = os.fsdecode(b"caf\xe9.py")
    write(project, name, "x = 1\n")
    tree = gitx.work_tree(project)
    assert name in gitx.files(project, tree)
    assert gitx.read(project, tree, name) == b"x = 1\n"
    assert [change.path for change in gitx.diff(project, "HEAD", tree)] == [name]
    assert len(gitx.code_key(project, tree)) == 64


# --- diff --------------------------------------------------------------------------------------------------------------


def numbered(count: int) -> list[str]:
    return [f"line {number}\n" for number in range(1, count + 1)]


@pytest.fixture
def changed(project: Path) -> list[FileDiff]:
    """One change of every kind in the working folder, and the answer worked out by hand."""
    lines = numbered(20)
    write(project, "changed.txt", "".join(lines))
    write(project, "папка/старое имя.txt", "".join(numbered(50)))
    write(project, "gone.txt", "1\n2\n3\n")
    write(project, "picture.bin", b"\0\1")
    write(project, "no end", "a")
    write(project, "exact.txt", "".join(numbered(9)) + "moved as it is\n")
    save(project)
    lines[4] = "five\n"
    del lines[9]
    write(project, "changed.txt", "".join([*lines, "21\n"]))
    (project / "папка" / "старое имя.txt").unlink()
    write(project, "папка/новое имя.txt", "".join([*numbered(49), "fifty\n"]))
    (project / "gone.txt").unlink()
    write(project, "picture.bin", b"\0\2")
    write(project, "no end", "b")
    write(project, "empty.txt", "")
    write(project, "new.py", "a = 1\nb = 2\n")
    (project / "exact.txt").rename(project / "moved.txt")
    return [
        FileDiff("changed.txt", None, "M", frozenset({5, 20}), 2, False),
        FileDiff("empty.txt", None, "A", frozenset(), 0, False),
        FileDiff("gone.txt", None, "D", frozenset(), 3, False),
        FileDiff("moved.txt", "exact.txt", "R", frozenset(), 0, False),
        FileDiff("new.py", None, "A", frozenset({1, 2}), 0, False),
        FileDiff("no end", None, "M", frozenset({1}), 1, False),
        FileDiff("picture.bin", None, "M", frozenset(), 0, True),
        FileDiff("папка/новое имя.txt", "папка/старое имя.txt", "R", frozenset({50}), 1, False),
    ]


def test_diff(project, changed):
    assert gitx.diff(project, "HEAD", gitx.work_tree(project)) == changed
    assert gitx.diff(project, "HEAD", "HEAD") == []


def test_settings_of_the_owner_do_not_change_the_diff(project, changed, monkeypatch):
    with (project / ".git" / "config").open("a") as settings:
        settings.write("[diff]\nnoprefix\nexternal = echo\nrenames = false\ncontext = 7\ninterHunkContext = 9\nalgorithm = patience\n"
                       "relative\nmnemonicPrefix\n[color]\nui = always\ndiff = always\n[core]\nquotePath\n")
    assert git(project, "config", "diff.external") == "echo"
    monkeypatch.setenv("GIT_EXTERNAL_DIFF", "echo")
    monkeypatch.setenv("GIT_DIFF_OPTS", "-u5")
    assert gitx.diff(project, "HEAD", gitx.work_tree(project)) == changed


@pytest.fixture(params=["git", "git before 2.41"])
def any_git(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """The older one does not know the variable that names other attributes."""
    if request.param != "git":
        real = proc.environment
        monkeypatch.setattr(proc, "environment", lambda extra=None: {
            name: value for name, value in real(extra).items() if name != "GIT_ATTR_SOURCE"})


@pytest.mark.usefixtures("any_git")
@pytest.mark.parametrize("place", [".gitattributes", ".git/info/attributes", "core.attributesFile", "a driver", "core.bigFileThreshold"])
def test_attributes_do_not_hide_the_lines_of_code(project, changed, place, tmp_path):
    rules = "* -diff\n*.txt binary\n"
    if place == "core.attributesFile":
        write(tmp_path, "attributes", rules)
        git(project, "config", place, (tmp_path / "attributes").as_posix())
    elif place == "core.bigFileThreshold":
        git(project, "config", place, "1")
    elif place == "a driver":
        write(project, ".git/info/attributes", "* diff=mine\n")
        git(project, "config", "diff.mine.binary", "true")
    else:
        write(project, place, rules)
    tree = gitx.work_tree(project)
    assert "Binary files" in git(project, "diff", "HEAD", "--", "changed.txt")
    assert [change for change in gitx.diff(project, "HEAD", tree) if change.path != ".gitattributes"] == changed


def test_what_an_open_merge_brings_from_the_main_branch_is_old(project):
    """After a conflict the merge waits for its commit. Until then every line of the others counted as a change of this chat."""
    write(project, "a.py", b"a = 1\n")
    save(project)
    git(project, "checkout", "-qb", "work")
    write(project, "a.py", b"a = 2\n")
    save(project)
    git(project, "checkout", "-q", "main")
    fork = git(project, "rev-parse", "HEAD").strip()
    write(project, "a.py", b"a = 3\n")
    write(project, "theirs.py", b"t = 1\n")
    save(project)
    theirs = git(project, "rev-parse", "HEAD").strip()
    git(project, "checkout", "-q", "work")
    assert gitx.base(project) == fork
    git(project, "merge", "-q", "main", code=1)
    write(project, "a.py", b"a = 4\n")
    assert gitx.base(project) == theirs
    assert [diff.path for diff in gitx.diff(project, theirs, gitx.work_tree(project))] == ["a.py"]
    git(project, "commit", "-qam", "merge")
    assert gitx.base(project) == theirs
    git(project, "checkout", "-qb", "older", fork)  # and a branch that knows less of the main one takes nothing back
    write(project, "b.py", b"b = 1\n")
    save(project)
    git(project, "checkout", "-q", "work")
    git(project, "merge", "-q", "--no-commit", "--no-ff", "older")
    assert gitx.base(project) == theirs


def test_the_line_ends_of_the_working_folder_are_no_change(project):
    """To save time git reads a new content from the working folder, when the index says that it lies there. With the attributes switched
    off it does not translate the line ends of Windows then, and every line was a changed one after a merge."""
    git(project, "config", "core.autocrlf", "false")
    (project / ".gitattributes").write_text("* text=auto\n", encoding="utf-8")
    text = "".join(f"x{number} = {number}\n" for number in range(50))
    for age, content in ((60, text), (30, text.replace("x7 = 7", "x7 = 8"))):
        (project / "a.py").write_bytes(content.replace("\n", "\r\n").encode())
        os.utime(project / "a.py", (time.time() - age,) * 2)  # of a younger file git does not believe the index
        git(project, "add", "-A")
        git(project, "commit", "-qm", "x")
    [found] = gitx.diff(project, "HEAD~1", "HEAD")
    assert (found.path, found.added, found.removed) == ("a.py", {8}, 1)


@pytest.mark.usefixtures("any_git")
def test_a_file_is_binary_when_git_would_say_so_without_attributes(project):
    """A zero byte among the first 8000 decides, on both sides of the change."""
    at_8000, at_7999 = b"x" * 7999 + b"\n\0\n", b"x" * 7998 + b"\n\0\n"
    for path, content in {"becomes binary": b"1\n", "becomes long": b"1\n", "was binary": at_7999,
                          "gone": b"1\n2\n", "gone binary": b"\0gone"}.items():
        write(project, path, content)
    save(project)
    for path, content in {"becomes binary": at_7999, "becomes long": at_8000, "was binary": b"1\n",
                          "new": b"a\nb\n", "new binary": b"new\0"}.items():
        write(project, path, content)
    (project / "gone").unlink()
    (project / "gone binary").unlink()
    expected = [
        FileDiff("becomes binary", None, "M", frozenset(), 0, True),
        FileDiff("becomes long", None, "M", frozenset({1, 2}), 1, False),
        FileDiff("gone", None, "D", frozenset(), 2, False),
        FileDiff("gone binary", None, "D", frozenset(), 0, True),
        FileDiff("new", None, "A", frozenset({1, 2}), 0, False),
        FileDiff("new binary", None, "A", frozenset(), 0, True),
        FileDiff("was binary", None, "M", frozenset(), 0, True),
    ]
    assert gitx.diff(project, "HEAD", gitx.work_tree(project)) == expected
    write(project, ".git/info/attributes", "* -diff\n")
    assert gitx.diff(project, "HEAD", gitx.work_tree(project)) == expected


@pytest.mark.usefixtures("any_git")
def test_hidden_lines_when_there_is_only_an_old_or_only_a_new_side(project):
    write(project, ".git/info/attributes", "* -diff\n")
    old = git(project, "rev-parse", "HEAD^{tree}")
    (project / "src" / "app.py").unlink()
    assert gitx.diff(project, old, gitx.work_tree(project)) == [FileDiff("src/app.py", None, "D", frozenset(), 2, False)]
    assert gitx.diff(project, "", old) == [FileDiff("src/app.py", None, "A", frozenset({1, 2}), 0, False)]


@pytest.mark.usefixtures("any_git")
def test_a_replaced_blob_does_not_hide_a_change(project):
    old = git(project, "rev-parse", "HEAD:src/app.py")
    write(project, "src/app.py", APP + "x = 1\n")
    git(project, "replace", old, git(project, "hash-object", "-w", "src/app.py"))
    [change] = gitx.diff(project, "HEAD", gitx.work_tree(project))
    assert 3 in change.added
    assert gitx.read(project, "HEAD", "src/app.py") != (project / "src" / "app.py").read_bytes()


def test_text_that_looks_like_a_patch(project):
    write(project, "a.txt", "-- a/x\n++ b/x\nkeep\n")
    write(project, "b.txt", "keep\n")
    save(project)
    write(project, "a.txt", "keep\n")
    write(project, "b.txt", "keep\n@@ -1,5 +1,5 @@\ndiff --git a/q b/q\n--- a/q\n+++ b/q\nBinary files a/q and b/q differ\r@@ -1 +1 @@\n")
    assert gitx.diff(project, "HEAD", gitx.work_tree(project)) == [
        FileDiff("a.txt", None, "M", frozenset(), 2, False),
        FileDiff("b.txt", None, "M", frozenset({2, 3, 4, 5, 6}), 0, False),
    ]


def test_links_and_submodules_have_no_lines(project, empty):
    """In the index only: Windows needs a right of its own to create a link."""
    write(empty, "lib.py", "x = 1\n")
    first = save(empty)
    write(empty, "lib.py", "x = 2\n")
    second = save(empty)
    write(project, "becomes link", "text\n")
    write(project, "target.txt", "src/app.py")
    write(project, ".gitmodules", '[submodule "lib"]\n\tpath = lib\n\turl = ../lib\n\tignore = all\n')
    git(project, "add", "-A")
    git(project, "update-index", "--add", "--cacheinfo", f"160000,{first},lib")
    git(project, "commit", "-qm", "with a submodule")
    link = git(project, "rev-parse", ":target.txt")
    git(project, "update-index", "--add", "--cacheinfo", f"120000,{link},link.py")
    git(project, "update-index", "--cacheinfo", f"120000,{link},becomes link")
    git(project, "update-index", "--cacheinfo", f"160000,{second},lib")
    tree = git(project, "write-tree")
    assert gitx.diff(project, "HEAD", tree) == [
        FileDiff("becomes link", None, "M", frozenset(), 0, True),
        FileDiff("lib", None, "M", frozenset(), 0, True),
        FileDiff("link.py", None, "A", frozenset(), 0, True),
    ]
    assert gitx.files(project, tree)["lib"] == second
    assert gitx.read(project, tree, "lib") is None
    assert gitx.read(project, tree, "link.py") == b"src/app.py"


def test_a_checked_out_submodule_and_a_link_in_the_working_folder(project, empty):
    write(empty, "lib.py", "x = 1\n")
    save(empty)
    git(project, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(empty), "lib")
    save(project)
    write(project / "lib", "lib.py", "x = 2\n")
    moved = save(project / "lib")
    write(project / "lib", "not committed.py", "y = 1\n")
    if not WINDOWS:
        (project / "folder link").symlink_to("src", target_is_directory=True)
        (project / "broken link").symlink_to("nowhere")
    tree = gitx.work_tree(project)
    assert gitx.files(project, tree)["lib"] == moved
    assert set(gitx.files(project / "lib", gitx.work_tree(project / "lib"))) == {"lib.py", "not committed.py"}
    links = [] if WINDOWS else ["broken link", "folder link"]
    assert [change.path for change in gitx.diff(project, "HEAD", tree)] == [*links, "lib"]


def test_a_damaged_repository_is_an_error_and_not_an_empty_diff(project):
    name = git(project, "rev-parse", "HEAD:src/app.py")
    write(project, "src/app.py", "changed\n")
    damaged = project / ".git" / "objects" / name[:2] / name[2:]
    damaged.chmod(0o644)
    damaged.write_bytes(b"not what git wrote")
    with pytest.raises(NewflowError, match=name):
        gitx.diff(project, "HEAD", gitx.work_tree(project))


def test_a_large_diff_is_read_quickly(project):
    write(project, "big.txt", "@@ -1 +1 @@\n" * 300_000)
    tree = gitx.work_tree(project)
    began = time.perf_counter()
    [change] = gitx.diff(project, "HEAD", tree)
    assert len(change.added) == 300_000
    assert time.perf_counter() - began < 15


# --- code_key ----------------------------------------------------------------------------------------------------------


def test_code_key_is_the_same_for_a_commit_and_for_what_done_adds_to_it(project):
    write(project, ".newflow/contract/interface.json", "{}\n")
    write(project, "new.py", "n = 1\n")
    key = gitx.code_key(project, gitx.work_tree(project))
    assert key != gitx.code_key(project, "HEAD")
    write(project, "brain/lessons/L-1.md", "one\n")
    write(project, ".newflow/contract/interface.json", '{"a": 1}\n')
    assert gitx.code_key(project, save(project)) == key


def test_code_key_changes_with_the_kind_of_a_file(project):
    """The same content as a file, as a program and as a link: an old report must not speak for the new state. In the index only."""
    write(project, "target", "src/app.py")
    git(project, "add", "-A")
    name = git(project, "rev-parse", ":target")
    keys = set()
    for mode in ("100644", "100755", "120000"):
        git(project, "update-index", "--cacheinfo", f"{mode},{name},target")
        tree = git(project, "write-tree")
        assert gitx.files(project, tree)["target"] == name
        keys.add(gitx.code_key(project, tree))
    assert len(keys) == 3


def test_code_key_changes_with_every_other_file(monkeypatch):
    before = {"src/app.py": "1", "src/brain/model.py": "2", ".newflow/config.toml": "3", ".newflow/contract/manual.toml": "4",
              "brain.py": "5", "brain/model.py": "7"}  # a project may have code in a folder of this name
    trees = {f"changed {path}": {**before, path: "new"} for path in before}
    trees |= {f"without {path}": {name: blob for name, blob in before.items() if name != path} for path in before}
    trees |= {"before": before, "added": {**before, "new": "6"}, "moved": {**trees["without brain.py"], "brain2.py": "5"}}
    monkeypatch.setattr(gitx, "_entries", lambda root, tree: {path: ("100644", name) for path, name in trees[tree].items()})
    keys = {gitx.code_key(Path(), tree) for tree in trees}
    assert len(keys) == len(trees)
    assert all(len(key) == 64 for key in keys)
    trees["other order"] = dict(reversed(before.items()))
    assert gitx.code_key(Path(), "other order") == gitx.code_key(Path(), "before")


# --- commit ------------------------------------------------------------------------------------------------------------


def shown(root: Path, *args: str) -> set[str]:
    return set(filter(None, git(root, "-c", "core.quotePath=false", *args).splitlines()))


def test_commit_takes_exactly_the_given_paths(project):
    write(project, "tracked.py", "t = 1\n")
    write(project, "delete me.py", "d = 1\n")
    write(project, "removed by git.py", "r = 1\n")
    write(project, "foreign staged.py", "f = 1\n")
    write(project, "app/i/page.tsx", "old\n")
    save(project)
    write(project, "tracked.py", "t = 2\n")
    (project / "delete me.py").unlink()
    git(project, "rm", "-q", "removed by git.py")
    write(project, "brain/урок.md", "новый\n")
    write(project, "app/[id]/page.tsx", "new\n")  # as a pattern it would also mean app/i
    write(project, "app/i/page.tsx", "not mine\n")
    write(project, "foreign staged.py", "f = 2\n")
    git(project, "add", "foreign staged.py")
    write(project, "foreign untracked.py", "u = 1\n")

    message = "fix: починка\n\nNewflow-Change: fix\nNewflow-Proof: src/app.py=tests/test_app.py::test_add"
    commit = gitx.commit(project, message, ["tracked.py", "delete me.py", "removed by git.py", "brain/урок.md", "app/[id]/page.tsx"])

    assert commit == git(project, "rev-parse", "HEAD")
    assert git(project, "log", "-1", "--format=%B") == message
    assert shown(project, "show", "--name-status", "--format=") == {
        "M\ttracked.py", "D\tdelete me.py", "D\tremoved by git.py", "A\tbrain/урок.md", "A\tapp/[id]/page.tsx"}
    assert shown(project, "diff", "--cached", "--name-only") == {"foreign staged.py"}
    assert shown(project, "diff", "--name-only") == {"app/i/page.tsx"}
    assert shown(project, "ls-files", "--others") == {"foreign untracked.py"}


def test_the_first_commit(empty):
    write(empty, "a.py", "a = 1\n")
    write(empty, "b.py", "b = 1\n")
    assert gitx.commit(empty, "first", ["a.py"]) == git(empty, "rev-parse", "HEAD")
    assert shown(empty, "ls-tree", "--name-only", "HEAD") == {"a.py"}


def test_commit_works_without_an_identity_and_respects_the_one_there_is(project, sandbox, monkeypatch):
    (sandbox / ".gitconfig").write_text("[user]\n\tuseConfigOnly = true\n")
    write(project, "a.py", "a = 1\n")
    gitx.commit(project, "nobody", ["a.py"])
    assert git(project, "log", "-1", "--format=%an <%ae>") == "NEWFLOW <newflow@localhost>"
    git(project, "config", "user.name", "Владелец")
    write(project, "a.py", "a = 2\n")
    gitx.commit(project, "half an identity", ["a.py"])
    assert git(project, "log", "-1", "--format=%an <%ae>") == "Владелец <newflow@localhost>"


def hook(root: Path, name: str, text: str) -> None:
    script(root, f".git/hooks/{name}", text)


def test_a_refusal_by_a_hook_of_the_project_is_told_and_leaves_the_index_as_it_was(project):
    hook(project, "pre-commit", "echo 'линтер: ошибка в new.py'\nexit 1")
    write(project, "new.py", "n = 1\n")
    write(project, "src/app.py", "changed\n")
    write(project, "staged.py", "s = 1\n")
    git(project, "add", "staged.py")
    before = git(project, "status", "--porcelain")
    with pytest.raises(NewflowError, match=r"линтер: ошибка в new\.py"):
        gitx.commit(project, "refused", ["new.py", "src/app.py"])
    assert git(project, "status", "--porcelain") == before


def test_a_hook_that_goes_on_in_the_background_does_not_hold_the_commit(project):
    hook(project, "post-commit", "sleep 25 &")
    write(project, "a.py", "a = 1\n")
    began = time.monotonic()
    gitx.commit(project, "with a hook that never lets go", ["a.py"])
    assert time.monotonic() - began < 20


def test_commit_takes_more_paths_than_a_command_line(project):
    paths = [f"папка с длинным именем {number % 7}/файл номер {number}.txt" for number in range(1500)]
    for path in paths:
        write(project, path, "x\n")
    gitx.commit(project, "many", paths)
    assert len(gitx.files(project, "HEAD")) == 1501


def test_commit_finishes_a_merge(project):
    """Git refuses to commit single paths here: what the other branch brings is part of the merge."""
    git(project, "switch", "-qc", "other")
    write(project, "src/app.py", "other\n")
    write(project, "theirs.py", "t = 1\n")
    save(project)
    git(project, "switch", "-q", "main")
    write(project, "src/app.py", "main\n")
    save(project)
    git(project, "merge", "other", code=1)
    write(project, "src/app.py", "both\n")
    write(project, "brain/урок.md", "x\n")
    gitx.commit(project, "merge", ["src/app.py", "brain/урок.md"])
    assert len(git(project, "log", "-1", "--format=%P").split()) == 2
    assert set(gitx.files(project, "HEAD")) == {"src/app.py", "theirs.py", "brain/урок.md"}
    assert git(project, "status", "--porcelain") == ""


def test_commit_does_not_leave_out_a_file_in_silence(project):
    """Git passes over a file with this flag, also when it is named."""
    git(project, "update-index", "--skip-worktree", "src/app.py")
    write(project, "src/app.py", "changed\n")
    write(project, "a.py", "a = 1\n")
    before = git(project, "rev-parse", "HEAD")
    with pytest.raises(NewflowError, match=r"src/app\.py"):
        gitx.commit(project, "both", ["a.py", "src/app.py"])
    assert (git(project, "rev-parse", "HEAD"), git(project, "status", "--porcelain")) == (before, "?? a.py")


@pytest.fixture
def became(project):
    """What a link, two files and a folder of the last commit are by now."""
    git(project, "config", "core.symlinks", "false")  # as on Windows, where a link lies there as a small text file
    for name in ("run", "build", "conf/a.py", "theirs.py", "AGENTS.md"):
        write(project, name, "old\n")
    git(project, "add", "-A")
    git(project, "update-index", "--cacheinfo", f"120000,{git(project, 'hash-object', '-w', 'AGENTS.md')},AGENTS.md")
    git(project, "commit", "-q", "-m", "before")
    write(project, ".git/info/exclude", "build/\nseen\n")
    git(project, "rm", "-q", "--cached", "AGENTS.md")
    for name in ("run", "build", "conf/a.py"):
        (project / name).unlink()
    (project / "conf").rmdir()
    for name in ("AGENTS.md", "run/a.sh", "build/out", "conf", "theirs.py"):
        write(project, name, "new\n")
    git(project, "add", "AGENTS.md", "theirs.py")
    return project


@pytest.mark.parametrize("refused", [False, True])
@pytest.mark.parametrize("paths", [["AGENTS.md"], ["run", "run/a.sh"], ["build"], ["conf", "conf/a.py"],
                                   ["AGENTS.md", "run", "run/a.sh", "build", "conf", "conf/a.py"]], ids="+".join)
def test_commit_of_what_has_become_something_else(became, paths, refused):
    """`git commit <file>` asks the last commit whether a path is a file or a link, and fails where a file is a folder now."""
    hook(became, "pre-commit", f"git diff --cached --name-only --no-renames > seen\nexit {int(refused)}")
    before, index = git(became, "rev-parse", "HEAD"), shown(became, "diff", "--cached", "--name-only", "--no-renames")
    if refused:
        with pytest.raises(NewflowError, match="git commit"):
            gitx.commit(became, "refused", paths)
        assert (git(became, "rev-parse", "HEAD"), shown(became, "diff", "--cached", "--name-only", "--no-renames")) == (before, index)
        return
    gitx.commit(became, "now", paths)
    assert {*(became / "seen").read_text(encoding="utf-8").splitlines()} == {*paths}, "the hooks see what goes into the commit"
    there = dict(line.split("\t")[::-1] for line in shown(became, "ls-tree", "-r", "--format=%(objectmode)\t%(path)", "HEAD"))
    expected = {"AGENTS.md": "100644", "run/a.sh": "100644", "conf": "100644"}
    assert {path: there.get(path) for path in paths} == {path: expected.get(path) for path in paths}
    assert shown(became, "status", "--porcelain", "-uall", "--", *paths) == set()
    assert shown(became, "diff", "--cached", "--name-only", "--no-renames") == index - {*paths}, "what else is staged stays so"


def test_nothing_to_commit_is_an_error(project):
    with pytest.raises(NewflowError, match="commit"):
        gitx.commit(project, "nothing", ["src/app.py"])
    with pytest.raises(NewflowError, match=r"no such\.py"):
        gitx.commit(project, "nothing", ["no such.py"])


def test_commit_waits_for_a_git_command_that_is_just_finishing(project):
    lock = project / ".git" / "index.lock"
    lock.write_text("")
    write(project, "a.py", "a = 1\n")
    timer = threading.Timer(0.7, lock.unlink)
    timer.start()
    gitx.commit(project, "after the other one", ["a.py"])
    assert git(project, "log", "-1", "--format=%s") == "after the other one"


# --- the other kind of object ids --------------------------------------------------------------------------------------


def test_a_repository_with_sha256(sandbox, tmp_path):
    root = tmp_path / "sha256"
    root.mkdir()
    git(root, "init", "-q", "-b", "main", "--object-format=sha256")
    write(root, "a.py", "a = 1\n")
    tree = gitx.work_tree(root)
    assert len(tree) == 64
    assert gitx.diff(root, "", tree) == [FileDiff("a.py", None, "A", frozenset({1}), 0, False)]
    assert gitx.read(root, tree, "a.py") == b"a = 1\n"
    first = gitx.commit(root, "first", ["a.py"])
    write(root, ".newflow/baseline.json", json.dumps({"commit": first}))
    assert gitx.base(root) == first


def test_an_error_does_not_begin_with_advice_about_our_own_setting(project):
    """GIT_GRAFT_FILE, which we set, makes git talk about grafts for eight lines."""
    with pytest.raises(NewflowError) as refused:
        gitx.git(project, "commit", "-m", "nothing has changed")
    assert "hint: " not in refused.value.message
    assert "nothing to commit" in refused.value.message
