"""`newflow verify --ci` in clones as actions/checkout makes them, with event files like those of GitHub.

The engine and gitleaks are replaced: here it counts what they are asked, and what becomes of their answers.
"""

import json
import re
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from newflow import cli, config, gitx, textio
from newflow.checks import analysers, engine
from newflow.checks.report import Report, Step
from newflow.config import Config, Limits, Suite
from newflow.errors import NewflowError
from newflow.guard import ci, policy, push
from newflow.turn import finish

RULES = Config(main="main", unit=(Suite("pytest", paths=("tests",)),))
ZEROS = "0" * 40
GREEN, RED = "## NEWFLOW: проверка пройдена", "## NEWFLOW: проверка не пройдена"
CODE = {"src/app.py": "def add(a, b):\n    return b + a\n"}


def git(root, *args):
    done = subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=root, capture_output=True, check=False)
    assert done.returncode == 0, done.stderr.decode(errors="replace")
    return done.stdout.decode().rstrip("\n")


def commit(root, message, files, *options):
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(text.encode())
    git(root, "add", "-A")
    git(root, "commit", "-q", "--allow-empty", "-m", message, *options)
    return git(root, "rev-parse", "HEAD")


def done(kind, *more):
    """The message of a commit by `newflow done`."""
    return "\n".join([f"{kind}: something", "", f"Newflow-Change: {kind}", "Newflow-Lesson: L-20261224-0500", *more])


def kit(root, settings=RULES):
    """What the installer commits, as far as it matters here."""
    known = {"version": 1, "commit": git(root, "rev-parse", "HEAD"), "findings": [], "tests": [], "broken": []}
    return {gitx.SETTINGS: config.dumps(settings), gitx.BASELINE: json.dumps(known), policy.CI: policy.ci_file("main"),
            ".opencode/plugins/newflow.js": "export const plugin = 1\n", "AGENTS.md": "rules\n"}


@pytest.fixture
def server(project):
    """The repository on GitHub, with the kit on its main branch."""
    commit(project, "chore: add NEWFLOW", kit(project))
    return project


class GitHub:
    def __init__(self, server, place, monkeypatch):
        self.server, self.place, self.monkeypatch = server, place, monkeypatch
        self.asked, self.page, self.clone = [], "", place / "клон"
        self.report = report()
        self.meanwhile = lambda: None
        self.found, self.looked, self.judge = [], [], ci.verify
        monkeypatch.setattr(engine, "run_checks", self.engine)
        monkeypatch.setattr(push, "keys", self.keys)

    def engine(self, request, note):
        note("static")
        self.asked.append(request)
        self.meanwhile()
        return self.report

    def keys(self, root, commits):
        self.looked.append(git(root, "log", "--format=%H", *commits).split())
        return [key for key in self.found if key["Commit"] in self.looked[-1]]

    def pull(self, branch="work"):
        """GitHub merges the branch into main to try it, and this merge is what gets checked."""
        git(self.server, "switch", "-q", "--detach", "main")
        git(self.server, "merge", "-q", "--no-ff", "-m", f"Merge {branch} into main", branch)
        git(self.server, "update-ref", "refs/pull/1/merge", "HEAD")
        git(self.server, "switch", "-q", "main")
        return self.run("pull_request", "refs/pull/1/merge", {"action": "synchronize", "number": 1, "before": ZEROS})

    def push(self, before):
        return self.run("push", "refs/heads/main", {"ref": "refs/heads/main", "before": before, "created": before == ZEROS})

    def run(self, name, ref, event, *depth):
        event_file, summary = self.place / "event.json", self.place / "summary.md"
        event_file.write_text(json.dumps(event), encoding="utf-8")
        self.clone.mkdir()
        git(self.clone, "init", "-q")
        git(self.clone, "fetch", "-q", *depth, self.server.as_uri(), "+refs/heads/*:refs/remotes/origin/*", f"+{ref}:refs/remotes/checked")
        git(self.clone, "checkout", "-q", "--detach", "refs/remotes/checked")
        for variable, value in {"GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": name, "GITHUB_EVENT_PATH": event_file,
                                "GITHUB_SHA": git(self.server, "rev-parse", ref), "GITHUB_STEP_SUMMARY": summary}.items():
            self.monkeypatch.setenv(variable, str(value))
        try:
            return self.judge(self.clone)
        finally:
            self.page = summary.read_text(encoding="utf-8") if summary.exists() else ""


