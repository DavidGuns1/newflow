"""Settings for projects of several kinds. Each project is a list of files, the answer is written as short lines."""

import json
import subprocess
from dataclasses import replace

import pytest

from newflow import config, gitx
from newflow.config import Config
from newflow.errors import NewflowError
from newflow.install import detect

REACT = json.dumps({"dependencies": {"react": "19"}, "devDependencies": {"vitest": "4"}})
JEST = json.dumps({"devDependencies": {"jest": "30"}})
NODE = json.dumps({"scripts": {"test": "node --test"}})
TOOLS = json.dumps({"devDependencies": {"prettier": "3"}})
SPEC = 'import { test } from "@playwright/test"\n'
ALWAYS = ["semgrep .", "gitleaks ."]


def short(suite):
    without = f" without {' '.join(suite.exclude)}" if suite.exclude else ""
    return f"{suite.runner} {suite.cwd}: {' '.join(suite.paths)}{without}"


def levels(runner, place=".", home="tests", **other):
    """What a place without any test gets."""
    return {level: other.get(level, [f"{runner} {place}: {home}/{level}"]) for level in detect.LEVELS}


REST = "tests/integration tests/contract tests/e2e"
PROJECTS = {
    "nothing yet": ({}, [], {level: [] for level in detect.LEVELS}),
    "another language": ({"main.go": ""}, [], {level: [] for level in detect.LEVELS}),
    "python without a manifest": ({"скрипт.py": ""}, ["ruff .", "mypy ."], levels("pytest")),
    "python with flat tests": (
        {"pyproject.toml": "", "tests/test_a.py": "", "tests/unit/test_b.py": ""}, ["ruff .", "mypy ."],
        levels("pytest", unit=[f"pytest .: tests without {REST}"])),
    "tests next to the code": (
        {"package.json": JEST, "src/a.test.ts": "", "tsconfig.json": "{}", ".eslintrc.json": "{}"}, ["tsc .", "eslint ."],
        levels("jest", unit=[f"jest .:  without {REST}"])),
    "levels in a folder test": ({"package.json": NODE, "test/unit/a.test.js": ""}, [], levels("node", home="test")),
    "a web page and its server": (
        {"api/pyproject.toml": "", "api/app.py": "", "web/package.json": REACT, "web/tsconfig.json": "{}", "docs/package.json": TOOLS},
        ["ruff api", "mypy api", "tsc web"],
        {level: ["pytest api: tests/" + level, "vitest web: tests/" + level] for level in detect.LEVELS[:3]}
        | {"e2e": ["playwright web: tests/e2e"]}),
    "browser tests between the others": (
        {"package.json": REACT, "tests/a.test.ts": "", "tests/browser/b.spec.ts": SPEC, "tests/c.spec.ts": SPEC}, [],
        levels("vitest", unit=[f"vitest .: tests without {REST} tests/browser/b.spec.ts tests/c.spec.ts"], e2e=["playwright .: tests"])),
    "browser tests in their own folder": (
        {"package.json": REACT, "src/a.test.ts": "", "e2e/b.spec.ts": SPEC}, [],
        levels("vitest", unit=[f"vitest .:  without {REST} e2e"], e2e=["playwright .: e2e"])),
    "packages of one project": (
        {"package.json": JEST, "packages/a/package.json": JEST, "packages/b/package.json": TOOLS}, [], levels("jest")),
    "a package.json for tools": ({"setup.py": "", "package.json": TOOLS}, ["ruff .", "mypy ."], levels("pytest")),
    "code of others": (
        {"requirements-dev.txt": "", "node_modules/x/package.json": JEST, "examples/package.json": JEST, "a/b/c/package.json": JEST},
        ["ruff .", "mypy ."], levels("pytest")),
}


def put(root, files):
    root.mkdir(exist_ok=True)
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


def said(found):
    return [f"{row.tool} {row.cwd}" for row in found.static], {
        level: [short(suite) for suite in getattr(found, level)] for level in detect.LEVELS}


@pytest.mark.parametrize("kind", PROJECTS)
def test_what_a_project_has(tmp_path, sandbox, kind):
    files, static, suites = PROJECTS[kind]
    assert said(detect.config(put(tmp_path / "Мой проект", files))) == ([*static, *ALWAYS], suites)


NOTHING = {level: [] for level in detect.LEVELS}
LATER = {  # what was there before the kit, what came afterwards, and what is new
    "the first code": ({}, {"скрипт.py": ""}, ["ruff .", "mypy ."], levels("pytest")),
    "a web page beside its server": (
        {"api/pyproject.toml": "", "api/app.py": ""}, {"web/package.json": REACT, "web/tsconfig.json": "{}"}, ["tsc web"],
        levels("vitest", "web", e2e=["playwright web: tests/e2e"])),
    "a second language in the same folder": (
        {"package.json": JEST, "a.js": ""}, {"pyproject.toml": "", "tsconfig.json": "{}"}, ["ruff .", "mypy .", "tsc ."], levels("pytest")),
    "more of the same": ({"package.json": JEST}, {"packages/b/package.json": JEST, "src/a.test.js": ""}, [], NOTHING),
    "a manifest above the old one": ({"api/pyproject.toml": ""}, {"pyproject.toml": ""}, [], NOTHING),
    "another program for the same tests": ({"package.json": JEST}, {"package.json": REACT.replace("react", "x")}, [], NOTHING),
    "a package that was damaged then": ({"package.json": "{"}, {"package.json": JEST, "tsconfig.json": "{}"}, ["tsc ."], NOTHING),
    "a script, and packages of others": (
        {}, {"node_modules/x/package.json": JEST, "docs/conf.py": ""}, ["ruff .", "mypy ."], levels("pytest")),
}


