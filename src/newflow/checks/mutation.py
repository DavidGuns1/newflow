"""Do the tests notice small deliberate breaks in the changed lines? What could not be tried or judged is said and never counted."""

import os
import posixpath
import random
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from time import monotonic
from typing import Any

from newflow import gitx
from newflow.checks import copies, mutants
from newflow.checks.changes import Change
from newflow.checks.copies import Copy
from newflow.checks.mutants import Mutant
from newflow.checks.reach import Break
from newflow.checks.report import Step
from newflow.checks.token_mutants import LANGUAGES
from newflow.checks.trials import KILLED, NO_PROGRAM, SURVIVED, UNKNOWN, Trials, some
from newflow.config import Limits, Suite
from newflow.mask import mask

TRIED = 0.9  # after this part of the time no break begins: the tests have to run once more without one
SHOWN = 10


def step(root: Path, tree: str, changes: Sequence[Change], suites: Sequence[Suite], limits: Limits, *, seed: int = 0,
         seconds: float = 600.0) -> Step:
    """`changes`: those with code. `suites`: the fast ones, without e2e. `seconds`: how long this step may take."""
    began = monotonic()
    notes: list[str] = []
    failures: list[str] = []
    breaks = _possible(root, tree, changes, seed, notes)
    trials = Trials(breaks, limits, began + TRIED * seconds)
    if not breaks:
        notes.append("there is nothing to break in the changed lines")
    elif limits.mutants < 1:
        notes.append(f"no break was tried, the settings say mutants = {limits.mutants}")
    else:
        made: list[Copy] = []
        started = monotonic()
        with _copies(root, tree, 1, made) as [first]:
            cost = monotonic() - started
            failures = trials.learn(first, suites)
            if not failures:
                with _copies(root, tree, trials.helpers(cost), made) as others:
                    failures = trials.run([first, *others])
        notes += dict.fromkeys(note for one in made for note in one.notes)

    survived = sorted(trials.found[SURVIVED], key=lambda one: (one.path, one.mutant.line, one.mutant.start))
    survivors = [_facts(one, trials) for one in survived]
    killed, checked = len(trials.found[KILLED]), len(trials.found[KILLED]) + len(survivors)
    chosen = min(limits.mutants, len(breaks) - len(trials.found[NO_PROGRAM]))
    if not failures and checked < _least(chosen):
        failures = [f"{UNKNOWN}: {chosen - checked} of {chosen} breaks were not tried or not judged"]
    elif not failures and not enough(killed, checked, chosen, limits):
        failures = [f"the tests noticed {killed} of {checked} deliberate breaks in the changed lines, {limits.mutation_killed}% are "
                    "needed. No test fails with these:", *map(_line, survivors[:SHOWN])]
        failures += [f"... and {len(survivors) - SHOWN} more"] * (len(survivors) > SHOWN)
    facts = {"killed": killed, "checked": checked, "possible": len(breaks), "survivors": survivors}
    return Step("mutation", not failures, facts, failures, [*notes, *trials.notes, *_uncounted(trials, chosen)], monotonic() - began)


def enough(killed: int, checked: int, chosen: int, limits: Limits) -> bool:
    """`chosen`: how many had to be checked. When most of a few were not, the good ones among them prove nothing.

    Of a few breaks one may be missed, but never all of them: tests that notice nothing may as well compare nothing.
    """
    one_missed = checked < 5 and checked - killed <= 1 and killed > 0
    return checked >= _least(chosen) and (killed * 100 >= limits.mutation_killed * checked or one_missed)


def _least(chosen: int) -> int:
    return min(5, (chosen + 1) // 2)


# --- before ----------------------------------------------------------------------------------------------------------


def _possible(root: Path, tree: str, changes: Sequence[Change], seed: int, notes: list[str]) -> list[Break]:
    """All of them, in the order of chance."""
    found: list[Break] = []
    for change in changes:
        language = posixpath.splitext(change.path)[1][1:].lower() or change.language
        data = gitx.read(root, tree, change.path) if change.lines else None
        if data is None:
            continue
        if language not in mutants.PYTHON and language not in LANGUAGES:
            notes.append(f"{change.path}: no breaks are made in files of this kind")
            continue
        try:
            found += [Break(change.path, language, one) for one in mutants.make(data.decode(), language, change.lines, seed)]
        except UnicodeDecodeError:
            notes.append(f"{change.path}: no breaks are made in it, because it is not in UTF-8")
    random.Random(seed).shuffle(found)  # noqa: S311
    return found


@contextmanager
def _copies(root: Path, tree: str, count: int, made: list[Copy]) -> Iterator[list[Copy]]:
    """`made` keeps them for their notes, one may come when a copy is deleted."""
    if count < 1:
        yield []
        return
    with copies.copy(root, tree) as one:
        made.append(one)
        with _copies(root, tree, count - 1, made) as others:
            yield [one, *others]


# --- after -----------------------------------------------------------------------------------------------------------


def _uncounted(trials: Trials, chosen: int) -> Iterator[str]:
    if trials.unreached:
        yield f"{trials.unreached} of {chosen} breaks were not reached in the time and are not counted"
    for reason, count in trials.doubts.most_common(3):
        yield f"{_breaks(count)} could not be judged and {'are' if count > 1 else 'is'} not counted: {mask(reason)}"
    if count := len(trials.found[NO_PROGRAM]):
        yield f"{_breaks(count)} made no valid program and {'are' if count > 1 else 'is'} not counted"


def _breaks(count: int) -> str:
    return f"{count} break{'s' * (count > 1)}"


def _facts(one: Break, trials: Trials) -> dict[str, Any]:
    old, new = _shown(one.mutant)
    return {"path": one.path, "line": one.mutant.line, "old": old, "new": new, "tests": trials.names(one)}


def _shown(one: Mutant) -> tuple[str, str]:
    """The line before and after, without secrets; of a long one the part where they differ."""
    source, end = one.source, one.start + len(one.old)
    before = source[max(source.rfind("\n", 0, one.start) + 1, one.start - 2000):one.start]
    after = source[end:end + 2000].partition("\n")[0]
    old, new = (mask(" ".join(f"{before}{part}{after}".split())) for part in (one.old, one.new))
    begin = max(0, len(os.path.commonprefix([old, new])) - 80)
    return tuple(f"{'...' * (begin > 0)}{text[begin:begin + 200]}{'...' * (len(text) > begin + 200)}" for text in (old, new))  # type: ignore[return-value]


def _line(fact: dict[str, Any]) -> str:
    tests = fact["tests"]
    known = f"run by {some(tests)}" if tests else "which tests run this line is not known"
    return (f"{fact['path']}:{fact['line']}: `{fact['old']}` -> `{fact['new']}` "
            f"({'no unit, integration or contract test runs this line' if tests == [] else known})")