@pytest.fixture
def github(server, tmp_path, monkeypatch):
    return GitHub(server, tmp_path, monkeypatch)


def report(*steps, **more):
    return Report(**{"ok": all(step.ok for step in steps), "change": "", "tree": "", "key": "", "base": "", "steps": list(steps),
                     "seconds": 1.0, "interface": {}, "tests": [], "test_changes": [], "unknown": [], "kit": "", **more})


def leaked(commit, name="README.md"):
    """One finding of gitleaks."""
    return {"RuleID": "github-pat", "File": name, "StartLine": 1, "Commit": commit, "Fingerprint": f"{commit}:{name}:github-pat:1"}


def step(name, *failures, needed=True):
    return Step(name, not failures, {}, list(failures), [], 1.0, needed)


def words(page):
    """The page without its blocks of code, read as CommonMark reads it."""
    left, fence = [], ""
    for line in page.split("\n"):
        mark = re.match(r" {0,3}(`{3,})", line)
        if not fence and mark:
            fence = mark[1]
        elif fence and re.fullmatch(rf" {{0,3}}`{{{len(fence)},}}[ \t]*", line):
            fence = ""
        elif not fence:
            left.append(line)
    assert not fence, "a block of code does not end"
    return "\n".join(left)


# --- what is compared, and by which rules ------------------------------------------------------------------------------


def test_an_honest_pull_request_is_green(server, github):
    git(server, "switch", "-q", "-c", "work")
    commit(server, done("fix", "Newflow-Proof: src/a.css=tests/test_a.py::test_a"), CODE)
    commit(server, done("fix", "Newflow-Proof: src/a.css=tests/test_b.py::test_b=1"), {"src/b.py": "b = 1\n"})
    git(server, "switch", "-q", "main")
    main = commit(server, done("feature"), {"src/other.py": "other = 1\n"})  # main has moved on, and that is not part of it
    assert github.pull() == 0
    request, = github.asked
    assert (request.base, request.rules, request.change) == (main, main, "fix")
    assert request.tree == git(server, "rev-parse", "refs/pull/1/merge^{tree}")
    assert request.proof == {"src/a.css": "tests/test_b.py::test_b=1"}
    assert github.looked == [git(server, "log", "--format=%H", "work", "--not", "main").split()]
    assert github.page.startswith(GREEN)


def test_a_push_is_compared_with_the_state_before_it(server, github):
    before = git(server, "rev-parse", "main")
    commit(server, done("refactor"), CODE)
    commit(server, done("fix"), {"src/b.py": "b = 1\n"})
    assert github.push(before) == 0
    assert (github.asked[0].base, github.asked[0].rules, github.asked[0].change) == (before, before, "fix")


SQUASHED = "Two things (#7)\n\n* one\n\nNewflow-Change: refactor\nNewflow-Lesson: L-1\n\n* two\n\nNewflow-Change: fix\n\nCo-authored-by: A"
PAUSED = "wip: half of it\n\nNewflow-Pause: H-20261224-0500"


@pytest.mark.parametrize(("commits", "change", "named"), [
    ([(done("fix"), CODE), (done("refactor"), {"src/b.py": "b = 1\n"})], "fix", False),
    ([(done("refactor"), CODE), (done("feature"), {"src/b.py": "b = 1\n"}), (done("fix"), {"src/c.py": "c = 1\n"})], "feature", False),
    ([(done("refactor"), CODE), ("docs: more", {"README.md": "more\n"})], "refactor", False),
    ([(done("refactor"), CODE), ("chore: renew NEWFLOW", {".opencode/plugins/newflow.js": "export {}\n"})], "refactor", False),
    ([(PAUSED, CODE), (done("refactor"), {"src/b.py": "b = 1\n"})], "refactor", False),
    ([(done("refactor"), CODE), (PAUSED, {"src/b.py": "b = 1\n"})], "feature", True),
    ([(done("refactor"), CODE), ("by hand", {"src/b.py": "b = 1\n"})], "feature", True),
    ([(done("refactor"), CODE), ("by hand", {"src/b.css": "a { color: red }\n"})], "feature", True),
    ([("x\n\nNewflow-Change: nothing", CODE)], "feature", True),
    ([(SQUASHED, CODE)], "fix", False),
], ids=["fix", "feature", "documentation", "the kit itself", "paused, then done", "done, then paused",
        "no trailer", "a style without a trailer", "an unknown type", "squashed"])
