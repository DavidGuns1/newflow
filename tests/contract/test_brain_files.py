"""Files around the notes that others read: the owner in Obsidian, `doctor`, the start of a chat."""

import json
import re
import time

from newflow import cli, paths, textio
from newflow.brain import notes, store, views
from newflow.brain.notes import Note

VIEWS = ["Активные", "Не закончено", "Помогли", "Устаревшие"]


def test_the_stored_result_of_a_check(project, monkeypatch, capsys):
    textio.write_text(project / "brain" / "lessons" / "bad.md", "no header")
    monkeypatch.chdir(project)
    before = time.time()
    assert cli.main(["brain", "check"]) == 0
    stored = json.loads((paths.project_state(project) / "brain-check.json").read_text(encoding="utf-8"))
    assert list(stored) == ["at", "findings"]
    assert before <= stored["at"] <= time.time()
    assert stored["findings"] == capsys.readouterr().out.splitlines() != []


def test_the_owner_gets_two_files_once(project):
    home, lessons = project / "brain" / "Home.md", project / "brain" / "views" / "Lessons.base"
    assert views.write(project) == [home, lessons]
    assert views.write(project) == []
    home.write_text("моё", encoding="utf-8")
    lessons.unlink()
    assert views.write(project) == [lessons]
    assert home.read_text(encoding="utf-8") == "моё"
    assert store.note_files(project / "brain") == []


def test_home_leads_to_every_table_and_names_every_folder(project):
    views.write(project)
    text = (project / "brain" / "Home.md").read_text(encoding="utf-8")
    assert re.findall(r"\[\[Lessons\.base#([^|]+)\|\1\]\]", text) == VIEWS
    assert re.findall(r"^- `(\w+)/`", text, re.MULTILINE) == list(store.FOLDERS)
    assert "[[log|" in text


def test_the_tables_use_keys_and_states_that_the_notes_have(project):
    views.write(project)
    text = (project / "brain" / "views" / "Lessons.base").read_text(encoding="utf-8")
    assert re.findall(r"^    name: (.+)$", text, re.MULTILINE) == VIEWS
    assert "\t" not in text

    keys = {*notes.ALWAYS, *notes.WHEN_SET}
    formulas = set(re.findall(r"^  (\w+): '.+'$", text, re.MULTILINE))
    columns = re.findall(r"^      - (?:property: )?([\w.]+)$", text, re.MULTILINE)
    titles = re.findall(r"^  ([\w.]+):\n    displayName: [А-Я]", text, re.MULTILINE)
    assert columns
    for name in (*columns, *titles):
        kind, _, key = name.partition(".")
        assert key in {"note": keys, "formula": formulas, "file": {"name"}}[kind], name
    assert set(columns) <= {*titles, "file.name"}  # every column has a Russian title
    expressions = " ".join(re.findall(r"'(.+)'", text))
    assert set(re.findall(r"\b([a-z_]+) (?:==|!=|>)", expressions)) <= keys

    store.handoff(project, did="", left="a", next="", facts={}, draft=False)
    store.handoff(project, did="", left="b", next="", facts={}, draft=True)
    store.save(project, Note(id="L-20261224-0001"))
    store.save(project, Note(id="L-20261224-0002", supersedes="L-20261224-0001"))
    states = {notes.load(file).status for file in store.note_files(project / "brain")}
    assert states == set(re.findall(r'status == "(\w+)"', text))
