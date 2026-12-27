"""Settings of a project: nothing is lost on the way to the file and back, and a wrong key is named."""

import tomllib
from dataclasses import MISSING, fields

import pytest

from newflow.config import Analyser, Config, Limits, Suite, dumps, parse
from newflow.errors import NewflowError

FULL = Config(
    main="release/1.x", language="en", share=False, brain_in_git=False, git_lock=False, asked=("claude",),
    limits=Limits(unit_lines=85, mutation_killed=70, mutants=30, minutes=20),
    static=(Analyser("ruff"), Analyser("command", cwd="бэкенд", paths=("src", "папка с пробелом"), command='go vet "./..."')),
    unit=(Suite("pytest"), Suite(
        "command", paths=("tests/unit", "тесты"), exclude=("tests/unit/slow",), cwd="my app", python="uv run python",
        command="make 'unit tests'", junit="out/junit.xml", lcov="out/lcov.info", before=("npm run build", "echo \"готово\""),
        env=("MODE=test", "WHERE=C:\\temp\\новая"))),
    integration=(Suite("vitest", paths=("tests/integration",)),),
    contract=(Suite("jest"), Suite("node", cwd="packages/api")),
    e2e=(Suite("playwright", before=("npm run build",)),),
    ci_setup=("npm ci", "npx playwright install --with-deps"),
)


def test_every_setting_survives_the_file():
    assert parse(dumps(FULL)) == FULL
    for part in (FULL, FULL.limits, FULL.static[1], FULL.unit[1]):
        for field in fields(part):
            assert field.default is MISSING or getattr(part, field.name) != field.default, f"{field.name} is not covered by this test"


def test_an_empty_file_gives_the_defaults():
    assert parse("") == parse(dumps(Config())) == Config()
    assert Config().limits == Limits(unit_lines=80, mutation_killed=60, mutants=50, minutes=15)


def test_a_new_suite_can_be_added_by_hand():
    """An empty list written as `unit = []` would make the [[unit]] of the AI a TOML error."""
    assert parse(dumps(Config()) + '\n[[unit]]\nrunner = "pytest"\n').unit == (Suite("pytest"),)


def test_a_file_from_windows_notepad():
    text = "\ufeff" + 'main = "главная"\r\n\r\n[[e2e]]\r\nrunner = "node"\r\n'
    assert parse(text) == Config(main="главная", e2e=(Suite("node"),))


SUITE = '[[unit]]\nrunner = "pytest"\n'


@pytest.mark.parametrize(("text", "named"), [
    ("colour = 1", ["colour", "unknown"]),
    ("ci_setup = ['x']", ["ci_setup", "unknown"]),
    ("[limits]\nunit_line = 80", ["limits", "unit_line", "unknown"]),
    (SUITE + "path = ['x']", ["unit", "path", "unknown"]),
    ("[ci]\nsteps = ['x']", ["ci", "steps", "unknown"]),
    ("share = 'yes'", ["share", "true or false"]),
    ("language = 5", ["language", "text"]),
    ("main = 2026-12-24", ["main", "text"]),
    ("[limits]\nminutes = '15'", ["limits", "minutes", "whole number"]),
    ("[limits]\nminutes = 15.5", ["limits", "minutes", "whole number"]),
    ("[limits]\nminutes = true", ["limits", "minutes", "whole number"]),
    ("limits = 5", ["limits", "table"]),
    (SUITE + "paths = 'tests'", ["unit", "paths", "list"]),
    (SUITE + "paths = ['tests', 1]", ["unit", "paths", "text"]),
    ("unit = 'pytest'", ["unit", "list"]),
    ("unit = ['pytest']", ["unit", "table"]),
    ("[ci]\nsetup = 'npm ci'", ["ci", "setup", "list"]),
    ("[[ci]]\nsetup = ['npm ci']", ["ci", "table"]),
    (SUITE + "[[unit]]\nrunner = 'pytset'", ["unit #2", "runner", "pytset"]),
    ("[[static]]\ntool = 'flake8'", ["static #1", "tool", "flake8"]),
    ("[[unit]]\npaths = ['x']", ["unit #1", "runner", "missing"]),
    ("[[static]]\npaths = ['x']", ["static #1", "tool", "missing"]),
    ("main = \nshare = true", ["line 1"]),
    ("share = true\nshare = false\n", ["line 2"]),
])
def test_a_mistake_is_named(text, named):
    with pytest.raises(NewflowError) as caught:
        parse(text)
    for part in [".newflow/config.toml", *named]:
        assert part in caught.value.message


@pytest.mark.parametrize(("text", "help_"), [
    ("[[unit]]\nrunner = 'pytset'", "pytest, vitest, jest, node, playwright, command"),
    ("[[static]]\ntool = 'flake8'", "ruff, mypy, tsc, eslint, semgrep, gitleaks, command"),
    ("[limits]\nx = 1", "unit_lines, mutation_killed, mutants, minutes"),
    ("x = 1", "main, language, share, brain_in_git, git_lock, asked, limits, static, unit, integration, contract, e2e, ci"),
    ("[unit]\nrunner = 'pytest'", "[[unit]]"),
    ("[ci]\nsetup = 'npm ci'", '["a", "b"]'),
    ('main = "C:\\Users"', "/"),
])
def test_the_hint_says_what_is_possible(text, help_):
    with pytest.raises(NewflowError) as caught:
        parse(text)
    assert help_ in caught.value.hint
    assert "ci_setup" not in caught.value.hint


def test_dumps_writes_readable_toml():
    text = dumps(FULL)
    assert tomllib.loads(text)["unit"][1]["cwd"] == "my app"
    assert '"тесты"' in text