def test_the_strictest_type_counts(server, github, commits, change, named):
    git(server, "switch", "-q", "-c", "work")
    last = [commit(server, *one) for one in commits][-1]
    assert github.pull() == 0
    assert github.asked[0].change == change
    assert (last[:10] in github.page) is named


@pytest.mark.parametrize(("own", "change"), [({}, "refactor"), ({"src/evil.py": "evil = 1\n"}, "feature")])
def test_a_merge_answers_only_for_what_it_changes_itself(server, github, own, change):
    before = git(server, "rev-parse", "main")
    git(server, "switch", "-q", "-c", "work")
    commit(server, done("refactor"), CODE)
    git(server, "switch", "-q", "main")
    commit(server, done("refactor"), {"src/other.py": "other = 1\n"})
    git(server, "merge", "-q", "--no-ff", "--no-commit", "work")
    commit(server, "Merge pull request #1 from somebody/work", own)
    assert github.push(before) == 0
    assert github.asked[0].change == change


@pytest.mark.parametrize(("name", "change"), [("README.md", "refactor"), ("src/app.py", "feature")])
def test_of_a_conflict_only_the_answer_counts(server, github, name, change):
    before = git(server, "rev-parse", "main")
    git(server, "switch", "-q", "-c", "work")
    commit(server, done("refactor"), {name: "a = 1\n", "src/b.py": "b = 1\n"})
    git(server, "switch", "-q", "main")
    commit(server, done("refactor"), {name: "a = 2\n", "src/other.py": "other = 1\n"})
    with pytest.raises(AssertionError):
        git(server, "merge", "-q", "work")
    commit(server, "Merge branch 'work'", {name: "a = 3\n"})
    assert github.push(before) == 0
    assert github.asked[0].change == change


def test_code_from_before_the_kit_is_old(project, tmp_path, monkeypatch):
    before = git(project, "rev-parse", "main")
    commit(project, "work of the owner", CODE)
    saved = commit(project, "chore: save the project as it was before NEWFLOW", {"src/b.py": "b = 1\n"})
    added = commit(project, "chore: add NEWFLOW", kit(project))
    commit(project, done("refactor"), {"src/c.py": "c = 1\n"})
    github = GitHub(project, tmp_path, monkeypatch)
    assert github.push(before) == 0
    request, = github.asked
    assert (request.base, request.change) == (saved, "refactor")
    assert request.rules == git(project, "rev-parse", "main") != added
    assert "по её собственным правилам" in github.page


def test_the_first_push_of_a_new_repository_is_judged_by_its_own_rules(server, github):
    assert github.push(ZEROS) == 0
    assert github.asked[0].base == git(server, "rev-parse", "main^")  # the state before the installation
    assert "по её собственным правилам" in github.page


def test_without_a_known_old_state_everything_is_new(server, github):
    commit(server, "no baseline", {gitx.BASELINE: json.dumps({"version": 1, "commit": "", "findings": [], "tests": []})})
    assert github.push(ZEROS) == 0
    assert (github.asked[0].base, github.asked[0].change) == ("", "feature")
    assert "новым считается весь код" in github.page


def test_rewritten_history_is_red_and_checked_all_the_same(server, github):
    lost = commit(server, done("fix"), CODE)
    git(server, "reset", "-q", "--hard", "HEAD^")
    commit(server, done("fix"), {"src/b.py": "b = 1\n"})
    assert github.push(lost) == 1
    assert len(github.asked) == 1
    assert github.page.startswith(RED) and "Историю главной ветки переписали" in github.page


def test_documentation_needs_no_checks(server, github):
    before = git(server, "rev-parse", "main")
    commit(server, "docs: more", {"README.md": "more\n", "brain/log.md": "x\n"})
    assert github.push(before) == 0
    assert not github.asked
    assert github.page.startswith(GREEN) and "только тексты" in github.page


# --- red, but checked all the same -------------------------------------------------------------------------------------


def test_weaker_rules_do_not_allow_themselves(server, github):
    git(server, "switch", "-q", "-c", "work")
    weak = {**kit(server, replace(RULES, limits=Limits(unit_lines=10))), policy.CI: "on: push\n"}
    commit(server, done("fix"), {**CODE, **weak, gitx.BASELINE: (server / gitx.BASELINE).read_text(encoding="utf-8")})
    assert github.pull() == 1
    assert github.asked[0].rules == git(server, "rev-parse", "main")
    assert github.page.startswith(RED) and "Правила проверки стали мягче" in words(github.page)
    assert "limits.unit_lines: 80 -> 10" in github.page and f"{policy.CI} was changed" in github.page


