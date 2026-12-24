"""Do the tests notice this change? In a copy of the project the old code comes back for the time of a run, and the new tests stay.

A test that fails then proves something only if it passes with the new code in the same copy: some tests do not suit a copy at all. And a
suite to which even broken files make no difference runs other code than that of the copy, for example the one of the original.
"""

import posixpath
import time
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from newflow import gitx
from newflow.checks import copies, runners
from newflow.checks.baseline import Baseline
from newflow.checks.changes import Change
from newflow.checks.report import Step
from newflow.checks.runners import TestRun
from newflow.config import Config, Suite
from newflow.errors import NewflowError

LEVELS = ("unit", "integration", "contract", "e2e")
ALONE = ("style", "markup", "settings", "migration")  # no runner tells which of their lines were used
STAY = ("test", "deps", "service", "docs", "comments")  # the tests with what they need to run, and what makes no difference
BROKEN = b"<<<<<<< broken by newflow (((\n"  # an error in every language
MANY = 50  # tests; the names of more may not fit into a command
Files = Mapping[str, bytes | None]


def step(root: Path, base: str, tree: str, change_type: str, changes: Sequence[Change], config: Config, baseline: Baseline, *,
         proof: Mapping[str, str], timeout: float) -> Step:
    """With the old code a test has to fail (fix, feature), or all of them have to pass (refactor). Besides, every file of styles, markup,
    settings and migrations needs a test that notices this file alone."""
    suites = [suite for level in LEVELS for suite in getattr(config, level)]
    return _Bench(root, base, tree, change_type == "refactor", changes, suites, baseline, proof, timeout).check(
        [change for change in changes if change.kind in ALONE])


def alone(root: Path, base: str, tree: str, change_type: str, files: Sequence[Change], suites: Sequence[Suite], baseline: Baseline, *,
          proof: Mapping[str, str], timeout: float) -> Step:
    """For code whose executed lines no runner can tell: a test of these suites, those of one level, has to notice every file alone."""
    return _Bench(root, base, tree, change_type == "refactor", [], suites, baseline, proof, timeout).check(files)


