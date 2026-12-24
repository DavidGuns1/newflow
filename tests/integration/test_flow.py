"""The record of what happened in a working folder: one SQLite file that many hooks write at once."""

import mmap
import os
import sqlite3
import subprocess
import sys
import textwrap
import threading
import time
from collections.abc import Iterator
from contextlib import closing
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest

from newflow import flow as flow_module
from newflow import paths
from newflow.errors import NewflowError
from newflow.flow import Flow, Row

DAY = 86_400


@pytest.fixture
def flow(project: Path) -> Iterator[Flow]:
    opened = Flow(project)
    yield opened
    opened.close()


def test_rows_come_back_as_they_were_written(project, flow):
    first = flow.add("edit", session="чат 1", ide="claude", at=100.5, path="папка/файл.py")
    began = time.time()
    second = flow.add("failure", command="pytest", errors=["ошибка: 'x'", "caf\udce9.py"], files={"a.py": [1.5, None, True]})
    flow.close()

    again = Flow(project)
    rows = again.rows()
    again.close()
    assert began <= rows[1].at <= time.time()
    assert rows == [
        Row(first, 100.5, "чат 1", "claude", "edit", {"path": "папка/файл.py"}),
        Row(second, rows[1].at, "", "", "failure",
            {"command": "pytest", "errors": ["ошибка: 'x'", "caf\udce9.py"], "files": {"a.py": [1.5, None, True]}}),
    ]
    assert second > first


def test_rows_and_last_can_be_narrowed(flow):
    ids = [flow.add(kind, session=session, at=at) for kind, session, at in
           (("edit", "a", 1), ("edit", "b", 2), ("shown", "a", 3), ("edit", "a", 4))]

    def found(*args, **kwargs):
        return [ids.index(row.id) for row in flow.rows(*args, **kwargs)]

    assert found() == [0, 1, 2, 3]
    assert found("edit") == [0, 1, 3]
    assert found(session="a") == [0, 2, 3]
    assert found("edit", session="a", after=1) == [3]
    assert found("nothing") == found(session="") == []
    assert [flow.last(*args) for args in (["edit"], ["shown"])] == [flow.rows()[3], flow.rows()[2]]
    assert flow.last("edit", session="b") == flow.rows()[1]
    assert flow.last("edit", session="c") is None


def test_edits_since_the_last_settled_moment(flow):
    assert (flow.settled_at(), flow.edits("a")) == (0.0, {})
    flow.add("edit", session="a", at=10, path="covered.py")
    flow.add("edit", session="a", at=11, path="again.py")
    flow.add("edit", session="a", at=20, path="covered in the same moment.py")
    flow.add("edit", session="a", at=21, path="while the tests ran.py")
    flow.add("settled", at=30, by="done", until=20, ref="abc")
    flow.add("edit", session="a", at=33, path="again.py")
    flow.add("edit", session="b", at=32, path="another chat.py")
    flow.add("edit", session="a", at=31, path="again.py")  # a parallel hook that got its turn later
    assert flow.settled_at() == 20
    assert flow.edits("a") == {"while the tests ran.py": 21, "again.py": 33}
    assert flow.edits("b") == {"another chat.py": 32}
    flow.add("settled", session="b", at=40, by="pause", until=40, ref="def")
    assert (flow.settled_at(), flow.edits("a"), flow.edits("b")) == (40, {}, {})


def test_a_clock_that_was_set_back(project, monkeypatch):
    """What was recorded before that must not cover what comes now, and nothing stays open until the old time comes again."""
    now = time.time()
    clock = SimpleNamespace(time=lambda: now + 3600, monotonic=time.monotonic, sleep=time.sleep)
    monkeypatch.setattr(flow_module, "time", clock)
    with closing(Flow(project)) as flow:
        flow.add("edit", session="a", path="recorded.py")
        flow.add("settled", by="done", until=now + 3600, ref="")
        flow.add("edit", session="a", path="open.py")
        assert list(flow.edits("a")) == []  # written in the same moment
    clock.time = lambda: now
    with closing(Flow(project)) as flow:
        assert [row.at <= now for row in flow.rows()] == [True] * 3 and [row.kind for row in flow.rows()] == ["edit", "settled", "edit"]
        assert list(flow.edits("a")) == ["open.py"]
        clock.time = lambda: now + 1
        flow.add("edit", session="a", path="new.py")
        assert list(flow.edits("a")) == ["open.py", "new.py"]
        flow.add("settled", by="done", until=now + 1, ref="")
        assert flow.edits("a") == {}


