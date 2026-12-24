"""Which languages a project speaks, what can analyse them, where its tests of every level lie, and what they need on GitHub.

A line that is listed here can only be taken out by the owner, but everybody may add one. So nothing is listed on a mere suspicion.
"""

import json
import posixpath
import re
import shlex
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path
from typing import Any

from newflow.checks.runners.pytest import PACKAGES
from newflow.config import Analyser, Config, Suite
from newflow.errors import NewflowError
from newflow.install import pieces, survey

LEVELS = ("unit", "integration", "contract", "e2e")
PYTHON = re.compile(r"pyproject\.toml|setup\.(py|cfg)|requirements[\w.-]*\.txt|Pipfile")
SCRIPTS, TYPES = re.compile(r"package\.json"), re.compile(r"tsconfig\.json")
ESLINT = re.compile(r"eslint\.config\.\w+|\.eslintrc(\.\w+)?")
PYTHON_TEST = re.compile(r"(test_.*|.*_test)\.py")
SCRIPT_TEST = re.compile(r".*[._-](test|spec)\.[cm]?[jt]sx?")
SIDE = {"tests", "test", "e2e", "examples", "example", "docs", "samples", "fixtures", "templates", "vendor"}  # no projects of their own
SCRIPT_LOCKS = {  # what brings the packages to an empty computer; the first lock file that is there counts
    "package-lock.json": "npm ci", "npm-shrinkwrap.json": "npm ci",
    "pnpm-lock.yaml": "corepack enable && pnpm install --frozen-lockfile", "yarn.lock": "corepack enable && yarn install",
    "bun.lock": "npm install -g bun && bun install --frozen-lockfile", "bun.lockb": "npm install -g bun && bun install --frozen-lockfile"}
REQUIREMENTS = re.compile(r"requirements([-_.](dev|tests?|ci))?\.txt")
BROWSERS, BROWSER = "playwright install --with-deps", re.compile(r'^(name = ")?(pytest-)?playwright\b', re.MULTILINE)
WEB = {"react", "vue", "svelte", "next", "nuxt", "astro", "vite", "gatsby", "preact", "solid-js", "@angular/core", "@sveltejs/kit"}


def config(root: Path) -> Config:
    """For a level without tests the settings name the folder where they will be."""
    names = survey.names(root)
    suites: dict[str, list[Suite]] = {level: [] for level in LEVELS}
    static = []
    packages = {place: _package(root, place) for place in _places(names, SCRIPTS, parts=True)}
    runners = {place: _runner(package) for place, package in packages.items()}
    scripts = _tops([place for place, runner in runners.items() if runner] or [*packages])
    web = {place for place in scripts if WEB & {*_needs(packages[place])} or f"{_prefix(place)}index.html" in names}
    python = _places(names, PYTHON) or (["."] if any(name.endswith(".py") for name in names) else [])
    driven = []  # places where Playwright drives a browser

    for place in python:
        static += [Analyser("ruff", place), Analyser("mypy", place)]
        tests = _tests(names, place, PYTHON_TEST)
        for level, suite in _levels(tests, "pytest", place, []).items():
            if level != "e2e" or not web or any(test.startswith(suite.paths) for test in tests):  # a web page is looked at in a browser
                suites[level].append(suite)
    for place in scripts:
        tests = _tests(names, place, SCRIPT_TEST)
        if python and not (runners[place] or tests or place in web):
            continue  # a package.json for tools around a Python project
        browser = [test for test in tests if "@playwright/test" in _text(root, _prefix(place) + test)]
        found = _levels([test for test in tests if test not in browser], runners[place] or "vitest", place, browser)
        if browser or "@playwright/test" in _needs(packages[place]):
            driven.append(place)
        if place in web or place in driven:
            folders = _tops([posixpath.dirname(test) or "." for test in browser])
            found["e2e"] = Suite("playwright", tuple(folders) or found["e2e"].paths, cwd=place)
        for level, suite in found.items():
            suites[level].append(suite)
    static += [Analyser("tsc", place) for place in _places(names, TYPES)]
    static += [Analyser("eslint", place) for place in _places(names, ESLINT)]
    return Config(static=(*static, Analyser("semgrep"), Analyser("gitleaks")), unit=tuple(suites["unit"]),
                  integration=tuple(suites["integration"]), contract=tuple(suites["contract"]), e2e=tuple(suites["e2e"]),
                  ci_setup=tuple(_setup(root, names, driven, python)))