@dataclass
class _Bench:
    """A copy with the new code, in which files change for the time of one run."""

    root: Path
    base: str
    tree: str
    refactor: bool
    changes: Sequence[Change]
    suites: Sequence[Suite]
    baseline: Baseline
    proof: Mapping[str, str]
    timeout: float
    began: float = field(default_factory=time.monotonic)
    result: Step = field(default_factory=lambda: Step("proof", False, {"tests": [], "files": {}}, [], [], 0.0))
    copy: copies.Copy = field(init=False)
    passed: dict[str, list[str]] = field(default_factory=dict)  # with the new code: test or file -> tests
    asked: set[str] = field(default_factory=set)
    unfit: dict[str, str] = field(default_factory=dict)  # test that fails with the new code too -> message
    forgiven: set[str] = field(default_factory=set)
    silent: dict[str, str] = field(default_factory=dict)  # suite that did not run -> why

    def check(self, files: Sequence[Change]) -> Step:
        result, code = self.result, [change.path for change in self.changes if change.kind == "code"]
        result.needed = bool(code or files)
        if result.needed:
            notes: list[str] = []
            try:
                with copies.copy(self.root, self.tree) as self.copy:
                    notes = self.copy.notes
                    self.suites = [suite for suite in self.suites if not suite.paths or any(
                        (self.copy.path / suite.cwd / path).exists() for path in suite.paths)]  # some are still to be written
                    if self.refactor:
                        self._makes_no_difference(code)
                    elif code:
                        self._makes_a_difference(code)
                    for change in files:
                        self._is_noticed(change)
            except NewflowError as error:
                result.failures.append(f"{error.message} {error.hint}".strip())
            if self.refactor or result.failures:
                (result.failures or result.notes).extend(self._not_measured())
            result.notes += notes
        result.ok, result.seconds = not result.failures, time.monotonic() - self.began
        return result

    def _makes_a_difference(self, code: Sequence[str]) -> None:
        old, runs = self._old_code(), []
        for suite, names in self._order(self.proof.values()):
            run, tests = self._compare(suite, old, names)
            if tests:
                self.result.facts["tests"] = tests
                return
            if not names:
                runs.append((suite, run))
        weak = any(self._notices_broken(code, suite, run) for suite, run in runs)
        self.result.failures.append("No test fails when the old code comes back, so nothing proves this change. Write a test that fails "
                                    f"without it. Changed: {_some(code)}" if weak else _unmeasured(code))

    def _makes_no_difference(self, code: Sequence[str]) -> None:
        old, measured, unmoved = self._old_code(), not code, {}
        for suite in self.suites:
            run, tests = self._compare(suite, old)
            messages = {case.id: case.message for case in run.cases}
            for test in tests[:10]:
                message = messages.get(test) or messages.get(test.partition("::")[0], "")
                self.result.failures.append(f"{test} passes with the new code and fails with the old one, so this is no refactoring. If "
                                            f"the new behaviour is wanted, finish it as fix or feature. With the old code: "
                                            f"{runners.tail(message, 5)}")
            if run.broken and not _failed(run) and not self._run(suite).broken:
                self.result.failures.append(f"`{_title(suite)}` does not run with the old code, but it does with the new one.")
                measured = True
            elif tests or not code or self._notices_broken(code, suite, run):
                measured = True
            elif run.cases:
                unmoved[_title(suite)] = "broken text in the changed files makes no difference to it"
        if measured:
            self.silent |= unmoved
        else:
            self.result.failures.append(_unmeasured(code))

    def _is_noticed(self, change: Change) -> None:
        now = self._now(change.path) or b""
        versions = _without_some(now, change.lines) if self.refactor else [self._old(change.old_path or change.path, now)]
        for suite, names in self._order(test for file, test in self.proof.items() if _clean(file) == change.path):
            for data in versions:
                if tests := self._compare(suite, {change.path: data}, names)[1]:
                    self.result.facts["files"][change.path] = tests[0]
                    return
        when = "some of its changed lines are missing" if self.refactor else "this file alone is as before"
        self.result.failures.append(f"{change.path}: no test fails when {when}. Write one that notices the change; "
                                    f"`--proof {change.path}=<test>` makes it run first.")

    def _order(self, named: Iterable[str]) -> Iterator[tuple[Suite, list[str]]]:
        """First the tests that were named, then all, level after level."""
        tests = [*map(_clean, named)]
        yield from ((suite, names) for suite in self.suites if (names := [test for test in tests if _may_hold(suite, test)]))
        yield from ((suite, []) for suite in self.suites)

    # --- runs

    def _compare(self, suite: Suite, files: Files, only: Sequence[str] = ()) -> tuple[TestRun, list[str]]:
        """A run with other files, and the tests that fail only because of them. A test file that did not load stands for its tests."""
        run = self._run_with(files, suite, only)
        failed = _failed(run)
        if run.broken and not failed and not only:
            self.silent[_title(suite)] = run.broken
        if unknown := [test for test in failed if test not in self.asked]:
            self.asked.update(unknown)
            for case in self._run(suite, unknown if len(unknown) <= MANY else ()).cases:
                for name in {case.id, case.id.partition("::")[0]} if case.status == "passed" else ():
                    self.passed.setdefault(name, []).append(case.id)
        never = {test: message for test, message in failed.items() if test not in self.passed}
        self.forgiven |= {test for test in never if self.baseline.knows(test)}
        self.unfit |= {test: message for test, message in never.items() if test not in self.forgiven}
        new = {change.path for change in self.changes if change.kind == "test"}
        tests = dict.fromkeys(test for name in failed for test in self.passed.get(name, []))
        return run, sorted(tests, key=lambda test: test.partition("::")[0] not in new)  # those of this change first

    def _notices_broken(self, code: Sequence[str], suite: Suite, before: TestRun) -> bool:
        run = self._run_with(dict.fromkeys(code, BROKEN), suite, stop_first=before.ok)
        return not _failed(run).keys() <= _failed(before).keys() or bool(run.broken and not before.broken)

    def _run_with(self, files: Files, suite: Suite, only: Sequence[str] = (), stop_first: bool = False) -> TestRun:
        """In half of the time: code that hangs must leave enough for the run that shows that the new one does not."""
        now = {name: self._now(name) for name in files}
        try:
            self.copy.change(files)
            return self._run(suite, only, stop_first, share=0.5)
        finally:
            self.copy.change(now)

    def _run(self, suite: Suite, only: Sequence[str] = (), stop_first: bool = False, share: float = 1) -> TestRun:
        left = runners.left(self.began, self.timeout) * share
        if left < 1:
            raise NewflowError(f"The time limit ended before the proof did, {self.timeout:.0f} s were left for it.",
                               "Name the tests that notice the change, then they run first: --proof <file>=<test>")
        return self.copy.run(suite, only=only, stop_first=stop_first, timeout=left)

    def _not_measured(self) -> list[str]:
        """What else has to be known about a failure, or about a refactoring of which a part was not looked at."""
        lines = [f"`{title}` measured nothing in the copy of the project: {why}" for title, why in self.silent.items()]
        if self.unfit:
            test, message = next(iter(self.unfit.items()))
            lines.append(f"In a copy of the project these tests fail with the new code too, so they prove nothing: {_some(self.unfit)}. "
                         f"{test}: {runners.tail(message, 5)}")
        if lines:
            lines += [f"The copy is without: {line}" for line in self.copy.missing]
        if self.forgiven and not self.refactor:
            lines.append(f"Failures that are listed in .newflow/baseline.json prove nothing: {_some(sorted(self.forgiven))}")
        return lines

    # --- files

    def _old_code(self) -> dict[str, bytes | None]:
        """All that differs from the base, as it was there. Both trees tell it: `changes` does not name a file that was only renamed."""
        before, after = gitx.files(self.root, self.base), gitx.files(self.root, self.tree)
        kinds = {change.old_path: change.kind for change in self.changes if change.old_path}
        for change in sorted(self.changes, key=lambda change: change.status != "D"):  # of two records with one path the new file decides
            kinds[change.path] = change.kind
        names = [name for name in before.keys() | after.keys() if before.get(name) != after.get(name) and kinds.get(name) not in STAY]
        return {name: old for name in names if (old := self._old(name, self._now(name))) != self._now(name)}

    def _old(self, name: str, now: bytes | None) -> bytes | None:
        """With the line ends that git gives to this file on this computer."""
        data = gitx.read(self.root, self.base, name)
        if data and now and b"\r\n" in now and b"\r\n" not in data and b"\0" not in data:
            return data.replace(b"\n", b"\r\n")
        return data

    def _now(self, name: str) -> bytes | None:
        place = self.copy.path / name
        return place.read_bytes() if place.is_file() else None