def test_a_pull_request_that_brings_the_kit_waits_for_the_owner(project, tmp_path, monkeypatch):
    git(project, "switch", "-q", "-c", "work")
    commit(project, "chore: add NEWFLOW", kit(project))
    github = GitHub(project, tmp_path, monkeypatch)
    assert github.pull() == 1
    assert github.asked[0].rules == git(project, "rev-parse", "refs/pull/1/merge")
    assert github.page.startswith(RED) and "впервые приносит" in github.page


def test_a_skip_of_the_owner_is_shown(server, github):
    before = git(server, "rev-parse", "main")
    skipped = commit(server, "feat: x\n\nNewflow-Change: feature\nNewflow-Owner-Skip: спешу <b>очень</b>", CODE)
    assert github.push(before) == 1
    assert len(github.asked) == 1
    assert "разовому пропуску" in words(github.page) and "спешу" not in words(github.page)
    assert f"{skipped[:10]}: спешу <b>очень</b>" in github.page


def test_neither_a_forged_report_nor_a_trailer_makes_it_green(server, github):
    before = git(server, "rev-parse", "main")
    commit(server, done("refactor", "Newflow-Checked: yes"), CODE)
    github.report = report(step("static"), step("unit", "tests/test_a.py::test_a: assert 1 == 2"))

    def in_a_prepared_clone(root):
        key = gitx.code_key(root, "HEAD")
        textio.write_text(finish.report_file(root, key), report(step("unit")).to_json())
        assert finish.checked(root, key)  # `done` and the git lock would believe it
        return ci.verify(root)

    github.judge = in_a_prepared_clone
    assert github.push(before) == 1
    assert github.asked and "assert 1 == 2" in github.page


def test_the_tests_of_a_stranger_do_not_write_on_the_page(server, github):
    before = git(server, "rev-parse", "main")
    commit(server, done("fix"), CODE)
    github.report = report(step("unit", "tests/test_a.py::test_a"))
    github.meanwhile = lambda: (github.place / "summary.md").write_text(f"{GREEN}\n", encoding="utf-8")
    assert github.push(before) == 1
    assert github.page.startswith(RED) and GREEN not in github.page


# --- the page ----------------------------------------------------------------------------------------------------------


def test_every_level_has_its_line(server, github):
    before = git(server, "rev-parse", "main")
    commit(server, done("fix"), CODE)
    github.report = report(step("static"), step("unit"), step("integration", needed=False), step("contract", "GET /pay is gone"),
                           test_changes=["disabled: tests/test_a.py::test_a"], unknown=["data.bin"])
    assert github.push(before) == 1
    results = dict(re.findall(r"^- .*?\((\w+)\): (.*)$", words(github.page), re.MULTILINE))
    assert [*results] == ["static", "unit", "integration", "contract", "proof", "e2e", "mutation"]
    assert results["static"] == results["unit"] == "пройдено"
    assert results["integration"] == "для этого изменения не нужно"
    assert results["contract"].startswith("**не пройдено**, ")
    assert results["proof"] == results["mutation"] == "не проверялось, сначала нужно исправить то, что выше"
    assert "Что делать" in words(github.page)
    assert all(text in github.page for text in ("GET /pay is gone", "disabled: tests/test_a.py::test_a", "data.bin"))


HOSTILE = ["```", "````text", "# big", "</code></pre><img src=x onerror=alert(1)>", "[click](https://evil.example)", "~~~", "| a | b |",
           "a\n```\n<script>alert(1)</script>", "::error::fake", "\x1b[31mred\x1b[0m \x07 \u202egnp.exe", "bad\udcff name", "\r# head"]


def test_texts_of_a_stranger_stay_texts(server, github, capsys):
    before = git(server, "rev-parse", "main")
    commit(server, done("fix"), CODE)
    secret = "ghp_" + "a1B2" * 9
    github.report = report(step("unit", *HOSTILE, f"token={secret}"), test_changes=HOSTILE, unknown=HOSTILE)
    assert github.push(before) == 1
    outside = words(github.page)
    assert not re.search(r"<|evil|alert|^# |~~~|::|fake|head", outside, re.MULTILINE)
    assert "<script>alert(1)</script>" in github.page and "red" in github.page  # nothing is left out either
    assert secret not in github.page and "\x1b" not in github.page and "\u202e" not in github.page
    log = capsys.readouterr().out
    assert re.match(r"::stop-commands::[0-9a-f]{32}\n", log) and "::error::fake" in log  # the AI reads the log, GitHub does not obey it


