"""The estimate the limits of the kit are counted with."""

import pytest

from newflow.tokens import cut, estimate


@pytest.mark.parametrize(("text", "tokens"), [
    ("", 0),
    ("a", 1),
    ("abcd", 1),
    ("abcde", 2),
    ("ёж", 1),
    ("ёжик", 2),
    ("ёжики", 3),
    ("abcd ёжик", 4),  # 5/4 + 4/2 = 3.25
    ("✓", 1),
    ("\n" * 8, 2),
])
def test_estimate(text, tokens):
    assert estimate(text) == tokens


@pytest.mark.parametrize(("limit", "kept"), [
    (100, "12345678\nпривет\r\nend"),
    (7, "12345678\nпривет\r\nend"),  # (9 + 2 + 3) / 4 + 6 / 2 = 6.5
    (6, "12345678\nпривет\r\n"),
    (5, "12345678\n"),
    (3, "12345678\n"),
    (2, ""),
    (0, ""),
    (-1, ""),
])
def test_cut_keeps_whole_lines_from_the_start(limit, kept):
    assert cut("12345678\nпривет\r\nend", limit) == kept


def test_cut_never_exceeds_the_limit():
    text = "".join(f"строка {number} with words\n" for number in range(100))
    for limit in range(0, 400, 7):
        kept = cut(text, limit)
        assert estimate(kept) <= limit
        assert text.startswith(kept)
        assert kept == text or estimate(kept + text[len(kept):].splitlines(keepends=True)[0]) > limit
