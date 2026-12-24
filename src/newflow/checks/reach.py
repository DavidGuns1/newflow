"""Which tests of a suite come to a place in the code, and what the suite does without a break there."""

import os
import tempfile
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from newflow import proc
from newflow.checks.copies import Copy
from newflow.checks.mutants import PYTHON, Mutant
from newflow.checks.runners import TestRun, jest, node
from newflow.checks.token_mutants import SCRIPTS
from newflow.config import Suite

SHORTEST, TIMES = 10.0, 5  # the limit of a run: so many seconds, or so many times the same run without a break
READS = {"pytest": PYTHON, "vitest": SCRIPTS, "jest": SCRIPTS, "node": SCRIPTS}  # languages; the other runners start anything


@dataclass(frozen=True)
class Break:
    path: str
    language: str  # as in `mutants.make`
    mutant: Mutant


@dataclass(eq=False)
class Group:
    """A test suite with its run in a copy without a break."""

    suite: Suite
    run: TestRun
    passed: frozenset[str]
    failing: frozenset[str]  # without a break too, so they prove nothing
    seconds: dict[tuple[str, ...], float | None] = field(default_factory=dict)  # of these tests alone; None: alone they do not pass
    loaders: dict[str, list[str]] = field(default_factory=dict)  # file -> files with tests that load it
    asking: threading.Lock = field(default_factory=threading.Lock)

    def executed(self, one: Break) -> set[int] | None:
        """The lines of the file that the tests execute, None when nobody knows."""
        if one.language not in READS.get(self.suite.runner, (one.language,)):
            return set()
        return None if one.path not in (self.run.executable or {}) else (self.run.executed or {}).get(one.path, set())

    def tests(self, one: Break) -> list[str] | None:
        """The tests that come to this place, [] when nobody knows which, None when none does."""
        executed, line = self.executed(one), one.mutant.line
        if executed is None:
            return []
        if not executed or (line not in executed and line in (self.run.executable or {})[one.path]):
            return None
        if self.run.by_line is None:
            return []
        by_line = self.run.by_line.get(one.path, {})
        return sorted((by_line.get(line) or set().union(*by_line.values())) - self.failing) or None  # not every line is known

    def limit(self, only: Sequence[str] = ()) -> float:
        return max(SHORTEST, TIMES * (self.seconds.get(tuple(only)) or self.run.seconds))

    def trouble(self, run: TestRun) -> str:
        """The first thing in this run that is worse than it was without a break."""
        failed = next((case for case in run.cases if case.status == "failed" and case.id not in self.failing), None)
        return f"{failed.id}: {failed.message}" if failed else run.broken

    def related(self, place: Copy, path: str) -> list[str]:
        """The files with tests of vitest or jest that load this file, [] when that is not known. `place`: a copy without a break."""
        with self.asking:
            if path not in self.loaders:
                self.loaders[path] = self._ask(place, path) if self.suite.runner in ("vitest", "jest") else []
            return self.loaders[path]

    def _ask(self, place: Copy, path: str) -> list[str]:
        suite, cwd = self.suite, place.path / self.suite.cwd
        files = {case.id.partition("::")[0] for case in self.run.cases}
        package = node.installed(suite.runner, place.path, cwd)
        if len(files) < 2 or package is None:
            return []
        env = {"CI": "1", **dict(entry.split("=", 1) for entry in suite.env), **place.env}
        with tempfile.TemporaryDirectory(prefix="newflow-", ignore_cleanup_errors=True) as name:
            report, source = Path(name, "report"), os.path.relpath(place.path / path, cwd)
            ask = ["related", "--run", "--reporter=json", source] if suite.runner == "vitest" else ["--json", "--findRelatedTests", source]
            done = proc.run([*node.program(package), *ask, f"--outputFile={report}"], cwd, env=node.environment(place.path, cwd, env),
                            timeout=self.limit())
            found = jest.read(report, place.path, cwd) if report.is_file() and not done.timed_out else []
        return sorted(files & {case.id.partition("::")[0] for case in found})
