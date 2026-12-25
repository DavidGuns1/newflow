"""What happened in a working folder: one SQLite file that many hooks write at once."""

import json
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from newflow import paths
from newflow.errors import NewflowError

SCHEMA = 1
KEEP_SECONDS = 30 * 86_400
NEWEST = 50  # rows; to look at all of them would take longer than all the rest here
WAIT_SECONDS = 30  # for the other writers; an edit that is lost would leave code unchecked


@dataclass(frozen=True)
class Row:
    id: int
    at: float
    session: str
    ide: str
    kind: str
    data: dict[str, Any]


class Flow:
    """May be used from several threads."""

    def __init__(self, root: Path) -> None:
        self.path = paths.project_state(root) / "flow.db"
        self._turn = threading.Lock()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._db = sqlite3.connect(self.path, timeout=WAIT_SECONDS, isolation_level=None, check_same_thread=False)
        except (OSError, sqlite3.Error) as error:
            raise NewflowError(f"cannot open {self.path}: {error}") from error
        try:
            with self._use() as db:
                _patiently(db, "PRAGMA synchronous = NORMAL")
                version = db.execute("PRAGMA user_version").fetchone()[0] or _create(db)
            if version > SCHEMA:
                raise NewflowError(f"{self.path} was written by a newer version of NEWFLOW", "Update NEWFLOW on this computer.")
            self._back_to_now()
        except BaseException:
            self.close()
            raise

    def add(self, kind: str, *, session: str = "", ide: str = "", at: float | None = None, **data: Any) -> int:
        """Also drops what is older than 30 days when `kind` is "start". No row comes from the future: `at` may be the time of a file."""
        now = time.time()
        moment = now if at is None else min(at, now)
        with self._use() as db, db:
            db.execute("BEGIN IMMEDIATE")
            if kind == "start":
                db.execute("DELETE FROM rows WHERE at < ?", (moment - KEEP_SECONDS,))
            return db.execute("INSERT INTO rows (at, session, ide, kind, data) VALUES (?, ?, ?, ?, ?)",
                              (moment, session, ide, kind, json.dumps(data))).lastrowid or 0

    def rows(self, kind: str | None = None, *, session: str | None = None, after: float = 0.0) -> list[Row]:
        """In the order they were written; `after` itself is not included."""
        return self._select("id", kind, session, after)

    def last(self, kind: str, *, session: str | None = None) -> Row | None:
        return next(iter(self._select("id DESC LIMIT 1", kind, session, None)), None)

    def settled_at(self) -> float:
        """The moment up to which edits are covered by the newest `settled` row, else 0.0."""
        row = self.last("settled")
        return covered(row) if row else 0.0

    def done_at(self) -> float:
        """The same for the newest `newflow done` alone: a pause in between ends no work."""
        ends = [covered(row) for row in self.rows("settled") if row.data["by"] == "done"]
        return ends[-1] if ends else 0.0

    def edits(self, session: str) -> dict[str, float]:
        """Path -> time of the last edit, only edits after `settled_at`."""
        rows = self.rows("edit", session=session, after=self.settled_at())
        return {row.data["path"]: row.at for row in sorted(rows, key=lambda row: row.at)}

    def close(self) -> None:
        with self._turn:
            self._db.close()

    def _back_to_now(self) -> None:
        """The clock was set back. Rows from the future would cover what is changed now, or stay open until that time comes again."""
        with self._use() as db:
            newest, latest = db.execute(
                "SELECT max(id), max(at) FROM (SELECT id, at FROM rows ORDER BY id DESC LIMIT ?)", (NEWEST,)).fetchone()
            now = time.time()
            if latest and latest > now + 1:  # they keep their order
                db.execute("UPDATE rows SET at = ? - (? - id) * 1e-6 WHERE at > ?", (now, newest, now))

    def _select(self, order: str, kind: str | None, session: str | None, after: float | None) -> list[Row]:
        conditions = {"kind = ?": kind, "session = ?": session, "at > ?": after}
        given = {condition: value for condition, value in conditions.items() if value is not None}
        query = ("SELECT id, at, session, ide, kind, data FROM rows WHERE", " AND ".join(given), "ORDER BY", order)
        with self._use() as db:
            found = db.execute(" ".join(query), tuple(given.values())).fetchall()
        return [Row(number, at, session, ide, kind, json.loads(data)) for number, at, session, ide, kind, data in found]

    @contextmanager
    def _use(self) -> Iterator[sqlite3.Connection]:
        with self._turn:
            try:
                yield self._db
            except sqlite3.Error as error:
                name = getattr(error, "sqlite_errorname", type(error).__name__)  # "disk I/O error" alone stands for thirty of them
                hint = "If this stays, delete the file: only the history of this folder is lost."
                raise NewflowError(f"{self.path}: {error}, {name}", hint) from error


def covered(settled: Row) -> float:
    """The moment up to which this row covers edits. Not later than the row itself: the clock may have been set back since."""
    return min(float(settled.data["until"]), settled.at)


def _patiently(db: sqlite3.Connection, command: str) -> None:
    """For two things SQLite does not wait by itself. Several processes switch a new file to WAL at the same moment. Or a hook was killed:
    Windows takes its memory away some time after its locks, and until then SQLite 3.50 and newer cannot empty the file beside this one."""
    end = time.monotonic() + WAIT_SECONDS
    while True:
        try:
            db.execute(command)
            return
        except sqlite3.OperationalError as error:
            passing = error.sqlite_errorcode & 0xFF == sqlite3.SQLITE_BUSY or error.sqlite_errorcode == sqlite3.SQLITE_IOERR_TRUNCATE
            if not passing or time.monotonic() > end:
                raise
            time.sleep(0.01)


def _create(db: sqlite3.Connection) -> int:
    """Several processes may do this at the same moment."""
    _patiently(db, "PRAGMA journal_mode = WAL")
    with db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("PRAGMA user_version").fetchone()[0]:
            db.execute("CREATE TABLE rows (id INTEGER PRIMARY KEY, at REAL NOT NULL, session TEXT NOT NULL, ide TEXT NOT NULL, "
                       "kind TEXT NOT NULL, data TEXT NOT NULL)")
            db.execute("CREATE INDEX rows_by_kind ON rows (kind)")
            db.execute(f"PRAGMA user_version = {SCHEMA}")
    return int(db.execute("PRAGMA user_version").fetchone()[0])
