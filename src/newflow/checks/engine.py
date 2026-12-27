"""Runs what a change requires, from the fast to the slow, until a step fails.

The main branch says how strict that is, and the change itself only where it is stricter. Whatever speaks against a change is a failure of
a step: `done`, the lock and GitHub explain a red result by the steps alone.
"""

import posixpath
import time
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

from newflow import __version__, config, gitx, proc
from newflow.checks import baseline, changes, contract, lines, mutation, plan, proof, runners, static
from newflow.checks.changes import Change
from newflow.checks.report import ORDER, Report, Request, Step, shorten
from newflow.checks.silenced import silenced
from newflow.checks.trials import some
from newflow.config import Suite
from newflow.errors import NewflowError
from newflow.guard import policy
from newflow.mask import mask

LONG = 20  # lines of one failure
MANY = 10  # lines that one file loses


def run_checks(request: Request, note: Callable[[str], None]) -> Report:
    """`note` is told the name of every step that begins."""
    checks, steps = _Checks(request), list[Step]()
    for name in ORDER if not checks.plan.nothing else ():
        note(name)
        steps.append(checks.step(name))
        if not steps[-1].ok:
            break
    facts = {step.name: step.facts for step in steps}
    interface = {how: facts.get("contract", {}).get(how, []) for how in ("added", "changed", "removed")}
    return Report(ok=all(step.ok for step in steps), change=request.change, tree=request.tree, key=gitx.code_key(checks.root, request.tree),
                  base=request.base, steps=steps, seconds=time.monotonic() - checks.began, interface=interface,
                  tests=facts.get("proof", {}).get("tests", []), test_changes=checks.plan.test_changes, unknown=checks.plan.unknown,
                  kit=__version__, gone=checks.gone())


@dataclass
class _Tests:
    """What the suites of one level did, taken together."""

    step: Step
    is_broken: bool = False  # not all of them ran to their end
    passed: set[str] = field(default_factory=set)  # files with tests that passed
    executed: dict[str, set[int]] = field(default_factory=dict)
    executable: dict[str, set[int]] = field(default_factory=dict)
    in_browser: set[str] = field(default_factory=set)  # files of which a browser may have executed more than anybody knows


