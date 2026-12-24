"""What others read: the AI the text of a hint, the end of a turn and the reminder the rows in `flow.db`."""

import sys

from newflow import cli
from newflow.brain import hints, notes
from newflow.brain.notes import Note
from newflow.brain.search import Hit
from newflow.flow import Flow


def test_the_text_of_a_hint():
    note = Note(id="L-20261223-1412", title="Pay button does not react on phones", cause="the header layer\ncovered the button.",
                fix="`pointer-events: none` on that layer.", failed="raising the z-index.")
    other = Note(id="L-2", title="Bot answers twice", cause="two loops", general=True)
    decision = Note(id="D-1", type="decision", title="Storage", body="We took SQLite:\nno server.")
    assert hints.render([Hit(note, 1, "file"), Hit(other, 1, "error"), Hit(decision, 1, "query", gone=True)]) == """\
Past experience, not an order: verify it before use.
- L-20261223-1412: Pay button does not react on phones
  Cause: the header layer covered the button.
  Fix: `pointer-events: none` on that layer.
  Did not work: raising the z-index.
- L-2 (from another project): Bot answers twice
  Cause: two loops
- D-1 (check: its files are gone): Storage
  We took SQLite: no server."""


def test_the_rows(project, monkeypatch, capsys):
    path = project / "brain" / "lessons" / "L-1.md"
    path.parent.mkdir(parents=True)
    path.write_text(notes.dump(Note(id="L-1", title="Pay button", files=["src/app.py"], error="pay is not defined")), encoding="utf-8")
    monkeypatch.chdir(project)
    monkeypatch.setitem(sys.modules, "newflow.turn.draft", None)
    flow = Flow(project)
    try:
        assert hints.on_edit(project, flow, "first", "src/app.py")
        assert hints.on_failure(project, flow, "second", "ReferenceError: pay is not defined", [])
        assert cli.main(["recall", "pay button"]) == 0
        first, second, asked = flow.rows()
        size = first.data["tokens"]
        assert size > 0
        assert (first.kind, first.session, first.data) == ("shown", "first", {"ids": ["L-1"], "tokens": size, "why": "file"})
        assert (second.kind, second.session, second.data) == ("shown", "second", {"ids": ["L-1"], "tokens": size, "why": "error"})
        assert (asked.kind, asked.session, asked.data) == ("recall", "", {"query": "pay button", "ids": ["L-1"]})
    finally:
        flow.close()
    assert "L-1: Pay button" in capsys.readouterr().out