@pytest.mark.parametrize("kind", LATER)
def test_what_came_after_the_kit(tmp_path, sandbox, kind):
    before, after, static, suites = LATER[kind]
    root = put(tmp_path / "Мой проект", before)
    git(root, "init", "-q")
    git(root, "add", ".")
    git(root, "commit", "-q", "--allow-empty", "-m", "before the kit")
    put(root, after)
    commit = gitx.head(root)
    assert said(detect.later(root, Config(), commit)) == (static, suites)
    assert detect.later(root, detect.config(root), commit) == Config()  # all of that is in the settings


@pytest.mark.parametrize("end", ["\n", "\r\n"])
def test_what_somebody_took_out_does_not_come_back(tmp_path, sandbox, end):
    """It is gone since a commit: the owner had to allow that."""
    root = put(tmp_path / "Мой проект", {"a.py": "", config.FILE: ""})
    git(root, "init", "-q")
    for settings in (detect.config(root), Config(static=(config.Analyser("ruff"),))):
        (root / config.FILE).write_text(config.dumps(settings), encoding="utf-8", newline=end)
        git(root, "add", ".")
        git(root, "commit", "-q", "-m", "settings")
    assert detect.later(root, Config(), "") == Config()


def git(root, *args):
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


PLAYWRIGHT = json.dumps({"devDependencies": {"vitest": "4", "@playwright/test": "1"}})
PIP = 'uv venv && uv pip install -r requirements-dev.txt -r requirements.txt pytest "coverage>=7.10.3"'
SETUP = {
    "no lock file": ({"package.json": JEST, "pyproject.toml": ""}, []),
    "npm": ({"package.json": JEST, "package-lock.json": "{}"}, ["npm ci"]),
    "pnpm": ({"package.json": JEST, "pnpm-lock.yaml": ""}, ["corepack enable && pnpm install --frozen-lockfile"]),
    "yarn": ({"package.json": JEST, "yarn.lock": ""}, ["corepack enable && yarn install"]),
    "bun": ({"package.json": JEST, "bun.lock": ""}, ["npm install -g bun && bun install --frozen-lockfile"]),
    "two lock files": ({"package.json": JEST, "yarn.lock": "", "package-lock.json": "{}"}, ["npm ci"]),
    "a web page without browser tests": ({"package.json": REACT, "package-lock.json": "{}"}, ["npm ci"]),
    "Playwright": ({"package.json": PLAYWRIGHT, "package-lock.json": "{}"}, ["npm ci", "npx playwright install --with-deps"]),
    "browser tests of a part": (
        {"package.json": JEST, "package-lock.json": "{}", "apps/web/e2e/a.spec.ts": SPEC},
        ["npm ci", "npx playwright install --with-deps"]),
    "uv": ({"pyproject.toml": "", "uv.lock": '[[package]]\nname = "flask"\n'}, ["uv sync --locked"]),
    "uv and a browser": (
        {"pyproject.toml": "", "uv.lock": '[[package]]\nname = "playwright"\n'},
        ["uv sync --locked", "uv run playwright install --with-deps"]),
    "poetry and a browser": (
        {"pyproject.toml": "", "poetry.lock": '[[package]]\nname = "pytest-playwright"\n'},
        ["uv tool install poetry && poetry install", "poetry run playwright install --with-deps"]),
    "requirements": (
        {"requirements.txt": "flask\nplaywright==1.5\n", "requirements-dev.txt": "", "requirements-docs.txt": ""},
        [PIP, ".venv/bin/python -m playwright install --with-deps"]),
    "parts in folders": (
        {"api/pyproject.toml": "", "api/uv.lock": "", "my web/package.json": REACT, "my web/package-lock.json": "{}"},
        ["cd 'my web' && npm ci", "cd api && uv sync --locked"]),
    "code of others": ({"node_modules/x/package-lock.json": "{}", "examples/package-lock.json": "{}", "a/b/c/yarn.lock": ""}, []),
}


@pytest.mark.parametrize("kind", SETUP)
def test_what_an_empty_computer_has_to_do_first(tmp_path, sandbox, kind):
    files, setup = SETUP[kind]
    found = replace(detect.config(put(tmp_path / "project", files)), main="main")
    assert [*found.ci_setup] == setup
    assert config.parse(config.dumps(found)) == found


def test_a_damaged_package_is_named(tmp_path, sandbox):
    (tmp_path / "package.json").write_text("{", encoding="utf-8")
    with pytest.raises(NewflowError, match="package.json is not valid JSON"):
        detect.config(tmp_path)
