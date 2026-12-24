"""Any command as a test suite."""

from collections.abc import Mapping, Sequence
from pathlib import Path

from newflow import proc
from newflow.checks.runners import Case, TestRun, ended, junit, lcov, merge, tail
from newflow.config import Suite
from newflow.errors import NewflowError


def run(suite: Suite, where: Path, *, coverage: bool, only: Sequence[str], stop_first: bool, timeout: float,
        env: Mapping[str, str]) -> TestRun:
    """The exit code decides, and so does a failure in the JUnit report. An unknown program cannot be told `only` or `stop_first`: all run.

    `junit` and `lcov` of the suite may be patterns, because some programs write one file per class.
    """
    if not suite.command:
        raise NewflowError('a test suite with runner = "command" has no command', 'add command = "..."')
    cwd = where / suite.cwd
    old = {**_files(cwd, suite.junit), **_files(cwd, suite.lcov)}
    done = proc.run(suite.command, cwd, env=env, timeout=timeout)

    def written(pattern: str) -> list[Path]:
        return [file for file, stamp in _files(cwd, pattern).items() if old.get(file) != stamp]  # not one of an earlier run

    title = suite.command if cwd == where else f"{suite.cwd}: {suite.command}"
    how = f"`{suite.command}` {ended(done, timeout)}"
    reports = [] if done.timed_out else written(suite.junit)
    result = TestRun(False, [], done.out, done.seconds)
    cases: dict[str, Case] = {}
    for file in reports:
        try:
            for case in junit.read(file, where, cwd):
                cases[case.id] = merge(cases.get(case.id), case)
        except NewflowError as error:
            result.broken = error.message
    if not reports and (done.code or not suite.junit):
        cases[title] = Case(title, "failed" if done.code else "passed", done.seconds, f"{how}:\n{tail(done.out)}" if done.code else "")
    failed = any(case.status == "failed" for case in cases.values())

    if not done.code and suite.junit and not reports:
        result.broken = f"{how}, but did not write {suite.junit}"
    elif done.code and not failed:
        result.broken = result.broken or f"{how}, although no test failed:\n{tail(done.out)}"
    if coverage and suite.lcov and not done.timed_out:
        result.executed, result.executable = {}, {}
        lines = written(suite.lcov)
        for file in lines:
            for total, found in zip((result.executed, result.executable), lcov.read(file, where, cwd), strict=True):
                for name, numbers in found.items():
                    total.setdefault(name, set()).update(numbers)
        if not lines:
            result.executed = result.executable = None
            if not done.code:
                result.broken = result.broken or f"{how}, but did not write {suite.lcov}"
    result.cases = list(cases.values())
    result.ok = not (done.code or failed or result.broken) and bool(cases)
    return result


def _files(cwd: Path, pattern: str) -> dict[Path, tuple[int, int]]:
    found = {file: file.stat() for file in sorted(cwd.glob(pattern))} if pattern else {}
    return {file: (stat.st_mtime_ns, stat.st_size) for file, stat in found.items()}
