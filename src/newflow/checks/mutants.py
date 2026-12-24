"""Small deliberate breaks of source code: a good test fails with every one of them.

One break for each place, and none where no test has a reason to look: annotations, documentation, imports, logs, the words of an error.
"""

import ast
import random
import re
import warnings
from bisect import bisect_left
from collections.abc import Collection, Iterator
from dataclasses import dataclass, field
from functools import cached_property
from itertools import accumulate, pairwise

from newflow.checks import token_mutants
from newflow.checks.lexer import tokens
from newflow.checks.token_mutants import BREAKS, ERROR, QUIET, Place, is_log, is_prose

PYTHON = ("py", "pyw", "python")
_UNSEEN = ("help", "help_text", "description", "summary", "epilog", "metavar", "frozen", "slots", "daemon", "timeout")  # arguments
_NOTHING = ("[]", "{}", "()", "set()", "list()", "dict()", "tuple()")


@dataclass(frozen=True)
class Mutant:
    line: int  # counted like git does
    old: str  # only the place that changes: `<`
    new: str
    source: str = field(repr=False)
    start: int = field(repr=False)

    @property
    def text(self) -> str:
        """The whole file with this break. Not stored: a new file of 3000 lines has as many places."""
        return self.source[:self.start] + self.new + self.source[self.start + len(self.old):]


def make(text: str, language: str, lines: Collection[int], seed: int) -> list[Mutant]:
    """The breaks that begin in these lines, in random order: the first ones are a fair choice. Almost all of them are valid programs.

    `language` is what `lexer.tokens` takes, best the file extension. An unknown one, or a file that cannot be read, has none.
    """
    chance = random.Random(seed)  # noqa: S311
    ends = [match.start() for match in re.finditer("\n", text)]
    found = []
    for start, old, news in sorted(_python(text) if language in PYTHON else token_mutants.places(text, language)):
        line = bisect_left(ends, start) + 1
        if line in lines:
            found.append(Mutant(line, old, chance.choice(news), text, start))
    chance.shuffle(found)
    return found


# --- Python, by its own parser -----------------------------------------------------------------------------------------


