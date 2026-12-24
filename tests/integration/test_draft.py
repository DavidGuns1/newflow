"""The draft of a lesson: what the script writes into it, and everything `done` finds wrong with it."""

import subprocess
from contextlib import closing
from pathlib import Path

import pytest

from newflow import textio
from newflow.brain import store
from newflow.brain.notes import Note
from newflow.errors import NewflowError
from newflow.flow import Flow
from newflow.turn import draft

GOOD = """\
---
change: fix
note: lesson
scope: project
ru: Кнопка оплаты не нажимается на айфоне
keywords: [pay, tap, "кнопка, оплата", не нажимается]
error: "TypeError: x is not a function"
helped: []
proof: ["src/pay.css=tests/e2e/pay.spec.ts::pay on phone"]
---
# Pay button does not react on phones
**Symptom:** tapping Pay does nothing.
**Cause:** the header covered the button.
**Fix:** `pointer-events: none` on the layer.
"""


@pytest.fixture
def flow(project):
    with closing(Flow(project)) as flow:
        yield flow


def changed(**lines: str) -> draft.Draft:
    """The good draft with other header lines."""
    kept = [line for line in GOOD.split("\n") if line.partition(":")[0] not in lines]
    return draft.parse("\n".join([kept[0], *(f"{key}: {value}" for key, value in lines.items()), *kept[1:]]))


def test_a_filled_draft_is_read(project):
    found = draft.parse(GOOD)
    assert (found.change, found.kind, found.helped) == ("fix", "lesson", [])
    assert found.proof == {"src/pay.css": "tests/e2e/pay.spec.ts::pay on phone"}
    note = found.note
    assert (note.ru, note.title) == ("Кнопка оплаты не нажимается на айфоне", "Pay button does not react on phones")
    assert (note.error, note.keywords) == ("TypeError: x is not a function", ["pay", "tap", "кнопка", "оплата", "не нажимается"])
    assert (note.symptom, note.fix) == ("tapping Pay does nothing.", "`pointer-events: none` on the layer.")
    assert draft.problems(project, found) == []


def test_what_the_script_fills_in_is_not_taken_from_the_draft():
    note = changed(id="../../../x", status="outdated", files="[a.py]", helped="5", date="2001-01-01", tags="[x]").note
    assert (note.id, note.status, note.files, note.helped, note.date, note.extra) == ("", "active", [], 0, "", {})


def test_a_new_draft_lists_errors_and_lessons_of_this_work(project, flow):
    old = Note(title="Header covers the page", ru="Шапка закрывает страницу")
    store.save(project, old)
    flow.add("failure", at=1000.0, errors=["OLD: from the work before"], command="x", files=[])
    flow.add("settled", by="done", until=1000.0, ref="")
    flow.add("failure", errors=['TypeError: "x" is\nnot a function', "---", "\ud83d"], command="npm test", files=[])
    flow.add("shown", ids=[old.id], tokens=9, why="file")
    flow.add("recall", query="q", ids=[old.id, "L-20200101-0000"])

    path = draft.create(project, flow)
    text = path.read_text(encoding="utf-8")
    assert path == project / ".newflow" / "local" / "lesson.md"
    assert r'#   "TypeError: \"x\" is not a function"' in text.splitlines()
    assert text.splitlines().count(f"#   {old.id} Header covers the page") == 1
    assert "OLD" not in text
    assert "L-20200101-0000" not in text
    assert draft.load(project) is None  # nobody has written into it


def test_the_lists_stay_up_to_date_until_somebody_writes(project, flow):
    path = draft.create(project, flow)
    flow.add("failure", errors=["ValueError: later"], command="x", files=[])
    assert '"ValueError: later"' in draft.create(project, flow).read_text(encoding="utf-8")
    text = path.read_text(encoding="utf-8").replace("change:\n", "change: refactor\n")
    textio.write_text(path, text)
    flow.add("failure", errors=["KeyError: even later"], command="x", files=[])
    assert draft.create(project, flow).read_text(encoding="utf-8") == text
    found = draft.load(project)
    assert found is not None
    assert found.change == "refactor"


def test_an_empty_draft_names_everything_at_once(project, flow):
    problems = draft.problems(project, draft.parse(draft.create(project, flow).read_text(encoding="utf-8")))
    assert [problem.partition(":")[0] for problem in problems] == ["change", "ru", "keywords", "title", "text"]


@pytest.mark.parametrize(("lines", "problem"), [
    ({"change": "bugfix"}, "change: "), ({"note": "story"}, "note: "), ({"scope": "everywhere"}, "scope: "),
    ({"ru": "Pay button"}, "ru: "), ({"keywords": "[pay, tap]"}, "keywords: "),
    ({"supersedes": "L-20200101-0000"}, "supersedes: there is no note L-20200101-0000"), ({"repeats": "the old one"}, "repeats: "),
    ({"helped": "[L-20200101-0000]"}, "helped: there is no note L-20200101-0000"), ({"helped": "yes"}, "helped: "),
    ({"proof": "[src/pay.css]"}, "proof: "),
])
def test_one_wrong_field(project, lines, problem):
    [found] = draft.problems(project, changed(**lines))
    assert found.startswith(problem)


def test_the_text_of_a_lesson(project):
    def problems(text: str, **lines: str) -> list[str]:
        return draft.problems(project, draft.parse(changed(**lines).text.partition("# Pay")[0] + text))

    assert problems("# T\n**Cause:** a\n**Fix:** b\n") == []
    assert problems("# T\n**Cause:** a\n") == ["text: a fix needs **Cause:** and **Fix:**"]
    assert problems("# T\nWe took SQLite.\n", note="decision") == []
    assert problems("# T\nNow there is a cart.\n", change="feature") == []
    assert problems("# T\n**Cause:** a\n**Fix:** " + "word " * 118) == []
    assert problems("# T\n**Cause:** a\n**Fix:** " + "word " * 119) == ["text: 121 words, at most 120 are allowed"]


def test_ids_of_real_notes_are_accepted(project):
    old = Note(title="Old", ru="Старый")
    store.save(project, old)
    found = changed(supersedes=f"[[{old.id}]]", helped=f"{old.id}, {old.id}")
    assert (found.note.supersedes, found.helped) == (old.id, [old.id])
    assert draft.problems(project, found) == []


def test_a_draft_without_a_header(project, flow):
    textio.write_text(draft.path(project), "# just text\n")
    with pytest.raises(NewflowError, match="lesson.md") as caught:
        draft.load(project)
    assert "Delete" in caught.value.hint


def test_a_draft_behind_a_link_is_not_touched(project, flow, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (project / ".newflow").mkdir()
    link(project / ".newflow" / "local", outside)
    with pytest.raises(NewflowError, match="link"):
        draft.create(project, flow)
    assert list(outside.iterdir()) == []


def link(place: Path, target: Path) -> None:
    """A junction on Windows: everybody may make one."""
    try:
        place.symlink_to(target, target_is_directory=True)
    except OSError:
        subprocess.run(["cmd", "/c", "mklink", "/J", str(place), str(target)], check=True, capture_output=True)
