"""The lock at the end of an answer, with real git and a real database: whom it asks to go on, how often, and when it lets go."""

import json
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from newflow import config, gitx, paths, textio, tokens
from newflow.brain import store
from newflow.checks import changes
from newflow.checks.report import Report, Request
from newflow.flow import Flow
from newflow.ides import NAMES, Event, Reply
from newflow.turn import draft, finish, lock, runs
from newflow.turn.runs import Status

ides = pytest.mark.parametrize("ide", NAMES)
CODE = "def add(a, b):\n    return b + a\n"


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True).stdout.decode().strip()


@pytest.fixture
def kit(project: Path) -> Path:
    textio.write_text(project / config.FILE, config.dumps(config.Config()))
    textio.write_text(project / ".gitignore", ".newflow/local/\n")
    git(project, "add", ".")
    git(project, "commit", "-qm", "kit")
    return project


class Chat:
    """What the hooks of one chat write down."""

    def __init__(self, root: Path, flow: Flow, session: str = "чат", ide: str = "claude", ago: float = 60) -> None:
        self.root, self.flow, self.session, self.ide = root, flow, session, ide
        self.row("start", at=time.time() - ago, source="startup")

    def row(self, kind: str, **data: Any) -> None:
        self.flow.add(kind, session=self.session, ide=self.ide, **data)

    def edit(self, name: str, text: str = CODE) -> None:
        textio.write_text(self.root / name, text)
        self.row("edit", path=name)

    def stop(self, first: bool = True) -> str:
        reply = lock.on_stop(Event(self.ide, "stop", self.session, str(self.root), first_stop=first), self.flow)
        assert reply == Reply(block=reply.block)  # nothing else reaches the AI at this moment
        return reply.block


@pytest.fixture
def flow(kit: Path) -> Iterator[Flow]:
    flow = Flow(kit)
    yield flow
    flow.close()


@pytest.fixture
def chat(kit: Path, flow: Flow) -> Chat:
    return Chat(kit, flow)


@pytest.fixture(autouse=True)
def patient(monkeypatch: pytest.MonkeyPatch) -> None:
    """On a busy computer the start of one program can take seconds. Only the test of the limit has one."""
    monkeypatch.setattr(lock, "SECONDS", 100)


@pytest.fixture
def git_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """The lock works in a thread, where a failed assertion would not fail the test: so they are only counted here."""
    calls: list[tuple[str, ...]] = []
    real = gitx._call

    def counted(root: Path, args: Any, *others: Any, **named: Any) -> Any:
        calls.append(tuple(args))
        return real(root, args, *others, **named)

    monkeypatch.setattr(gitx, "_call", counted)
    return calls


def errors() -> str:
    return textio.read_text(paths.state() / "errors.log") or ""


# --- silence --------------------------------------------------------------------------------------------------------------


@ides
def test_a_chat_without_edits_costs_no_git(kit, flow, ide, git_calls):
    chat, other = Chat(kit, flow, ide=ide), Chat(kit, flow, "другой")
    other.edit("src/app.py")
    chat.row("dirty", at=time.time() - 60, files={"src/app.py": [1, 1]}, head="")  # the look of its start
    before = flow.rows()
    assert chat.stop() == ""
    assert (git_calls, flow.rows(), errors()) == ([], before, "")


def test_one_edit_costs_few_processes(chat, git_calls):
    """Each takes 30 ms, and at times seconds: the number is what the lock can keep small."""
    chat.edit("src/app.py")
    assert chat.stop()
    assert len(git_calls) <= 14


def test_documentation_and_ignored_files_need_no_record(chat):
    chat.edit("README.md", "# Проект\n")
    chat.edit(".newflow/local/x.py")
    assert chat.stop() == ""


def test_a_long_branch_does_not_cost_the_lock_its_time(chat, monkeypatch):
    """There the contents are not read, and what this chat has changed counts whatever it is."""
    git(chat.root, "switch", "-qc", "work")
    for number in range(lock.MANY):
        textio.write_text(chat.root / f"src/part{number}.py", f"x = {number}\n")
    git(chat.root, "add", ".")
    git(chat.root, "commit", "-qm", "much work")
    chat.edit("README.md", "# Проект\n")
    monkeypatch.setattr(changes, "collect", lambda *args: [])
    text = chat.stop()
    assert ("README.md" in text, "part" in text) == (True, False)


