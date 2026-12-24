"""A run of the checks in the background: its folder, its state, and the lock for whoever starts, replaces or finishes one.

`runs/<id>/` holds request.json, status.json, report.json, the output of the process, and undo.json while the run is finishing.
"""

import json
import shutil
import sqlite3
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from newflow import paths, proc, textio
from newflow.checks.report import Report, Request
from newflow.errors import NewflowError

BEAT = 5.0  # seconds between two signs of life
SILENCE = 60.0  # after that its pid alone proves nothing: another program may have it since a restart
KEEP = 20
STAMP = "%Y%m%d-%H%M%S-%f"


@dataclass
class Status:
    phase: str = "running"  # running | passed | failed | stale | crashed
    step: str = ""
    pid: int = 0  # 0: about to be started
    seen: bool = False  # the AI knows the result
    at: float = 0.0  # last sign of life
    text: str = ""  # what the AI has to know besides the report

    @property
    def killed(self) -> bool:
        """The process is gone, and nobody has said how the run ended."""
        return self.phase == "crashed" and not self.text


class Busy(NewflowError):
    """Another process starts or finishes a run right now."""


@dataclass(frozen=True)
class Run:
    folder: Path

    def request(self) -> Request:
        return Request.from_json(textio.read_text(self.folder / "request.json") or "")

    def report(self) -> Report | None:
        text = textio.read_text(self.folder / "report.json")
        return None if text is None else Report.from_json(text)

    def status(self) -> Status:
        """A run that says "running" but has lost its process comes back as "crashed"."""
        status = self._stored()
        if _silent(status):
            status = self._stored()  # it may have ended between the two looks, and said how
            if _silent(status):
                status.phase = "crashed"
        return status

    def _stored(self) -> Status:
        try:
            return Status(**json.loads(textio.read_text(self.folder / "status.json") or ""))
        except (ValueError, TypeError) as error:
            return Status("crashed", text=f"{self.folder / 'status.json'} cannot be read: {error}")

    def write(self, status: Status) -> None:
        status.at = time.time()
        textio.write_json(self.folder / "status.json", vars(status))

    def see(self, status: Status) -> None:
        """The AI knows the result. A lost process is not stored: should it be there after all, its result must not be replaced."""
        if not status.killed:
            self.write(replace(status, seen=True))

    def start(self, request: Request | None = None, step: str = "") -> None:
        """Start the process, also a second time. With a report in the folder, or with `step="commit"`, it does not check.

        The caller holds the lock (`alone`), and the new process waits for it before it writes its own pid. Ours may be that of a launcher.
        """
        if request:
            textio.write_text(self.folder / "request.json", request.to_json())
        self.write(Status(step=step))
        command = [sys.executable, "-P", "-m", "newflow", "run-checks", str(self.folder)]
        try:  # -P: a file of the project named like a module of Python must not be run
            pid = proc.spawn(command, self.folder, self.folder / "output.txt")
        except NewflowError:
            self.write(Status("crashed", seen=True))
            raise
        self.write(Status(step=step, pid=pid))

    def stop(self, why: str) -> None:
        status = self.status()
        if status.phase == "running":  # so its pid is fresh and belongs to it
            if status.pid:
                proc.kill_tree(status.pid)
            self.write(replace(status, phase="stale", seen=True, text=why))


def _silent(status: Status) -> bool:
    """Not merely quiet: on a busy computer, or after its sleep, the last sign of life is old and the process still there."""
    if status.phase != "running":
        return False
    quiet = abs(time.time() - status.at) > SILENCE
    return not proc.alive(status.pid, status.at if quiet else None) if status.pid else quiet


def new_id(root: Path) -> str:
    """Later ids are greater ones, also when the clock was set back: the last one is the newest run."""
    now, last = datetime.now(UTC), latest(root)
    if last:
        now = max(now, datetime.strptime(last.folder.name, STAMP).replace(tzinfo=UTC) + timedelta(microseconds=1))
    return now.strftime(STAMP)


def create(root: Path, request: Request) -> Run:
    """The folder of a new run, which has not begun yet. Old folders go."""
    run = Run(_place(root) / request.id)
    run.folder.mkdir(parents=True)
    run.write(Status("crashed", seen=True, text="It was interrupted before it began."))
    textio.write_text(run.folder / "request.json", request.to_json())
    for old in _all(root)[:-KEEP]:
        shutil.rmtree(old, ignore_errors=True)
    return run


def latest(root: Path) -> Run | None:
    found = _all(root)
    return Run(found[-1]) if found else None


@contextmanager
def alone(root: Path, seconds: float) -> Iterator[None]:
    """One process at a time. SQLite serves as the lock: it waits on every system, and a process that is killed lets go."""
    file = paths.project_state(root) / "runs.lock"
    db = None
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(file, timeout=seconds, isolation_level=None)
        db.execute("BEGIN EXCLUSIVE")
    except (OSError, sqlite3.Error) as error:
        if db:
            db.close()
        if isinstance(error, sqlite3.OperationalError) and error.sqlite_errorcode & 0xFF == sqlite3.SQLITE_BUSY:
            raise Busy("another `newflow done` is at work here", "repeat in a minute: newflow done --wait") from error
        raise NewflowError(f"cannot use {file}: {error}") from error
    try:
        yield
    finally:
        db.close()


def _place(root: Path) -> Path:
    return paths.project_state(root) / "runs"


def _all(root: Path) -> list[Path]:
    return sorted(file.parent for file in _place(root).glob("*/request.json"))
