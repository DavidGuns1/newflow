"""What `done` asks for and what the checks found, as the files request.json and report.json."""

import json
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any, Self

from newflow.errors import NewflowError

ORDER = ("static", "unit", "integration", "contract", "proof", "e2e", "mutation")  # from the fast to the slow
LINES, WIDTH, WIDEST = 40, 240, 1000  # of the text for the AI
TO_DO = {
    "static": "Repair these places. Do not silence the analyser, the report names that too:",
    **dict.fromkeys(("unit", "integration", "e2e"), "Repair the code, or write the test that is missing. Change an older test only when "
                                                    "it is wrong, and tell the owner why:"),
    "contract": "Keep what others rely on, or describe the change and cover it with a contract test:",
    "proof": "Write or name the test that is missing:",
    "mutation": "Write tests that fail with these breaks:",
}


class _Stored:
    def to_json(self) -> str:
        return json.dumps(self, default=vars, indent=1) + "\n"

    @classmethod
    def from_json(cls, text: str) -> Self:
        """Refuses missing and unknown fields: another version of the kit may have meant something else."""
        try:
            return cls(**json.loads(text))
        except (ValueError, TypeError) as error:
            raise NewflowError(f"not a {cls.__name__.lower()} of this version of NEWFLOW: {error}") from error


@dataclass(frozen=True)
class Request(_Stored):
    id: str
    root: str
    base: str  # commit id, "" in a repository without commits
    tree: str  # of the working folder at the moment of `done`
    change: str  # fix | feature | refactor
    proof: dict[str, str]  # file -> test named by the AI
    until: float  # edits up to this moment are covered
    recall: bool  # memory was asked since the last `done`
    draft: str  # text of the lesson draft, "" with no_lesson
    no_lesson: str  # reason, "" with a draft
    message: str  # commit subject, "" = from the note
    session: str
    ide: str
    rules: str = ""  # commit to take settings and baseline from, "" = main branch
    seed: int = 0  # for the choice of mutants
    strangers: list[str] = field(default_factory=list)  # files in it that no chat has written, as far as the hooks know


@dataclass
class Step(_Stored):
    name: str
    ok: bool
    facts: dict[str, Any]
    failures: list[str]
    notes: list[str]
    seconds: float
    needed: bool = True


@dataclass
class Report(_Stored):
    ok: bool
    change: str
    tree: str
    key: str
    base: str
    steps: list[Step]  # without those that were not reached, because one before them failed
    seconds: float
    interface: dict[str, list[str]]  # added, changed, removed
    tests: list[str]  # tests that failed on the old code
    test_changes: list[str]
    unknown: list[str]
    kit: str
    owner_skip: str = ""
    gone: list[str] = field(default_factory=list)  # code that was taken out, as far as nothing similar has come for it

    def __post_init__(self) -> None:
        self.steps = [step if isinstance(step, Step) else Step(**step) for step in self.steps]


def shorten(text: str, count: int) -> str:
    """At most so many lines: the first one says where it happened, the last ones what."""
    rows = text.rstrip().splitlines()
    return "\n".join(rows if len(rows) <= count else [*rows[:1], *rows[len(rows) - count + 1:]])


def some(names: Sequence[str], count: int = 5) -> str:
    return ", ".join(names[:count]) + f" and {len(names) - count} more" * (len(names) > count)