def _failed(run: TestRun) -> dict[str, str]:
    return {case.id: case.message for case in run.cases if case.status == "failed"}


def _title(suite: Suite) -> str:
    return suite.command or " ".join((suite.runner, *suite.paths))


def _clean(name: str) -> str:
    """A file or a test as the runners write it."""
    file, mark, rest = name.partition("::")
    return posixpath.normpath(file.replace("\\", "/")) + mark + rest


def _may_hold(suite: Suite, test: str) -> bool:
    places = [_clean(f"{suite.cwd}/{path}") for path in suite.paths]
    return not places or any(place == "." or f"{test.partition('::')[0]}/".startswith(f"{place}/") for place in places)


def _without_some(data: bytes, lines: Iterable[int]) -> list[bytes]:
    """Up to three broken versions of a file, each without another part of its changed lines; empty when it has none."""
    rows = data.split(b"\n")
    changed = sorted(line for line in lines if line <= len(rows))
    parts = [changed[start::3] for start in range(min(3, len(changed)))]
    return [b"\n".join(row for number, row in enumerate(rows, 1) if number not in part) for part in parts] or [b""]


def _some(names: Iterable[str]) -> str:
    names = [*names]
    return ", ".join(names[:10]) + (f" and {len(names) - 10} more" if len(names) > 10 else "")


def _unmeasured(code: Sequence[str]) -> str:
    return ("This cannot be measured: broken text in the changed files makes no difference to any test. Either no test uses them, or the "
            f"tests run other code than that of the project folder, for example an installed copy of it. Changed: {_some(code)}")
