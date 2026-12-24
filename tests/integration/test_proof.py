"""Proof by rollback with a real git, real copies and a real pytest: do the tests notice what has changed?"""

import subprocess
import sys
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from newflow import gitx
from newflow.checks import changes, copies, proof, runners
from newflow.checks.baseline import Baseline
from newflow.checks.report import Step
from newflow.config import Config, Suite

UNIT = Suite("pytest", paths=("tests",), python=sys.executable)
E2E = Suite("pytest", paths=("e2e",), python=sys.executable)
SHOP = "def total(prices):\n    return sum(prices)\n"
FIXED = "def total(prices):\n    return sum(price or 0 for price in prices)\n"
TESTS = "from shop import total\n\n\ndef test_total():\n    assert total([1, 2]) == 3\n"
NEW_TEST = "\n\ndef test_none():\n    assert total([1, None]) == 1\n"
STYLE = "a { color: red }\nb { color: blue }\n"
BASE = {"src/shop.py": SHOP, "tests/test_shop.py": TESTS, "web/style.css": STYLE}
Prove = Callable[..., Step]


def write(folder: Path, files: Mapping[str, str | None]) -> None:
    for name, text in files.items():
        file = folder / name
        if text is None:
            file.unlink()
        else:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text, encoding="utf-8", newline="\n")


@pytest.fixture
def prove(project: Path) -> Prove:
    """Commit one state of the project, write the next one and ask for the proof. Nothing of the project itself may change."""
    def ask(change: str, new: Mapping[str, str | None], *, old: Mapping[str, str] = {}, config: Config | None = None,
            named: Mapping[str, str] = {}, failing: frozenset[str] = frozenset(), timeout: float = 100, level: str = "") -> Step:
        write(project, {**BASE, **old})
        for args in (["add", "."], ["commit", "-q", "-m", "base"]):
            subprocess.run(["git", *args], cwd=project, check=True, capture_output=True)
        write(project, new)
        base, tree, config = gitx.head(project) or "", gitx.work_tree(project), config or Config(unit=(UNIT,), e2e=(E2E,))
        found = changes.collect(project, base, tree, config)
        if level:
            step = proof.alone(project, base, tree, change, [change for change in found if change.kind == "code"], getattr(config, level),
                               Baseline({}, failing), level=level, proof=named, timeout=timeout)
        else:
            step = proof.step(project, base, tree, change, found, config, Baseline({}, failing), proof=named, timeout=timeout)
        assert gitx.work_tree(project) == tree
        assert step.ok == (not step.failures) and step.name == "proof"
        return step
    return ask


# --- fix and feature


def test_a_fix_is_proven_by_a_test_that_fails_with_the_old_code(prove: Prove) -> None:
    """An older test fails there too, but the one of this change is the one to remember."""
    older = "from shop import total\n\n\ndef test_older():\n    assert total([None]) == 0\n"
    step = prove("fix", {"src/shop.py": FIXED, "tests/test_shop.py": TESTS + NEW_TEST}, old={"tests/test_older.py": older})
    assert step.ok, step.failures
    assert step.facts == {"tests": ["tests/test_shop.py::test_none", "tests/test_older.py::test_older"], "files": {}}
    assert step.needed and step.notes == []


def test_a_fix_without_such_a_test_is_not_proven(prove: Prove) -> None:
    step = prove("fix", {"src/shop.py": FIXED, "tests/test_shop.py": TESTS + "\n\ndef test_weak():\n    assert total([]) == 0\n"})
    assert step.facts["tests"] == []
    assert len(step.failures) == 1 and "No test fails" in step.failures[0] and "src/shop.py" in step.failures[0]


def test_a_test_file_that_the_old_code_cannot_load_stands_for_its_tests(prove: Prove) -> None:
    step = prove("feature", {"src/shop.py": SHOP + "\n\ndef tax(price):\n    return price * 0.2\n",
                             "tests/test_tax.py": "from shop import tax\n\n\ndef test_tax():\n    assert tax(10) == 2\n"})
    assert step.facts["tests"] == ["tests/test_tax.py::test_tax"]


def test_a_feature_in_a_project_without_a_commit(prove: Prove, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gitx, "head", lambda root: None)
    assert prove("feature", {}).facts["tests"] == ["tests/test_shop.py::test_total"]


