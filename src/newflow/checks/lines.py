"""Which of the changed lines did the tests execute?"""

import ast
import warnings
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass

from newflow.checks.changes import Change

_Function = ast.FunctionDef | ast.AsyncFunctionDef
_Import = ast.Import | ast.ImportFrom


@dataclass(frozen=True)
class Reached:
    executed: set[int]
    measured: set[int]  # all that could have been executed
    unclear: bool  # there are functions in one line, and an import executes them like a call


def reached(change: Change, text: bytes, executed: Mapping[str, Collection[int]],
            executable: Mapping[str, Collection[int]]) -> Reached | None:
    """None: nobody knows anything about the lines of this file."""
    if change.path not in executable:
        return None
    ran, known, unclear = set(executed.get(change.path, ())), set(executable[change.path]), set[int]()
    if change.language == "python":
        try:
            unclear = _without_imports(text, ran, known)
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            return None
    return Reached(ran & known & change.lines, known & change.lines, not unclear.isdisjoint(change.lines))


def ranges(numbers: Iterable[int]) -> str:
    """1-3, 7"""
    found: list[list[int]] = []
    for number in sorted(numbers):
        if found and found[-1][1] == number - 1:
            found[-1][1] = number
        else:
            found.append([number, number])
    return ", ".join(str(first) if first == last else f"{first}-{last}" for first, last in found)


def _without_imports(text: bytes, ran: set[int], known: set[int]) -> set[int]:
    """Take out of both sets what the import of a module executes although no test calls it: the lines with `def`, `class` and imports.
    The head of a function counts when something in its body was executed. The answer: functions whose head and body share a line."""
    with warnings.catch_warnings():  # about "\\d" and the like
        warnings.simplefilter("ignore")
        nodes = list(ast.walk(ast.parse(text)))  # an outer function comes before those in it
    rows, unclear = text.splitlines(), set[int]()
    called = {line for node in nodes if isinstance(node, _Function) for line in range(node.body[0].lineno, (node.end_lineno or 0) + 1)}
    for node in nodes:
        if isinstance(node, _Import) and node.lineno not in called:
            head, body = {*range(node.lineno, (node.end_lineno or 0) + 1)}, set[int]()
        elif isinstance(node, _Function) or (isinstance(node, ast.ClassDef) and node.lineno not in called):
            first, start = node.body[0], min([node.lineno, *(mark.lineno for mark in node.decorator_list)])
            shares = bool(rows[first.lineno - 1][:first.col_offset].strip())
            head, body = {*range(start, first.lineno + shares)}, {*range(first.lineno + shares, (node.end_lineno or 0) + 1)}
            if isinstance(node, ast.ClassDef):
                body = set()
            elif shares:
                unclear |= (head | body) & known
                head, body = head | body, set()
        else:
            continue
        for lines in (ran, known):
            (lines.difference_update if body.isdisjoint(lines) else lines.update)(head)
    return unclear
