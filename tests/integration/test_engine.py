"""The engine with a real git. The test programs, the proof and the breaks are replaced: here it counts what they are asked and what becomes
of their answers. With the real ones: test_engine_shops.py."""

import json
import shutil
import subprocess
from dataclasses import replace
from itertools import count
from pathlib import Path
from types import SimpleNamespace

import pytest

from newflow import __version__, config, gitx, paths, proc, textio
from newflow.checks import engine, mutation, proof, runners, static
from newflow.checks.report import ORDER, Report, Request, Step, render
from newflow.checks.runners import Case, TestRun
from newflow.config import Analyser, Config, Limits, Suite
from newflow.errors import NewflowError
from newflow.guard import policy

LEVELS = ("unit", "integration", "contract", "e2e")
PATH = "src/app.py"
APP = """\
import os

LIMIT = 5


class Cart:
    def total(self, prices):
        found = sum(prices)
        return found


def double(price): return price * 2
"""
NEW = APP.replace("sum(prices)", "sum(prices) + 0")  # line 8
MORE = APP + "\n\ndef _one(a):\n    b = a\n    c = b\n    d = c\n    return d\n"  # lines 15 to 19, all of them new
EVERY = frozenset(range(1, 60))
KIT = Config(main="main", **{level: (Suite("pytest", paths=(f"tests/{level}",)),) for level in LEVELS})


def ran(level, *cases, executed=EVERY, path=PATH, **fields):
    """What a level answers: tests as name=status, and the lines they executed. None: this runner knows nothing of lines."""
    found = [Case(name if "/" in name else f"tests/{level}/test_a.py::{name}", status, 0.1, f"{name} says no" * (status == "failed"))
             for name, status in cases or [("test_a", "passed")]]
    lines = (None, None) if executed is None else ({path: set(executed)}, {path: set(EVERY)})
    return TestRun(all(case.status != "failed" for case in found), found, "", 0.1, *lines, **fields)


def write(root, files):
    for name, text in files.items():
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(text if isinstance(text, bytes) else text.encode())


def commit(root):
    for args in (["add", "-A"], ["commit", "-q", "--allow-empty", "-m", "x"]):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


class Shop:
    """A project with the kit. `answers` says what the tests of a level do."""

    def __init__(self, root, monkeypatch):
        self.root, self.asked, self.alone, self.proofs, self.broken, self.noted = root, [], [], [], [], []
        self.answers = {level: ran(level) for level in LEVELS}
        self.proven = Step("proof", True, {"tests": ["tests/unit/test_a.py::test_a"], "files": {}}, [], [], 0.1)
        self.noticed = Step("proof", True, {"tests": [], "files": {PATH: "tests/x.py::test_x"}}, [], ["a copy was left behind"], 0.1)
        self.breaks = Step("mutation", True, {"killed": 3, "checked": 3, "possible": 9, "survivors": []}, [], [], 0.1)

        def run(suite, where, *, coverage, timeout, wanted):
            level = suite.paths[0].split("/")[1]
            self.asked.append(SimpleNamespace(level=level, coverage=coverage, timeout=timeout, wanted=wanted, suite=suite, where=where))
            return self.answers[level]

        def step(*args, **options):
            self.proofs.append(SimpleNamespace(args=args, **options))
            return self.proven

        def alone(root, base, tree, change, files, suites, baseline, *, level, proof, timeout):
            files = [file.path for file in files]
            self.alone.append(SimpleNamespace(files=files, suites=suites, level=level, proof=proof, timeout=timeout))
            return self.noticed

        def breaks(root, tree, changes, suites, limits, *, seed, seconds):
            self.broken.append(SimpleNamespace(files=[file.path for file in changes], suites=suites, seed=seed, seconds=seconds))
            if isinstance(self.breaks, Exception):
                raise self.breaks
            return self.breaks

        monkeypatch.setattr(runners, "run", run)
        monkeypatch.setattr(proof, "step", step)
        monkeypatch.setattr(proof, "alone", alone)
        monkeypatch.setattr(mutation, "step", breaks)

    def commit(self, files):
        write(self.root, files)
        commit(self.root)

    def check(self, files, change="feature", **fields) -> Report:
        write(self.root, files)
        base, tree = gitx.head(self.root) or "", gitx.work_tree(self.root)
        self.noted.clear()
        report = engine.run_checks(Request(**{
            "id": "1", "root": str(self.root), "base": base, "tree": tree, "change": change, "proof": {}, "until": 0.0, "recall": True,
            "draft": "", "no_lesson": "typo", "message": "", "session": "", "ide": "", "seed": 7, **fields}), self.noted.append)
        assert Report.from_json(report.to_json()) == report
        assert report.ok == all(step.ok for step in report.steps) and all(step.ok == (not step.failures) for step in report.steps)
        assert [step.name for step in report.steps] == self.noted
        return report