@pytest.mark.parametrize("others", [0, 1])
def test_only_the_files_of_this_chat_count(kit, flow, others):
    textio.write_text(kit / "src/of the owner.py", CODE)
    chat = Chat(kit, flow, ago=0)
    chat.edit("README.md", "# Проект\n")
    for _ in range(others):
        Chat(kit, flow, "другой").edit("src/other.py")
    assert chat.stop() == ""
    chat.edit("src/app.py")
    text = chat.stop()
    assert "src/app.py" in text
    assert "owner" not in text
    assert "other" not in text


def test_an_edit_that_was_undone(chat):
    before = (chat.root / "src/app.py").read_text(encoding="utf-8")
    chat.edit("src/app.py")
    assert chat.stop()
    chat.edit("src/app.py", before)
    assert chat.stop(first=False) == ""


@ides
@pytest.mark.parametrize("by", ["done", "pause"])
def test_a_record_lets_the_ai_go(kit, flow, ide, by):
    chat = Chat(kit, flow, ide=ide)
    chat.edit("src/app.py")
    assert chat.stop()
    chat.row("settled", by=by, until=time.time(), ref="")
    assert chat.stop(first=False) == ""
    assert store.note_files(kit / "brain") == []


def test_work_that_was_committed_by_hand(chat):
    """On a branch it still differs from the main one. Only checks of exactly this state let it go."""
    git(chat.root, "switch", "-qc", "work")
    chat.edit("src/app.py")
    git(chat.root, "commit", "-qam", "by hand")
    assert "src/app.py" in chat.stop()
    key = gitx.code_key(chat.root, "HEAD")
    passed = Report(ok=True, change="fix", tree="", key=key, base="", steps=[], seconds=1, interface={}, tests=[], test_changes=[],
                    unknown=[], kit="")
    textio.write_text(finish.report_file(chat.root, key), passed.to_json())
    assert chat.stop() == ""


# --- three returns, then a draft ------------------------------------------------------------------------------------------


@ides
def test_three_returns_then_a_draft_then_a_new_answer(kit, flow, ide):
    chat = Chat(kit, flow, ide=ide)
    chat.edit("src/app.py")
    chat.edit("src/новый файл.py")
    for number in range(3):
        text = chat.stop(first=number == 0)
        assert [part in text for part in ("src/app.py", "src/новый файл.py", "`newflow done`", "`newflow pause ")] == [True] * 4
    assert [row.data for row in flow.rows("returned")] == [{"answer": 1}] * 3
    assert store.note_files(kit / "brain") == []

    assert chat.stop(first=False) == ""
    [note] = store.open_handoffs(kit)
    assert (note.status, note.branch, note.tool) == ("draft", "main", ide)
    assert "src/новый файл.py" in note.body
    settled = flow.last("settled")
    assert settled is not None
    assert (settled.data["by"], settled.data["ref"], settled.session) == ("draft", note.id, chat.session)
    assert note.path.stem in (kit / "brain/log.md").read_text(encoding="utf-8")
    assert chat.stop(first=False) == ""

    chat.edit("src/app.py", "x = 1\n")
    # Cursor counts the returns of the whole chat, so there no later stop looks like the first one of an answer
    assert "src/app.py" in chat.stop(first=ide != "cursor")
    assert flow.last("returned").data == {"answer": 2}
    assert len(store.open_handoffs(kit)) == 1


def test_a_record_in_the_middle_does_not_begin_a_new_answer(chat):
    """Never more than three returns, whatever happens between them."""
    returned = []
    for number in range(4):
        chat.edit("src/app.py", f"x = {number}\n")
        returned.append(bool(chat.stop(first=number == 0)))
        if number == 1:
            chat.row("settled", by="pause", until=chat.flow.last("edit").at, ref="")
    assert returned == [True, True, True, False]
    assert len(store.open_handoffs(chat.root)) == 1


def test_an_ide_that_calls_every_stop_the_first_one(chat):
    chat.edit("src/app.py")
    assert [bool(chat.stop()) for _ in range(5)] == [True, True, True, False, False]


