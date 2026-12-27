"""What a hook writes down and what it answers, with real git and a real database.

The clock of these tests is ahead of the real one and moves only when a test says so. A file can be given a time in the future on every
system, while a time in the past would leave the real one in `st_ctime`.
"""

import os
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from newflow import flow, gitx, paths
from newflow.brain import hints
from newflow.flow import Flow
from newflow.guard import gitlock
from newflow.hooks import handlers
from newflow.ides import Event, Reply
from newflow.tokens import estimate
from newflow.turn import lock, start


class World:
    def __init__(self, root: Path) -> None:
        self.root, self.flow, self.now = root, Flow(root), time.time() + 1000

    sleep, monotonic = staticmethod(time.sleep), staticmethod(time.monotonic)

    def time(self) -> float:  # from here on `time` is this method
        return self.now

    def write(self, name: str, text: str = "changed\n") -> None:
        file = self.root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
        os.utime(file, (self.now, self.now))

    def git(self, *args: str, cwd: Path | None = None) -> str:
        date = f"{int(self.now)} +0000"
        env = os.environ | {"GIT_COMMITTER_DATE": date, "GIT_AUTHOR_DATE": date}
        return subprocess.run(["git", *args], cwd=cwd or self.root, env=env, check=True, capture_output=True, text=True).stdout.strip()

    def send(self, kind: str = "after", session: str = "a", **fields: object) -> str:
        event = Event("claude", kind, session, str(fields.pop("cwd", self.root)), **fields)  # type: ignore[arg-type]
        return handlers.handle(event, self.root, self.flow, self.time).context

    def edit(self, name: str, session: str = "a") -> str:
        self.now += 100
        self.write(name)
        self.now += 0.2
        return self.send(session=session, tool="edit", paths=(str(self.root / name),))

    def shell(self, action: Callable[[], object] = lambda: None, session: str = "a", *, seconds: float = 10, told: bool = True,
              command: str = "python build.py", **fields: object) -> str:
        """A command that starts a while after everything before, does `action` in its second second and ends."""
        self.now += 100
        began = self.now
        self.now += 1
        action()
        self.now = began + seconds
        return self.send(session=session, tool="shell", command=command, seconds=seconds if told else None, **fields)

    def edits(self, session: str = "a") -> set[str]:
        return set(self.flow.edits(session))