def test_no_row_comes_from_the_future(flow):
    """The time of an edit may be that of a file, and an archive from another time zone brings later ones than now."""
    flow.add("edit", session="a", at=time.time() + 3600, path="unpacked.py")
    [row] = flow.rows()
    assert row.at <= time.time()


def test_a_start_drops_what_is_older_than_thirty_days(flow):
    now = time.time()
    flow.add("edit", at=now - 31 * DAY, path="old.py")
    flow.add("edit", at=now - 29 * DAY, path="young.py")
    assert len(flow.rows()) == 2
    flow.add("start", source="startup")
    assert [row.data for row in flow.rows()] == [{"path": "young.py"}, {"source": "startup"}]


def test_the_file_lies_outside_of_the_project(project, flow):
    flow.add("start", source="startup")
    assert (paths.project_state(project) / "flow.db").is_file()
    assert subprocess.run(["git", "status", "--porcelain"], cwd=project, capture_output=True, check=True).stdout == b""


def test_one_folder_has_one_record_under_all_its_names(project, flow, tmp_path):
    other = tmp_path / "другое имя"
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(other), str(project)], check=True, capture_output=True)
    else:
        other.symlink_to(project, target_is_directory=True)
    flow.add("edit", session="a", at=1, path="x.py")
    through = Flow(other)
    assert through.edits("a") == {"x.py": 1}
    through.close()


# --- many at once ------------------------------------------------------------------------------------------------------

WORKER = """
import sys, time
from pathlib import Path
from newflow.flow import Flow
root, name, rows, reopen, go = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]), sys.argv[4] == "reopen", Path(sys.argv[5])
print("ready", flush=True)
while not go.exists():
    pass
flow = Flow(root)
for number in range(rows):
    if reopen and number:
        flow.close()
        flow = Flow(root)
    flow.add("edit", session=name, path=f"{number}.py")
flow.close()
"""