@pytest.fixture(scope="session")
def template(first_commit, tmp_path_factory):
    """Committed once and copied for every test."""
    root = Path(shutil.copytree(first_commit, tmp_path_factory.mktemp("shop") / "Мой проект"))
    write(root, {PATH: APP, config.FILE: config.dumps(KIT),
                 **{f"tests/{level}/test_a.py": "def test_a():\n    pass\n" for level in LEVELS}})
    commit(root)
    return root


@pytest.fixture
def shop(sandbox, template, tmp_path, monkeypatch):
    return Shop(Path(shutil.copytree(template, tmp_path / template.name)), monkeypatch)


def last(report):
    """The step that ended the run, with its failures as one text."""
    return report.steps[-1].name, "\n".join(report.steps[-1].failures)


# --- what runs, and in which order


def test_all_steps_in_their_order(shop):
    report = shop.check({PATH: NEW})
    assert report.ok, last(report)
    assert shop.noted == [*ORDER]
    assert all(step.needed for step in report.steps)
    assert [(run.level, run.coverage, run.where) for run in shop.asked] == [(level, True, shop.root) for level in LEVELS]
    assert (report.change, report.base, report.kit) == ("feature", gitx.head(shop.root), __version__)
    assert (report.tree, report.key) == (gitx.work_tree(shop.root), gitx.code_key(shop.root, report.tree))
    assert report.tests == ["tests/unit/test_a.py::test_a"]
    [proven], [broken] = shop.proofs, shop.broken
    assert [change.path for change in proven.args[4]] == broken.files == [PATH]
    assert ([suite.paths[0] for suite in broken.suites], broken.seed) == (["tests/unit", "tests/integration", "tests/contract"], 7)


def test_the_first_step_that_fails_ends_the_run_and_names_all_its_failures(shop):
    shop.answers["integration"] = ran("integration", ("test_a", "failed"), ("test_b", "passed"), ("test_c", "failed"))
    report = shop.check({PATH: NEW})
    assert shop.noted == ["static", "unit", "integration"]
    assert report.steps[-1].failures == [f"tests/integration/test_a.py::{name}: {name} says no" for name in ("test_a", "test_c")]
    assert report.steps[-1].facts.items() >= {"passed": 1, "failed": 2, "known": 0, "skipped": 0}.items()


@pytest.mark.parametrize(("path", "text", "code"), [
    (PATH, APP.replace("LIMIT = 5", "LIMIT = 6"), True),
    ("web/style.css", "a { color: red }\n", False),
    ("tests/unit/test_a.py", "def test_a():\n    assert True\n", False),
    (PATH, APP.replace("prices):", "prices: list):"), False),
    (PATH, APP.replace("\n\ndef double(price): return price * 2\n", ""), False),
    ("web/logo.png", b"\x89PNG\0", False),
    ("strange.xyz", "?", False),
])
def test_what_a_change_requires(shop, path, text, code):
    """All tests that are there have to pass; lines count, and breaks are made, only where code has changed."""
    report = shop.check({path: text})
    assert report.ok, last(report)
    assert shop.noted == [*ORDER]
    assert [run.coverage for run in shop.asked if run.level != "contract"] == [code] * 3
    assert (report.steps[-1].needed, len(shop.broken)) == (code, int(code))
    assert report.unknown == [path] * (path == "strange.xyz")
    assert report.test_changes == ["rewritten: tests/unit/test_a.py::test_a"] * path.startswith("tests/")