@pytest.fixture
def world(project: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    world = World(project)
    monkeypatch.setattr(handlers, "time", world)
    monkeypatch.setattr(flow, "time", world)  # else its rows would come from the future, and it takes none
    world.send("start")
    yield world
    world.flow.close()


def errors() -> str:
    log = paths.state() / "errors.log"
    return log.read_text(encoding="utf-8") if log.exists() else ""


# --- facts ---


def test_a_start_is_written_down_with_the_state_of_the_folder(world):
    world.write("src/app.py")
    (world.root / "src" / "app.py").rename(world.root / "мой файл.py")
    world.send("start", source="resume")
    assert [row.data for row in world.flow.rows("start")] == [{"source": ""}, {"source": "resume"}]
    state = (world.root / "мой файл.py").stat()
    assert world.flow.rows("dirty")[-1].data == {
        "files": {"src/app.py": [0, 0], "мой файл.py": [state.st_mtime_ns, state.st_size]}, "head": world.git("rev-parse", "HEAD")}
    assert world.edits() == set()


def test_edits_of_the_edit_tool(world):
    world.edit("src/app.py")
    world.edit("папка с пробелом/новый файл.py")
    outside = world.root.parent / "other.py"
    world.send(tool="edit", paths=(str(outside), str(world.root / "a.py"), "src/b.py"))
    world.send("failed", tool="edit", paths=("refused.py",))
    assert world.edits() == {"src/app.py", "папка с пробелом/новый файл.py", "a.py", "src/b.py"}


def test_what_a_command_wrote_is_an_edit_of_this_chat(world):
    world.write("old notes.txt", "of the owner")
    world.write("notes.txt", "of the owner")

    def build() -> None:
        world.write("src/app.py", "formatted\n")
        world.write("dist/новый файл.js")
        world.write("notes.txt", "of the command")

    world.shell(build, cwd=world.root / "src")
    assert world.edits() == {"src/app.py", "dist/новый файл.js", "notes.txt"}
    world.shell(lambda: (world.root / "src" / "app.py").unlink(), "b")
    assert world.edits("b") == {"src/app.py"}
    assert world.edits() == {"src/app.py", "dist/новый файл.js", "notes.txt"}


def test_a_formatter_of_this_chat_counts_and_the_same_change_by_the_owner_does_not(world):
    def prettier() -> None:
        world.write("src/app.py", "formatted\n")

    prettier()
    world.shell(command="npx prettier --check .")
    assert world.edits() == set()
    world.shell(prettier, command="npx prettier --write .")
    assert world.edits() == {"src/app.py"}


def test_without_the_time_of_the_command_the_last_sign_of_the_chat_counts(world):
    world.write("before.py")
    world.edit("src/app.py")
    world.shell(lambda: world.write("after.py"), told=False)
    assert world.edits() == {"src/app.py", "after.py"}


def test_an_edit_without_a_file_name_is_found_like_the_work_of_a_command(world):
    world.write("owner.py")
    world.now += 100
    world.write("src/app.py")
    world.send(tool="edit", seconds=0.5)
    assert world.edits() == {"src/app.py"}


def test_the_moment_of_an_edit_is_the_time_of_the_file(world):
    """`pause` covers what was written before it, also when the next command looks two seconds back."""
    world.now += 100
    world.write("src/app.py")
    world.now += 0.5
    world.flow.add("settled", by="pause", until=world.now)
    world.now += 0.5
    world.send(tool="shell", command="python x.py", seconds=0.1)
    assert world.edits() == set()


@pytest.mark.parametrize("name", ["brain/lessons/a.md", ".newflow/config.toml", "graphify-out/graph.json"])
def test_files_of_the_kit_are_no_edits(world, name):
    world.edit(name)
    world.shell(lambda: world.write(name, "again\n"))
    assert world.flow.rows("edit") == []


def test_code_in_a_folder_called_brain_is_an_edit(world):
    """The checks take only notes for notes, and a project may have a package of this name."""
    def commit() -> None:
        world.write("brain/new.py")
        world.git("add", ".")
        world.git("commit", "-q", "-m", "new")

    assert "newflow recall" in world.edit("brain/model.py")
    world.shell(lambda: world.write("brain/layers.py"))
    world.shell(commit)
    assert world.edits() == {"brain/model.py", "brain/layers.py", "brain/new.py"}


def test_what_comes_with_a_pull_is_no_edit(world, tmp_path):
    server, friend = tmp_path / "server.git", tmp_path / "friend"
    world.git("init", "-q", "--bare", "-b", "main", str(server), cwd=tmp_path)
    world.git("remote", "add", "origin", str(server))
    world.git("push", "-q", "-u", "origin", "main")
    world.git("clone", "-q", str(server), str(friend), cwd=tmp_path)

    def commit_of_a_friend(name: str) -> None:
        (friend / name).write_text("new\n", encoding="utf-8")
        world.git("add", ".", cwd=friend)
        world.git("commit", "-q", "-m", name, cwd=friend)
        world.git("push", "-q", cwd=friend)

    def pull(name: str) -> None:
        commit_of_a_friend(name)
        world.git("pull", "-q", "--no-rebase", "--no-edit")

    world.shell(lambda: pull("theirs.py"), command="git pull")
    world.write("mine.py")
    world.git("add", ".")
    world.git("commit", "-q", "-m", "of the owner")
    world.shell(lambda: pull("theirs too.py"), command="git pull --no-rebase")
    assert (world.root / "theirs too.py").exists()
    assert world.git("rev-list", "--merges", "--count", "HEAD") == "1"
    assert world.edits() == set()


def test_what_a_command_wrote_and_committed_counts(world):
    def commit(name: str, message: str) -> None:
        world.write(name)
        world.git("add", ".")
        world.git("commit", "-q", "-m", message)

    def twice() -> None:
        commit("one.py", "one")
        commit("два два.py", "two")

    world.shell(twice)
    assert world.edits() == {"one.py", "два два.py"}
    world.shell(lambda: commit("checked.py", "fix: x\n\nNewflow-Change: fix\nNewflow-Lesson: L-1"), "b")  # `done` works in the background
    commit("of the owner.py", "three")
    world.shell(session="b")
    assert world.edits("b") == set()


def test_the_first_commit_of_a_repository(world, tmp_path):
    empty = tmp_path / "empty"
    world.git("init", "-q", "-b", "main", str(empty), cwd=tmp_path)
    new = World(empty)
    new.now = world.now

    def first() -> None:
        new.write("a.py")
        new.git("add", ".")
        new.git("commit", "-q", "-m", "first")

    new.send("start")
    handlers.time = new
    new.shell(first)
    assert new.edits() == {"a.py"}
    new.flow.close()


def test_a_commit_before_the_first_hook_of_a_project_is_not_ours(project):
    """Without a known state nobody can say that HEAD has moved. The commit of this project is some milliseconds old."""
    flow = Flow(project)
    handlers.handle(Event("claude", "after", "a", str(project), tool="shell", command="python x.py"), project, flow)
    assert flow.edits("a") == {}
    flow.close()


def test_a_repository_inside_the_project_is_another_project(world):
    inner = world.root / "inner"

    def change(message: str) -> None:
        (inner / "a.py").write_text(message)
        world.git("add", ".", cwd=inner)
        world.git("commit", "-q", "-m", message, cwd=inner)
        os.utime(inner, (world.now, world.now))

    def take_in() -> None:
        world.git("add", "inner")
        world.git("commit", "-q", "-m", "a submodule")

    world.git("init", "-q", str(inner))
    world.shell(lambda: change("one"))
    world.shell(take_in)
    world.shell(lambda: change("two"))
    assert world.edits() == set()


# --- two chats in one folder ---


def test_the_edits_of_another_chat_stay_with_it(world):
    world.send("start", session="b")

    def meanwhile() -> None:
        world.edit("src/app.py", "a")
        world.shell(lambda: world.write("by command.py"), "a")

    world.shell(meanwhile, "b", command="npm test", seconds=1000)
    assert world.edits("a") == {"src/app.py", "by command.py"}
    assert world.edits("b") == set()
    world.shell(lambda: world.write("src/app.py", "again, by b\n"), "b")
    assert world.edits("b") == {"src/app.py"}


def test_a_hook_of_another_chat_does_not_hide_an_edit(world):
    """It looks at the folder while our command is still running, so the last known state already contains our change."""
    def slow() -> None:
        world.write("src/app.py", "generated\n")
        world.now += 10
        world.send("start", session="b")

    world.shell(slow, seconds=100)
    assert world.edits("a") == {"src/app.py"}
    assert world.edits("b") == set()


def test_a_removed_file_belongs_to_the_chat_that_removed_it(world):
    world.shell(lambda: (world.root / "src" / "app.py").unlink(), "a")
    world.shell(session="b")
    assert (world.edits("a"), world.edits("b")) == ({"src/app.py"}, set())


# --- cost ---


def test_a_new_row_about_the_folder_only_when_it_has_changed(world):
    for _ in range(3):
        world.shell()
    assert len(world.flow.rows("dirty")) == 1
    world.write("new.py")
    for _ in range(3):
        world.shell()
    assert len(world.flow.rows("dirty")) == 2


def test_a_command_that_only_reads_starts_no_git(world, monkeypatch):
    monkeypatch.setattr(gitx, "git", lambda *args, **kwargs: pytest.fail("git was started"))
    before = world.flow.rows()
    assert world.shell(command="cat src/app.py | head -5") == ""
    assert world.flow.rows() == before


# --- failures ---


def test_what_a_command_complained_about(world, monkeypatch):
    asked = []
    monkeypatch.setattr(hints, "on_failure", lambda *args: asked.append(args) or "Lesson 1")
    world.write("web/app/[id]/page.tsx")
    output = "\n".join([
        "Exit code 1", "\x1b[38:5:9mError: password=hunter2hunter2 refused\x1b[0m", f"  at {world.root / 'src' / 'app.py'}:3:4",
        "app/[id]/page.tsx(1,2): error TS1", "see /usr/lib/python3/os.py and missing.py and ../../etc/passwd.txt", "bye"])
    command = "TOKEN=ghp_" + "0123456789" * 4 + " npm test"  # in pieces, or our own push check stops this file
    reply = world.shell(kind="failed", command=command, output=output, cwd=world.root / "web")
    row = world.flow.last("failure", session="a")
    assert row.data["errors"] == ["Error: password=*** refused", "app/[id]/page.tsx(1,2): error TS1"]
    assert "ghp_" not in row.data["command"]
    assert row.data["command"].endswith("npm test")
    assert row.data["files"] == ["src/app.py", "web/app/[id]/page.tsx"]
    assert asked == [(world.root, world.flow, "a", output, row.data["files"])]
    assert reply == "Lesson 1"


def test_files_changed_by_a_failed_command_count_too(world):
    world.shell(lambda: world.write("src/app.py", "half\n"), kind="failed", output="Error: stopped in the middle")
    assert world.edits() == {"src/app.py"}


def test_a_fact_that_cannot_be_written_down_does_not_cost_the_other(world, monkeypatch):
    def broken(*args: object) -> str:
        raise ValueError("broken")

    monkeypatch.setattr(handlers, "_named", broken)
    with pytest.raises(ValueError, match="broken"):
        world.shell(lambda: world.write("src/app.py"), kind="failed", output="Error: x")
    assert world.edits() == {"src/app.py"}
    monkeypatch.undo()
    monkeypatch.setattr(handlers, "time", world)
    monkeypatch.setattr(gitx, "git", broken)
    with pytest.raises(ValueError, match="broken"):
        world.shell(kind="failed", output="Error: y")
    assert world.flow.last("failure", session="a").data["errors"] == ["Error: y"]


def test_a_command_stopped_by_the_owner_is_no_failure(world):
    world.shell(kind="failed", output="")
    assert world.flow.rows("failure") == []


def test_no_other_computer_is_asked_about_a_path_in_the_output(world, monkeypatch):
    """`\\\\server\\share` in the output of a foreign program would make Windows send the login of the owner there."""
    asked = []
    real = Path.is_file
    monkeypatch.setattr(Path, "is_file", lambda path: asked.append(str(path)) or real(path))
    handlers._named(world.root, "", "Error in \\\\evil\\share\\a.js and //evil/share/b.js and file://evil/c.js and Z:\\d.js")
    assert len(asked) >= 4
    assert all(path.startswith(str(world.root)) for path in asked)


# --- hints ---


def test_a_lesson_comes_with_the_first_edit_of_a_file(world, monkeypatch):
    monkeypatch.setattr(hints, "on_edit", lambda root, flow, session, path: f"about {path}" if path != "none.md" else "")
    assert world.edit("a.md") == "about a.md"
    assert world.edit("a.md") == ""
    assert world.edit("a.md", "b") == "about a.md"
    assert world.shell(lambda: (world.write("none.md"), world.write("other.md"), world.write("some.md"))) == "about other.md"


def test_the_reminder_comes_once(world):
    assert world.edit("README.md") == ""
    text, questions = world.edit("src/app.py").split("\n\n")
    assert 'newflow recall "<' in text
    assert "\n" not in text
    assert questions.startswith("Questions to every line")
    assert text.isascii()
    assert world.edit("src/b.py") == ""
    assert "newflow recall" in world.edit("src/b.py", "b")
    assert len(world.flow.rows("reminded")) == 2


def test_no_reminder_for_a_chat_that_has_asked(world):
    world.flow.add("recall", at=world.now, query="x", ids=[])
    assert "newflow recall" not in world.edit("src/app.py")
    world.flow.add("settled", by="done", until=world.now + 1)
    assert "newflow recall" in world.edit("src/app.py")


def test_the_questions_to_a_change_come_once_and_only_with_code(world):
    (world.root / ".newflow").mkdir(exist_ok=True)
    (world.root / ".newflow" / "axes.md").write_text("- Does it go out through the proxy?\n", encoding="utf-8")
    assert "Would the test fail" not in world.edit("notes.md")
    said = world.edit("a.py")
    assert "Would the test fail if this code broke?" in said
    assert said.index("Would the test fail") < said.index("- Does it go out through the proxy?")
    assert "Would the test fail" not in world.edit("b.py")
    assert "Would the test fail" in world.edit("c.py", session="b")


def test_the_questions_are_short():
    text = (Path(handlers.__file__).parents[1] / "data" / "axes.md").read_text(encoding="utf-8")
    assert estimate(text) <= 450
    assert len(text.splitlines()) == 16


# --- a subagent does not wait long ---


def ask(world, tool: str = "shell", limit: float | None = None, agent: str = "x") -> str:
    event = Event("claude", "before", "a", str(world.root), tool=tool, agent=agent, limit=limit)
    return handlers.handle(event, world.root, world.flow, world.time).block


def test_a_command_that_may_take_longer_than_the_cache_lives(world):
    assert ask(world) == ""
    assert ask(world, limit=240) == ""
    said = ask(world, limit=241)
    assert "belongs to the calling agent" in said
    assert "at most 4 minutes" in said
    assert ask(world, limit=0) == ""  # it goes on in the background
    assert ask(world, tool="other", limit=600) == ""


def test_the_calls_of_one_script_are_one_wait(world):
    assert ask(world, tool="code") == ""
    assert ask(world, limit=200) == ""
    world.now += 100
    assert "running for 100 s" in ask(world, limit=200)
    assert ask(world, limit=140) == ""
    assert ask(world, limit=200, agent="another") == ""
    world.now += 81
    assert "Return what you have now" in ask(world)
    assert ask(world, tool="code") == ""  # the next script
    assert ask(world, limit=200) == ""


def test_a_script_says_itself_how_long_it_may_take(world):
    """It can wait without any command, in a loop of its own, and then no other call tells of it."""
    assert "at most 4 minutes for one command, and this one may take 10" in ask(world, tool="code", limit=600)
    assert ask(world, limit=200) == ""  # it has not begun
    assert ask(world, tool="code", limit=240) == ""


@pytest.mark.parametrize("kind", ["after", "failed"])
def test_after_a_script_every_command_counts_alone(world, kind):
    ask(world, tool="code")
    world.now += 200
    assert "running for 200 s" in ask(world, limit=100)

    def end(agent: str) -> Reply:
        return handlers.handle(Event("claude", kind, "a", str(world.root), tool="code", agent=agent), world.root, world.flow, world.time)

    assert end("another") == Reply()
    assert "running for 200 s" in ask(world, limit=100)
    assert end("x") == Reply()
    world.now += 200
    assert ask(world, limit=200) == ""
    assert "at most 4 minutes" in ask(world, limit=300)


def test_a_script_whose_end_nobody_reported_does_not_hold_for_ever(world):
    ask(world, tool="code")
    world.now += 479
    assert "Return what you have now" in ask(world)
    world.now += 2
    assert ask(world, limit=200) == ""


def test_what_is_asked_before_a_command_is_no_edit(world):
    world.write("a.py")
    before = len(world.flow.rows())
    ask(world, limit=10)
    assert world.edits() == set()
    assert len(world.flow.rows()) == before


def test_a_broken_hint_is_recorded_and_takes_nothing_with_it(world, monkeypatch):
    def broken(*args: object) -> str:
        raise ValueError("broken index")

    monkeypatch.setattr(hints, "on_edit", broken)
    assert "newflow recall" in world.edit("src/app.py")
    assert world.edits() == {"src/app.py"}
    assert "hook claude: ValueError: broken index" in errors()


def test_a_late_hint_is_dropped_without_a_word(world, monkeypatch, capfd):
    release = threading.Event()

    def slow(root: Path, flow: Flow, session: str, path: str) -> str:
        release.wait(60)
        flow.add("shown", ids=["L-1"])
        return "too late"

    monkeypatch.setattr(hints, "on_edit", slow)
    monkeypatch.setattr(handlers, "HINT_SECONDS", 0.05)
    assert world.edit("notes.md") == ""
    world.flow.close()  # what the entry does next
    release.set()
    for thread in set(threading.enumerate()) - {threading.current_thread()}:
        thread.join(60)
    assert capfd.readouterr() == ("", "")
    assert errors() == ""


def test_no_time_left_no_hint(world, monkeypatch):
    monkeypatch.setattr(hints, "on_edit", lambda *args: pytest.fail("there was no time for this"))
    event = Event("claude", "after", "a", str(world.root), tool="edit", paths=("notes.md",))
    assert handlers.handle(event, world.root, world.flow, lambda: world.now - 5) == Reply()
    assert world.edits() == {"notes.md"}


# --- start and stop ---


def test_a_start_repairs_the_git_hooks_and_tells_what_is_left(world, monkeypatch):
    repaired = []
    monkeypatch.setattr(start, "summary", lambda root, flow, session: "Paused: the login form")
    monkeypatch.setattr(gitlock, "install", lambda root: repaired.append(root) or [])
    monkeypatch.setattr(gitlock, "status", lambda root: "")
    assert world.send("start") == "Paused: the login form"
    assert repaired == []
    monkeypatch.setattr(gitlock, "status", lambda root: "the git hooks are missing")
    assert world.send("start") == "Paused: the login form"
    assert repaired == [world.root]

    def refused(root: Path, *args: str) -> list[str]:
        raise PermissionError("no rights")

    monkeypatch.setattr(gitlock, "install", refused)
    assert world.send("start") == "Paused: the login form"
    monkeypatch.setattr(gitx, "git", refused)
    assert world.send("start") == "Paused: the login form"
    assert errors().count("hook claude: PermissionError: no rights") == 3


def test_the_end_of_an_answer_goes_to_the_lock(world, monkeypatch):
    monkeypatch.setattr(lock, "on_stop", lambda event, flow: Reply(block=f"{event.session} {flow is world.flow}"))
    event = Event("claude", "stop", "a", str(world.root))
    assert handlers.handle(event, world.root, world.flow) == Reply(block="a True")
