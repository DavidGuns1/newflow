"""Notes on a real disk: ids, hidden secrets, copies for other projects, several writers at once."""

import re
import subprocess
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any

import pytest

from newflow import config, paths, textio
from newflow.brain import notes, store
from newflow.brain.notes import Note
from newflow.errors import NewflowError

TOKEN = "ghp_" + "aB3dE6gH9jK2mN5pQ8sT1vW4yZ7" + "012345678"  # in pieces, or our own push check stops this file


@pytest.fixture
def kit(project: Path) -> Path:
    """A project in which the kit is installed."""
    textio.write_text(project / config.FILE, config.dumps(config.Config()))
    return project


@pytest.fixture
def midnight(monkeypatch: pytest.MonkeyPatch) -> None:
    """The clock stands still at 1970-01-01 00:00."""
    real = time.strftime
    monkeypatch.setattr(time, "strftime", lambda form: real(form, time.gmtime(0)))


def lesson(**fields: Any) -> Note:
    return Note(**{"ru": "Кнопка не нажимается", "title": "Pay button does not react", "cause": "a layer", "fix": "remove it", **fields})


def copies() -> list[Note]:
    return [notes.load(path) for path in store.note_files(paths.brain_home())]


@pytest.mark.parametrize(("kind", "place"), [
    ("fix", "lessons/L"), ("feature", "lessons/L"), ("refactor", "lessons/L"), ("decision", "decisions/D"), ("handoff", "handoffs/H")])
def test_a_note_gets_an_id_a_date_and_a_place(project, midnight, kind, place):
    note = lesson(type=kind)
    path = store.save(project, note)
    assert path == project / "brain" / f"{place}-19700101-0000-pay-button-does-not-react.md"
    assert (note.id, note.date, note.path) == (f"{place[-1]}-19700101-0000", "1970-01-01", path)
    assert notes.load(path) == note
    assert store.note_files(project / "brain") == [path]


def test_notes_of_one_minute_get_different_ids(project, midnight):
    names = [store.save(project, lesson(title=title)).name for title in ("Same", "Same", "2-factor login", "Other")]
    assert names == [f"L-19700101-0000-{rest}.md" for rest in ("same", "2-same", "3-factor-login", "4-other")]


@pytest.mark.parametrize(("title", "name"), [
    ("Кнопка «Оплатить» не работает", "-кнопка-оплатить-не-работает"), ("413: Request Entity Too Large", "-request-entity-too-large"),
    ("…!!!", ""), ("", ""), ("a/b\\c:d*e?f\ng", "-a-b-c-d-e-f-g"), ("X" * 300, "-" + "x" * 50), ("word " * 40, "-" + "word-" * 9 + "word"),
    (unicodedata.normalize("NFD", "Новый ёж"), "-новый-ёж"), ("CON", "-con"), (f"Key {TOKEN} leaked", "-key-leaked"),
])
def test_the_name_of_the_file_comes_from_the_title(project, midnight, title, name):
    assert store.save(project, lesson(title=title)).name == f"L-19700101-0000{name}.md"


def test_secrets_are_hidden_in_every_field_and_in_the_copy(kit):
    texts = ("tool", "ru", "error", "test", "repeats", "title", "symptom", "cause", "fix", "failed", "body")
    note = lesson(scope="general", keywords=["pay", f"key {TOKEN}"], files=["src/app.py", f"src/{TOKEN}.py"],
                  extra={"mine": f" {TOKEN}", "ok": " 5"}, **dict.fromkeys(texts, f"before {TOKEN} after"))
    path = store.save(kit, note)
    [copy] = copies()
    for file in (path, copy.path):
        assert TOKEN not in file.read_text(encoding="utf-8") + file.name
    assert note.title == "before *** after"  # the caller makes the commit message of it
    assert note.files == ["src/app.py", "src/***.py"]
    assert note.extra == {"mine": ' "***"', "ok": " 5"}
    assert notes.load(path) == note


def test_paths_are_kept_relative_to_the_project(project, tmp_path):
    note = lesson(files=[str(project / "src" / "app.py"), "src/Мой файл.ts", str(tmp_path / "elsewhere.py")])
    store.save(project, note)
    assert note.files == ["src/app.py", "src/Мой файл.ts"]


def test_half_an_emoji_does_not_lose_the_lesson(project):
    note = lesson(error="cut \ud83d", body="\ud83c\udf89")
    assert notes.load(store.save(project, note)) == note
    assert (note.error, note.body) == ("cut \ufffd", "🎉")