def test_texts_need_no_step(shop):
    report = shop.check({"README.md": "# Shop\n", PATH: APP.replace("import os\n", "import os  # not used\n")})
    assert (report.ok, report.steps, shop.asked) == (True, [], [])


def test_a_project_without_a_commit(shop, monkeypatch):
    monkeypatch.setattr(gitx, "head", lambda root: None)
    report = shop.check({}, rules=gitx.git(shop.root, "rev-parse", "HEAD"))
    assert report.ok, last(report)
    assert report.base == "" and PATH in shop.broken[0].files


def test_an_error_in_a_step_is_a_failure_of_this_step(shop):
    shop.breaks = NewflowError("no copy is possible", "Make room on the disk.")
    assert last(shop.check({PATH: NEW})) == ("mutation", "no copy is possible Make room on the disk.")


def test_a_project_without_the_kit(shop):
    (shop.root / config.FILE).unlink()
    shop.commit({})
    with pytest.raises(NewflowError, match="not installed"):
        shop.check({PATH: NEW}, rules=gitx.head(shop.root))


# --- the tests of a level


@pytest.mark.parametrize("cases", [[], [Case("tests/x.py::test_x", "skipped", 0.0, "later")]])
@pytest.mark.parametrize("level", ["unit", "integration", "e2e"])
def test_no_test_is_a_failure_when_code_has_changed(shop, level, cases):
    shop.answers[level] = replace(ran(level), cases=cases, ok=False)
    name, said = last(shop.check({PATH: NEW}))
    assert name == level and f"No {level} test passed" in said and f"tests/{level}" in said
    assert ("skipped" in said) == bool(cases)
    write(shop.root, {PATH: APP})
    assert shop.check({"web/logo.png": b"\x89PNG\0"}).ok


def test_the_contract_is_judged_by_its_snapshot_and_needs_no_test(shop):
    shop.answers["contract"] = replace(ran("contract"), cases=[], ok=False)
    assert shop.check({PATH: NEW}).ok


def test_a_folder_for_tests_that_are_still_to_be_written(shop):
    """The installer names it. For code a test is missing there, for all else nothing is."""
    (shop.root / "tests/e2e/test_a.py").unlink()
    (shop.root / "tests/e2e").rmdir()
    shop.commit({})
    assert shop.check({"web/logo.png": b"\x89PNG\0"}).ok
    assert [run.level for run in shop.asked] == ["unit", "integration", "contract"]
    assert "No e2e test passed" in last(shop.check({PATH: NEW}))[1]


def test_a_suite_of_another_language_waits_for_its_first_test(shop):
    """A project of two languages has a suite for both, in the same folder."""
    shop.commit({config.FILE: config.dumps(replace(KIT, unit=(*KIT.unit, Suite("vitest", paths=("tests/unit",)))))})
    assert shop.check({PATH: NEW, "tests/unit/data.json": "{}"}).ok
    shop.check({"tests/unit/cart/a.test.mts": ""})
    assert [run.suite.runner for run in shop.asked if run.level == "unit"] == ["pytest", "pytest", "vitest"]


def test_a_level_without_a_suite_says_how_to_add_one(shop):
    shop.commit({config.FILE: config.dumps(replace(KIT, integration=()))})
    name, said = last(shop.check({PATH: NEW}))
    assert name == "integration" and "[[integration]]" in said


def test_a_test_counts_for_one_level_only(shop):
    shop.answers["integration"] = ran("integration", ("tests/unit/test_a.py::test_a", "passed"), ("test_b", "passed"))
    name, said = last(shop.check({PATH: NEW}))
    assert name == "integration" and "tests/unit/test_a.py::test_a" in said and "`unit`" in said and "test_b" not in said


