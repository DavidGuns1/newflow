"""Which changed lines count as executed. An import executes `def`, `class` and other imports, and that is no test."""

import pytest

from newflow.checks import lines
from newflow.checks.changes import Change

TEXT = """\
import os
from a import (
    b,
)


@decorated
class Cart(
        Base):
    size = 1

    @property
    def total(
        self,
    ) -> int:
        "The sum."
        import json
        return json.loads("1")

    def empty(self): ...


def outer(a):
    def inner(b):
        return b
    return inner


class Wrong(Exception): pass


def short(a): return a


def long(
    a,
): return a


def nothing():
    "Only a text."
"""
HEAD, BODY = {12, 13, 14, 15}, {17, 18}
ALL = set(range(1, TEXT.count("\n") + 1))


def reached(executed, *changed, executable=ALL, text=TEXT, language="python"):
    change = Change("src/a.py", None, "M", "code", language, frozenset(changed or ALL))
    return lines.reached(change, text.encode(), {"src/a.py": set(executed)}, {"src/a.py": set(executable)})


def test_the_head_of_a_function_counts_when_its_body_was_executed():
    assert reached(HEAD, *HEAD) == lines.Reached(set(), HEAD, False)
    assert reached(HEAD | {18}, *HEAD).executed == HEAD
    assert reached({23, 24, 26}, 23, 24, 25, 26).executed == {23, 26}  # the inner one was made, but not called
    assert reached({23, 24, 25, 26}, 23, 24, 25, 26).executed == {23, 24, 25, 26}


def test_what_only_an_import_executes_is_not_measured():
    for head in ({1}, {2, 3, 4}, {7, 8, 9}, {29}):
        assert reached(ALL, *head) == lines.Reached(set(), set(), False)
    assert reached({17}, 17) == lines.Reached({17}, {17}, False)  # an import in a function that was called
    assert reached({10}, 10) == lines.Reached({10}, {10}, False)  # a value


@pytest.mark.parametrize("changed", [{32}, {35, 36, 37}, {37}])
def test_a_function_in_one_line_is_unclear(changed):
    assert reached(ALL, *changed) == lines.Reached(set(), set(), True)


def test_a_function_without_anything_to_execute_is_not_measured():
    """Coverage leaves `...` and texts out, for example in a protocol."""
    assert reached(ALL, 20, executable=ALL - {20}) == lines.Reached(set(), set(), False)
    assert reached({40}, 40, executable=ALL - {41}) == lines.Reached(set(), set(), False)


def test_lines_that_the_runner_does_not_know_are_not_measured():
    assert reached({18}, 10, 18, executable={18}) == lines.Reached({18}, {18}, False)


def test_no_data_is_no_answer():
    change = Change("src/a.py", None, "M", "code", "python", frozenset({1}))
    assert lines.reached(change, b"", {}, {}) is None
    assert reached(ALL, text="def broken(:\n") is None  # not for this Python


def test_other_languages_are_as_their_runner_says():
    assert reached({1, 2}, 1, 2, 3, language="typescript", executable={1, 2, 3}) == lines.Reached({1, 2}, {1, 2, 3}, False)


@pytest.mark.parametrize(("numbers", "said"), [([5], "5"), ([1, 2, 3, 7, 9, 10], "1-3, 7, 9-10"), ([], "")])
def test_ranges(numbers, said):
    assert lines.ranges(numbers) == said


def test_line_ends_and_letters_do_not_shift_the_lines():
    text = "класс = 1\r\ndef сумма(а): return а\r\ndef другая(а):\r\n    return а\r\n"
    assert reached({1, 2, 3}, 2, text=text) == lines.Reached(set(), set(), True)
    assert reached({1, 2, 3, 4}, 3, text=text) == lines.Reached({3}, {3}, False)