def test_an_old_failure_that_is_mended_proves_the_fix(prove: Prove) -> None:
    test = "tests/test_shop.py::test_none"
    step = prove("fix", {"src/shop.py": FIXED}, old={"tests/test_shop.py": TESTS + NEW_TEST}, failing=frozenset({test}))
    assert step.ok, step.failures
    assert step.facts["tests"] == [test]


def test_an_old_failure_that_goes_on_proves_nothing(prove: Prove) -> None:
    test = "tests/test_old.py::test_old"
    step = prove("fix", {"src/shop.py": FIXED}, old={"tests/test_old.py": "def test_old():\n    assert False\n"}, failing=frozenset({test}))
    assert not step.ok and any("baseline.json" in line and test in line for line in step.failures)
    assert not any("with the new code too" in line for line in step.failures)


def test_a_test_that_does_not_suit_a_copy_proves_nothing(prove: Prove) -> None:
    """It fails with the old code, and with the new one just as well."""
    step = prove("fix", {"src/shop.py": FIXED, "tests/test_git.py": "from pathlib import Path\n\n\ndef test_git():\n"
                         "    assert Path('.git').exists(), 'no git here'\n"})
    assert not step.ok and step.facts["tests"] == []
    assert any("tests/test_git.py::test_git" in line and "with the new code too" in line for line in step.failures)


def test_a_named_test_goes_first(prove: Prove) -> None:
    """The other tests would take the whole time."""
    slow = "import time\n\n\ndef test_slow():\n    time.sleep(600)\n"
    step = prove("fix", {"src/shop.py": FIXED, "tests/test_shop.py": TESTS + NEW_TEST, "tests/test_a_slow_one.py": slow},
                 named={"src/shop.py": "tests\\test_shop.py::test_none"}, timeout=40)
    assert step.facts["tests"] == ["tests/test_shop.py::test_none"]


def test_many_failures_are_looked_at_without_their_names(prove: Prove, monkeypatch: pytest.MonkeyPatch) -> None:
    """Some runners get the names in the command, and Windows cuts a long one."""
    run, asked = runners.run, []

    def watched(*args: Any, **options: Any) -> runners.TestRun:
        asked.append(len(options["only"]))
        return run(*args, **options)

    monkeypatch.setattr(runners, "run", watched)
    many = "import pytest\nfrom shop import total\n\n\n@pytest.mark.parametrize('n', range(60))\ndef test_many(n):\n"
    step = prove("fix", {"src/shop.py": FIXED, "tests/test_many.py": many + "    assert total([n, None]) == n\n"})
    assert len(step.facts["tests"]) == 60 and asked == [0, 0]


def test_code_that_hangs_without_the_fix(prove: Prove) -> None:
    """Half of the time is left for the run that shows: with the fix it ends."""
    command = Suite("command", command=f'"{sys.executable}" check.py')
    step = prove("fix", {"src/shop.py": SHOP}, old={"src/shop.py": "def total(prices):\n    while prices:\n        pass\n",
                                                   "check.py": "import shop\n\nshop.total([1])\n"},
                 config=Config(unit=(command,)), timeout=16)
    assert step.facts["tests"] == [command.command]


def test_the_time_limit_is_a_failure_and_no_proof(prove: Prove) -> None:
    step = prove("fix", {"src/shop.py": FIXED, "tests/test_shop.py": TESTS + NEW_TEST}, timeout=0.1)
    assert not step.ok and "time limit" in step.failures[0]


def test_a_copy_that_was_left_behind_is_said(prove: Prove, monkeypatch: pytest.MonkeyPatch) -> None:
    made = copies.copy

    @contextmanager
    def leaves_it(root: Path, tree: str) -> Iterator[copies.Copy]:
        with made(root, tree) as copy:
            try:
                yield copy
            finally:
                copy.notes.append("left behind")

    monkeypatch.setattr(copies, "copy", leaves_it)
    assert prove("fix", {"src/shop.py": FIXED}, timeout=0.1).notes == ["left behind"]


# --- refactor


RENAMED = {"src/shop.py": "from _helpers import add\n\n\ndef total(prices):\n    return add(prices)\n", "src/_util.py": None,
           "src/_helpers.py": "def add(numbers):\n    return sum(numbers)\n"}
WITH_UTIL = {"src/shop.py": "from _util import add\n\n\ndef total(prices):\n    return add(prices)\n",
             "src/_util.py": "def add(numbers):\n    return sum(numbers)\n"}


