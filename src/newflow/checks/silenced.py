"""What a change does to keep an analyser silent. That holds nobody, but the report names it.

What hides a secret from gitleaks is not here: `analysers` names all of it, whether it is new or not.
"""

import re
from collections import Counter
from collections.abc import Collection, Iterable, Iterator
from pathlib import Path
from typing import Any

from newflow import gitx
from newflow.checks.changes import table

_COMMENT = re.compile(r"#\s*(?:(?:ruff|flake8):\s*)?noqa\b|#\s*type:\s*ignore\b|#\s*mypy:\s*\w|@ts-(?:ignore|nocheck|expect-error)\b"
                      r"|\beslint-disable|\bnosemgrep\b", re.IGNORECASE)
_SETTINGS = re.compile(r"(?:^|/)(?:\.?(?:ruff\.toml|mypy\.ini)|\.eslintrc[^/]*|eslint\.config\.[^/]+|\.(?:eslint|semgrep)ignore"
                       r"|tsconfig[^/]*\.json)$", re.IGNORECASE)
_TABLES = {"pyproject.toml": ("tool.ruff", "tool.mypy"), "setup.cfg": ("mypy",), "package.json": ("eslintConfig",)}


def silenced(root: Path, old: str, new: str, diffs: Iterable[gitx.FileDiff], code: Collection[str]) -> list[str]:
    """One line for every comment that is new, and for all settings that are different. `code`: the files that analysers read."""
    found = list[str]()
    for diff in diffs:
        before, had = _read(root, old, diff.old_path or diff.path, diff.path in code)
        after, has = _read(root, new, diff.path, diff.path in code)
        found += [f"{name}: the settings of an analyser have changed" for name in sorted(had.keys() | has.keys())
                  if had.get(name) != has.get(name)]
        if diff.path in code:
            found += [f"{diff.path}:{number}: silences an analyser: {comment[:80]}"
                      for number, comment in _new(before, after, diff.added)]
    return found


def _read(root: Path, tree: str, path: str, is_code: bool) -> tuple[str, dict[str, Any]]:
    """The text of a file, and what it says to analysers, by its name in the report."""
    tables, is_whole = _TABLES.get(path.rpartition("/")[2].lower(), ()), bool(_SETTINGS.search(path))
    data = gitx.read(root, tree, path) if is_code or tables or is_whole else None
    if data is None:
        return "", {}
    text = data.decode("utf-8", "replace")
    return text, {path: text} if is_whole else {f"{path}::{name}": table(path, text, name) for name in tables}


def _new(before: str, after: str, added: Collection[int]) -> Iterator[tuple[int, str]]:
    """Without those that only moved, or whose line has other code now."""
    comments = dict(_comments(after))
    old = Counter(comment for _, comment in _comments(before)) - Counter(
        comment for number, comment in comments.items() if number not in added)
    for number in sorted(comments.keys() & {*added}):
        old[comments[number]] -= 1
        if old[comments[number]] < 0:
            yield number, comments[number]


def _comments(text: str) -> Iterator[tuple[int, str]]:
    for number, row in enumerate(text.split("\n"), 1):
        if found := _COMMENT.search(row):
            yield number, row[found.start():].strip()