def test_a_broken_lesson_draft_does_not_prevent_the_record(chat):
    textio.write_text(draft.path(chat.root), "the header is gone\n")
    chat.edit("src/app.py")
    for number in range(4):
        chat.stop(first=number == 0)
    assert len(store.open_handoffs(chat.root)) == 1
    assert errors() == ""


def test_somebody_else_is_writing_notes(chat):
    """A hook has no time to wait. The next answer is looked at again."""
    chat.edit("src/app.py")
    for number in range(3):
        chat.stop(first=number == 0)
    with runs.alone(chat.root, 1):
        assert chat.stop(first=False) == ""
    assert (chat.flow.rows("settled"), store.open_handoffs(chat.root)) == ([], [])
    assert chat.stop() != ""


def test_it_was_recorded_meanwhile(chat, monkeypatch):
    """Another process has just finished the same work. Then there is nothing left for a draft."""
    chat.edit("src/app.py")
    for number in range(3):
        chat.stop(first=number == 0)
    monkeypatch.setattr(finish, "recover", lambda root: chat.row("settled", by="done", until=time.time(), ref=""))
    assert chat.stop(first=False) == ""
    assert [row.data["by"] for row in chat.flow.rows("settled")] == ["done"]
    assert store.note_files(chat.root / "brain") == []


# --- a run of the checks --------------------------------------------------------------------------------------------------


@pytest.fixture
def going(kit: Path) -> Iterator[runs.Run]:
    request = Request(id=runs.new_id(kit), root=str(kit), base="", tree="", change="fix", proof={}, until=time.time(), recall=True,
                      draft="", no_lesson="x", message="", session="другой", ide="")
    run = runs.create(kit, request)
    sleeper = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    run.write(Status(pid=sleeper.pid, step="unit"))
    yield run
    sleeper.kill()
    sleeper.communicate()


def test_the_checks_are_still_running(kit, chat, going, git_calls):
    chat.row("dirty", files={"src/app.py": [1, 1]}, head="")
    assert chat.stop() == ""  # another chat has begun them, and this one has changed nothing for sure
    chat.edit("src/app.py")
    for number in range(3):
        assert "`newflow done --wait`" in chat.stop(first=number == 0)
    assert chat.stop(first=False) == ""
    # The run ends by itself: a draft would stay open after its commit
    assert store.note_files(kit / "brain") == []
    assert {row.kind for row in chat.flow.rows()} == {"start", "dirty", "edit", "returned", "released"}
    assert (git_calls, errors()) == ([], "")


# --- changes that no hook has written down --------------------------------------------------------------------------------


def unrecorded(chat: Chat) -> None:
    """A command changed two files, but its hook came too late to know whose they are."""
    textio.write_text(chat.root / "src/новый.py", "VALUE = 1\n")
    (chat.root / "src/app.py").unlink()
    chat.row("dirty", files={"src/новый.py": [1, 1], "src/app.py": [0, 0]}, head="")


def test_an_unrecorded_change_belongs_to_the_only_chat(chat):
    unrecorded(chat)
    text = chat.stop()
    assert ("src/новый.py" in text, "src/app.py" in text) == (True, True)


def test_the_sign_of_a_hook_that_was_cut_off(chat):
    """It only repeats what was known before, because git has not answered."""
    known = {"files": {}, "head": git(chat.root, "rev-parse", "HEAD")}
    chat.row("dirty", at=time.time() - 60, **known)
    textio.write_text(chat.root / "src/app.py", CODE)
    assert chat.stop() == ""
    chat.row("dirty", **known)
    assert "src/app.py" in chat.stop()


def test_an_unrecorded_change_in_a_folder_called_brain(chat):
    """Code there is code, for the checks as well, and a note is a note."""
    textio.write_text(chat.root / "brain/model.py", CODE)
    textio.write_text(chat.root / "brain/lessons/a.md", "a note\n")
    chat.row("dirty", files={"brain/model.py": [1, 1]}, head="")
    text = chat.stop()
    assert ("brain/model.py" in text, "a.md" in text) == (True, False)


def test_an_unrecorded_change_while_another_chat_is_at_work(kit, chat):
    unrecorded(chat)
    Chat(kit, chat.flow, "другой").row("search", hint=False)
    assert chat.stop() == ""


