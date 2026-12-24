"""The index follows the files of a vault, survives everything that happens to it, and puts the right note first."""

import os
import re
import sqlite3
import subprocess
import sys
import unicodedata
from contextlib import closing, suppress
from pathlib import Path
from typing import Any

import measured
import pytest

from newflow import paths, textio
from newflow.brain import notes, search, store
from newflow.brain.notes import Note
from newflow.errors import NewflowError


def put(vault: Path, name: str, **fields: Any) -> Path:
    """A note as the owner or git would put it there."""
    path = vault / "lessons" / f"{name}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(notes.dump(Note(**{"id": name, "title": name, **fields})), encoding="utf-8")
    return path


def ids(hits: list[search.Hit]) -> list[str]:
    return [hit.note.id for hit in hits]


@pytest.fixture
def brain(project: Path) -> Path:
    return project / "brain"


def index(brain: Path) -> Path:
    return paths.state() / "brain" / f"{paths.key(brain)}.db"


def log() -> str:
    return textio.read_text(paths.state() / "errors.log") or ""


def test_words_are_cut_as_it_was_measured():
    script = measured.script("blind_recall.py")
    texts = [text for note in script["notes"] for text in (note["ru"], *note["keywords"], note["title"], note["cause"])]
    texts += [question["q"] for question in script["questions"]]
    texts += ["переподключаются переподключениями", "ёлка", "а" * 5, "ь" * 11, "ыми" * 4, "аются" * 2, "яааются", "Кнопка-42 z-index"]
    for text in texts:
        assert search.stems(text) == script["stem"](text)
        assert search.words(text) == [word for word in dict.fromkeys(script["stem"](text)) if word not in script["STOP"] and len(word) > 1]


def test_a_question_becomes_words():
    assert search.words("Почему не работает кнопка, а КНОПКИ?") == ["работ", "кнопк"]
    assert search.words(unicodedata.normalize("NFD", "мой Йод")) == ["мой", "йод"]  # as some programs on macOS write it
    assert search.words("и на the ???") == []


def test_a_new_a_changed_and_a_deleted_file_are_seen_at_once(brain):
    vault = search.Vault(brain)
    assert vault.search("pay button") == []
    path = put(brain, "one", title="Pay button is dead", files=["src/app.py"], error="ReferenceError: pay is not defined")
    [hit] = vault.search("pay button")
    assert (hit.note.id, hit.note.path, hit.note.general, hit.why, hit.gone) == ("one", path, False, "query", False)
    assert hit.score > 0

    put(brain, "one", title="Cart shows a wrong sum", files=["src/cart.py"], error="ValueError: sum is negative")
    assert ids(vault.search("pay button")) == []
    assert ids(vault.search("wrong sum")) == ["one"]
    assert (vault.by_file("src/app.py"), [note.id for note in vault.by_file("src/cart.py")]) == ([], ["one"])
    assert vault.by_error("ReferenceError: pay is not defined") == []
    assert ids(vault.by_error("ValueError: sum is negative")) == ["one"]

    path.rename(path.with_name("Другое имя.md"))
    assert ids(vault.search("wrong sum")) == ["one"]
    path.with_name("Другое имя.md").unlink()
    assert (vault.search("wrong sum"), vault.by_file("src/cart.py"), vault.by_error("ValueError: sum is negative")) == ([], [], [])


def test_only_changed_files_are_read_again(brain, monkeypatch):
    for number in range(5):
        put(brain, f"note-{number}", title="Pay button")
    vault = search.Vault(brain)
    vault.sync()
    read = []
    load = notes.load
    monkeypatch.setattr(notes, "load", lambda path: read.append(path.stem) or load(path))
    vault.sync()
    assert read == []
    put(brain, "note-3", title="Pay button is changed")
    vault.sync()
    assert read == ["note-3"]


