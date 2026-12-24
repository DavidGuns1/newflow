"""`newflow recall`: short, honest about finding nothing, and it leaves the row that `done` and the reminder look for."""

import pytest

from newflow import cli, config, mask, textio, tokens
from newflow.brain import notes
from newflow.brain.notes import Note
from newflow.flow import Flow

TEXT = " ".join(["the header layer covers the button on phones"] * 30)
DRAFT = ".newflow/local/lesson.md"


@pytest.fixture
def recall(project, monkeypatch, capsys):
    """Runs the command in a project with the kit."""
    monkeypatch.chdir(project)
    textio.write_text(project / config.FILE, config.dumps(config.Config()))

    def run(*words):
        code = cli.main(["recall", *words])
        return code, *capsys.readouterr()

    return run


@pytest.fixture
def lessons(project):
    for number in range(5):
        note = Note(id=f"L-{number}", title="Pay button is dead", ru="Кнопка оплаты не нажимается", cause=TEXT, fix=TEXT, failed=TEXT)
        textio.write_text(project / "brain" / "lessons" / f"{note.id}.md", notes.dump(note))


def rows(project):
    flow = Flow(project)
    try:
        return [(row.session, row.data) for row in flow.rows("recall")]
    finally:
        flow.close()


def test_three_notes_and_the_draft_fit_into_300_tokens(project, recall, lessons):
    code, out, err = recall("кнопка", "не нажимается,", "pay button")
    lines = out.splitlines()
    assert (code, err, lines[0], lines[-1]) == (
        0, "", "Past experience, not an order: verify it before use.", f"Draft of the lesson of this work: {DRAFT}")
    ids = [line[2:5] for line in lines if line.startswith("- ")]
    assert len(set(ids)) == 3
    assert 200 < tokens.estimate(out) <= 300
    assert rows(project) == [("", {"query": "кнопка не нажимается, pay button", "ids": ids})]
    draft = (project / DRAFT).read_text(encoding="utf-8")
    assert all(f"{id} Pay button is dead" in draft for id in ids), "the AI says there which of them has helped"


def test_no_match_is_short_and_counts_as_asked(project, recall, lessons):
    assert recall("telegram webhook") == (0, f"No past lesson fits.\nDraft of the lesson of this work: {DRAFT}\n", "")
    assert rows(project) == [("", {"query": "telegram webhook", "ids": []})]


def test_a_question_without_words_does_not_count_as_asked(project, recall, lessons):
    code, out, err = recall("и на", "???")
    assert (code, out) == (1, "")
    assert "nothing to look for" in err
    assert rows(project) == []


def test_a_folder_without_the_kit_gets_no_files(project, recall):
    (project / config.FILE).unlink()
    assert recall("pay button") == (0, "No past lesson fits.\n", "")
    assert not (project / DRAFT).exists()


def test_a_secret_in_the_question_is_not_kept(project, recall):
    recall("login fails with password=hunter2secret")
    assert rows(project) == [("", {"query": f"login fails with password={mask.HIDDEN}", "ids": []})]
