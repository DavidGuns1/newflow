"""Tries breaks out in copies of the project and says what it proves when tests fail.

A break counts as noticed only when a test fails that passes without it.
"""

import os
import re
import threading
from collections import Counter
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from time import monotonic
from typing import TypeVar

from newflow.checks.copies import Copy
from newflow.checks.reach import READS, Break, Group
from newflow.checks.runners import TestRun
from newflow.config import Limits, Suite
from newflow.errors import NewflowError
from newflow.mask import mask

WORKERS = 4
WORTH = 20.0  # seconds of work for which one more copy is made
KILLED, SURVIVED, NO_PROGRAM, UNCLEAR, NO_TIME = "killed", "survived", "no program", "unclear", "no time"
UNKNOWN = "the strength of the tests cannot be measured"
_T = TypeVar("_T")
_NO_PROGRAM = re.compile(  # what compilers and loaders say about a text that is no program
    r"SyntaxError|IndentationError|syntax error|parse error|PARSE_ERROR|Transform failed|could not compile|compilation (?:error|fail)"
    r"|\[build failed\]|\berror:? (?:TS|CS)\d|:\d+: (?:fatal )?error:", re.IGNORECASE)


class Trials:
    """The breaks that wait, and what became of the others. Every thread has a copy of the project for itself."""

    def __init__(self, breaks: Sequence[Break], limits: Limits, end: float) -> None:
        self.waiting = list(breaks)[::-1]  # the next one is the last
        self.later: list[Break] = []  # unclear ones: at the end the computer may be less busy
        self.repeated: set[Break] = set()
        self.most = 2 * limits.mutants
        self.quota = min(limits.mutants, len(breaks))
        self.end = end
        self.groups: list[Group] = []
        self.notes: list[str] = []
        self.found: dict[str, list[Break]] = {name: [] for name in (KILLED, SURVIVED, NO_PROGRAM, UNCLEAR, NO_TIME)}
        self.doubts = Counter[str]()  # why some could not be judged
        self.noticed: list[tuple[Copy, Group, str]] = []  # which test failed where
        self.taken = self.unreached = 0
        self.lock = threading.Lock()

    def names(self, one: Break) -> list[str] | None:
        """Some tests that run the line of this break. None: nobody knows them."""
        found = [group.loaders.get(one.path, tests) if (tests := group.tests(one)) == [] else tests for group in self.groups]
        names = sorted({name for tests in found for name in tests or ()})
        return names[:5] if names or [] not in found else None

    # --- without a break ---

    def learn(self, place: Copy, suites: Sequence[Suite]) -> list[str]:
        """Run the suites once. The answer: why nothing can be measured with them."""
        languages = {one.language for one in self.waiting}
        files = some(sorted({one.path for one in self.waiting}))
        troubles = []
        for suite in suites:
            if languages.isdisjoint(READS.get(suite.runner, languages)):
                continue
            try:
                run: TestRun = place.run(suite, coverage=True, timeout=max(1.0, self.end - monotonic()),
                                         wanted={one.path for one in self.waiting})
            except NewflowError as error:
                run = TestRun(False, [], "", 0.0, broken=error.message)
            passed, failing = (frozenset(case.id for case in run.cases if case.status == status) for status in ("passed", "failed"))
            if run.broken or not passed:
                name = suite.command or " ".join([suite.runner, *suite.paths])
                troubles.append(mask(f"{name} does not work in an unchanged copy of the project: {run.broken or 'no test passes'}"))
                continue
            self.groups.append(Group(suite, run, passed, failing))
            if failing:
                self.notes.append(f"without a break these fail too, so they prove nothing here: {some(sorted(failing))}")
        if not self.groups:
            return [f"{UNKNOWN}, no unit, integration or contract tests can be used for {files}", *troubles, *place.missing]
        self.notes += [*troubles, *(place.missing if troubles or any(group.failing for group in self.groups) else [])]
        if all(group.executed(one) == set() for group in self.groups for one in self.waiting):
            return [f"{UNKNOWN}, in a copy of the project the tests execute nothing of {files}. Either no test loads this code, or it is "
                    "loaded from another place: an editable install, a link of a workspace, an old build"]
        return []

    def helpers(self, cost: float = 0.0) -> int:
        """How many copies besides the first one are worth the time to make them. `cost`: seconds for one; they are made one by one."""
        work = 0.0
        for one in self.waiting[-self.quota:]:
            for group in self.groups:
                if (tests := group.tests(one)) is not None:
                    chosen = set(tests)
                    others = sum(case.seconds for case in group.run.cases if chosen and case.id not in chosen)
                    work += max(1.0, group.run.seconds - others)
        best = max(1, int((work / cost) ** 0.5)) if cost else WORKERS  # where the time for the copies and for the work is least
        return min(WORKERS, os.cpu_count() or 1, self.quota, 1 + int(work / WORTH), best) - 1

    def _rehearse(self, place: Copy) -> str:
        """What goes wrong with all the tests that the breaks need."""
        for group in self.groups:
            needed = [tests for one in self.waiting[-self.quota:] if (tests := group.tests(one)) is not None]
            only = [] if [] in needed else sorted(set().union(*needed))
            if needed and (trouble := group.trouble(self._calmly(place, group, only))):
                return trouble
        return ""

    def _check(self, place: Copy) -> str:
        """Do the tests that noticed something pass again? What a break leaves behind would fail them for each of the later ones."""
        trouble = ""
        for group in self.groups:
            only = sorted({test for where, which, test in self.noticed if where is place and which is group})
            for tests in (only, []) if only else ():  # some pass only together with the others
                trouble = group.trouble(self._calmly(place, group, tests))
                if not trouble:
                    break
            if trouble:
                break
        return trouble

    # --- with one ---

    def run(self, places: Sequence[Copy]) -> list[str]:
        """Try the breaks. The answer: why the result cannot be trusted."""
        if len(places) > 1 and (trouble := next(filter(None, _at_once(self._rehearse, places)), "")):
            self.notes.append(mask(f"the tests fail when copies run them side by side, so the breaks were tried one by one: {trouble}"))
            places = places[:1]
        _at_once(self._work, places)
        self.unreached = len(self.found[NO_TIME]) + len(self.later) + min(self.quota - self.taken, len(self.waiting))
        if trouble := next(filter(None, _at_once(self._check, places)), ""):
            return [mask(f"{UNKNOWN}, because a break left something behind that fails the tests also without it: {trouble}")]
        return []

    def _work(self, place: Copy) -> None:
        while one := self._next():
            try:
                verdict, doubt = self._judge(place, one)
            except BaseException:
                self.end = 0.0  # the other threads stop as well
                raise
            with self.lock:
                if verdict == UNCLEAR and one not in self.repeated:
                    self.later.append(one)
                    continue
                self.found[verdict].append(one)
                self.doubts.update([doubt] if verdict == UNCLEAR else [])
                self.quota += verdict == NO_PROGRAM and self.quota < self.most

    def _next(self) -> Break | None:
        with self.lock:
            if monotonic() >= self.end:
                return None
            if self.waiting and self.taken < self.quota:
                self.taken += 1
                return self.waiting.pop()
            if not self.later:
                return None
            self.repeated.add(self.later[-1])
            return self.later.pop()

    def _judge(self, place: Copy, one: Break) -> tuple[str, str]:
        """What became of the break, and the reason when that is not clear."""
        doubt = ""
        for group in self.groups:
            only = self._tests(place, group, one)
            if only is None:
                continue
            verdict, why = self._try(place, group, only, one)
            if verdict not in (SURVIVED, UNCLEAR):
                return verdict, ""
            doubt = doubt or why
        return (UNCLEAR, doubt) if doubt else (SURVIVED, "")

    def _tests(self, place: Copy, group: Group, one: Break) -> list[str] | None:
        """What to run for a break: names that also pass without the other tests, or [] for the whole suite."""
        only = group.tests(one)
        if only == []:
            only = group.related(place, one.path)
        if not only or (not group.failing and group.passed <= set(only)):
            return only and []
        if tuple(only) not in group.seconds:
            run = self._calmly(place, group, only)
            group.seconds[tuple(only)] = None if group.trouble(run) else run.seconds
        return only if group.seconds[tuple(only)] is not None else []

    def _try(self, place: Copy, group: Group, only: list[str], one: Break) -> tuple[str, str]:
        limit, left = group.limit(only), self.end - monotonic()
        original = (place.path / one.path).read_bytes()
        place.put(one.path, one.mutant.text.encode())
        try:
            run = self._run(place, group, only, min(limit, left))
        finally:
            place.put(one.path, original)
        failed = [case for case in run.cases if case.status == "failed" and case.id not in group.failing]
        if run.seconds < min(limit, left):
            if not failed and not run.broken:
                return self._try(place, group, [], one) if only and not run.cases else (SURVIVED, "")  # it may change the names of tests
            said = "\n".join([run.broken, run.output, *(case.message for case in failed)])
            if all("::" not in case.id for case in failed) and _NO_PROGRAM.search(said) and not _NO_PROGRAM.search(group.run.output):
                return NO_PROGRAM, ""
            if failed:
                with self.lock:
                    self.noticed.append((place, group, failed[0].id))
                return KILLED, ""
        elif left < limit:
            return NO_TIME, ""
        again = self._run(place, group, only, limit)  # was it the break that stopped the tests, or the computer?
        if not group.trouble(again) and again.seconds < limit / 2:
            return KILLED, ""
        return UNCLEAR, group.trouble(again) or "the computer is too busy, without it the tests take almost as long"

    def _calmly(self, place: Copy, group: Group, only: Sequence[str]) -> TestRun:
        """Without a break there is no reason for haste: a computer that freezes for a moment must not look like failed tests."""
        return self._run(place, group, only, min(3 * group.limit(), max(group.limit(), self.end - monotonic())))

    def _run(self, place: Copy, group: Group, only: Sequence[str], timeout: float) -> TestRun:
        try:
            run: TestRun = place.run(group.suite, only=only, stop_first=not group.failing, timeout=timeout)
        except NewflowError as error:  # for example a report that cannot be read
            run = TestRun(False, [], "", 0.0, broken=error.message)
        return run


def some(names: Sequence[str], count: int = 3) -> str:
    return ", ".join(names[:count]) + (f" and {len(names) - count} more" if len(names) > count else "")


def _at_once(function: Callable[[Copy], _T], places: Sequence[Copy]) -> list[_T]:
    with ThreadPoolExecutor(len(places)) as pool:
        return list(pool.map(function, places))