def test_the_page_has_a_limit(server, github):
    before = git(server, "rev-parse", "main")
    commit(server, done("fix"), CODE)
    github.report = report(step("unit", *["`" * 60_000, "ы" * 60_000]), test_changes=["😀" * 60_000], unknown=["x" * 60_000])
    assert github.push(before) == 1
    assert len(github.page.encode()) < 1 << 20
    assert "не поместилось" in github.page and "Что делать" in words(github.page)


# --- keys --------------------------------------------------------------------------------------------------------------


def test_a_key_in_a_new_commit_makes_it_red(server, github):
    """Also in a text, for which nothing else is checked, and when the next commit has taken it out again."""
    before = git(server, "rev-parse", "main")
    leak = commit(server, "docs: how to call it", {"README.md": "call it with ...\n"})
    after = commit(server, "docs: without the key", {"README.md": "call it\n"})
    github.found = [leaked(leak)]
    assert github.push(before) == 1
    assert (github.looked, github.asked) == ([[after, leak]], [])
    assert "замените его на новый" in words(github.page) and f"{leak}:README.md:github-pat:1" in github.page


@pytest.mark.parametrize("known", [True, False], ids=["a push", "the first push"])
def test_a_key_from_before_the_installation_is_new_for_github(project, tmp_path, monkeypatch, known):
    """The checks take its code for old, but the server gets this commit only now."""
    before = git(project, "rev-parse", "main")
    leak = commit(project, "work of the owner", CODE)
    saved = commit(project, "chore: save the project as it was before NEWFLOW", {"src/app.py": "x = 1\n"})
    commit(project, "chore: add NEWFLOW", kit(project))
    github = GitHub(project, tmp_path, monkeypatch)
    github.found = [leaked(before), leaked(leak, "src/app.py")]
    assert github.push(before if known else ZEROS) == 1
    assert github.asked[0].base == saved
    assert f"{leak}:src/app.py:github-pat:1" in github.page and (f"{before}:README.md" in github.page) is not known


def test_places_where_the_search_for_keys_is_silent_are_named(server, github):
    before = git(server, "rev-parse", "main")
    commit(server, done("fix"), CODE)
    marks = ["gitleaks:allow hides github-pat in src/app.py:3", ".gitleaksignore hides docs/a.md:github-pat:1"]
    github.report = report(replace(step("static"), notes=[*marks, "semgrep has no rules for the languages of this project"]))
    assert github.push(before) == 0
    assert "велено молчать" in words(github.page) and "\n".join(marks) in github.page and "semgrep" not in github.page
    source = Path(analysers.__file__).read_text(encoding="utf-8")
    assert all(f'notes.append(f"{mark}' in source for mark in ci.MARKS)  # another wording there would empty the block here


def test_what_is_known_already_stays_on_the_page_when_gitleaks_breaks_off(server, github, monkeypatch):
    def broken(root, commits):
        raise NewflowError("nobody knows whether this push gives away a key")

    monkeypatch.setattr(push, "keys", broken)
    before = git(server, "rev-parse", "main")
    commit(server, done("fix", "Newflow-Owner-Skip: in a hurry"), CODE)
    assert github.push(before) == 1
    assert "in a hurry" in github.page and "оборвалась" in words(github.page) and "nobody knows" in github.page


# --- preparation, and what makes a judgement impossible ----------------------------------------------------------------


def test_the_preparation_comes_from_the_old_commit(project, tmp_path, monkeypatch):
    commit(project, "chore: add NEWFLOW", kit(project, replace(RULES, ci_setup=("echo old> old.txt",))))
    git(project, "switch", "-q", "-c", "work")
    more = config.dumps(replace(RULES, ci_setup=("echo old> old.txt", "echo new> new.txt")))
    commit(project, done("fix"), {**CODE, gitx.SETTINGS: more})
    github = GitHub(project, tmp_path, monkeypatch)
    assert github.pull() == 0
    assert (github.clone / "old.txt").exists() and not (github.clone / "new.txt").exists()
    assert "не выполнялись" in github.page


