"""Test suites of any project: which tests ran, which failed, which source lines they executed.

Every runner is a module of this package with the same `run`, started through the one below.
"""

import os
import re
import time
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from importlib import import_module
from pathlib import Path

from newflow import paths, proc
from newflow.config import CHOICES, Suite
from newflow.errors import NewflowError
from newflow.mask import COLOUR, end

STATUS = ("passed", "skipped", "failed")  # the worst one last
READS = {"pytest": re.compile(r"\.py$"),  # which files can be tests of a runner; `command` may read anything
         **dict.fromkeys(("vitest", "jest", "node", "playwright"), re.compile(r"\.[cm]?[jt]sx?$"))}


@dataclass(frozen=True)
class Case:
    id: str  # file::class::name with the file as a path inside the project; only the file when it cannot be loaded
    status: str  # passed | failed | skipped
    seconds: float
    message: str


@dataclass
class TestRun:
    __test__ = False  # pytest takes every class with such a name for a test

    ok: bool  # the program ended well, there were tests, none failed
    cases: list[Case]
    output: str
    seconds: float
    executed: dict[str, set[int]] | None = None  # path in the project -> lines; None: not asked for, or this runner cannot tell
    executable: dict[str, set[int]] | None = None
    by_line: dict[str, dict[int, set[str]]] | None = None  # the tests that depend on a line; all of them for one that an import executes
    broken: str = ""  # why nothing was tested, or why the end is not to be trusted. A file that cannot be loaded is a failed case too


def run(suite: Suite, where: Path, *, coverage: bool, only: Sequence[str] = (), stop_first: bool = False,
        timeout: float, env: Mapping[str, str] = {}, wanted: Collection[str] | None = None) -> TestRun:
    """Run one suite of the project in `where`. `timeout` includes the commands in `before`; `env` wins over the one of the suite.

    `wanted`: whoever needs the lines of these files only says so. Files that no test touches are then left out where that costs time.
    """
    if suite.runner not in CHOICES["runner"]:
        raise NewflowError(f"unknown test runner: {suite.runner}", f"one of {', '.join(CHOICES['runner'])}")
    began = time.monotonic()
    env = {**dict(map(_variable, suite.env)), **env}
    for command in suite.before:
        done = proc.run(command, where / suite.cwd, env=env, timeout=left(began, timeout))
        if done.code:
            return TestRun(False, [], done.out, done.seconds, broken=f"`{command}` has to work before the tests, but it "
                           f"{ended(done, timeout)}:\n{tail(done.out)}")
    runner = import_module(f"{__name__}.{suite.runner}")
    more = {"wanted": wanted} if suite.runner == "pytest" else {}
    found: TestRun = runner.run(suite, where, coverage=coverage, only=only, stop_first=stop_first, timeout=left(began, timeout), env=env,
                                **more)
    return replace(found, seconds=time.monotonic() - began, output=COLOUR.sub("", found.output),
                   cases=[replace(case, message=COLOUR.sub("", case.message)) for case in found.cases])


def has_tests(suite: Suite, where: Path) -> bool:
    """Else they are still to be written: the installer names a folder for every level, and in a project of two languages for both."""
    places, kind = [where / suite.cwd / path for path in suite.paths], READS.get(suite.runner)
    if not places or kind is None:
        return not places or any(place.exists() for place in places)
    return any(place.is_file() or any(kind.search(name) for _, _, names in os.walk(place) for name in names) for place in places)


def _variable(entry: str) -> tuple[str, str]:
    name, sign, value = entry.partition("=")
    if not sign:
        raise NewflowError(f"env of a test suite: {entry!r}", "write NAME=value")
    return name, value


# --- for the runners -------------------------------------------------------------------------------------------------


def left(began: float, timeout: float) -> float:
    return max(0.0, began + timeout - time.monotonic())


def ended(done: proc.Result, timeout: float) -> str:
    return f"did not end within {timeout:.0f} s" if done.timed_out else f"ended with code {done.code}"


def tail(text: str, lines: int = 20) -> str:
    """The last lines of what a program said, without secrets: for an explanation."""
    return "\n".join(end(text, 20_000).splitlines()[-lines:])


def merge(old: Case | None, new: Case) -> Case:
    """Two results of one test: the worse one counts, the times add up."""
    if old is None:
        return new
    worse = new if STATUS.index(new.status) > STATUS.index(old.status) else old
    return replace(worse, seconds=old.seconds + new.seconds)


def repo_path(where: Path, cwd: Path, name: str) -> str | None:
    """A file named by a report that was written in `cwd`, as a path inside the project. None: it lies elsewhere."""
    name = name.replace("\\", "/")
    if name.startswith("//") and not where.as_posix().startswith("//"):
        return None  # a folder of another computer: to look at it is to log in there
    return paths.rel(where, cwd / name)
