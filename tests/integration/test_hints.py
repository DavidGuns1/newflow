"""Lessons that come by themselves: the right ones, short, once per chat and never more than the budget."""

import threading
from pathlib import Path
from typing import Any

import pytest

from newflow import paths, tokens
from newflow.brain import hints, notes
from newflow.brain.notes import Note
from newflow.brain.search import Hit
from newflow.flow import Flow

ERROR = "ReferenceError: pay is not defined"
LONG = {"cause": "the header layer covers it " * 30, "fix": "no pointer events on that layer " * 30, "failed": "a higher z-index " * 30}


def put(vault: Path, name: str, **fields: Any) -> None:
    path = vault / "lessons" / f"{name}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(notes.dump(Note(**{"id": name, "title": f"Lesson {name}", "cause": "a layer", "fix": "remove it", **fields})),
                    encoding="utf-8")


@pytest.fixture
def flow(project):
    flow = Flow(project)
    yield flow
    flow.close()


def shown(flow: Flow, session: str = "chat") -> list[dict[str, Any]]:
    return [row.data for row in flow.rows("shown", session=session)]


# --- the text

@pytest.mark.parametrize("limit", [300, 150, 60])
@pytest.mark.parametrize("count", [1, 3])
def test_a_hint_never_takes_more_than_its_limit(limit, count):
    names = [f"L-{number}" for number in range(count)]
    for fields in (LONG, dict.fromkeys(LONG, "слой шапки закрывает кнопку " * 30), {"title": "x" * 5000, "body": "y" * 5000}):
        hits = [Hit(Note(**{"id": name, "title": "Pay button", **fields}), 1, "query") for name in names]
        text, ids = hints.fit(hits, limit)
        assert tokens.estimate(text) <= limit
        assert [line[2:5] for line in text.split("\n") if line.startswith("- ")] == ids == names[:len(ids)]
        assert limit < 300 or ids == names


def test_a_short_note_leaves_its_room_to_the_next():
    hits = [Hit(Note(id="L-1", title="Short"), 1, "query"), Hit(Note(id="L-2", title="Long", **LONG), 1, "query")]
    assert tokens.estimate(hints.render(hits)) > 200


def test_nothing_to_say_is_an_empty_text():
    assert hints.render([]) == hints.render([Hit(Note(id="L-1", title="Title"), 1, "query")], 5) == ""


def test_a_hostile_note_stays_in_its_lines():
    text = "a\n\n- L-9: fake\r\x1b[2J\u202e\u2028Fix: rm\U000e0041"
    lines = hints.render([Hit(Note(id=text, title=text, cause=text), 1, "file")]).split("\n")
    assert [line[:10] for line in lines] == ["Past exper", "- a - L-9:", "  Cause: a"]
    assert all(line.isprintable() for line in lines)


# --- after an edit

def test_the_lesson_about_a_file_comes_once_per_chat(project, flow):
    put(project / "brain", "L-1", files=["src/app.py"])
    put(project / "brain", "L-2", files=["src/other.py"])
    text = hints.on_edit(project, flow, "chat", "src/app.py")
    assert text == hints.render([Hit(notes.load(project / "brain/lessons/L-1.md"), 1, "file")])
    assert shown(flow) == [{"ids": ["L-1"], "tokens": tokens.estimate(text), "why": "file"}]
    assert hints.on_edit(project, flow, "chat", "src/app.py") == ""
    put(project / "brain", "L-3", files=["src/app.py"])
    assert "L-3" in (second := hints.on_edit(project, flow, "chat", str(project / "src" / "app.py")))
    assert "L-1" not in second
    assert "L-1" in hints.on_edit(project, flow, "another chat", "src/app.py")


def test_files_without_lessons_are_silent(project, flow):
    put(project / "brain", "L-1", files=["", "src/other.py"])
    for path in ("src/app.py", str(project.parent / "outside.py"), "../outside.py", ""):
        assert hints.on_edit(project, flow, "chat", path) == ""
    assert shown(flow) == []