def test_a_refactoring_passes_with_the_old_code_too(prove: Prove) -> None:
    """The renamed file is no change of its own, but the old code needs it under the old name. The test that moved must not come back:
    pytest refuses two files with one name."""
    moved = {"tests/test_shop.py": None, "tests/unit/test_shop.py": TESTS + "\n\ndef test_more():\n    assert total([4]) == 4\n"}
    later = Suite("pytest", paths=("later",), before=("no-such-program-anywhere",))
    step = prove("refactor", {**RENAMED, **moved}, old=WITH_UTIL, config=Config(unit=(UNIT,), e2e=(later,)))
    assert step.ok, step.failures
    assert step.facts == {"tests": [], "files": {}} and step.notes == []


def test_a_refactoring_that_changes_what_the_program_does(prove: Prove) -> None:
    step = prove("refactor", {"src/shop.py": FIXED, "tests/test_shop.py": TESTS + NEW_TEST})
    assert len(step.failures) == 1 and "tests/test_shop.py::test_none" in step.failures[0] and "TypeError" in step.failures[0]


def test_a_refactoring_forgives_old_failures(prove: Prove) -> None:
    broken = TESTS + "\n\ndef test_old():\n    assert total([1]) == 2\n"
    step = prove("refactor", RENAMED, old={**WITH_UTIL, "tests/test_shop.py": broken}, failing=frozenset({"tests/test_shop.py::test_old"}))
    assert step.ok, step.failures


def test_a_refactoring_says_what_was_not_measured(prove: Prove) -> None:
    alien = Suite("pytest", paths=("other",), python=sys.executable)
    missing = Suite("pytest", paths=("tests",), python=sys.executable, before=("no-such-program-anywhere",))
    step = prove("refactor", RENAMED, config=Config(unit=(UNIT,), contract=(alien,), e2e=(E2E, missing)), old={
        **WITH_UTIL, "other/test_other.py": "def test_other():\n    assert True\n",
        "tests/test_git.py": "from pathlib import Path\n\n\ndef test_git():\n    assert Path('.git').exists()\n"})
    assert step.ok, step.failures
    said = "\n".join(step.notes)
    assert "`pytest other` measured nothing" in said and "no-such-program-anywhere" in said and "tests/test_git.py::test_git" in said


@pytest.mark.parametrize("change", ["fix", "refactor"])
def test_a_suite_that_runs_the_original_is_never_a_proof(prove: Prove, project: Path, change: str) -> None:
    """As with a program that is installed for the whole computer: old code or new code in the copy, the tests do not see it."""
    elsewhere = f"import sys\nsys.path.insert(0, {str(project / 'src')!r})\n"
    new = {"src/shop.py": FIXED, "tests/test_shop.py": elsewhere + TESTS + NEW_TEST}
    step = prove(change, new)
    assert len(step.failures) == 1 and "cannot be measured" in step.failures[0], step.failures


BUILD = "import sys\nsys.path.insert(0, 'src')\nimport shop\nprint(shop.VERSION)\n"
BREAKS_OFF = "import os\nimport shop\n\n\ndef pytest_sessionfinish():\n    if not hasattr(shop, 'VERSION'):\n        os._exit(3)\n"


@pytest.mark.parametrize("change, old", [
    ("fix", {"build.py": BUILD}), ("refactor", {"build.py": BUILD}), ("refactor", {"build.py": "", "conftest.py": BREAKS_OFF})])
def test_a_suite_that_only_runs_with_the_new_code(prove: Prove, change: str, old: Mapping[str, str]) -> None:
    """A build before the tests, or a process that ends too early: that is no failed test, but the tests did not pass either."""
    build = Suite("pytest", paths=("tests",), python=sys.executable, before=(f'"{sys.executable}" build.py',))
    step = prove(change, {"src/shop.py": SHOP + "\n\nVERSION = 2\n"}, old=old, config=Config(unit=(build,)))
    assert not step.ok and step.facts["tests"] == []
    assert change == "fix" or "does not run with the old code" in step.failures[0]
    assert not old["build.py"] or any("has no attribute 'VERSION'" in line for line in step.failures)


# --- single files


NOTICES = "from pathlib import Path\n\n\ndef test_{name}():\n    assert {text!r} in Path('web/style.css').read_text()\n"
GREEN = {"web/style.css": STYLE.replace("red", "green")}


