"""Lines out of `coverage-final.json`, the format of Istanbul, which vitest writes too."""

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from newflow.checks.runners import repo_path

WORD = re.compile(r"[^\W_]|[_$'\"`]")
LISTS = re.compile(r"import\b(?!\s*[(.])|export\s*(?:type\s+)?[{*]")  # they only say what is used from where
NAMES = re.compile(r"[\w$\s,{}*]*(?:['\"][^'\"]*['\"];?)?")
LEAD = re.compile(r"(?:\s|/\*.*?\*/)*")
CLASS = re.compile(r"(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\b")


def read(file: Path, where: Path, cwd: Path) -> tuple[dict[str, set[int]], dict[str, set[int]]]:
    """Executed and executable lines of the files inside the project."""
    executed: dict[str, set[int]] = {}
    executable: dict[str, set[int]] = {}
    for path, entry in json.loads(file.read_text(encoding="utf-8")).items():
        name = repo_path(where, cwd, path)
        if name and (where / name).is_file():
            counts = _counts(entry)
            executable[name] = counts.keys() & code_lines((where / name).read_text(encoding="utf-8", errors="replace"))
            executed[name] = {line for line in executable[name] if counts[line]}
    return executed, executable


def _counts(entry: dict[str, Any]) -> dict[int, int]:
    """How often every line ran. Where statements begin, the busiest of them says it; any other line belongs to the smallest thing around
    it: a long statement, a function, one arm of a condition. Loading a file passes over the first line of a function: for a longer one it
    counts only when the function was called."""
    around = sorted(_places(entry), key=lambda place: (place[0] - place[1], place[2]))  # the largest first, and of equal ones the idle one
    counts = {line: count for first, last, count in around for line in range(first, last + 1)}
    begins: dict[int, int] = {}
    for number, place in entry["statementMap"].items():
        line = place["start"]["line"]
        begins[line] = max(begins.get(line, 0), entry["s"][number])
    heads: dict[int, int] = {}
    for number, function in entry["fnMap"].items():
        first, last = _span(function)
        if first < last:
            heads[first] = max(heads.get(first, 0), entry["f"][number])
    return counts | begins | heads


def _span(function: dict[str, Any]) -> tuple[int, int]:
    return function.get("decl", function["loc"])["start"]["line"], function["loc"]["end"]["line"]


def _places(entry: dict[str, Any]) -> Iterator[tuple[int, int, int]]:
    """First line, last line, count."""
    for number, place in entry["statementMap"].items():
        yield place["start"]["line"], place["end"]["line"], entry["s"][number]
    for number, function in entry["fnMap"].items():
        yield *_span(function), entry["f"][number]
    for number, branch in entry["branchMap"].items():
        for place, count in zip(branch["locations"], entry["b"][number], strict=False):
            if place.get("start", {}).get("line") and place.get("end", {}).get("line"):  # an `else` that is not there has no place
                yield place["start"]["line"], place["end"]["line"], count


def code_lines(text: str) -> set[int]:
    """Lines that can run or not: not blank, not only brackets, no comment that begins its line, no import, no head of a class."""
    found = set()
    comment = names = False  # one that goes on in the next line
    for number, line in enumerate(re.split(r"\r\n|[\n\r\u2028\u2029]", text), 1):
        if comment:
            _, end, line = line.partition("*/")
            comment = not end
        line = LEAD.sub("", line, count=1).rstrip()
        if line.startswith("/*"):
            comment, line = True, ""
        if names and NAMES.fullmatch(line):
            names = "}" not in line
        elif LISTS.match(line):
            names = "{" in line and "}" not in line
        else:
            names = False
            if not line.startswith("//") and WORD.search(line) and not (CLASS.match(line) and line.endswith("{")):
                found.add(number)
    return found