@pytest.mark.parametrize("old", ["tests/unit/test_old.py::test_old", "tests/unit/test_old.py"])
def test_a_failure_from_before_the_installation_holds_nobody(shop, old):
    before = {"version": 1, "commit": gitx.head(shop.root), "findings": [], "tests": [old], "broken": []}
    shop.commit({gitx.BASELINE: json.dumps(before)})
    shop.answers["unit"] = ran("unit", (old, "failed"), ("test_a", "passed"))
    report = shop.check({PATH: NEW})
    assert report.ok, last(report)
    assert report.steps[1].facts["known"] == 1 and old in "\n".join(report.steps[1].notes)
    shop.answers["unit"] = ran("unit", (old, "failed"), ("test_new", "failed"))
    assert last(shop.check({PATH: NEW})) == ("unit", "tests/unit/test_a.py::test_new: test_new says no")


@pytest.mark.parametrize("level", ["unit", "integration", "e2e"])
def test_what_failed_before_the_installation_proves_nothing(shop, level):
    """It holds nobody, and changed code still needs a test that passes."""
    old = [f"tests/{level}/test_old.py::test_{name}" for name in "ab"]
    shop.commit({gitx.BASELINE: json.dumps({"version": 1, "commit": gitx.head(shop.root), "findings": [], "tests": old, "broken": []})})
    shop.answers[level] = ran(level, *((name, "failed") for name in old))
    name, said = last(shop.check({PATH: NEW}))
    assert name == level and f"tests/{level}" in said
    assert f"No {level} test passed (2 failed before the installation too), and changed code needs one" in said
    write(shop.root, {PATH: APP})
    assert shop.check({"web/logo.png": b"\x89PNG\0"}).ok


def test_files_that_cannot_be_loaded_are_named_once_and_forgiven_when_they_are_old(shop):
    old = "tests/unit/test_old.py"
    shop.answers["unit"] = ran("unit", (old, "failed"), executed=None, broken=f"{old} cannot be loaded:\n{old} says no")
    assert last(shop.check({"web/logo.png": b"\x89PNG\0"})) == ("unit", f"{old}: {old} says no")
    (shop.root / "web/logo.png").unlink()
    shop.commit({gitx.BASELINE: json.dumps({"version": 1, "commit": gitx.head(shop.root), "findings": [], "tests": [old]})})
    assert shop.check({"web/logo.png": b"\x89PNG\0"}).ok


def test_a_program_that_does_not_start_is_the_only_failure(shop):
    """That it executed no line goes without saying."""
    shop.answers["unit"] = replace(ran("unit", executed=None), cases=[], broken="pytest is not installed. Run: uv add pytest")
    assert last(shop.check({PATH: NEW})) == ("unit", "`pytest tests/unit`: pytest is not installed. Run: uv add pytest")


def test_a_message_keeps_its_first_line_and_loses_its_secrets(shop):
    key = "ghp_" + "aB3dE6gH9jK2mN5pQ8sT1vW4yZ7012345678"
    message = "\n".join(["tests/unit/test_a.py:3: AssertionError", f"token {key}", *map(str, range(200)), "the end"])
    shop.answers["unit"] = replace(ran("unit"), cases=[Case("tests/unit/test_a.py::test_a", "failed", 0.1, message)])
    [said] = shop.check({PATH: NEW}).steps[-1].failures
    assert said.startswith("tests/unit/test_a.py::test_a: tests/unit/test_a.py:3: AssertionError\n") and said.endswith("\nthe end")
    assert len(said.splitlines()) <= 20 and key not in said


# --- changed lines


def test_unit_tests_execute_most_of_the_changed_lines(shop):
    shop.answers["unit"] = ran("unit", executed=EVERY - {19})
    report = shop.check({PATH: MORE})
    assert report.ok, last(report)
    assert report.steps[1].facts["lines"] == {PATH: [4, 5]}
    shop.answers["unit"] = ran("unit", executed=EVERY - {17, 18})
    name, said = last(shop.check({PATH: MORE}))
    assert name == "unit" and "3 of 5 changed lines" in said and "80%" in said and f"{PATH}: lines 17-18" in said