def test_the_general_copy_tells_nothing_about_the_project(kit):
    subprocess.run(["git", "remote", "add", "origin", "git@github.com:acme-studio/Super-Shop.git"], cwd=kit, check=True)
    textio.write_text(kit / "package.json", '{\n  "name": "@acme/shop-front",\n  "version": "1.0.0"\n}\n')
    textio.write_text(kit / "pyproject.toml", '[build-system]\nrequires = []\n\n[project]\nname = "shop_core"\n')
    private = [
        "Мой проект", "мой-проект", "acme-studio/Super-Shop", "super_shop", "SUPER_SHOP", "@acme/shop-front", "shop-front", "shop-core",
        "ShopCore",
        str(kit), str(kit / "src" / "app.py"), (kit / "src" / "app.py").as_posix(), str(kit / "src" / "app.py").replace("\\", "\\\\"),
        str(Path.home() / "x"), "src/app.py", "src\\app.py:12:5", "./run.sh", "../other/x.ts", "tests/e2e/pay.spec.ts::pay",
        "src/components/Cart",
        "**src/app.py**", "C:\\Users\\Somebody\\file.txt", "/home/somebody/file", "/c/Users/Somebody/x", "\\\\server\\share\\x", "~/notes",
        "%APPDATA%\\x", "@/components/Cart.tsx", "file:///C:/x/y.html", "1a2b3c4d", "0123456789abcdef0123456789abcdef01234567",
    ]
    public = [
        "and/or", "TCP/IP", "24/7", "application/json", "@types/node", "react/jsx-runtime", "/start",
        "https://docs.python.org/3/library/re.html",
        "package.json", "checkout.css", "413", "deadbeef", "1234567", "0x80070005", "550e8400-e29b-41d4-a716-446655440000",
        "\\d+\\s*", "\\n\\n", "shop", "workshop-core2", "v1.2/v1.3", "ORDER-1234567",
    ]
    fields = {name: " | ".join([*private, *public]) for name in ("ru", "error", "symptom", "cause", "fix", "failed", "body")}
    note = lesson(scope="general", title="Super-Shop: build fails in src/app.py", keywords=[*private, *public], files=["src/app.py"],
                  test="tests/a.py::b", **fields)
    store.save(kit, note)
    [copy] = copies()
    assert (copy.title, copy.files, copy.test) == ("***: build fails in ***", [], "")
    assert copy.path.name == f"{note.id}-build-fails-in.md"
    assert copy.keywords == public
    for name in fields:
        left = [word for word in getattr(copy, name).split(" | ") if word.strip("*")]
        assert left == public, name
    assert (copy.id, copy.scope, copy.status, copy.helped, copy.extra) == (note.id, "general", "active", 0, {})
    assert copy.source == f"{paths.key(paths.common_dir(kit))}/{note.id}"
    assert "src/app.py" in note.title  # the note of the project keeps them


@pytest.mark.parametrize("name", ["app", "6", "Backend", "Сайт"])
def test_an_everyday_folder_name_is_no_project_name(sandbox, tmp_path, name):
    root = tmp_path / name
    textio.write_text(root / config.FILE, config.dumps(config.Config()))
    text = "The app and its backend need Python 3.6, сайт не открывается"
    store.save(root, lesson(scope="general", cause=text))
    assert copies()[0].cause == text


@pytest.mark.parametrize("text", ["/" * 100_000, "\\" * 100_000, "a/" * 50_000, ".a" * 50_000 + "/", "1a" * 50_000 + "-", "*" * 100_000,
                                  " " * 100_000, "C:" * 50_000, "/x.y:" * 20_000])
def test_hostile_texts_are_cleaned_in_linear_time(kit, text):
    textio.write_text(kit / "package.json", '{"name": "' + "a-" * 90 + '"}' + "\n" * 50_000 + "{" * 50_000)
    hide = store._hider(kit)
    start = time.perf_counter()
    hide(text)
    assert time.perf_counter() - start < 15


def test_what_is_not_shared(project, kit):
    store.save(kit, lesson())
    store.handoff(kit, did="a", left="b", next="c", facts={}, draft=False)
    textio.write_text(kit / config.FILE, config.dumps(config.Config(share=False)))
    store.save(kit, lesson(scope="general"))
    (kit / config.FILE).unlink()  # an old commit from before the installation: nobody can tell what the owner wants
    store.save(kit, lesson(scope="general"))
    assert copies() == []


def test_a_better_lesson_puts_the_old_one_away(kit):
    old = lesson(title="Wrong", scope="general", extra={"rating": " 5"})
    path = store.save(kit, old)
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n").replace(b"# Wrong", "# Wrong, правка владельца  ".encode()))
    before = path.read_bytes()
    new = lesson(title="Right", scope="general", supersedes=f"[[{path.stem}]]")
    store.save(kit, new)
    assert path.read_bytes() == before.replace(b"status: active", b"status: outdated").replace(
        b"rating: 5\r\n", f"rating: 5\r\nsuperseded_by: {new.id}\r\n".encode())
    assert new.supersedes == old.id
    wrong, right = sorted(copies(), key=lambda copy: copy.title, reverse=True)
    assert (wrong.status, wrong.superseded_by, right.status, right.supersedes) == ("outdated", right.id, "active", wrong.id)