class _Source:
    """Where things are: `ast` counts bytes and lines of its own, and does not tell where an operator stands."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.first = int(text.startswith("\ufeff"))
        self.rows = [self.first, *(match.end() for match in re.finditer(r"\r\n|[\r\n]", text)), len(text)]
        self.columns: dict[int, list[int]] = {}  # row -> bytes before each character

    @cached_property
    def code(self) -> list[tuple[int, str]]:
        return [(token.start, token.text) for token in tokens(self.text, "py")
                if token.kind not in ("comment", "space", "newline") and token.text[0] not in "#\\"]

    def _place(self, row: int, column: int) -> int:
        if row not in self.columns:
            line = self.text[self.rows[row - 1]:self.rows[row]]
            self.columns[row] = list(accumulate((len(char.encode()) for char in line), initial=0))
        return self.rows[row - 1] + bisect_left(self.columns[row], column)

    def span(self, node: ast.expr | ast.stmt) -> tuple[int, int]:
        return (self._place(node.lineno, node.col_offset),
                self._place(node.end_lineno or node.lineno, node.end_col_offset or node.col_offset))

    def whole(self, node: ast.expr | ast.stmt, *news: str) -> Place:
        start, end = self.span(node)
        return start, self.text[start:end], news

    def operator(self, left: ast.expr, right: ast.expr) -> Iterator[Place]:
        start, end = self.span(left)[1], self.span(right)[0]
        found = [(at, text) for at, text in self.code[bisect_left(self.code, (start, "")):bisect_left(self.code, (end, ""))]
                 if text not in ("(", ")")]
        news = BREAKS.get(" ".join(text for _, text in found))
        if news:
            start = found[0][0]
            yield start, self.text[start:found[-1][0] + len(found[-1][1])], news

    def sign(self, node: ast.UnaryOp) -> Iterator[Place]:
        start = self.span(node)[0]
        if isinstance(node.op, ast.USub):
            yield start, "-", ("+",)
        elif isinstance(node.op, ast.Not):
            behind = self.code[bisect_left(self.code, (start + 1, ""))][0]
            yield start, self.text[start:behind], ("",)


def _python(text: str) -> Iterator[Place]:
    source = _Source(text)
    try:
        with warnings.catch_warnings():  # about "\d" and the like
            warnings.simplefilter("ignore")
            tree = ast.parse(text[source.first:])
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return
    todo: list[tuple[ast.AST, bool]] = [(tree, False)]  # and whether its texts are only words for people
    while todo:
        node, words = todo.pop()
        if _is_left_alone(node):
            continue
        yield from _places(source, node, words)
        words = words or isinstance(node, ast.Raise) or (isinstance(node, ast.Call) and bool(ERROR.fullmatch(_names(node.func)[-1])))
        todo += [(child, words) for child in _children(node)]


def _children(node: ast.AST) -> Iterator[ast.AST]:
    if type(node).__name__ in ("JoinedStr", "TemplateStr"):  # Python 3.11 does not know the places inside
        return
    for name, value in ast.iter_fields(node):
        if name not in ("annotation", "returns", "type_params"):
            yield from (child for child in (value if isinstance(value, list) else [value]) if isinstance(child, ast.AST))


def _names(func: ast.expr) -> list[str]:
    """`logging.getLogger("a").info` -> logging, getLogger, info. What has no name is ""."""
    names: list[str] = []
    while isinstance(func, ast.Attribute | ast.Call | ast.Subscript) and len(names) < 20:
        if isinstance(func, ast.Attribute):
            names.append(func.attr)
        func = func.func if isinstance(func, ast.Call) else func.value
    return [func.id if isinstance(func, ast.Name) else "", *names[::-1]]


def _is_left_alone(node: ast.AST) -> bool:
    if isinstance(node, ast.Expr):
        call = node.value.value if isinstance(node.value, ast.Await) else node.value
        return isinstance(call, ast.Constant) or (isinstance(call, ast.Call) and is_log(_names(call.func), alone=True))
    if isinstance(node, ast.Call):
        return is_log(_names(node.func), alone=False)
    if isinstance(node, ast.keyword):
        return node.arg in _UNSEEN
    if isinstance(node, ast.If):  # only whoever starts the file comes there, and that is no fast test
        return isinstance(node.test, ast.Compare) and isinstance(node.test.left, ast.Name) and node.test.left.id == "__name__"
    if isinstance(node, ast.Assign | ast.AnnAssign | ast.AugAssign):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        return any(isinstance(target, ast.Name) and target.id.startswith("__") for target in targets)
    if isinstance(node, ast.MatchValue):  # `case -1` is a pattern, `case +1` is an error
        return not isinstance(node.value, ast.Constant)
    return isinstance(node, ast.Import | ast.ImportFrom | ast.Assert) or type(node).__name__ == "TypeAlias"


def _places(source: _Source, node: ast.AST, words: bool) -> Iterator[Place]:
    if isinstance(node, ast.Compare):
        for left, right in pairwise([node.left, *node.comparators]):
            yield from source.operator(left, right)
    elif isinstance(node, ast.BoolOp):
        for left, right in pairwise(node.values):
            yield from source.operator(left, right)
    elif isinstance(node, ast.BinOp) and not (_is_text(node.left) or _is_text(node.right)):
        yield from source.operator(node.left, node.right)
    elif isinstance(node, ast.AugAssign) and not _is_text(node.value):
        yield from source.operator(node.target, node.value)
    elif isinstance(node, ast.UnaryOp):
        yield from source.sign(node)
    elif isinstance(node, ast.JoinedStr | ast.Constant):
        start, old, _ = source.whole(node)
        if news := _other_value(node, old, words):
            yield start, old, news
    elif isinstance(node, ast.Return) and node.value and not isinstance(node.value, ast.Constant):
        place = source.whole(node.value, "None")
        if place[1] not in _NOTHING and not source.text[place[0] - 1].isalpha():  # often as good as None for the one who asked; return[a]
            yield place
    elif isinstance(node, ast.Expr):
        call = node.value.value if isinstance(node.value, ast.Await) else node.value
        if isinstance(call, ast.Call) and (names := _names(call.func))[0] != "super" and names[-1] not in QUIET:
            yield source.whole(node, "pass")


def _other_value(node: ast.JoinedStr | ast.Constant, old: str, words: bool) -> tuple[str, ...]:
    value = old if isinstance(node, ast.JoinedStr) else node.value
    if isinstance(value, bool):
        return (str(not value),)
    if isinstance(value, int | float) and value < 1e18:
        return (repr(value + 1 if value < 10 else type(value)(0)),)
    if isinstance(value, str | bytes) and not words and not is_prose(old):
        return ("b" * isinstance(value, bytes) + ('""' if value else '"mutant"'),)
    return ()


def _is_text(node: ast.expr) -> bool:
    """Or a list. To divide one is an error in itself: every test that comes by would fail, and that proves nothing."""
    for _ in range(20):
        if not isinstance(node, ast.BinOp):
            break
        if _is_text(node.right):
            return True
        node = node.left
    return isinstance(node, ast.JoinedStr | ast.List | ast.ListComp | ast.Tuple) or (
        isinstance(node, ast.Constant) and isinstance(node.value, str | bytes))