@pytest.mark.parametrize("level", ["integration", "e2e"])
def test_one_changed_line_of_every_changed_file_is_enough_there(shop, level):
    shop.answers[level] = ran(level, executed={16})
    report = shop.check({PATH: MORE})
    assert report.ok, last(report)
    shop.answers[level] = ran(level, executed={8})
    name, said = last(shop.check({PATH: MORE}))
    assert name == level and PATH in said and "15-19" in said and "vitest" not in said


@pytest.mark.parametrize("runner", ["vitest", "jest"])
def test_the_failure_says_that_a_runner_does_not_see_other_programs(shop, runner):
    shop.commit({config.FILE: config.dumps(replace(KIT, e2e=(Suite(runner, paths=("tests/e2e",)),))), "tests/e2e/a.test.ts": ""})
    shop.answers["e2e"] = ran("e2e", executed=())
    name, said = last(shop.check({PATH: NEW}))
    assert name == "e2e" and runner in said and "server" in said and f"--proof {PATH}=<test>" in said and "`node`" in said


@pytest.mark.parametrize(("fields", "runner"), [({}, "playwright"), ({"proof": {"src\\app.py": "tests/e2e/test_a.py::test_a"}}, "pytest")])
def test_a_line_that_seems_idle_is_no_verdict(shop, fields, runner):
    """A browser may have run it, or a program that nobody measures: then the test that was named has to notice the file."""
    shop.commit({config.FILE: config.dumps(replace(KIT, e2e=(Suite(runner, paths=("tests/e2e",)),))), "tests/e2e/a.spec.ts": ""})
    shop.answers["e2e"] = ran("e2e", executed=())
    report = shop.check({PATH: NEW}, **fields)
    assert report.ok, last(report)
    [asked] = shop.alone
    assert (asked.files, asked.suites[0].runner, asked.proof) == ([PATH], runner, fields.get("proof", {}))
    assert report.steps[5].facts["files"] == {PATH: "tests/x.py::test_x"} and "a copy was left behind" in report.steps[5].notes


@pytest.mark.parametrize("answer", [ran("unit", executed=None), ran("unit", path="src/other.py")])
def test_a_file_without_data_about_its_lines_has_to_be_noticed(shop, answer):
    shop.answers["unit"] = answer
    report = shop.check({PATH: NEW})
    assert report.ok, last(report)
    assert [(asked.files, asked.level, asked.suites[0].paths) for asked in shop.alone] == [([PATH], "unit", ("tests/unit",))]
    shop.noticed.failures.append("no test fails when this file alone is as before")
    assert last(shop.check({PATH: NEW})) == ("unit", "no test fails when this file alone is as before")


def test_nothing_is_rolled_back_while_tests_fail(shop):
    shop.answers["unit"] = ran("unit", ("test_a", "failed"), executed=None)
    report = shop.check({PATH: NEW})
    assert last(report) == ("unit", "tests/unit/test_a.py::test_a: test_a says no") and shop.alone == []
    assert any(PATH in note for note in report.steps[-1].notes)


def test_an_import_alone_does_not_reach_a_function(shop):
    """It executes the line with `def`. A function in one line looks called as well, so the old file has to make a test fail."""
    imported = {1, 3, 6, 7, 12}
    shop.answers["e2e"] = ran("e2e", executed=imported)
    assert last(shop.check({PATH: APP.replace("(self, prices)", "(self, prices, *more)")}))[0] == "e2e"
    report = shop.check({PATH: APP.replace("price * 2", "price + price")})
    assert report.ok and [asked.suites[0].paths[0] for asked in shop.alone] == ["tests/unit", "tests/integration", "tests/e2e"]


