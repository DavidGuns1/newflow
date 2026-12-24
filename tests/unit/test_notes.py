"""Reading and writing notes: any text goes there and back, and nothing the owner did in Obsidian gets lost."""

import time
from pathlib import Path

import pytest

from newflow.brain import notes
from newflow.brain.notes import Note
from newflow.errors import NewflowError

NASTY = [
    "TypeError: Cannot read properties of undefined (reading 'map')", "Ошибка: файл «а» # не найден", 'say "hi" and \'bye\'', "[a, b]",
    "{a: 1}",
    "# not a comment", "a #b", "a # b", "- item", "* item", "***", "&anchor", "!tag", "%TEMP%", "@at", "`code`", "| pipe",
    "> quote", "? q",
    "ends with a colon:", ":starts", "a:b", "a: b", "C:\\Users\\Я\\new", "true", "No", "null", "~", "1.10", "007", "2026-12-24", "-1",
    ".5", ",",
    "---", "...", "it's", "''", '"', "\\", "\\n", "Ёлка ✓ 🎉", "[[L-20261201-1010|x]]", "a\u00a0b", "a\u2028b\u0085c", "\x1b[31mred\x7f",
    "tab\there",
]


@pytest.mark.parametrize("text", NASTY)
def test_any_text_goes_there_and_back_in_every_field(text):
    note = Note(id="L-20261224-0900", type=text, status=text, scope=text, date=text, tool=text, ru=text, keywords=[text, "x", text],
                error=text, files=[text], test=text, helped=3, branch=text, source=text,
                symptom=text, cause=text, fix=text, failed=text, body=text)
    note.title = " ".join(text.split())
    assert notes.parse(notes.dump(note)) == note


def test_several_lines_and_spaces_go_there_and_back():
    code = "use this:\n```css\n.header {\n\n  pointer-events: none }\n# not a title\n**Cause:** not a label\n```\nand restart"
    note = Note(id="L-20261224-0900", ru=" spaced ", error="line 1: a\nline 2\n\nline 4\n", keywords=["", " "], title="T",
                symptom="one\ntwo", fix=code, failed="```\nstarts with code\n```", body="first\n\n    indented\n\n# heading\nlast")
    assert notes.parse(notes.dump(note)) == note
    assert "**Did not work:**\n```\n" in notes.dump(note)


def test_an_empty_line_in_a_labelled_text_is_dropped_and_no_word_is_lost():
    note = notes.parse(notes.dump(Note(title="T", fix="one\n\ntwo", body="rest")))
    assert (note.fix, note.body) == ("one\ntwo", "rest")


EDITED = """\
---
tags:
  - баги
"мой рейтинг": 5
keywords:
  - pay
  - "ключ: значение"
  - 'it''s'
  - не нажимается
status: active
plugin:
  nested: {a: 1}
  list:
    - x
files:
- src/checkout.css
- "src/[id]/page.tsx"
error: |-
  TypeError: x
    at pay.js

  exit 1
ru: >-
  Кнопка оплаты
  не нажимается
helped: 2
id: L-20261223-1412
test:
cause_of: "long text \\
  folded \\u00e9\\x41
  here"
# a comment of the owner
aliases:
  - Оплата
supersedes: "[[L-20261201-1010-old-note|старая]]"
---

Вступление владельца.
# Pay button

- **Symptom**: nothing
happens

**cause:** a layer

It came with the redesign.

**Fix:** remove it

Смотри также [[Оплата]].
"""


def test_a_note_after_an_edit_in_obsidian():
    for text in (EDITED, EDITED.replace("\n", "\r\n"), "\ufeff" + EDITED):
        note = notes.parse(text, Path("x.md"))
        assert note.keywords == ["pay", "ключ: значение", "it's", "не нажимается"]
        assert note.files == ["src/checkout.css", "src/[id]/page.tsx"]
        assert note.error == "TypeError: x\n  at pay.js\n\nexit 1"
        assert (note.ru, note.helped, note.id, note.test) == ("Кнопка оплаты не нажимается", 2, "L-20261223-1412", "")
        assert (note.supersedes, note.status, note.scope, note.type) == ("L-20261201-1010", "active", "project", "fix")
        assert (note.title, note.symptom) == ("Pay button", "nothing\nhappens")
        assert (note.cause, note.fix) == ("a layer\n\nIt came with the redesign.", "remove it")
        assert note.body == "Вступление владельца.\n\n\nСмотри также [[Оплата]]."
        assert list(note.extra) == ["tags", '"мой рейтинг"', "plugin", "cause_of", "aliases"]
        again = notes.dump(note)
        for kept in ("tags:\n  - баги\n", '"мой рейтинг": 5\n', "plugin:\n  nested: {a: 1}\n  list:\n    - x\n", "aliases:\n  - Оплата\n"):
            assert kept in again
        assert notes.parse(again).extra == note.extra