def race(project: Path, workers: int, rows: int, mode: str, go: Path) -> None:
    """Start processes that write at the same time. Each one waits for the last to be ready."""
    started = [subprocess.Popen([sys.executable, "-c", WORKER, str(project), str(number), str(rows), mode, str(go)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for number in range(workers)]
    for worker in started:
        assert worker.stdout
        assert worker.stdout.readline() == "ready\n"
    go.write_text("")
    errors = [worker.communicate(timeout=100)[1] for worker in started]
    assert errors == [""] * workers


@pytest.mark.parametrize(("mode", "rows"), [("keep", 50), ("reopen", 10)])
def test_eight_processes_lose_nothing(project, tmp_path, mode, rows):
    """`reopen` is what hooks do: the last one to close removes the write-ahead log while others already open it."""
    race(project, 8, rows, mode, tmp_path / "go")
    flow = Flow(project)
    assert len(flow.rows()) == len({row.id for row in flow.rows()}) == 8 * rows
    for number in range(8):
        assert [row.data["path"] for row in flow.rows(session=str(number))] == [f"{row}.py" for row in range(rows)]
    flow.close()


def test_the_file_may_be_created_by_several_at_the_same_moment(sandbox, tmp_path):
    """Threads, because processes do not start exactly enough. SQLite itself refuses all but one of them without waiting."""
    for turn in range(20):
        together, ids = threading.Barrier(8), []

        def first_hook(root=tmp_path / str(turn), together=together, ids=ids):
            together.wait()
            flow = Flow(root)
            ids.append(flow.add("start", source="startup"))
            flow.close()

        threads = [threading.Thread(target=first_hook) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert sorted(ids) == list(range(1, 9))


def test_threads_share_one_record(flow):
    """The hints of a hook run in a thread of their own."""
    threads = [threading.Thread(target=lambda: [flow.add("shown", ids=[]) and flow.rows("shown") for _ in range(50)]) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(flow.rows("shown")) == 200


def test_a_writer_that_is_killed_holds_nobody_up_and_leaves_no_half_row(project, flow):
    flow.add("edit", path="before.py")
    code = textwrap.dedent("""
        import sqlite3, sys, time
        db = sqlite3.connect(sys.argv[1], isolation_level=None)
        db.execute("BEGIN IMMEDIATE")
        db.execute("INSERT INTO rows SELECT NULL, at, session, ide, kind, data FROM rows")
        print("inside", flush=True)
        time.sleep(60)
    """)
    writer = subprocess.Popen([sys.executable, "-c", code, str(paths.project_state(project) / "flow.db")], stdout=subprocess.PIPE)
    assert writer.stdout
    assert writer.stdout.readline().strip() == b"inside"
    waiting = threading.Thread(target=flow.add, args=["edit"], kwargs={"path": "after.py"})
    waiting.start()
    time.sleep(0.5)
    assert waiting.is_alive()
    writer.kill()
    waiting.join(timeout=20)
    writer.communicate()
    assert [row.data["path"] for row in flow.rows()] == ["before.py", "after.py"]


def test_the_memory_of_a_killed_hook_goes_later_than_its_locks(project, flow):
    """On Windows. SQLite 3.50 and newer cannot empty the file beside the record until then, and calls that a disk I/O error."""
    flow.add("edit", path="before.py")
    flow.close()
    shared = paths.project_state(project) / "flow.db-shm"
    shared.write_bytes(bytes(32_768))
    with shared.open("r+b") as file:
        memory = mmap.mmap(file.fileno(), 0)
    gone = threading.Timer(0.5, memory.close)
    gone.start()
    again = Flow(project)
    again.add("edit", path="after.py")
    assert [row.data["path"] for row in again.rows()] == ["before.py", "after.py"]
    again.close()
    gone.join()


@pytest.fixture
def refusals(monkeypatch) -> dict[str, list[int]]:
    """Beginning of a command -> what SQLite answers to it, one after the other, before it does the work."""
    answers: dict[str, list[int]] = {}

    class Refusing(sqlite3.Connection):
        def execute(self, command, *given):
            for beginning, codes in answers.items():
                if codes and command.startswith(beginning):
                    error = sqlite3.OperationalError("disk I/O error")
                    error.sqlite_errorcode, error.sqlite_errorname = codes.pop(), "SQLITE_IOERR_ANY"
                    raise error
            return super().execute(command, *given)

    monkeypatch.setattr(sqlite3, "connect", partial(sqlite3.connect, factory=Refusing))
    return answers


@pytest.mark.parametrize("command", ["PRAGMA synchronous", "PRAGMA journal_mode"])
def test_what_sqlite_refuses_for_a_moment_is_tried_again(project, refusals, command):
    refusals[command] = [sqlite3.SQLITE_IOERR_TRUNCATE, sqlite3.SQLITE_BUSY] * 2
    flow = Flow(project)
    flow.add("edit", path="a.py")
    assert (refusals[command], [row.data for row in flow.rows()]) == ([], [{"path": "a.py"}])
    flow.close()


@pytest.mark.parametrize(("code", "seconds"), [(sqlite3.SQLITE_IOERR_TRUNCATE, 0.3), (sqlite3.SQLITE_IOERR_READ, 30)],
                         ids=["it stays", "a disk that is broken"])
def test_what_sqlite_refuses_for_good_is_told_with_its_name(project, refusals, monkeypatch, code, seconds):
    monkeypatch.setattr(flow_module, "WAIT_SECONDS", seconds)
    refusals["PRAGMA synchronous"] = [code] * 10_000
    began = time.monotonic()
    with pytest.raises(NewflowError, match=r"flow\.db: disk I/O error, SQLITE_IOERR_ANY"):
        Flow(project)
    assert time.monotonic() - began < 10


# --- files that cannot be used -----------------------------------------------------------------------------------------


def test_a_file_of_a_newer_kit_is_not_touched(project):
    Flow(project).close()
    file = paths.project_state(project) / "flow.db"
    with sqlite3.connect(file) as db:
        db.execute("PRAGMA user_version = 99")
    db.close()
    with pytest.raises(NewflowError, match="newer version") as caught:
        Flow(project)
    assert str(file) in caught.value.message
    file.unlink()  # on Windows this needs a closed file


def test_a_damaged_file_is_named(project):
    file = paths.project_state(project) / "flow.db"
    file.parent.mkdir(parents=True)
    file.write_bytes(b"this is no database at all, " * 100)
    with pytest.raises(NewflowError, match="not a database") as caught:
        Flow(project)
    assert str(file) in caught.value.message
    file.unlink()
    flow = Flow(project)
    assert flow.rows() == []
    flow.close()


def test_a_folder_that_cannot_be_written_is_named(project, monkeypatch):
    place = paths.project_state(project)
    place.parent.mkdir(parents=True)
    place.write_text("a file where the folder should be")
    with pytest.raises(NewflowError) as caught:
        Flow(project)
    assert place.name in caught.value.message


def test_an_error_while_writing_is_told(flow, project):
    with sqlite3.connect(paths.project_state(project) / "flow.db") as db:
        db.execute("DROP TABLE rows")
    db.close()
    for use in (lambda: flow.add("edit", path="a.py"), flow.rows, lambda: flow.last("edit")):
        with pytest.raises(NewflowError, match="no such table"):
            use()
    flow.close()