def test_lines_that_nobody_can_measure_hold_nobody_and_are_named(shop):
    report = shop.check({PATH: APP.replace("import os", "import sys")})
    assert report.ok, last(report)
    assert shop.alone == []
    assert all(any(PATH in note and "measure" in note for note in report.steps[at].notes) for at in (1, 2, 5))


# --- contract


def test_a_changed_interface_needs_a_contract_test_and_is_in_the_report(shop):
    """The type of a parameter belongs to it, although it needs no other test. So lines are asked for."""
    typed = {PATH: APP.replace("prices):", "prices: list):")}
    report = shop.check(typed)
    assert report.ok and [run.coverage for run in shop.asked] == [False, False, True, False]
    assert [len(names) for names in report.interface.values()] == [0, 1, 0] and "total" in report.interface["changed"][0]
    assert "total" in report.steps[3].facts["interface"]
    shop.answers["contract"] = ran("contract", executed=())
    name, said = last(shop.check(typed))
    assert name == "contract" and "total" in said and "no contract test" in said
    shop.commit({"tests/contract/test_a.py": "from app import Cart\n\n\ndef test_a():\n    Cart().total([])\n", PATH: APP})
    assert shop.check(typed).ok  # its text names the function


def test_a_refactoring_leaves_the_interface_as_it_is(shop):
    assert shop.check({PATH: NEW}, change="refactor").ok
    name, said = last(shop.check({PATH: NEW + "\n\ndef third(price):\n    return price / 3\n"}, change="refactor"))
    assert name == "contract" and "refactoring" in said and "third" in said


# --- rules


def test_code_that_is_gone_is_named(shop):
    long = "".join(f"def f{number}():\n    return {number}\n" for number in range(8))
    shop.commit({"src/long.py": long, "src/old.py": "def old():\n    return 1\n", "src/moved.py": f"# moved\n{long}", "notes.md": "a\n" * 9,
                 "tests/unit/test_old.py": "def test_old():\n    pass\n"})
    (shop.root / "src/old.py").unlink()
    (shop.root / "tests/unit/test_old.py").unlink()
    (shop.root / "src/moved.py").rename(shop.root / "src/there.py")
    report = shop.check({"src/long.py": "".join(long.splitlines(keepends=True)[:6]), "notes.md": "a\n"}, change="refactor")
    assert report.gone == ["src/long.py: 10 lines, 0 came for them", "src/old.py: the whole file, 2 lines"]


def test_code_that_was_rewritten_is_not_gone(shop):
    long = "".join(f"def f{number}():\n    return {number}\n" for number in range(8))
    shop.commit({"src/long.py": long})
    assert shop.check({"src/long.py": long.replace("return", "return 1 +")}).gone == []  # as many lines came
    assert shop.check({"src/long.py": "".join(long.splitlines(keepends=True)[:7]) + "x = 1\n" * 1}).gone == []  # nine lines


def test_weaker_rules_do_not_count_and_only_the_owner_allows_them(shop):
    weak = {config.FILE: config.dumps(replace(KIT, limits=Limits(unit_lines=50))), PATH: MORE}
    shop.answers["unit"] = ran("unit", executed=EVERY - {17, 18})
    name, said = last(shop.check(weak))
    assert name == "static" and "limits.unit_lines: 80 -> 50" in said and "newflow approve" in said
    name, said = last(shop.check(weak, rules=gitx.head(shop.root)))  # GitHub tells the owner itself, and goes on by the old rules
    assert name == "unit" and "80%" in said
    key = policy.snapshot(shop.root, gitx.work_tree(shop.root)).key
    textio.write_json(paths.shared_state(shop.root) / "approvals.json", {key: {}})
    assert shop.check(weak).ok


def test_what_keeps_analysers_and_tests_silent_is_named_and_holds_nobody(shop):
    report = shop.check({PATH: f"{MORE}ONE = 1  # noqa: E501\n", "pyproject.toml": "[tool.pytest]\naddopts = '-k a'\n"})
    assert report.ok and f"{PATH}:{MORE.count(chr(10)) + 1}: silences an analyser: # noqa: E501" in report.steps[0].notes
    assert report.test_changes == ["added: pyproject.toml::tool.pytest"]