def test_the_header_of_any_file():
    assert notes.header(EDITED)["cause_of"] == "long text folded éA here"
    draft = "---\nchange: fix\nhelped: [L-20261201-1010, L-20261202-1010]  # shown here\nproof:\n  - a.css=b.spec.ts\nerror: ~\n---\n"
    assert notes.header(draft) == {
        "change": "fix", "helped": ["L-20261201-1010", "L-20261202-1010"], "proof": ["a.css=b.spec.ts"], "error": ""}


@pytest.mark.parametrize(("raw", "expected"), [
    ("Ошибка: не открывается", "Ошибка: не открывается"),  # YAML refuses this one, Obsidian lets the owner type it
    ("text  # comment", "text"), ("C#", "C#"), ("[a, 'b, c', \"d]\"]", ["a", "b, c", "d]"]), ("[]", []), ("[a,\n  b,\n]", ["a", "b"]),
    ("[urgent] pay button", "[urgent] pay button"), ("[never closed", "[never closed"), ('"never closed', '"never closed'),
    ("[[A note]]", "[[A note]]"), ("plain\n  goes on", "plain goes on"), ("\n  - a: b", ["a: b"]),
    ("\n  - a\n  # no item\n\n  - b\n    goes on", ["a", "b goes on"]), ("\n- 'a\n\n  # b'\n- c", ["a\n# b", "c"]),
    (r'"\ud83c\udf89 \U0001F389 \UFFFFFFFF \e"', "🎉 🎉 \ufffd \x1b"), ("|\n   a\n     b\n", "a\n  b"), ("null", ""), ("", ""),
])
def test_values(raw, expected):
    assert notes.header(f"---\nkey: {raw}\n---\n") == {"key": expected}


def test_missing_and_odd_values_do_not_stop_the_reading():
    note = notes.parse("---\nhelped: many\nkeywords: pay\nru: [a, b]\nbroken line\nfiles:\n---\ntext", Path("notes/Моя заметка.md"))
    assert (note.id, note.helped, note.keywords, note.ru, note.files, note.body) == ("Моя заметка", 0, ["pay"], "a\nb", [], "text")
    assert (note.type, note.status, note.scope, note.title) == ("fix", "active", "project", "")


@pytest.mark.parametrize("text", ["", "text", "# Title\n", "---\nid: x\n", "\n---\nid: x\n---\n", "--- \nid: x\n----\n"])
def test_a_file_without_a_header_is_not_a_note(text):
    with pytest.raises(NewflowError, match="Моя.md") as caught:
        notes.parse(text, Path("brain/Моя.md"))
    assert caught.value.hint


def test_a_file_that_is_gone(tmp_path):
    with pytest.raises(NewflowError, match="gone.md"):
        notes.load(tmp_path / "gone.md")


def test_rewrite_touches_only_the_named_keys():
    keywords = EDITED[EDITED.index("keywords:"):EDITED.index("status:")]
    error = EDITED[EDITED.index("error:"):EDITED.index("ru:")]
    expected = EDITED.replace("status: active", "status: outdated").replace(keywords, 'keywords: [a b, "c: d"]\n')
    expected = expected.replace(error, 'error: ""\n').replace('|старая]]"\n', '|старая]]"\nsuperseded_by: L-20261224-0900\n')
    changes = {"status": "outdated", "superseded_by": "L-20261224-0900", "keywords": ["a b", "c: d"], "error": ""}
    assert notes.rewrite(EDITED, changes) == expected
    assert notes.rewrite("\ufeff" + EDITED, changes) == "\ufeff" + expected
    assert notes.rewrite(EDITED.replace("\n", "\r\n"), changes) == expected.replace("\n", "\r\n")


@pytest.mark.parametrize("text", [
    "---\nru: " + '"\\' * 50_000 + "\n---\n", "---\nru: " + "'" * 100_001 + "\n---\n", "---\nru: [" + "a, '" * 30_000 + "\n---\n",
    "---\nru: " + "[" * 100_000 + "\n---\n", "---\nru: a" + " " * 100_000 + "#\n---\n", "---\na" + " " * 100_000 + "b\n---\n",
    "---\nru:" + "\n" * 100_000 + "---\n", "---\nru: |" + "\n  a" * 30_000 + "\n---\n", '---\nru: "' + " " * 100_000 + 'x\n---\n',
    "---\nid: x\n---\n" + "**Fix" * 20_000, "---\nid: x\n---\n**Fix:**" + " " * 100_000 + "x", "---\nid: x\n---\n" + "```\n" * 25_000,
    "---\n" + "a: b\n" * 20_000 + "---\n", "---\nru:\n" + "  - \"\n" * 20_000 + "---\n",
])
def test_hostile_files_are_read_in_linear_time(text):
    start = time.perf_counter()
    note = notes.parse(text)
    notes.dump(note)
    notes.rewrite(text, {"status": "outdated"})
    assert time.perf_counter() - start < 15