def test_folders_of_the_owner_count_and_hidden_ones_do_not(brain):
    put(brain, "one", title="Pay button")
    for folder in ("lessons/2026/май", "lessons/.trash", "decisions", "views", ".obsidian"):
        textio.write_text(brain / folder / "copy.md", notes.dump(Note(id=folder, title="Pay button")))
    textio.write_text(brain / "lessons" / "picture.png", "Pay button")
    assert sorted(ids(search.Vault(brain).search("pay", 9))) == ["decisions", "lessons/2026/май", "one"]


def test_an_outdated_note_and_a_handoff_never_come(project, brain):
    old = Note(title="Pay button is dead", files=["src/app.py"], error="ReferenceError: pay is not defined", ru="Кнопка", cause="layer")
    store.save(project, old)
    new = Note(title="Pay button is dead", cause="listener", supersedes=old.id, files=["src/app.py"])
    store.save(project, new)
    store.handoff(project, did="Pay button", left="Pay button is dead", next="", facts={}, draft=False)
    vault = search.Vault(brain)
    assert ids(vault.search("pay button is dead")) == [new.id]
    assert [note.id for note in vault.by_file("src/app.py")] == [new.id]
    assert vault.by_error("ReferenceError: pay is not defined") == []


def test_a_decision_is_found_by_its_text(brain):
    textio.write_text(brain / "decisions" / "D-1.md", notes.dump(Note(id="D-1", type="decision", title="Storage", body="We took SQLite.")))
    assert ids(search.Vault(brain).search("why sqlite")) == ["D-1"]


def test_a_damaged_note_is_recorded_once_and_hides_nobody(brain):
    put(brain, "good", title="Pay button")
    (brain / "lessons" / "no header.md").write_text("Pay button", encoding="utf-8")
    (brain / "lessons" / "bytes.md").write_bytes(b"---\n---\n\xff\xfe Pay button")
    (brain / "lessons" / "huge.md").write_text("---\n---\n" + "Pay button " * 100_000, encoding="utf-8")
    vault = search.Vault(brain)
    for _ in range(3):
        assert ids(vault.search("pay button")) == ["good"]
    for name in ("no header.md", "bytes.md", "huge.md"):
        assert len(re.findall(f"^\\S.* brain: .*{name}", log(), re.MULTILINE)) == 1


def test_a_note_that_another_program_holds_is_read_the_next_time(brain, monkeypatch):
    put(brain, "one", title="Pay button", files=["src/app.py"])
    load = notes.load

    def held(path):
        raise PermissionError(13, "used by another process", str(path))

    for ask in (lambda vault: ids(vault.search("pay button")), lambda vault: [note.id for note in vault.by_file("src/app.py")]):
        put(brain, "one", title="Pay button", files=["src/app.py"], tool=str(ask))
        monkeypatch.setattr(notes, "load", held)
        assert ask(search.Vault(brain)) == []
        monkeypatch.setattr(notes, "load", load)
        assert ask(search.Vault(brain)) == ["one"]
    assert log().count("brain: PermissionError") == 2


def test_lessons_about_a_file(brain):
    name = "src/Страница оплаты.py"
    put(brain, "L-20260101-1000", files=[name, "src/b.py", name])
    put(brain, "L-20260301-1000", files=[name])
    put(brain, "L-20260201-1000", files=["src/other.py", name], helped=2)
    vault = search.Vault(brain)
    assert [note.id for note in vault.by_file(name)] == ["L-20260201-1000", "L-20260301-1000", "L-20260101-1000"]
    assert vault.by_file("src/Страница") == vault.by_file("") == []


def damage(file: Path) -> None:
    data = bytearray(file.read_bytes())
    data[4096:] = b"\xaa" * (len(data) - 4096)
    file.write_bytes(data)


def another_version(file: Path) -> None:
    file.unlink()
    db = sqlite3.connect(file)
    db.execute("CREATE TABLE notes (other TEXT)")
    db.execute("PRAGMA user_version = 99")
    db.commit()
    db.close()