@pytest.mark.parametrize("changed", [replace(KIT, main="other"), replace(KIT, unit=())])
def test_another_main_branch_and_a_suite_that_is_gone_are_weaker(shop, changed):
    name, said = last(shop.check({config.FILE: config.dumps(changed)}))
    assert name == "static" and "newflow approve" in said


def test_another_old_commit_is_weaker(shop):
    before = {"version": 1, "commit": gitx.head(shop.root), "findings": [], "tests": []}
    shop.commit({gitx.BASELINE: json.dumps(before)})
    name, said = last(shop.check({gitx.BASELINE: json.dumps({**before, "commit": gitx.head(shop.root)})}))
    assert name == "static" and "commit" in said


def test_stricter_rules_count_at_once(shop):
    both = (*KIT.unit, Suite("pytest", paths=("tests/unit/more",)))
    shop.answers["unit"] = ran("unit", executed=EVERY - {19})
    name, said = last(shop.check({config.FILE: config.dumps(replace(KIT, limits=Limits(unit_lines=90), unit=both)), PATH: MORE,
                                  "tests/unit/more/test_b.py": "def test_b():\n    pass\n"}))
    assert name == "unit" and "90%" in said
    assert [run.suite.paths for run in shop.asked] == [("tests/unit",), ("tests/unit/more",)]


# --- static


def test_an_analyser_that_finds_something_ends_the_run(shop):
    shop.commit({config.FILE: config.dumps(replace(KIT, static=(Analyser("command", command="git no-such-command"),)))})
    name, said = last(shop.check({PATH: NEW}))
    assert name == "static" and "no-such-command" in said and shop.asked == []


@pytest.mark.parametrize(("lock", "same"), [("", True), ("left-pad==1.3\n", False)])
def test_the_old_code_is_the_one_before_the_change(shop, monkeypatch, lock, same):
    asked = []

    def run(root, config, baseline, before, *, same_packages):
        asked.append((before, same_packages))
        return Step("static", True, {}, [], [], 0.1)

    monkeypatch.setattr(static, "run", run)
    base = gitx.head(shop.root)
    shop.check({PATH: NEW, **({"requirements.txt": lock} if lock else {})})
    assert asked == [(base, same)]


def test_code_whose_lines_git_does_not_show_is_a_hidden_change(shop):
    name, said = last(shop.check({"src/hidden.py": b"x = 1\0\n", PATH: NEW}))
    assert name == "static" and "src/hidden.py" in said and PATH not in said


# --- time


def test_all_steps_share_one_limit(shop, monkeypatch):
    clock = count()  # and not the real one, which on Windows may stand still for 15 ms
    for module in (engine, runners):
        monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: float(next(clock))))
    shop.check({PATH: NEW})
    limits = [*(run.timeout for run in shop.asked[:3]), shop.proofs[0].timeout, shop.asked[3].timeout, shop.broken[0].seconds]
    assert limits == sorted(set(limits), reverse=True) and 0 < limits[-1] < limits[0] < 900


def test_the_end_of_the_time_is_said_clearly(shop):
    shop.commit({config.FILE: config.dumps(replace(KIT, limits=Limits(minutes=0)))})
    name, said = last(shop.check({PATH: NEW}))
    assert name == "unit" and "limits.minutes = 0" in said and "newflow pause" in said and shop.asked == []
    assert proc.BUSY in said, "else an AI mends tests that are right"


def test_the_end_of_the_time_is_not_hidden_behind_other_failures(shop, monkeypatch):
    now = [0.0]
    for module in (engine, runners):
        monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: now[0]))

    def slow(*args, **options):
        now[0] += 15 * 60
        return ran("unit", *((f"test_{number}", "failed") for number in range(60)))

    monkeypatch.setattr(runners, "run", slow)
    report = shop.check({PATH: NEW})
    assert len(report.steps[-1].failures) > 60 and "limits.minutes = 15" in render(report)
