"""Finds past lessons: by the words of a question, by a file, by the error in the output of a command.

The notes are the truth. The index beside them follows the time and size of their files, and is made again when it is broken or of
another version. It only says which files to open: what is shown always comes from the note itself.
"""

import heapq
import json
import math
import os
import re
import sqlite3
import time
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from contextlib import closing, suppress
from dataclasses import dataclass
from operator import itemgetter
from pathlib import Path
from typing import TypeVar

from newflow import paths, textio
from newflow.brain import check, errors, notes, store
from newflow.brain.notes import Note
from newflow.errors import NewflowError

VERSION = 2
HOOK_SECONDS = 0.6  # for reading new notes of one vault while an IDE waits: a file nobody has opened yet costs up to 15 ms on Windows
LARGEST = 200_000  # bytes, no lesson is that long
WAIT_SECONDS = 10  # for another process that writes the index
SPARE = 10  # so many more notes than asked for are opened, because what stands in them changes the order

_T = TypeVar("_T")
_Matches = tuple[int, dict[str, list[tuple[int, float]]]]  # size of the vault; word -> notes with their BM25


@dataclass(frozen=True)
class Hit:
    note: Note
    score: float
    why: str  # query | file | error
    gone: bool = False  # none of its files exists any more


class Vault:
    """One folder of notes. `without` is the key of a project: the copies it has put into the general vault do not come back to it."""

    def __init__(self, folder: Path, *, general: bool = False, without: str = "") -> None:
        self.folder = folder
        self.general = general
        self._without = f"{without}/"
        self._index = paths.state() / "brain" / f"{paths.key(folder)}.db"
        self._files: dict[int, str] = {}  # what the index knew at the last question

    def sync(self) -> None:
        """Every question does this by itself. When no file has changed, it costs one look into the folder."""
        self._ask(lambda db: None)

    def search(self, query: str, limit: int = 3) -> list[Hit]:
        return _search([self], query, limit)

    def by_file(self, path: str) -> list[Note]:
        """All lessons about a file, those that have helped first, then the newest. For hooks: many new notes are read bit by bit."""
        rows = self._ask(lambda db: db.execute("SELECT note FROM files WHERE path = ?", (path,)).fetchall(), HOOK_SECONDS)
        found = [note for (id,) in rows if (note := self.open(id))]
        return sorted(found, key=lambda note: (note.helped, note.id[1:]), reverse=True)

    def by_error(self, output: str, files: Sequence[str] = ()) -> list[Hit]:
        """Lessons whose recorded error stands in the output of a failed command. `files`: those the failure has to do with. For hooks."""
        def ask(db: sqlite3.Connection) -> dict[int, float]:
            about = db.execute("SELECT note FROM files WHERE path IN (SELECT value FROM json_each(?))", (json.dumps(list(files)),))
            return errors.find(db, output, {note for (note,) in about})

        best = heapq.nlargest(SPARE, self._ask(ask, HOOK_SECONDS).items(), key=itemgetter(1))
        hits = [Hit(note, score, "error", self.gone(note)) for id, score in best if (note := self.open(id))]
        return sorted(hits, key=lambda hit: (not hit.gone, hit.score, hit.note.helped, hit.note.id[1:]), reverse=True)

    def matches(self, wanted: Iterable[str]) -> _Matches:
        """One question for each word."""
        def ask(db: sqlite3.Connection) -> _Matches:
            size = db.execute("SELECT count(*) FROM words_docsize").fetchone()[0]
            return size, {word: db.execute("SELECT rowid, bm25(words, 5, 4, 6, 1, 1, 6, 6) FROM words WHERE words MATCH ?",
                                           (f'"{word}"',)).fetchall() for word in wanted}
        return self._ask(ask)

    def open(self, id: int) -> Note | None:
        """None for the copy of an own note, and for a file that has gone or broken a moment ago: the next `sync` records that."""
        with suppress(KeyError, NewflowError, OSError):
            return self._load(self._files[id])
        return None

    def gone(self, note: Note) -> bool:
        root = self.folder.parent
        return bool(note.files) and all(check.look(root, file) == check.GONE for file in note.files[:100])

    def _load(self, file: str) -> Note:
        note = notes.load(store.place(self.folder, *file.split("/")))
        note.general = self.general
        return note

    # --- the index

    def _ask(self, question: Callable[[sqlite3.Connection], _T], seconds: float = math.inf) -> _T:
        """The answer of an index that has caught up with the files."""
        listing = self._listing()
        trouble: Exception | None = None
        for _ in range(20):
            try:
                self._index.parent.mkdir(parents=True, exist_ok=True)
                with closing(sqlite3.connect(self._index, timeout=WAIT_SECONDS, isolation_level=None)) as db:
                    if _prepared(db):
                        return self._follow(db, question, listing, seconds)
            except (OSError, sqlite3.Error) as error:
                trouble = error
                if getattr(error, "sqlite_errorcode", 0) & 0xFF not in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
                    break
            try:
                for file in (self._index.with_name(self._index.name + "-journal"), self._index):
                    file.unlink(missing_ok=True)
            except PermissionError as error:  # on Windows as long as another process has it open
                trouble = error
                time.sleep(0.05)
        raise NewflowError(f"{self._index}: {trouble}", "delete this file and repeat: it is made again from the notes") from trouble

    def _listing(self) -> dict[str, tuple[int, int]]:
        """Time and size of every note. The same files as in `store.note_files`, but with one question for a whole folder: at 10,000
        notes 30 ms instead of 170, and every hook passes here."""
        found = {}
        folders = list(store.FOLDERS)
        for folder in folders:  # grows on the way
            with suppress(FileNotFoundError, NotADirectoryError), os.scandir(store.place(self.folder, *folder.split("/"))) as entries:
                for entry in entries:
                    name = f"{folder}/{entry.name}"
                    if entry.name.startswith(".") or not (name.isascii() or notes.whole(name) == name):
                        continue  # hidden, or a name with half a character, which no database can hold
                    if entry.is_dir(follow_symlinks=False):
                        if not paths.is_link(Path(entry.path)):
                            folders.append(name)
                    elif name.endswith(".md") and entry.is_file(follow_symlinks=False):
                        status = entry.stat(follow_symlinks=False)
                        found[name] = status.st_mtime_ns, status.st_size
        return found

    def _follow(self, db: sqlite3.Connection, question: Callable[[sqlite3.Connection], _T], listing: dict[str, tuple[int, int]],
                seconds: float) -> _T:
        """The numbers of the notes and the answer come from one state of the index: at any moment another process may write the same notes
        anew, and then they have other numbers."""
        written = False
        while True:
            with db:
                db.execute("BEGIN")
                known = _known(db)
                old = {file: stamp for file, (_, stamp, _) in known.items()}
                if written or old == listing:
                    self._files = {id: file for file, (id, _, source) in known.items() if not source.startswith(self._without)}
                    return question(db)
            self._write(db, old, listing, seconds)
            written = True

    def _write(self, db: sqlite3.Connection, old: dict[str, tuple[int, int]], listing: dict[str, tuple[int, int]], seconds: float) -> None:
        """Files are read before the transaction, so nobody waits for them. One that changes meanwhile has another time and comes again."""
        read = self._read([file for file, stamp in listing.items() if old.get(file) != stamp], listing, seconds)
        with db:
            db.execute("BEGIN IMMEDIATE")
            changed = json.dumps([*(file for file, stamp in old.items() if listing.get(file) != stamp), *read])
            for statement in _FORGET:
                db.execute(statement, (changed,))
            for file, note in read.items():
                _add(db, file, listing[file], note)

    def _read(self, files: Sequence[str], listing: dict[str, tuple[int, int]], seconds: float) -> dict[str, Note | None]:
        """A file that is no note is None: it is recorded once and gets its place in the index. One that another program holds at this
        moment is left out, so the next question tries again.

        A command reads in several threads, which is three times faster. Not so a hook: they would hold its process when it is late.
        """
        found: dict[str, Note | None] = {}
        end = time.monotonic() + seconds

        def load(file: str) -> None:
            try:
                if listing[file][1] > LARGEST:
                    raise NewflowError(f"{self.folder / file}: too long for a note, it is left out", "shorten it or move it elsewhere")
                found[file] = self._load(file)
            except NewflowError as error:
                found[file] = None
                textio.append_error("brain", error)
            except OSError as error:
                textio.append_error("brain", error)

        if seconds == math.inf:
            from concurrent.futures import ThreadPoolExecutor  # here, because hooks never need it
            with ThreadPoolExecutor(8) as pool:
                list(pool.map(load, files))
        else:
            for file in files:
                load(file)
                if time.monotonic() >= end:
                    break
        return found