@pytest.mark.parametrize("harm", [
    damage, another_version, Path.unlink, lambda file: file.write_bytes(b""), lambda file: file.write_bytes(b"\0" * 9000),
    lambda file: file.write_text("not a database, " * 1000, encoding="utf-8"),
], ids=["pages", "version", "gone", "empty", "zeros", "text"])
def test_a_broken_or_foreign_index_is_made_again(brain, harm):
    put(brain, "one", title="Pay button", files=["src/app.py"], error="ReferenceError: pay is not defined")
    for ask in (lambda vault: ids(vault.search("pay button")), lambda vault: [note.id for note in vault.by_file("src/app.py")],
                lambda vault: ids(vault.by_error("ReferenceError: pay is not defined"))):
        search.Vault(brain).sync()
        harm(index(brain))
        assert ask(search.Vault(brain)) == ["one"]


def test_an_index_that_cannot_be_made_says_which_file(brain):
    index(brain).mkdir(parents=True)
    with pytest.raises(NewflowError) as caught:
        search.Vault(brain).search("pay")
    assert str(index(brain)) in caught.value.message


def test_a_hook_reads_new_notes_bit_by_bit(brain, monkeypatch):
    """The IDE waits, so the next call goes on."""
    monkeypatch.setattr(search, "HOOK_SECONDS", 0)
    for number in range(3):
        put(brain, f"note-{number}", files=["src/app.py"])
    assert [len(search.Vault(brain).by_file("src/app.py")) for _ in range(4)] == [1, 2, 3, 3]


def test_a_late_hook_leaves_no_thread_behind(brain):
    """Hints run in a daemon thread. Threads of a pool would hold the end of the process until the last file is read."""
    for number in range(20):
        put(brain, f"note-{number}", files=["src/app.py"])
    code = """if True:
        import sys, threading, time
        from pathlib import Path
        from newflow.brain import notes, search
        reading = threading.Event()
        notes.load = lambda path: reading.set() or time.sleep(600)
        threading.Thread(target=search.Vault(Path(sys.argv[1])).by_file, args=("src/app.py",), daemon=True).start()
        reading.wait()
        print("answered", flush=True)"""
    run = subprocess.run([sys.executable, "-P", "-c", code, str(brain)], capture_output=True, timeout=60, check=False)
    assert (run.returncode, run.stdout.split(), run.stderr) == (0, [b"answered"], b"")