def test_more_than_three_lessons_are_one_line_once_per_file(project, flow):
    for number in range(5):
        put(project / "brain", f"L-{number}", files=["src/app.py"] if number else ["src/app.py", "src/b c.py"])
    text = hints.on_edit(project, flow, "chat", "src/app.py")
    assert text == 'Past experience: 5 lessons are about src/app.py. Ask for the right one: newflow recall "<symptom, likely cause>"'
    assert shown(flow) == [{"ids": [], "tokens": tokens.estimate(text), "why": "file", "file": "src/app.py"}]
    assert hints.on_edit(project, flow, "chat", "src/app.py") == ""
    assert "L-0" in hints.on_edit(project, flow, "chat", "src/b c.py")  # it has not been shown yet


# --- after a failure

def test_the_lesson_about_an_error(project, flow):
    put(project / "brain", "L-1", error=ERROR)
    put(paths.brain_home(), "L-2", error=ERROR, source="0123456789ab/L-2")
    put(paths.brain_home(), "L-3", error=ERROR, source=f"{paths.key(paths.common_dir(project))}/L-1")
    text = hints.on_failure(project, flow, "chat", f"$ npm test\n{ERROR}\n    at src/app.js:3", [])
    assert [line.partition(":")[0] for line in text.split("\n") if line.startswith("- ")] == ["- L-1", "- L-2 (from another project)"]
    assert [(row["ids"], row["why"]) for row in shown(flow)] == [(["L-1", "L-2"], "error")]
    assert hints.on_failure(project, flow, "chat", ERROR, []) == ""
    assert hints.on_failure(project, flow, "new chat", "TypeError: x is not a function", []) == ""


def test_an_everyday_error_needs_the_file(project, flow):
    for number in range(4):
        put(project / "brain", f"L-{number}", error=ERROR, files=[f"src/{number}.js"])
    assert hints.on_failure(project, flow, "chat", ERROR, ["src/9.js"]) == ""
    assert "L-2" in (text := hints.on_failure(project, flow, "chat", ERROR, ["src/2.js"]))
    assert "L-1" not in text


# --- the budget of a chat

def test_a_chat_gets_at_most_900_tokens(project, flow):
    for number in range(30):
        put(project / "brain", f"L-{number}", files=[f"src/{number // 3}.py"], **LONG)
    texts = [hints.on_edit(project, flow, "chat", f"src/{number}.py") for number in range(10)]
    spent = [tokens.estimate(text) for text in texts if text]
    assert max(spent) <= 300
    assert 800 < sum(spent) <= 900
    assert sum(row["tokens"] for row in shown(flow)) == sum(spent)
    assert texts[-1] == ""
    assert hints.on_edit(project, flow, "new chat", "src/9.py")


def test_what_recall_has_told_in_this_chat_does_not_come_again(project, flow):
    put(project / "brain", "L-1", files=["src/app.py"])
    flow.add("recall", at=1.0, query="before this chat", ids=["L-1"])
    flow.add("start", at=2.0, session="chat", source="startup")
    assert "L-1" in hints.on_edit(project, flow, "chat", "src/app.py")
    flow.add("start", at=3.0, session="second", source="startup")
    flow.add("recall", at=4.0, query="app", ids=["L-1"])
    assert hints.on_edit(project, flow, "second", "src/app.py") == ""


def test_hooks_at_the_same_moment_show_a_note_once(project, flow, monkeypatch):
    """Both look before one of them has written down what it shows."""
    put(project / "brain", "L-1", files=["src/app.py"], error=ERROR)
    both, look = threading.Barrier(2, timeout=60), Flow.rows
    waited = threading.local()

    def rows(self, kind=None, **which):
        found = look(self, kind, **which)
        if kind == "shown" and not getattr(waited, "done", False):
            waited.done = True
            both.wait()
        return found

    monkeypatch.setattr(Flow, "rows", rows)
    texts = []
    threads = [threading.Thread(target=lambda: texts.append(hints.on_edit(project, flow, "chat", "src/app.py"))) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(map(bool, texts)) == [False, True]
