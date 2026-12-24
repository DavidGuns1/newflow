"""What makes rules weaker. Free is what makes them stricter."""

import json
from dataclasses import replace

import pytest

from newflow import config
from newflow.config import Analyser, Config, Limits, Suite
from newflow.errors import NewflowError
from newflow.guard import policy
from newflow.guard.policy import Snapshot, weakened

RULES = Config(main="main", static=(Analyser("ruff"), Analyser("mypy", cwd="api")), unit=(Suite("pytest", paths=("tests/unit",)),),
               e2e=(Suite("command", command="make e2e"),), ci_setup=("npm ci",))
FINDING = {"tool": "ruff", "rule": "F401", "path": "src/app.py", "text": "import os", "count": 2}
OLD = {"version": 1, "commit": "a" * 40, "findings": [FINDING], "tests": ["tests/test_a.py::test_old"], "broken": []}
CI = "on: push\njobs: {}\n"


def rules(settings=RULES, baseline=OLD, ci=CI):
    return Snapshot(config.dumps(settings), json.dumps(baseline), ci)


@pytest.mark.parametrize(("new", "said"), [
    (rules(replace(RULES, limits=Limits(unit_lines=79))), "limits.unit_lines: 80 -> 79"),
    (rules(replace(RULES, limits=Limits(mutation_killed=0))), "limits.mutation_killed: 60 -> 0"),
    (rules(replace(RULES, limits=Limits(mutants=5))), "limits.mutants: 50 -> 5"),
    (rules(replace(RULES, main="trunk")), "main: 'main' -> 'trunk'"),
    (rules(replace(RULES, main="")), "main: 'main' -> ''"),
    (rules(replace(RULES, unit=())), "[[unit]] removed or changed: runner='pytest'"),
    (rules(replace(RULES, unit=(Suite("pytest", paths=("tests/unit",), exclude=("tests/unit/slow",)),))), "[[unit]] removed or changed"),
    (rules(replace(RULES, e2e=(Suite("command", command="true"),))), "command='make e2e'"),
    (rules(replace(RULES, static=RULES.static[:1])), "[[static]] removed or changed: tool='mypy', cwd='api'"),
    (rules(replace(RULES, ci_setup=())), "[ci] setup removed or changed: npm ci"),
    (rules(baseline={**OLD, "commit": "b" * 40}), "commit " + "b" * 40),
    (rules(baseline={**OLD, "tests": [*OLD["tests"], "tests/test_b.py::test_new"]}), "tests/test_b.py::test_new"),
    (rules(baseline={**OLD, "findings": [{**FINDING, "count": 3}]}), "ruff F401 src/app.py import os"),
    (rules(baseline={**OLD, "findings": [FINDING, {**FINDING, "path": "src/b.py"}]}), "ruff F401 src/b.py import os"),
    (rules(ci=CI + "# off\n"), f"{policy.CI} was changed"),
    (rules(ci=None), f"{policy.CI} was changed"),
    (Snapshot(None, None, None), ".newflow/config.toml is gone"),
])
def test_weaker(new, said):
    found = weakened(rules(), new)
    assert len(found) == 1
    assert said in found[0]


@pytest.mark.parametrize("new", [
    rules(),
    rules(replace(RULES, limits=Limits(unit_lines=90, mutation_killed=100, mutants=80, minutes=30))),
    rules(replace(RULES, unit=(Suite("vitest"), *RULES.unit), static=(*reversed(RULES.static), Analyser("semgrep")),
                  ci_setup=("npm ci", "make"))),
    rules(replace(RULES, language="en", share=False, brain_in_git=False)),
    rules(baseline={**OLD, "findings": [{**FINDING, "count": 1}], "tests": [], "broken": ["unit, make: 1"]}),
    Snapshot(config.dumps(RULES).replace("\n", "\r\n"), json.dumps(OLD, indent=4), CI.replace("\n", "\r\n")),
])
def test_free(new):
    assert weakened(rules(), new) == []


def test_a_command_before_the_tests_may_come_but_not_go():
    """A build, for example. `newflow done` would be stuck without it, and nobody gets around a test this way."""
    suite = replace(RULES.unit[0], before=("npm ci",))
    now, more = (rules(replace(RULES, unit=(row,))) for row in (suite, replace(suite, before=("npm run build", "npm ci"))))
    assert weakened(rules(), now) == weakened(now, more) == []
    assert ["[[unit]] removed or changed" in line for line in weakened(more, now)] == [True]
    other = rules(replace(RULES, unit=(replace(suite, before=("npm run build", "npm ci"), paths=("tests/unit/fast",)),)))
    assert ["[[unit]] removed or changed" in line for line in weakened(now, other)] == [True]


def test_the_ci_file_of_this_version_is_free():
    """Every renewal of the kit writes one."""
    theirs = policy.ci_file("main")
    assert weakened(rules(), rules(ci=theirs.replace("\n", "\r\n"))) == []
    assert weakened(rules(), rules(ci=policy.ci_file("trunk"))) == [f"{policy.CI} was changed"]
    assert weakened(rules(ci=theirs), rules(ci=theirs.replace("newflow verify --ci", "true"))) == [f"{policy.CI} was changed"]


def test_the_first_rules_and_the_first_ci_file_are_free():
    assert weakened(Snapshot(None, None, None), rules()) == []
    assert weakened(rules(ci=None), rules()) == []


def test_a_first_baseline_beside_old_settings_is_not():
    found = weakened(Snapshot(config.dumps(RULES), None, CI), rules())
    assert len(found) == 3  # the commit, the finding, the test


@pytest.mark.parametrize("broken", [
    Snapshot("main = ", json.dumps(OLD), CI),
    Snapshot("unknown = 1", json.dumps(OLD), CI),
    Snapshot(config.dumps(RULES), "{", CI),
    Snapshot(config.dumps(RULES), '{"version": 1, "findings": [], "tests": []}', CI),  # `gitx.base` needs the commit
])
def test_rules_that_nobody_can_read_are_an_error(broken):
    for old, new in ((rules(), broken), (broken, rules())):
        with pytest.raises(NewflowError, match=r"\.newflow/"):
            weakened(old, new)