def vaults(root: Path) -> list[Vault]:
    """The notes of a project, then those of all others."""
    return [Vault(root / "brain"), Vault(paths.brain_home(), general=True, without=paths.key(paths.common_dir(root)))]


def recall(root: Path, query: str, limit: int = 3) -> list[Hit]:
    return _search(vaults(root), query, limit)


# --- the order

HELPED = 0.1  # more for every time, at most 5 times
GONE = 0.5
OTHER = 0.7  # a note of another project, until it has helped: measured, the own notes lose nothing


def _search(vaults: Sequence[Vault], query: str, limit: int) -> list[Hit]:
    """BM25 of every word is added up, then multiplied by the number of words found: a note that covers more of the question wins over
    one with a single rare word. The notes of other projects that get a place stand below the own ones until they have helped."""
    wanted = words(query)
    asked = [vault.matches(wanted) for vault in vaults]
    size = sum(number for number, _ in asked)
    hits = []
    for vault, (own_size, rows) in zip(vaults, asked, strict=True):
        scores: dict[int, list[float]] = {}
        for word in wanted:  # BM25 counts how rare a word is in its own vault, two vaults need one measure
            scale = _rarity(size, sum(len(rows[word]) for _, rows in asked)) / _rarity(own_size, len(rows[word]))
            for id, rank in rows[word]:
                entry = scores.setdefault(id, [0.0, 0])
                entry[0] -= rank * scale
                entry[1] += 1
        ranked = ((total * count, id) for id, (total, count) in scores.items())
        for score, id in heapq.nlargest(limit + SPARE, ranked):
            if note := vault.open(id):
                gone = vault.gone(note)
                score *= (1 + HELPED * min(note.helped, 5)) * (GONE if gone else 1) * (OTHER if _foreign(note) else 1)
                hits.append(Hit(note, score, "query", gone))
    best = sorted(hits, key=lambda hit: -hit.score)[:limit]
    return sorted(best, key=lambda hit: _foreign(hit.note))


