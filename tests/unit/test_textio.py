"""Marked blocks in files of the owner, and the TOML writer."""

import itertools
import math
import tomllib

import pytest

from newflow.errors import NewflowError
from newflow.textio import drop_block, dump_toml, put_block

START, END = "<!-- newflow:start -->", "<!-- newflow:end -->"
BODY = "# NEWFLOW\n\n- правило раз\n- rule two"


def put(text: str, body: str = BODY) -> str:
    return put_block(text, body, START, END)


def drop(text: str) -> str:
    return drop_block(text, START, END)


@pytest.mark.parametrize(("text", "expected"), [
    ("", f"{START}\nbody\n{END}\n"),
    ("one\n", f"one\n\n{START}\nbody\n{END}\n"),
    ("one", f"one\n\n{START}\nbody\n{END}"),
    ("one\r\ntwo\r\n", f"one\r\ntwo\r\n\r\n{START}\r\nbody\r\n{END}\r\n"),
])
def test_a_new_block_goes_to_the_end_with_the_line_endings_of_the_text(text, expected):
    assert put(text, "body") == expected


@pytest.mark.parametrize("text", [
    "", "\n", "one", "one\n", "one\n\n\n", "one\r\ntwo", "one\r\n", "one\r\n\r\n", "crlf\r\nthen lf\n", "\ufeff", "\ufeffone\r\n",
    "old mac\rline\r", "form feed\x0c", "line separator\u2028", "# Правила\n\n- Ёлка\n", "  ",
], ids=ascii)
def test_drop_gives_back_every_character(text):
    assert drop(put(text)) == text


def test_drop_is_the_exact_inverse_for_every_short_text():
    for size in range(7):
        for letters in itertools.product("a \n\r", repeat=size):
            text = "".join(letters)
            once = put(text)
            assert drop(once) == text, ascii(text)
            assert put(once) == once, ascii(text)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_a_second_put_replaces_the_body_and_nothing_else(newline):
    before, after = f"mine{newline}{newline}", f"{newline}also mine{newline}  "
    old = newline.join([START, "old line", "another old line", END])
    new = newline.join([START, "new", "", "новая", END])
    for body in ("new\n\nновая\n", "new\r\n\r\nновая\r\n"):  # git on Windows may turn our own text into the second one
        assert put(before + old + after, body) == before + new + after


@pytest.mark.parametrize(("text", "expected"), [
    (f"mine\n\n{START}\nbody\n{END}\nadded later\n", "mine\nadded later\n"),
    (f"mine\n{START}\nbody\n{END}\n", "mine\n"),
    (f"added above\n{START}\nbody\n{END}\n\nadded below", "added above\n\nadded below"),
    (f"mine\n\n{START}  \nbody\n{END}\t\n", "mine\n"),
])
def test_drop_after_the_owner_edited_the_file_takes_only_our_part(text, expected):
    assert drop(text) == expected


def test_a_text_without_the_block_stays():
    assert drop("mine\n") == "mine\n"


def test_a_mark_named_in_a_sentence_is_not_a_block():
    text = f"Everything between `{START}` and `{END}` belongs to the kit.\n"
    assert drop(text) == text
    assert put(text).startswith(text)
    assert drop(put(text)) == text


@pytest.mark.parametrize("change", [put, drop])
@pytest.mark.parametrize("text", [f"{START}\nbody\nmy own text\n", f"{END}\nmine\n{START}\nmy own text\n"])
def test_half_a_block_is_refused_because_its_end_is_unknown(change, text):
    with pytest.raises(NewflowError, match="newflow:end"):
        change(text)


TOML = {
    "main": "", "language": "ru", "share": True, "count": 0, "negative": -12, "ratio": 0.5, "tiny": 1e-07, "huge": 1e30,
    "endless": -math.inf,
    "path": 'C:\\Мой проект\\новая папка "тест"', "lines": "one\ntwo\r\nthree\ttab", "emoji": "✓ 🎉",
    "control": "".join(map(chr, range(32))) + "\x7f", "empty": [], "list": ["a", 'с "кавычками"', "back\\slash", "'", "#"],
    "ключ": 1, "with space": 2, "a.b": 3, "": 4, 'quote"': 5, "bare-Key_9": 6,
    "limits": {"unit_lines": 80, "deeper": {"x": 1, "y": {"z": ["1"]}}},
    "nothing": {},
    "unit": [{"runner": "pytest", "paths": ["тесты/unit"]}, {}, {"runner": "node", "inner": [{"a": 1}, {"a": 2}], "table": {"b": False}}],
    "ci": {"setup": ["npm ci"]},
}


def test_toml_reads_back_the_same():
    assert tomllib.loads(dump_toml(TOML)) == TOML
    assert tomllib.loads(dump_toml({})) == {}


def test_toml_is_made_for_people():
    assert dump_toml({"table": {"b": 1}, "имя": "Мой проект", "ok": True, "rows": [{"c": ["x", "y"]}, {"d": "z"}]}) == (
        '"имя" = "Мой проект"\nok = true\n\n[table]\nb = 1\n\n[[rows]]\nc = ["x", "y"]\n\n[[rows]]\nd = "z"\n')


@pytest.mark.parametrize("value", [None, b"bytes", ["text", {"a": 1}], {1, 2}])
def test_toml_names_the_key_it_cannot_write(value):
    with pytest.raises(TypeError, match="weird"):
        dump_toml({"table": {"weird": value}})