def _setup(root: Path, names: Sequence[str], driven: Iterable[str], python: Iterable[str]) -> Iterator[str]:
    """The commands for the empty Linux computer of GitHub, as far as lock files show them."""
    for place in _places(names, re.compile("|".join(map(re.escape, SCRIPT_LOCKS))), parts=True):
        yield _in(place, next(command for lock, command in SCRIPT_LOCKS.items() if _prefix(place) + lock in names))
    for place in driven:
        yield _in(place, f"npx {BROWSERS}")
    for place in python:
        here = {posixpath.basename(name) for name in names if (posixpath.dirname(name) or ".") == place}
        files = sorted(filter(REQUIREMENTS.fullmatch, here))
        if "uv.lock" in here:
            files, install, start = ["uv.lock"], "uv sync --locked", "uv run"
        elif "poetry.lock" in here:
            files, install, start = ["poetry.lock"], "uv tool install poetry && poetry install", "poetry run"
        elif files:
            install, start = f"uv venv && uv pip install {' '.join(f'-r {file}' for file in files)} {PACKAGES}", ".venv/bin/python -m"
        else:
            continue
        yield _in(place, install)
        if any(BROWSER.search(_text(root, _prefix(place) + file)) for file in files):
            yield _in(place, f"{start} {BROWSERS}")


def _in(place: str, command: str) -> str:
    return command if place == "." else f"cd {shlex.quote(place)} && {command}"


def _levels(tests: Sequence[str], runner: str, place: str, browser: Sequence[str]) -> dict[str, Suite]:
    """Tests outside of the folder of a level are unit tests. `browser`: files that only Playwright can run."""
    home = "test" if tests and all(test.startswith("test/") for test in tests) else "tests"
    folders = {level: f"{home}/{level}" for level in LEVELS}
    loose = [test for test in tests if not test.startswith(tuple(f"{folder}/" for folder in folders.values()))]
    suites = {level: Suite(runner, (folder,), cwd=place) for level, folder in folders.items()}
    if loose:
        apart = _tops([posixpath.dirname(test) for test in browser])
        alone = [folder for folder in apart if folder and not any(test.startswith(f"{folder}/") for test in loose)]
        mixed = [test for test in browser if not test.startswith(tuple(f"{folder}/" for folder in alone))]
        others = dict.fromkeys([*(folders[level] for level in LEVELS[1:]), *alone, *mixed])
        suites["unit"] = Suite(runner, (home,) if all(test.startswith(f"{home}/") for test in loose) else (), tuple(others), place)
    return suites


def _places(names: Iterable[str], manifest: re.Pattern[str], *, parts: bool = False) -> list[str]:
    """Folders with such a file, at most two levels deep. What lies in one of them belongs to it, unless `parts` are wanted too."""
    folders = {posixpath.dirname(name) for name in names if manifest.fullmatch(posixpath.basename(name))}
    near = [folder or "." for folder in sorted(folders) if folder.count("/") < 2
            and not any(part in SIDE or part.startswith(".") for part in folder.split("/"))]
    return near if parts else _tops(near)


def _tops(folders: Iterable[str]) -> list[str]:
    """Without those that lie in another one."""
    all_folders = sorted({*folders})
    return [folder for folder in all_folders
            if not any(other != folder and (other == "." or folder.startswith(f"{other}/")) for other in all_folders)]


def _tests(names: Iterable[str], place: str, kind: re.Pattern[str]) -> list[str]:
    prefix = _prefix(place)
    return [name.removeprefix(prefix) for name in names if name.startswith(prefix) and kind.fullmatch(posixpath.basename(name))]


def _prefix(place: str) -> str:
    return "" if place == "." else f"{place}/"


def _package(root: Path, place: str) -> dict[str, Any]:
    name = f"{_prefix(place)}package.json"
    try:
        package = json.loads(_text(root, name).removeprefix("\ufeff") or "{}")
    except (ValueError, RecursionError) as error:
        raise NewflowError(f"{name} is not valid JSON: {error}", "repair it, then repeat; nothing was changed") from error
    return package if isinstance(package, dict) else {}


def _needs(package: dict[str, Any]) -> list[str]:
    lists = (package.get(name) for name in ("dependencies", "devDependencies"))
    return [name for found in lists if isinstance(found, dict) for name in found]


def _runner(package: dict[str, Any]) -> str:
    """"" when there is none yet."""
    needs, scripts = _needs(package), package.get("scripts")
    if "vitest" in needs:
        return "vitest"
    if "jest" in needs or "jest" in package or "react-scripts" in needs:
        return "jest"
    return "node" if isinstance(scripts, dict) and any("node --test" in str(script) for script in scripts.values()) else ""


def _text(root: Path, name: str) -> str:
    """A foreign project could lead us to any place with a link, on Windows also to a server that wants to see our password."""
    try:
        return pieces.place(root, name).read_bytes().decode("utf-8", "replace")
    except NewflowError:
        return ""