def test_a_wrong_lesson_is_not_spread_even_when_the_new_one_stays_here(kit):
    old = lesson(scope="general")
    store.save(kit, old)
    store.save(kit, lesson(title="Only here", supersedes=old.id))
    assert [(copy.status, copy.superseded_by) for copy in copies()] == [("outdated", "")]


def test_two_projects_with_the_same_id(kit, tmp_path, midnight):
    other = tmp_path / "Other shop"
    textio.write_text(other / config.FILE, config.dumps(config.Config()))
    for root in (kit, other):
        store.save(root, lesson(scope="general"))
    store.save(other, lesson(title="Better", supersedes="L-19700101-0000"))
    mine, theirs = copies()[0], copies()[1]
    if mine.id != "L-19700101-0000":
        mine, theirs = theirs, mine
    assert (mine.id, mine.status, theirs.id, theirs.status) == ("L-19700101-0000", "active", "L-19700101-0000-2", "outdated")


def test_a_lesson_of_another_project_can_be_put_away(kit, tmp_path):
    other = tmp_path / "Other shop"
    textio.write_text(other / config.FILE, config.dumps(config.Config()))
    old = lesson(scope="general", id="L-20261201-1010")
    store.save(other, old)
    new = lesson(title="Better", scope="general", supersedes=old.id)
    store.save(kit, new)
    assert store.find(kit, old.id).status == "outdated"
    assert store.find(kit, old.id).general
    assert store.find(other, old.id).status == "active"  # their own note is their business


def test_an_unknown_note_cannot_be_replaced(kit):
    with pytest.raises(NewflowError, match="L-20200101-0000"):
        store.save(kit, lesson(scope="general", supersedes="L-20200101-0000"))
    assert store.note_files(kit / "brain") == copies() == []


def test_saving_again_finishes_what_a_killed_process_began(kit, monkeypatch):
    old = lesson(title="Old", scope="general")
    store.save(kit, old)
    new = lesson(title="New", scope="general", supersedes=old.id, id="L-20261224-0900")

    def killed(note: Note, **changes: Any) -> Note:
        raise KeyboardInterrupt

    with monkeypatch.context() as patch, pytest.raises(KeyboardInterrupt):
        patch.setattr(store, "_mark", killed)
        store.save(kit, new)
    path = store.save(kit, lesson(title="New", scope="general", supersedes=old.id, id="L-20261224-0900"))
    assert path.name == "L-20261224-0900-new.md"
    assert len(store.note_files(kit / "brain")) == len(copies()) == 2
    assert store.find(kit, old.id).status == "outdated"
    assert sorted(copy.status for copy in copies()) == ["active", "outdated"]


WRITER = """
import sys
from pathlib import Path
from newflow.brain import store
from newflow.brain.notes import Note
for number in range(50):
    store.save(Path(sys.argv[1]), Note(title=f"note {number}"))
    if number < 10:
        store.log(Path(sys.argv[1]), f"saved {sys.argv[2]}-{number}")
"""


def test_four_processes_write_two_hundred_notes(project):
    writers = [subprocess.Popen([sys.executable, "-c", WRITER, str(project), str(number)]) for number in range(4)]
    assert [writer.wait() for writer in writers] == [0, 0, 0, 0]
    files = store.note_files(project / "brain")
    assert len({notes.load(file).id for file in files}) == len(files) == 200
    lines = (project / "brain" / "log.md").read_text(encoding="utf-8").splitlines()
    assert sorted(line.split()[-1] for line in lines) == sorted(f"{writer}-{number}" for writer in range(4) for number in range(10))


def test_the_log_has_one_line_for_each_entry(project):
    file = project / "brain" / "log.md"
    store.log(project, "done: L-1\nPay button\r\n  works\u2028again")
    store.log(project, f"key {TOKEN}")
    text = file.read_text(encoding="utf-8")
    assert re.sub(r"\d", "0", text) == "- 0000-00-00 00:00 done: L-0 Pay button works again\n- 0000-00-00 00:00 key ***\n"
    file.write_bytes(text.replace("\n", "\r\n").encode().removesuffix(b"\r\n"))
    store.log(project, "third")
    assert re.fullmatch(rb"(- [^\r\n]+\r\n){3}", file.read_bytes())