def _foreign(note: Note) -> bool:
    return note.general and not note.helped


def _rarity(notes: int, having: int) -> float:
    """As SQLite counts it."""
    return max(math.log((notes - having + 0.5) / (having + 0.5)), 1e-6)


# --- words

_ENDING = re.compile(
    r"(?:иями|ями|ами|иях|ого|его|ому|ему|ыми|ими|ешь|ишь|ются|утся|ится|ется|аются|ать|ять|ить|еть|ает|яет|ует|ают|яют"
    r"|ий|ый|ой|ая|яя|ое|ее|ые|ие|ов|ев|ей|ам|ям|ах|ях|ом|ем|ую|юю|ы|и|а|я|о|е|у|ю|ь)$")


def stems(text: str) -> list[str]:
    """Words in lower case. A Russian one loses its ending and what is behind its 7th letter."""
    return [_stem(word) for word in re.findall(r"[a-zа-я0-9]+", unicodedata.normalize("NFC", text).lower().replace("ё", "е"))]


def _stem(word: str) -> str:
    if len(word) < 5 or not "а" <= word[0] <= "я":
        return word
    return word[:7] if len(word) > 11 else _ENDING.sub("", word)[:7]  # the longest ending has 5 letters


_STOP = frozenset(stems(
    "не на в во с со и а но у к ко по за то нет всех всю всё два при это этот почему после опять снова что как когда "
    "уже ещё бы же ли мне меня мы вы он она они там тут где из до от для или если только просто сейчас "
    "the a an of to in is at from has been by on error and or for with that this"))


def words(query: str) -> list[str]:
    """What there is to look for, each word once."""
    return [word for word in dict.fromkeys(stems(query)) if word not in _STOP and len(word) > 1]


# --- tables

_TABLES = (
    "CREATE TABLE notes (id INTEGER PRIMARY KEY AUTOINCREMENT, file TEXT NOT NULL UNIQUE, time INTEGER NOT NULL, size INTEGER NOT NULL, "
    "source TEXT NOT NULL)",
    "CREATE VIRTUAL TABLE words USING fts5(title, symptom, error, cause, fix, ru, keywords, tokenize = 'unicode61')",
    "CREATE TABLE files (path TEXT NOT NULL, note INTEGER NOT NULL)",
    "CREATE INDEX files_by_path ON files (path)",
    *errors.TABLES,
    f"PRAGMA user_version = {VERSION}",
)
# The names of files come as one JSON list
_FORGET = (
    "DELETE FROM words WHERE rowid IN (SELECT id FROM notes WHERE file IN (SELECT value FROM json_each(?)))",
    "DELETE FROM files WHERE note IN (SELECT id FROM notes WHERE file IN (SELECT value FROM json_each(?)))",
    "DELETE FROM errors WHERE note IN (SELECT id FROM notes WHERE file IN (SELECT value FROM json_each(?)))",
    "DELETE FROM anchors WHERE note IN (SELECT id FROM notes WHERE file IN (SELECT value FROM json_each(?)))",
    "DELETE FROM notes WHERE file IN (SELECT value FROM json_each(?))",
)


def _prepared(db: sqlite3.Connection) -> bool:
    """An empty file gets its tables. False for the index of another version of the kit."""
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if not version:
        with db:
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]  # another process may have been faster
            for statement in () if version else _TABLES:
                db.execute(statement)
        version = version or VERSION
    return bool(version == VERSION)


def _known(db: sqlite3.Connection) -> dict[str, tuple[int, tuple[int, int], str]]:
    return {file: (id, (at, size), source) for id, file, at, size, source in db.execute("SELECT id, file, time, size, source FROM notes")}


def _add(db: sqlite3.Connection, file: str, stamp: tuple[int, int], note: Note | None) -> None:
    """An outdated note, a handoff and a damaged file are only remembered, so that nobody reads them again."""
    id = db.execute("INSERT INTO notes (file, time, size, source) VALUES (?, ?, ?, ?)",
                    (file, *stamp, note.source if note else "")).lastrowid
    if id is None or note is None or note.type == "handoff" or note.status.lower() == "outdated":
        return
    texts = (note.title, note.symptom, note.error, note.cause, f"{note.fix} {note.failed} {note.body}", note.ru, " ".join(note.keywords))
    db.execute("INSERT INTO words (rowid, title, symptom, error, cause, fix, ru, keywords) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
               (id, *(" ".join(stems(text)) for text in texts)))
    db.executemany("INSERT INTO files VALUES (?, ?)", [(path, id) for path in dict.fromkeys(note.files)])
    errors.add(db, id, note.error)