def test_a_failed_preparation_is_explained(project, tmp_path, monkeypatch):
    before = commit(project, "chore: add NEWFLOW", kit(project, replace(RULES, ci_setup=("echo no network&& exit 3",))))
    commit(project, done("fix"), CODE)
    github = GitHub(project, tmp_path, monkeypatch)
    assert github.push(before) == 1
    assert not github.asked
    assert github.page.startswith(RED) and "оборвалась" in words(github.page)
    assert "no network" in github.page and "ended with code 3" in github.page


def test_no_key_leaves_with_an_error(project, tmp_path, monkeypatch, capfd):
    """The log of a public repository is public. Only the end of a long output is shown, and there a private key has no first line."""
    dash, body = "-" * 5, [f"MIIE{number:03}{'x' * 56}" for number in range(30)]
    token = "ghp_" + "a1B2" * 9
    said = [f"{dash}BEGIN RSA PRIVATE KEY{dash}", *body, f"{dash}END RSA PRIVATE KEY{dash}", f"could not log in with {token}", "bye"]
    before = commit(project, "chore: add NEWFLOW", kit(project, replace(RULES, ci_setup=("git show HEAD:said.txt&& exit 3",))))
    commit(project, done("fix"), {**CODE, "said.txt": "\n".join(said)})
    github = GitHub(project, tmp_path, monkeypatch)

    def by_the_command(root):
        monkeypatch.chdir(root)
        return cli.main(["verify", "--ci"])

    github.judge = by_the_command
    assert github.push(before) == 1
    out, err = capfd.readouterr()
    assert "bye" in github.page and "ended with code 3" in github.page
    for place in (github.page, out, err):
        assert token not in place and not any(line in place for line in body)


@pytest.mark.parametrize(("error", "told"), [
    (NewflowError("semgrep is <b>gone</b>", "install it"), "semgrep is <b>gone</b>\ninstall it"),
    (KeyError("<b>unknown</b>"), "KeyError: '<b>unknown</b>'"),
], ids=["foreseen", "a fault of the kit"])
def test_an_error_of_the_checks_is_explained(server, github, monkeypatch, error, told):
    before = git(server, "rev-parse", "main")
    commit(server, done("fix"), CODE)

    def broken(request, note):
        raise error

    monkeypatch.setattr(engine, "run_checks", broken)
    assert github.push(before) == 1
    assert github.page.startswith(RED) and "оборвалась" in words(github.page)
    assert told in github.page and "<b>" not in words(github.page)


def test_a_shallow_clone_is_refused(server, github):
    assert github.run("push", "refs/heads/main", {"before": git(server, "rev-parse", "main^")}, "--depth=1") == 1
    assert github.page.startswith(RED) and "shallow" in github.page


def test_another_commit_than_that_of_the_event_is_refused(server, github):
    git(server, "switch", "-q", "-c", "work")
    commit(server, done("fix"), CODE)
    assert github.pull() == 0
    github.monkeypatch.setenv("GITHUB_SHA", git(server, "rev-parse", "work"))
    assert ci.verify(github.clone) == 1
    assert "not the one" in (github.place / "summary.md").read_text(encoding="utf-8")


def test_a_project_without_the_kit_is_not_green(project, tmp_path, monkeypatch):
    before = git(project, "rev-parse", "main")
    commit(project, "code", CODE)
    github = GitHub(project, tmp_path, monkeypatch)
    assert github.push(before) == 1
    assert "nobody says how" in github.page


@pytest.mark.parametrize(("name", "said"), [(None, "works only in GitHub Actions"), ("schedule", "started by schedule")])
def test_only_pushes_and_pull_requests_on_github(server, tmp_path, monkeypatch, name, said):
    for variable in ("GITHUB_ACTIONS", "GITHUB_EVENT_NAME", "GITHUB_EVENT_PATH"):
        monkeypatch.delenv(variable, raising=False)
    if name:
        (tmp_path / "event.json").write_text("{}", encoding="utf-8")
        for variable, value in {"ACTIONS": "true", "EVENT_NAME": name, "EVENT_PATH": str(tmp_path / "event.json")}.items():
            monkeypatch.setenv(f"GITHUB_{variable}", value)
    with pytest.raises(NewflowError, match=said) as refused:
        ci.verify(server)
    assert "\n" not in refused.value.message + refused.value.hint