def test_a_style_file_needs_a_test_that_notices_it(prove: Prove) -> None:
    step = prove("feature", {**GREEN, "e2e/test_page.py": NOTICES.format(name="colour", text="green")})
    assert step.ok, step.failures
    assert step.facts == {"tests": [], "files": {"web/style.css": "e2e/test_page.py::test_colour"}}


def test_a_style_file_that_no_test_notices(prove: Prove) -> None:
    named = {"web/style.css": "e2e/test_page.py::test_blue"}
    step = prove("feature", {**GREEN, "e2e/test_page.py": NOTICES.format(name="blue", text="blue")}, named=named)
    assert len(step.failures) == 1 and "web/style.css: no test fails" in step.failures[0] and "--proof web/style.css=" in step.failures[0]


def test_the_style_file_has_to_be_noticed_beside_new_code(prove: Prove) -> None:
    """Together they are noticed, but nobody looks at the style."""
    step = prove("fix", {**GREEN, "src/shop.py": FIXED, "tests/test_shop.py": TESTS + NEW_TEST})
    assert step.facts["tests"] == ["tests/test_shop.py::test_none"]
    assert len(step.failures) == 1 and "web/style.css" in step.failures[0]


@pytest.mark.parametrize("text, noticed", [("blue", True), ("red", False)])
def test_a_refactored_style_file_is_noticed_when_changed_lines_are_missing(prove: Prove, text: str, noticed: bool) -> None:
    """One test looks at a line that has changed, the other one at a line that has not."""
    step = prove("refactor", {"web/style.css": STYLE.replace("{ color: blue }", "{\n  color: blue\n}")},
                 old={"tests/test_style.py": NOTICES.format(name="style", text=text)})
    assert step.ok == noticed, step.failures
    assert step.facts["files"] == ({"web/style.css": "tests/test_style.py::test_style"} if noticed else {})


@pytest.mark.parametrize("level, ok", [("e2e", True), ("unit", False)])
def test_code_without_line_data_is_noticed_by_a_test_of_its_level(prove: Prove, level: str, ok: bool) -> None:
    test = NOTICES.format(name="page", text="hello").replace("style.css", "page.js")
    step = prove("feature", {"web/page.js": "alert('hello')\n", "e2e/test_page.py": test}, level=level,
                 named={"web/page.js": "e2e/test_page.py::test_page"})
    assert step.ok == ok, step.failures
    assert step.facts["files"] == ({"web/page.js": "e2e/test_page.py::test_page"} if ok else {})
    assert [f"no {level} test fails when this file alone is as before" in said for said in step.failures] == [True] * (not ok)


def test_a_suite_of_another_language_waits_for_its_first_test(prove: Prove) -> None:
    """A project of two languages has a suite for both, in the same folder. Vitest is not even installed here."""
    config = Config(unit=(Suite("vitest", paths=("tests",)), UNIT))
    step = prove("fix", {"src/shop.py": FIXED, "tests/test_shop.py": TESTS + NEW_TEST}, config=config)
    assert (step.ok, step.notes, step.facts["tests"]) == (True, [], ["tests/test_shop.py::test_none"])


# --- the rest


def test_a_file_that_became_a_test_stays(prove: Prove) -> None:
    """It comes as two records with one path: deleted code and an added test."""
    both = Suite("pytest", paths=("src", "tests"), python=sys.executable)
    step = prove("fix", {"src/shop.py": FIXED, "src/test_tools.py": TESTS + NEW_TEST}, config=Config(unit=(both,)),
                 old={"src/test_tools.py": "def helper():\n    return 1\n"})
    assert step.facts["tests"] == ["src/test_tools.py::test_none"]


def test_nothing_to_prove(prove: Prove, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(proof.copies, "copy", None)
    step = prove("fix", {"tests/test_shop.py": TESTS + "\n\ndef test_more():\n    assert total([4]) == 4\n", "README.md": "# Shop\n"})
    assert step.ok and not step.needed


def test_line_ends_are_no_difference(prove: Prove, project: Path) -> None:
    """Git for Windows gives text files other line ends than it keeps. A test that compares them must not take that for the old version."""
    subprocess.run(["git", "config", "core.autocrlf", "true"], cwd=project, check=True)
    ends = "from pathlib import Path\n\n\ndef test_ends():\n    assert Path('web/style.css').read_bytes().count(b'\\r\\n') == 2\n"
    step = prove("feature", {**GREEN, "tests/test_ends.py": ends})
    assert len(step.failures) == 1 and "web/style.css" in step.failures[0]
