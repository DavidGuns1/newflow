"""Turns the data of all measured processes into lines of source files. It works in the Python of the project: only that can read them all.

usage: python coverage_lines.py <folder of the run> <real path of the project>
"""

from __future__ import annotations

import json
import os
import sys
import tokenize
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import coverage
from coverage.exceptions import CoverageException


def statements(path: str) -> dict[int, range]:
    """Line -> all lines of its statement."""
    found: dict[int, range] = {}
    first = 0
    with tokenize.open(path) as file:
        for token in tokenize.generate_tokens(file.readline):
            if token.type == tokenize.NEWLINE:
                lines = range(first, token.start[0] + 1)
                found.update(dict.fromkeys(lines, lines))
                first = 0
            elif not first and token.type not in (tokenize.NL, tokenize.COMMENT, tokenize.INDENT, tokenize.DEDENT):
                first = token.start[0]
    return found


def lines(cov: coverage.Coverage, path: str) -> dict[str, Any]:
    _, known, _, missing, _ = cov.analysis2(path)  # a statement of several lines is known by its first one, here all of them count
    whole = statements(path)

    def spread(numbers: Iterable[int]) -> set[int]:
        return {line for number in numbers for line in whole.get(number, (number,))}

    executed = spread(set(known) - set(missing))
    tests: dict[int, set[str]] = {}
    for number, contexts in cov.get_data().contexts_by_lineno(path).items():
        for line in spread([number]) & executed:
            tests.setdefault(line, set()).update(contexts)
    groups: dict[tuple[str, ...], list[int]] = {}  # most lines of a function have the same tests
    for line, names in tests.items():
        groups.setdefault(tuple(sorted(names)), []).append(line)
    return {"executed": sorted(executed), "executable": sorted(executed | spread(missing)), "tests": list(groups.items())}


def add_written_down(data: coverage.CoverageData, file: Path) -> None:
    """What `sitecustomize.py` has saved of a program that may have been stopped hard."""
    for line in file.read_bytes().splitlines():
        try:
            found = json.loads(line)
        except ValueError:  # the program was stopped while it wrote this
            continue
        if isinstance(found, str):
            sys.exit(f"coverage {coverage.__version__} does not show the lines of a running program: {found}")
        context, executed = found
        data.set_context(context)
        data.add_lines(executed)


def main(folder: str, root: str) -> None:
    cov = coverage.Coverage(data_file=str(Path(folder, "data")), config_file=str(Path(folder, "rc")))
    cov.combine()
    for file in Path(folder).glob("lines-*"):
        add_written_down(cov.get_data(), file)
    measured = {path for path in cov.get_data().measured_files() if path.startswith(root.rstrip(os.sep) + os.sep)}
    found = {}
    for path in measured.union(json.loads(Path(folder, "files").read_text(encoding="utf-8"))):
        try:
            found[path] = lines(cov, path)
        except (CoverageException, SyntaxError, tokenize.TokenError):  # not Python after all, or written and removed by a test
            continue
    Path(folder, "lines").write_text(json.dumps(found), encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:])