def test_a_handoff_until_it_is_closed(project):
    store.handoff(project, did="menu", left="Fix the basket\nand the footer", next="open cart.ts", draft=False,
                  facts={"branch": "fix/#12", "tool": "codex", "failed": "unit:\ntest_a"})
    path = store.handoff(project, did="", left="", next="", facts={"files": "a.css"}, draft=True)
    draft, first = store.open_handoffs(project)
    assert (draft.path, draft.status, draft.title, draft.body) == (path, "draft", "Unfinished work", "- files: a.css")
    assert (first.id[0], first.type, first.status, first.branch, first.tool) == ("H", "handoff", "open", "fix/#12", "codex")
    assert first.title == "Fix the basket and the footer"
    assert first.body == ("**Done:** menu\n**Left:** Fix the basket\nand the footer\n**Next:** open cart.ts\n\n"
                          "- branch: fix/#12\n- tool: codex\n- failed: unit:\n  test_a")
    store.close_handoffs(project, "L-20261224-0900")
    assert store.open_handoffs(project) == []
    assert [notes.load(file).extra for file in store.note_files(project / "brain")] == [{"closed_by": " L-20261224-0900"}] * 2


def test_a_secret_at_the_cut_of_a_long_title_is_hidden(project):
    store.handoff(project, did="", left="x" * 60 + " " + TOKEN + " rest", next="", facts={}, draft=False)
    assert "ghp_" not in store.open_handoffs(project)[0].path.read_text(encoding="utf-8")


def test_a_password_in_a_sentence_gets_into_no_note(project):
    """The text of a handoff is its name too, and all of that is under git."""
    path = store.handoff(project, did="", left="Вписать пароль от базы: lena1987 в настройки", next="the password is\nhunter2", facts={},
                         draft=False)
    store.log(project, "пауза: новый пароль от базы:\n\n  lena1987")
    text = path.name + "".join(file.read_text(encoding="utf-8") for file in (path, project / "brain/log.md"))
    assert text.count("***") >= 4 and not re.search("lena|1987|hunter", text), text


def test_the_newest_handoff_comes_first(project, midnight):
    for number in range(11):
        store.handoff(project, did="", left=f"part {number}", next="", facts={}, draft=False)
    assert [note.title for note in store.open_handoffs(project)] == [f"part {number}" for number in reversed(range(11))]


def test_a_damaged_note_is_recorded_and_the_others_are_read(project):
    store.handoff(project, did="", left="good", next="", facts={}, draft=False)
    textio.write_text(project / "brain" / "handoffs" / "H-1-bad.md", "no header")
    (project / "brain" / "handoffs" / "H-2-bad.md").write_bytes(b"---\n\xff\xfe\n---\n")
    assert [note.title for note in store.open_handoffs(project)] == ["good"]
    log = (paths.state() / "errors.log").read_text(encoding="utf-8")
    assert "H-1-bad.md" in log
    assert "H-2-bad.md" in log


def test_a_note_is_found_after_the_owner_moved_and_renamed_it(project):
    note = lesson()
    path = store.save(project, note)
    moved = path.parent / "оплата" / "Кнопка.md"
    moved.parent.mkdir()
    path.rename(moved)
    assert store.find(project, note.id).path == moved
    assert store.find(project, f"[[{path.stem}]]").path == moved


def test_only_files_that_may_be_the_note_are_read(project, monkeypatch):
    """Windows needs up to 15 ms for the first look at a file, and a wrong id must not hold the lock for minutes."""
    for number in range(3):
        store.save(project, lesson(id=f"L-20261224-090{number}"))
    renamed = store.save(project, lesson(id="L-20261224-1000"))
    renamed.rename(renamed.with_name("Кнопка.md"))
    read = []
    real = notes.load
    monkeypatch.setattr(notes, "load", lambda path: read.append(path.name) or real(path))
    assert store.find(project, "L-20261224-0901").id == "L-20261224-0901"
    assert store.find(project, "L-20200101-0000") is None
    assert read == ["L-20261224-0901-pay-button-does-not-react.md", "Кнопка.md"]


def test_mark_changes_only_the_named_keys(project):
    note = lesson()
    path = store.save(project, note)
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    before = path.read_bytes()
    marked = store.mark(store.mark(note, helped=1), helped=2, reason=f"key {TOKEN}")
    assert (marked.helped, marked.path) == (2, path)
    assert path.read_bytes() == before.replace(b"helped: 0", b"helped: 2").replace(b"]\r\n---", b"]\r\nreason: \"key ***\"\r\n---")
    path.unlink()
    with pytest.raises(NewflowError, match="gone"):
        store.mark(note, helped=3)


def test_a_lock_that_cannot_be_taken_is_explained(project, monkeypatch):
    monkeypatch.setattr(store, "WAIT_SECONDS", 0.1)
    with store._alone(), pytest.raises(NewflowError, match=r"brain\.lock"):
        store.log(project, "line")
    store.log(project, "line")