class _Checks:
    def __init__(self, request: Request) -> None:
        self.request, self.root, self.began = request, Path(request.root), time.monotonic()
        rules, self.weaker = self._rules()
        if rules.settings is None:
            raise NewflowError(f"NEWFLOW is not installed in {self.root}", "newflow install")
        self.config, self.baseline = config.parse(rules.settings), baseline.load(rules.baseline)
        self.changes = changes.collect(self.root, request.base, request.tree, self.config)
        self.plan = plan.make(self.root, self.changes, request.change)
        self.levels: dict[str, str] = {}  # test -> the level that it counts for

    def _rules(self) -> tuple[policy.Snapshot, list[str]]:
        """Those that count, and what the change makes weaker without a yes of the owner."""
        old, new = policy.snapshot(self.root, self.request.rules), policy.snapshot(self.root, self.request.tree)
        weaker = policy.weakened(old, new)
        if not weaker or (not self.request.rules and policy.approved(self.root, new)):
            return new, []
        return old, [] if self.request.rules else weaker  # `verify --ci` names the rules and tells the owner itself what is weaker

    def left(self) -> float:
        return runners.left(self.began, self.config.limits.minutes * 60.0)

    def gone(self) -> list[str]:
        """Files and longer pieces of code that the change takes out. A green result says nothing about them: no test asks for them."""
        code = {change.path for change in self.changes if change.kind not in ("test", "docs", "comments")}
        found = []
        for diff in gitx.diff(self.root, self.request.base, self.request.tree):
            if diff.path not in code or diff.old_path:
                continue
            if diff.status == "D":
                found.append(f"{diff.path}: the whole file, {diff.removed} lines")
            elif diff.removed >= MANY and diff.removed > 2 * len(diff.added):
                found.append(f"{diff.path}: {diff.removed} lines, {len(diff.added)} came for them")
        return sorted(found)

    def step(self, name: str) -> Step:
        began = time.monotonic()
        step = Step(name, False, {}, [], [], 0.0)
        try:
            if name == "static" or self.left() >= 1:
                step = self._do(name)
        except NewflowError as error:
            step.failures.append(mask(f"{error.message} {error.hint}".strip()))
        if self.left() < 1 and not step.ok:
            # The first of all: the report shows only so many lines, and this one explains why others say that a test did not end.
            step.failures.insert(0, f"The time for all checks together is over: limits.minutes = {self.config.limits.minutes}. {proc.BUSY} "
                                    "Otherwise make the slow tests faster, or put the work aside with `newflow pause` and ask the owner "
                                    "for more minutes.")
        step.ok, step.seconds = not step.failures, time.monotonic() - began
        return step

    def _do(self, name: str) -> Step:
        request, root = self.request, self.root
        if name == "static":
            step = self._static()
        elif name == "contract":
            step = self._contract()
        elif name == "proof":
            step = proof.step(root, request.base, request.tree, request.change, self.changes, self.config, self.baseline,
                              proof=request.proof, timeout=self.left())
        elif name != "mutation":
            found = self._tests(name, coverage=bool(self.plan.code))
            if not found.is_broken:
                self._lines(name, found)
            step = found.step
        elif self.plan.code:
            suites = [suite for level in ("unit", "integration", "contract") for suite in self._suites(level)]
            step = mutation.step(root, request.tree, self.plan.code, suites, self.config.limits, seed=request.seed, seconds=self.left())
        else:
            step = Step(name, True, {}, [], [], 0.0, needed=False)
        step.ok = not step.failures
        return step

    def _static(self) -> Step:
        step = static.run(self.root, self.config, self.baseline, self.request.base,
                          same_packages=all(change.kind != "deps" for change in self.changes))
        trees = self.request.base, self.request.tree
        diffs = gitx.diff(self.root, *trees)
        step.notes += map(mask, silenced(self.root, *trees, diffs, {change.path for change in self.changes if change.language}))
        hidden = {diff.path for diff in diffs if diff.binary}
        step.failures += [f"{change.path}: git shows none of its lines, because it is a link or holds a zero byte, so nobody can tell what "
                          "has changed in it. Make it a real file with text in UTF-8."
                          for change in self.plan.code if change.path in hidden]
        if self.weaker:
            step.failures.append(f"The rules of the checks became weaker: {'; '.join(self.weaker)}. Put them back: only the owner can "
                                 "accept them, with `newflow approve` in a terminal.")
        return step

    # --- tests

    def _suites(self, level: str) -> list[Suite]:
        return [suite for suite in getattr(self.config, level) if runners.has_tests(suite, self.root)]

    def _tests(self, level: str, coverage: bool) -> _Tests:
        """A failure from before the installation holds nobody."""
        found, cases = _Tests(Step(level, True, {}, [], [], 0.0)), list[runners.Case]()
        step = found.step
        for suite in self._suites(level):
            run = runners.run(suite, self.root, coverage=coverage, timeout=max(1.0, self.left()),
                              wanted={change.path for change in self.changes})
            cases += run.cases
            if run.broken and " cannot be loaded:\n" not in run.broken:  # such files are among the cases
                found.is_broken = True
                title = suite.command or " ".join((suite.runner, *suite.paths))
                step.failures.append(shorten(mask(f"`{title}`: {run.broken}"), LONG))
            for total, part in ((found.executed, run.executed), (found.executable, run.executable)):
                for path, numbers in (part or {}).items():
                    total.setdefault(path, set()).update(numbers)
            if suite.runner == "playwright":
                found.in_browser.update(run.executable or {})
        failed = [case for case in cases if case.status == "failed"]
        new = [case for case in failed if not self.baseline.knows(case.id)]
        step.failures += [shorten(mask(f"{case.id}: {case.message}"), LONG) for case in new]
        if known := [case.id for case in failed if case not in new]:
            step.notes.append(f"failed before the installation too, which holds nobody: {some(known)}")
        if twice := sorted({case.id for case in cases if self.levels.setdefault(case.id, level) != level}):
            step.failures.append(f"A test counts for one level only, and these ran for `{self.levels[twice[0]]}` already: "
                                 f"{some(twice, 10)}. Move them into the folder of one level.")
        counts = Counter(case.status for case in cases)
        step.facts = {"passed": counts["passed"], "failed": len(new), "known": len(known), "skipped": counts["skipped"]}
        if self.plan.code and level != "contract" and not (counts["passed"] or step.failures):
            step.failures.append(self._no_test(level, {"skipped": counts["skipped"], "failed before the installation too": len(known)}))
        found.passed = {case.id.partition("::")[0] for case in cases if case.status == "passed"}
        return found

    def _no_test(self, level: str, others: Mapping[str, int]) -> str:
        places = [posixpath.normpath(f"{suite.cwd}/{path}") for suite in getattr(self.config, level) for path in suite.paths or (".",)]
        way = f"Write one in {some(places)}." if places else (
            f"Add [[{level}]] with `runner` and `paths` to {config.FILE}, which needs no approval, and write one.")
        said = ", ".join(f"{number} {what}" for what, number in others.items() if number)
        return f"No {level} test passed{f' ({said})' if said else ''}, and changed code needs one. {way}"

    def _lines(self, level: str, found: _Tests) -> None:
        """Did the tests execute what has changed? Where nobody knows it, one of them has to notice the old version of the file."""
        step, counts, unknown = found.step, dict[str, lines.Reached](), list[Change]()
        named = {posixpath.normpath(file.replace("\\", "/")) for file in self.request.proof} if level != "unit" else set()
        for change in self.plan.code:
            text = gitx.read(self.root, self.request.tree, change.path) or b""
            got = lines.reached(change, text, found.executed, found.executable)
            if not got or (got.unclear and not got.measured):
                unknown.append(change)
            elif not got.measured:
                step.notes.append(f"{change.path}: nobody can measure whether a test uses line {lines.ranges(change.lines)}")
            elif change.path in found.in_browser | named and (got.executed != got.measured if level == "unit" else not got.executed):
                unknown.append(change)
            else:
                counts[change.path] = got
        step.facts["lines"] = {path: [len(got.executed), len(got.measured)] for path, got in counts.items()}
        step.failures += self._idle(level, counts)
        if unknown and step.failures:
            step.notes.append(f"no runner knows the lines of {some([change.path for change in unknown], 10)}: whether a test notices them "
                              "is tried when the rest of this step passes")
        elif unknown:
            request = self.request
            told = proof.alone(self.root, request.base, request.tree, request.change, unknown, self._suites(level), self.baseline,
                               level=level, proof=request.proof, timeout=self.left())
            step.failures += told.failures
            step.notes += told.notes
            step.facts["files"] = told.facts["files"]

    def _idle(self, level: str, counts: dict[str, lines.Reached]) -> list[str]:
        """What is wrong with the changed lines that no test of this level has executed."""
        if level != "unit":
            blind = sorted({suite.runner for suite in self._suites(level)} & {"jest", "vitest"})
            other = (f"{' and '.join(blind)} cannot see into programs that a test starts, such as a server. If one runs this code, use the "
                     "runner `node`, or" if blind else "If a test does that in a program which nobody measures,")
            return [f"{path}: no {level} test executes one of its changed lines {lines.ranges(got.measured)}. Write one that goes through "
                    f"them. {other} name the test that notices the change: `--proof {path}=<test>`."
                    for path, got in counts.items() if not got.executed]
        executed, measured = (sum(len(getattr(got, name)) for got in counts.values()) for name in ("executed", "measured"))
        needed = self.config.limits.unit_lines
        if executed * 100 >= needed * measured:
            return []
        return [f"The unit tests execute {executed} of {measured} changed lines, {needed}% are needed. Not executed:",
                *(f"{path}: lines {lines.ranges(idle)}" for path, got in counts.items() if (idle := got.measured - got.executed))]

    # --- contract

    def _contract(self) -> Step:
        old, new = (contract.snapshot(partial(gitx.read, self.root, tree), gitx.files(self.root, tree))
                    for tree in (self.request.base, self.request.tree))
        difference = contract.compare(old, new)
        found = self._tests("contract", coverage=bool(self.plan.code or difference.changed))
        texts = [(gitx.read(self.root, self.request.tree, path) or b"").decode("utf-8", "replace") for path in sorted(found.passed)]
        judged, step = contract.step(old, new, tests=texts, executed=found.executed), found.step
        step.failures += judged.failures
        if self.request.change == "refactor" and (names := [*difference.added, *difference.changed, *difference.removed]):
            step.failures.append(f"A refactoring leaves the interface as it is, and this one changes {some(names, 10)}. Put it back, or "
                                 "finish the work as fix or feature.")
        step.notes += judged.notes
        step.facts |= judged.facts
        return step
