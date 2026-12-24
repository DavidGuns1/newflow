"""End-to-end tests of a project with Playwright."""

import json
import shutil
import tempfile
import time
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from newflow import proc
from newflow.checks.runners import Case, TestRun, left, merge, node, repo_path, v8
from newflow.config import Suite

STATUS = {"expected": "passed", "flaky": "passed", "unexpected": "failed", "skipped": "skipped"}


def run(suite: Suite, where: Path, *, coverage: bool, only: Sequence[str], stop_first: bool, timeout: float,
        env: Mapping[str, str]) -> TestRun:
    """Lines are known for what Node ran: the server, command-line programs, code that a test imports. Not for the code in a browser."""
    began = time.monotonic()
    cwd = where / suite.cwd
    package = node.installed("@playwright/test", where, cwd) or node.installed("playwright", where, cwd)
    if not package:
        return node.missing(["@playwright/test"], suite, where)
    with tempfile.TemporaryDirectory(prefix="newflow-", ignore_cleanup_errors=True) as name:
        folder = Path(name)
        reporter = shutil.copy(node.DATA / "running.cjs", folder)
        command = [*node.program(package), "test", "--pass-with-no-tests", f"--reporter=list,json,{reporter}",
                   f"--output={folder / 'results'}"]
        if stop_first:
            command.append("--max-failures=1")
        if titles := node.title_pattern(only):
            command.append(f"--grep={titles}")
        names = "|".join(sorted({node.escape(cwd.name), node.escape(cwd.resolve().name)}))  # they differ for a link
        command.append(node.file_pattern(suite, only, rf"[\\/](?:{names})", r"[\\/]"))
        report = str(folder / "report")
        # CI: the usual settings do not take a server that is already running then, it would hide which code is tested
        env = node.environment(where, cwd, {"CI": "1", **env})
        settings = {"PLAYWRIGHT_JSON_OUTPUT_FILE": report, "PLAYWRIGHT_JSON_OUTPUT_NAME": report}
        done = proc.run(command, cwd, env={**(v8.measured(folder, env) if coverage else env), **settings}, timeout=timeout)
        cases, problems = read(Path(report), where, cwd) if Path(report).is_file() else ([], [])
        result = node.summary("Playwright", suite, where, only, stop_first, cases, folder / "log", done, timeout)
        outside(result, cases, problems)
        if coverage and not result.broken and not done.timed_out:
            v8.add_lines(result, folder, where, env, left(began, timeout))
    return result


def outside(result: TestRun, cases: Sequence[Case], problems: Sequence[str]) -> None:
    """Errors in a setup, a teardown or the server count for every test, although they are not in a file of the tests."""
    problems = [*problems, *(case.message for case in cases if "::" not in case.id and case not in result.cases)]
    if problems and not result.broken:
        result.ok, result.broken = False, "\n".join(problems)


def read(report: Path, where: Path, cwd: Path) -> tuple[list[Case], list[str]]:
    """The tests, and what went wrong outside of them. One test in several browsers is one case, the worst result counts."""
    found = json.loads(report.read_text(encoding="utf-8"))
    cases: dict[str, Case] = {}
    problems = []
    for names, test in _tests(found["suites"], Path(found["config"]["rootDir"])):
        if test["results"]:  # else it did not run, because another one had failed
            name = node.case_id(names, where, cwd)
            status = STATUS[test["status"]]
            last = test["results"][-1]
            text = _message(last.get("error") or {}, where, cwd) if status == "failed" else ""
            cases[name] = merge(cases.get(name), Case(name, status, sum(result["duration"] for result in test["results"]) / 1000, text))
    for error in found["errors"]:
        place = (error.get("location") or {}).get("file")
        if place and (file := repo_path(where, cwd, place)):
            cases[file] = Case(file, "failed", 0.0, _message(error, where, cwd))
        else:
            problems.append(_message(error, where, cwd))
    return list(cases.values()), problems


def _tests(suites: list[dict[str, Any]], root: Path, groups: tuple[str, ...] = ()) -> Iterator[tuple[list[str], dict[str, Any]]]:
    for suite in suites:
        for spec in suite.get("specs", []):
            for test in spec["tests"]:
                yield [str(root / spec["file"]), *groups, spec["title"]], test
        for inner in suite.get("suites", []):
            yield from _tests([inner], root, (*groups, inner["title"]))


def _message(error: Mapping[str, Any], where: Path, cwd: Path) -> str:
    text = node.message(error.get("message") or error.get("value") or "", where, cwd)
    place = error.get("location") or {}
    name = place.get("file") and repo_path(where, cwd, place["file"])
    return f"{name}:{place['line']}: {text}" if name else text
