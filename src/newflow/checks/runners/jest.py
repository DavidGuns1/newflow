"""Tests of a project with jest, and the reader of its report, whose format vitest has taken over."""

import json
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

from newflow import proc
from newflow.checks.runners import Case, TestRun, istanbul, merge, node, tail
from newflow.config import Suite

STATUS = {"passed": "passed", "failed": "failed"}  # everything else did not run: skipped, pending, todo, disabled


def run(suite: Suite, where: Path, *, coverage: bool, only: Sequence[str], stop_first: bool, timeout: float,
        env: Mapping[str, str]) -> TestRun:
    cwd = where / suite.cwd
    package = node.installed("jest", where, cwd)
    if not package:
        return node.missing(["jest"], suite, where)
    with tempfile.TemporaryDirectory(prefix="newflow-", ignore_cleanup_errors=True) as name:
        folder = Path(name)
        reporter = shutil.copy(node.DATA / "running.cjs", folder)
        # The expression comes first: an option like `--reporters` takes every word after it. When it begins like a path, jest compares it
        # with real paths. ci: a snapshot that does not exist is a failure and not a new file in the project.
        command = [*node.program(package), node.file_pattern(suite, only, node.escape(cwd.resolve().as_posix())), "--ci",
                   "--passWithNoTests", "--json", f"--outputFile={folder / 'report'}", "--reporters=default", f"--reporters={reporter}"]
        if stop_first:
            command.append("--bail=1")
        if titles := node.title_pattern(only, "^"):
            command.append(f"--testNamePattern={titles}")
        if coverage:  # thresholds are for all tests together, this may be a part of them
            command += ["--coverage", "--coverageReporters=json", f"--coverageDirectory={folder / 'coverage'}", "--coverageThreshold={}"]
        done = proc.run(command, cwd, env=node.environment(where, cwd, {"CI": "1", **env}), timeout=timeout)
        return finish("jest", suite, where, only, stop_first, folder, done, timeout, coverage)


def finish(title: str, suite: Suite, where: Path, only: Sequence[str], stop_first: bool, folder: Path, done: proc.Result,
           timeout: float, coverage: bool) -> TestRun:
    cwd = where / suite.cwd
    report, lines = folder / "report", folder / "coverage" / "coverage-final.json"
    cases = read(report, where, cwd) if report.is_file() else []
    result = node.summary(title, suite, where, only, stop_first, cases, folder / "log", done, timeout)
    if coverage and lines.is_file() and not done.timed_out:
        result.executed, result.executable = istanbul.read(lines, where, cwd)
    elif coverage and result.ok:
        result.ok, result.broken = False, f"{title} did not write which lines it executed:\n{tail(done.out)}"
    return result


def read(report: Path, where: Path, cwd: Path) -> list[Case]:
    cases: dict[str, Case] = {}
    for file in json.loads(report.read_text(encoding="utf-8"))["testResults"]:
        found = [Case(node.case_id([file["name"], *test["ancestorTitles"], test["title"]], where, cwd),
                      STATUS.get(test["status"], "skipped"), (test.get("duration") or 0) / 1000,
                      node.message("\n".join(test.get("failureMessages") or []), where, cwd))
                 for test in file["assertionResults"]]
        if file["status"] == "failed" and not any(case.status == "failed" for case in found):  # it fails outside of a test
            found.append(Case(node.case_id([file["name"]], where, cwd), "failed", 0.0, node.message(file["message"], where, cwd)))
        for case in found:
            cases[case.id] = merge(cases.get(case.id), case)
    return list(cases.values())