def test_the_look_at_the_start_is_no_sign_of_work(chat, git_calls):
    began = chat.flow.last("start").at
    textio.write_text(chat.root / "src/app.py", CODE)
    chat.row("dirty", at=began + 0.2, files={"src/app.py": [1, 1]}, head="")
    chat.row("start", at=began + 30, source="compact")
    chat.row("dirty", at=began + 30.2, files={"src/app.py": [2, 2]}, head="")
    assert (chat.stop(), git_calls) == ("", [])
    chat.row("dirty", at=began + 40, files={"src/app.py": [3, 3]}, head="")
    assert "src/app.py" in chat.stop()


def test_what_was_there_before_the_chat_began(kit, flow):
    (kit / "src/app.py").unlink()
    textio.write_text(kit / "src/старый.py", "VALUE = 1\n")
    flow.add("dirty", files={"src/app.py": [0, 0], "src/старый.py": [1, 1]}, head="")
    chat = Chat(kit, flow, ago=0)
    chat.edit("README.md", "# Проект\n")
    assert chat.stop() == ""


def test_what_came_with_a_commit_of_somebody_else(chat):
    git(chat.root, "switch", "-qc", "work")
    textio.write_text(chat.root / "src/new.py", "VALUE = 1\n")
    git(chat.root, "add", ".")
    git(chat.root, "commit", "-qm", "as after git pull: committed, and younger than the chat")
    chat.edit("README.md", "# Проект\n")
    assert chat.stop() == ""


def test_a_file_that_git_was_told_not_to_look_at(chat):
    """`git status` is silent about it, so no hook has seen the change."""
    git(chat.root, "update-index", "--skip-worktree", "src/app.py")
    textio.write_text(chat.root / "src/app.py", CODE)
    chat.edit("README.md", "# Проект\n")
    assert "src/app.py" in chat.stop()


# --- it never traps the AI ------------------------------------------------------------------------------------------------


def test_git_cannot_take_a_file(kit, chat):
    """Said once: the AI may be able to mend it, and nobody is held for what it cannot mend."""
    git(kit, "init", "-q", "inner")
    chat.edit("src/app.py")
    text = chat.stop()
    assert "inner" in text
    assert "\n" not in text
    assert chat.stop(first=False) == ""
    assert "inner" in errors()
    assert store.note_files(kit / "brain") == []


def test_an_error_inside_lets_the_ai_go(chat, monkeypatch):
    def broken(*args: object) -> None:
        raise ValueError("broken")

    chat.edit("src/app.py")
    monkeypatch.setattr(changes, "collect", broken)
    assert chat.stop() == ""
    assert "hook claude: ValueError: broken" in errors()


def test_a_slow_computer_lets_the_ai_go(chat, monkeypatch, capfd):
    release, real, before = threading.Event(), changes.collect, set(threading.enumerate())

    def slow(*args: Any) -> Any:
        release.wait(60)
        return real(*args)

    chat.edit("src/app.py")
    monkeypatch.setattr(changes, "collect", slow)
    monkeypatch.setattr(lock, "SECONDS", 0.05)
    began = time.monotonic()
    assert chat.stop() == ""
    assert time.monotonic() - began < 25  # of the 60 that it would take
    assert errors().count("hook claude: ") == 1
    chat.flow.close()  # what the hook does next
    release.set()
    for thread in set(threading.enumerate()) - before:
        thread.join(60)
    assert capfd.readouterr() == ("", "")
    assert errors().count("hook claude: ") == 1


# --- what it says ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["файл с очень длинным именем и пробелами внутри, номер {}.py", "src/a{}.py", "ы" * 100 + "{}.py"])
def test_the_text_is_short(chat, name):
    for number in range(7):
        chat.edit(name.format(number))
    text = chat.stop()
    assert tokens.estimate(text) <= 80
    shown = sum(f"{number}.py" in text for number in range(7))
    assert 1 <= shown <= 5
    assert f"and {7 - shown} more" in text
    assert json.dumps(text).count("\\n") == 0


def test_every_other_text_is_short():
    assert tokens.estimate(lock.WAIT) <= 80
    assert tokens.estimate(lock._trouble("git add -A failed:\nerror: " + "ы" * 500 + "\nfatal: x")) <= 80