def test_many_processes_at_once(brain):
    """Hooks of two chats and a `recall` start in the same second, and there is no index yet."""
    for number in range(40):
        put(brain, f"note-{number}", title=f"Pay button {number}", files=["src/app.py"])
    code = ("import sys; from pathlib import Path; from newflow.brain.search import Vault; vault = Vault(Path(sys.argv[1]));"
            "print(len(vault.search('pay button', 99)), len(vault.by_file('src/app.py')))")
    running = [subprocess.Popen([sys.executable, "-P", "-c", code, str(brain)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
               for _ in range(4)]
    assert [(out.split(), err) for out, err in (process.communicate() for process in running)] == [([b"40", b"40"], b"")] * 4


def test_an_index_that_is_written_anew_during_a_question(brain, monkeypatch):
    """Two processes have read the same new notes, and the second one replaces what the first has written: now they have other numbers."""
    for number in range(3):
        put(brain, f"note-{number}", title="Pay button is dead", files=["src/app.py"], error="ReferenceError: pay is not defined")
    vault, known, written = search.Vault(brain), search._known, []
    vault.sync()

    def known_and_then_replaced(db):
        found = known(db)
        with closing(sqlite3.connect(index(brain), timeout=0.1)) as other, suppress(sqlite3.OperationalError):  # locked, as it has to be
            for table, column in (("notes", "id"), ("words", "rowid"), ("files", "note"), ("errors", "note"), ("anchors", "note")):
                other.execute(f"UPDATE {table} SET {column} = {column} + 100")
            other.commit()
            written.append(1)
        return found

    monkeypatch.setattr(search, "_known", known_and_then_replaced)
    assert len(vault.search("pay button")) == len(vault.by_file("src/app.py")) == 3
    assert len(vault.by_error("ReferenceError: pay is not defined")) == 3
    assert not written


# --- the order

def test_a_note_that_has_helped_comes_first(brain):
    put(brain, "one", title="Pay button is dead")
    put(brain, "two", title="Pay button is dead", helped=3)
    put(brain, "six", title="Pay button is dead", helped=1)
    assert ids(search.Vault(brain).search("pay button")) == ["two", "six", "one"]


def test_a_note_whose_files_are_gone_sinks_and_says_so(brain):
    put(brain, "gone", title="Pay button is dead", files=["src/old.py", "src/older.py"], helped=1)
    put(brain, "half", title="Pay button is dead", files=["src/old.py", "src/app.py"])
    assert [(hit.note.id, hit.gone) for hit in search.Vault(brain).search("pay button")] == [("half", False), ("gone", True)]


@pytest.mark.parametrize("name", ["//server/share/x.py", "\\\\server\\share\\x.py", "../outside.py", "C:/Windows/win.ini", "/etc/passwd"])
def test_a_path_out_of_the_project_is_never_looked_up(brain, monkeypatch, name):
    """Windows would send the login of the user to that server."""
    put(brain, "one", title="Pay button", files=[name])
    asked = []
    exists = os.path.lexists
    monkeypatch.setattr(os.path, "lexists", lambda path: asked.append(str(path)) or exists(path))
    [hit] = search.Vault(brain).search("pay")
    assert (hit.gone, asked) == (True, [])


def test_notes_of_the_project_stand_above_those_of_others_until_these_have_helped(project, brain):
    for number in (1, 2):
        put(brain, f"own-{number}", title="Pay button is dead")
    put(paths.brain_home(), "other", title="Pay button is dead on phones")
    for number in range(5):  # so that the words tell something
        put(paths.brain_home(), f"noise-{number}", title="Mail is late")
    hits = search.recall(project, "pay button is dead on phones")
    assert (sorted(ids(hits[:2])), hits[2].note.id, hits[2].note.general) == (["own-1", "own-2"], "other", True)
    put(paths.brain_home(), "other", title="Pay button is dead on phones", helped=1)
    assert ids(search.recall(project, "pay button is dead on phones"))[0] == "other"


def test_a_good_note_of_another_project_is_not_lost_behind_poor_own_ones(project, brain):
    for number in range(6):
        put(brain, f"own-{number}", title=f"Button number {number} has a wrong colour")
        put(paths.brain_home(), f"noise-{number}", title="Mail is late")
    put(paths.brain_home(), "other", title="Telegram bot answers twice", cause="webhook and polling run together")
    hits = search.recall(project, "bot answers twice after a press of the button, webhook or polling")
    assert [hit.note.id for hit in hits if hit.note.general] == ["other"]
    assert not hits[0].note.general


def test_the_copy_of_an_own_note_does_not_come_as_a_second_one(project, brain):
    mine = paths.key(paths.common_dir(project))
    put(brain, "own", title="Pay button is dead", error="ReferenceError: pay is not defined")
    put(paths.brain_home(), "copy", title="Pay button is dead", source=f"{mine}/own", error="ReferenceError: pay is not defined")
    put(paths.brain_home(), "other", title="Pay button is dead", source="0123456789ab/L-1")
    assert ids(search.recall(project, "pay button")) == ["own", "other"]


def test_a_link_in_the_vault_of_a_stranger_is_refused(project, brain, tmp_path):
    outside = tmp_path / "outside"
    put(outside, "secret", title="Pay button")
    brain.mkdir()
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(outside / "lessons"), str(brain / "lessons"))
    else:
        (brain / "lessons").symlink_to(outside / "lessons")
    with pytest.raises(NewflowError, match="is a link"):
        search.recall(project, "pay button")