def render(report: Report) -> str:
    """The report for the AI. What does not fit into the lines is counted."""
    failed = next((step for step in report.steps if not step.ok), None)
    result = "PASSED" if report.ok else "FAILED"
    rows = [f"{result}{f' at `{failed.name}`' if failed else ''}: {report.change}, {report.seconds:.0f} s",
            *_listed("Tests that were changed, removed or switched off. Tell the owner why:", report.test_changes, 5),
            *_listed("Code that is gone. Tell the owner what it did and why it went:", report.gone, 5),
            *map(_result, report.steps)]
    after = [_line(f"Interface {how}: {some(names)}") for how, names in report.interface.items() if names]
    if report.unknown:
        after.append(_line(f"Files of an unknown kind, which nobody checked: {some(report.unknown)}"))
    if not failed:
        breaks = [f"{one['path']}:{one['line']}: `{one['old']}` -> `{one['new']}`"
                  for step in report.steps for one in step.facts.get("survivors", ())]
        after += _listed("Breaks that no test noticed:", breaks, 4)
    notes = [f"{step.name}: {note}" for step in sorted(report.steps, key=lambda step: step.ok) for note in step.notes
             if not note.startswith("found: ")]  # the numbers of the contract say that already
    after += _listed("Notes:", notes, 3 if failed else 8)
    if failed:
        if missing := ORDER[ORDER.index(failed.name) + 1:]:
            rows.append(f"not run, repair `{failed.name}` first: {', '.join(missing)}")
        rows += [TO_DO[failed.name], *_failures(failed.failures, LINES - len(rows) - len(after) - 1)]
    return "\n".join([*rows, *after])


def _result(step: Step) -> str:
    if not step.needed:
        return f"{step.name:<12} not needed for this change"
    result = "passed" if step.ok else "FAILED"
    return _line(f"{step.name:<12} {result} {step.seconds:>3.0f} s  {'; '.join(_numbers(step))}").rstrip()


def _numbers(step: Step) -> Iterator[str]:
    """What a step has measured, nothing when it broke off before that."""
    facts = step.facts
    if step.name == "static" and facts:
        yield (", ".join(facts["found"]) or "no analyser") + f"; {facts['known']} findings from before" * bool(facts["known"])
    if "passed" in facts:
        words = {"failed": "failed", "skipped": "skipped", "known": "failed before too"}
        yield ", ".join([f"{facts['passed']} passed", *(f"{facts[name]} {word}" for name, word in words.items() if facts[name])])
    if reached := facts.get("lines"):
        executed, measured = map(sum, zip(*reached.values(), strict=True))
        yield (f"{executed} of {measured} changed lines executed" if step.name == "unit" else
               f"{sum(some_lines > 0 for some_lines, _ in reached.values())} of {len(reached)} changed files reached")
    if step.name == "contract" and facts:
        yield "interface: " + (", ".join(f"{count} {kind}" for kind, count in facts["found"].items()) or "nothing was recognised")
    if facts.get("tests"):
        yield f"fail with the old code: {some(facts['tests'])}"
    if facts.get("files"):
        yield some([f"{path} is noticed by {test}" for path, test in facts["files"].items()])
    if "possible" in facts:
        yield f"{facts['killed']} of {facts['checked']} breaks noticed, {facts['possible']} possible"


def _listed(title: str, names: Sequence[str], most: int) -> list[str]:
    rows = [f"  {_line(name)}" for name in names[:most]]
    return [title, *rows, *[f"  ... and {len(names) - most} more"] * (len(names) > most)] if names else []


def _failures(failures: list[str], room: int) -> list[str]:
    """All of them, one line each when they are many, otherwise as many lines as there are. The fewer there are, the longer the first line
    of each may be: the kit says what happened first, and the way out of it at the end."""
    if len(failures) > room:
        return _listed("", [failure.partition("\n")[0] for failure in failures], room - 1)[1:]
    rows, width = list[str](), min(WIDEST, WIDTH * room // len(failures))
    for failure in failures:
        first, *others = shorten(failure, room // len(failures)).splitlines() or [""]
        rows += [f"  {_line(first, width)}", *(f"    {_line(row.strip())}" for row in others)]
    return rows


def _line(text: str, width: int = WIDTH) -> str:
    """A name out of the repository is not to begin a line of its own or to steer the terminal."""
    text = "".join(char if char.isprintable() else " " if char.isspace() else "?" for char in text)
    return text if len(text) <= width else f"{text[:width]}..."
