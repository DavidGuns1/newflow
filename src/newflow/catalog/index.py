"""The index of all texts of the library: a short question finds a role, and the rest of the catalog costs nothing.

`state/catalog.db` is made anew when a library or a text of the owner changes. Every word is searched alone in the name, the description
and the text, and the scores are added: so a word that an entry says about itself counts more than one that a long text repeats. An entry
that covers more of the question wins, and a rare word covers more of it than a common one.
"""

import hashlib
import math
import re
import sqlite3
from collections import defaultdict
from collections.abc import Iterator
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from newflow import __version__, paths, textio
from newflow.brain import notes
from newflow.catalog import library
from newflow.errors import NewflowError

PLACES = {"agent": "agents/*.md", "skill": "skills/*/SKILL.md", "command": "commands/*.md", "rule": "rules/**/*.md"}
WEIGHTS = {"agent": 1.25, "skill": 1.0, "command": 0.6, "rule": 0.5}
STOP = frozenset((
    "a", "an", "the", "of", "to", "for", "in", "on", "and", "or", "is", "are", "with", "my", "our", "this", "that", "it", "be", "do",
    "does", "not", "how", "from", "when", "into", "between", "good", "these", "new", "check",
))
WRITING = {"Write", "Edit", "MultiEdit", "NotebookEdit", "*"}
WAIT = 30  # seconds for another command that makes the index; the first reading of all files can take ten

Sources = list[tuple[str, Path, dict[str, str], dict[str, Path]]]


@dataclass(frozen=True)
class Entry:
    kind: str  # agent | skill | command | rule
    name: str  # of a rule with its folder: python/testing
    description: str
    path: Path
    source: str  # own | ecc | ponytail
    read_only: bool  # a role without a tool that writes files
    held: str  # why the text must not be shown, "" for nearly all


def find(query: str, limit: int = 5, kind: str | None = None) -> list[Entry]:
    """The best entries, an exact name first. Held ones are left out."""
    words = dict.fromkeys(word for word in re.findall(r"(?:[^\W_]|[+#])+", query.lower()) if word not in STOP)
    scores, cover = defaultdict[int, float](float), defaultdict[int, float](float)
    matches = "select rowid, bm25(entries, 10, 5) from entries where entries match ?"
    with _index() as (db, entries):
        for word in words:
            found = defaultdict[int, float](float)
            for field in ("words", "description", "body"):
                for row, score in db.execute(matches, (f'{field} : "{word}"',)):
                    found[row] -= score
            for row in found:
                scores[row] += found[row]
                cover[row] += math.log((len(entries) + 1) / (len(found) + 0.5))
    ranked = sorted(scores, key=lambda row: -scores[row] * cover[row] * WEIGHTS[entries[row].kind])
    best = dict.fromkeys([*_named(entries, query, kind), *(entries[row] for row in ranked)])
    return [entry for entry in best if not entry.held and kind in (None, entry.kind)][:limit]


def get(name: str, kind: str | None = None) -> list[Entry]:
    """All entries of this name, held ones too. It may be written as the texts themselves do: `/plan`, `@planner`, `ecc:planner`,
    `agents/planner.md`, `../common/testing.md`, `skills/canvas/SKILL.md`."""
    with _index() as (_, entries):
        return _named(entries, name, kind)


def names() -> dict[str, list[str]]:
    """All names by kind, without held ones."""
    with _index() as (_, entries):
        return {kind: sorted(entry.name for entry in entries.values() if entry.kind == kind and not entry.held) for kind in PLACES}


def _named(entries: dict[int, Entry], text: str, kind: str | None) -> list[Entry]:
    text = "-".join(text.split()).lstrip("/@").rpartition(":")[2].replace("\\", "/")
    parts = [part for part in text.split("/") if part not in ("", ".", "..", "ecc")]
    said = None
    for place in PLACES:
        if f"{place}s" in parts[:-1]:
            said, parts = place, parts[parts.index(f"{place}s") + 1:]
    if parts[-1:] == ["SKILL.md"]:
        said = "skill"
        parts.pop()
    name, kind = "/".join(parts).removesuffix(".md"), kind or said
    return [entry for entry in entries.values() if entry.name == name and kind in (None, entry.kind)]


# --- the database


@contextmanager
def _index() -> Iterator[tuple[sqlite3.Connection, dict[int, Entry]]]:
    sources = _sources()
    own = [(str(file), file.stat().st_mtime_ns, file.stat().st_size) for file in sorted(sources[0][1].rglob("*.md"))]
    stamp = int(hashlib.sha256(repr((__version__, sources, own)).encode()).hexdigest()[:7], 16) or 1  # 0 is an empty database
    try:
        db = _stored(sources, stamp)
    except (OSError, sqlite3.Error):  # the shell of an IDE may read this folder and not write into it: one index for this one answer
        db = sqlite3.connect(":memory:", isolation_level=None)
        _fill(db, sources, stamp)
    with closing(db):
        db.execute("begin")  # the numbers of the entries and the answer come from one state, even if another command makes the index anew
        rows = db.execute("select rowid, kind, name, description, path, source, read_only, held from entries")
        yield db, {row: Entry(kind, name, about, Path(path), source, bool(read_only), held)
                   for row, kind, name, about, path, source, read_only, held in rows}


def _sources() -> Sources:
    """Name, folder, the entries that the sieve holds back there with the reason, and the older versions whose text stands in for them.
    The first one wins when two have the same name."""
    sources: Sources = [("own", paths.library("own"), {}, {})]
    for name in ("ecc", "ponytail"):
        folder, held = library.ensure(name), dict[str, str]()
        for finding in library.findings(name):
            if not finding.weak:
                held.setdefault(finding.entry, f"{finding.rule} in {finding.path}, line {finding.line}")
        sources.append((name, folder, held, library.old_texts(name)))
    return sources


def _stored(sources: Sources, stamp: int) -> sqlite3.Connection:
    file = paths.state() / "catalog.db"
    file.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(file, timeout=WAIT, isolation_level=None)
    try:
        if _stamp(db) != stamp:
            db.execute("begin immediate")
            if _stamp(db) != stamp:  # otherwise another command was faster
                _fill(db, sources, stamp)
            db.execute("commit")
    except BaseException as error:
        db.close()
        if type(error) is sqlite3.DatabaseError:  # the file is damaged, the next command makes a new one
            with suppress(OSError):
                file.unlink()
        raise
    return db


def _stamp(db: sqlite3.Connection) -> int:
    stamp: int = db.execute("pragma user_version").fetchone()[0]
    return stamp


def _fill(db: sqlite3.Connection, sources: Sources, stamp: int) -> None:
    db.execute("drop table if exists entries")
    db.execute("create virtual table entries using fts5(words, description, kind unindexed, name unindexed, path unindexed, "
               "source unindexed, read_only unindexed, held unindexed, body, tokenize = 'porter unicode61')")
    db.executemany("insert into entries values (?, ?, ?, ?, ?, ?, ?, ?, ?)", _rows(sources))
    db.execute(f"pragma user_version = {stamp}")


def _rows(sources: Sources) -> Iterator[tuple[str | bool, ...]]:
    seen = set()
    for source, folder, held, older in sources:
        for kind, pattern in PLACES.items():
            for path in sorted(folder.glob(pattern)):
                place = path.relative_to(folder).as_posix().removesuffix("/SKILL.md")  # the name that `Finding.entry` uses
                name = place.partition("/")[2].removesuffix(".md")
                if (kind, name) in seen:
                    continue
                seen.add((kind, name))
                if place in older and (old := older[place] / path.relative_to(folder)).is_file():
                    path = old
                elif place in held:  # nothing of its text gets into the index
                    yield "", "", kind, name, str(path), source, False, held[place], ""
                    continue
                head, body = _parts(textio.read_text(path) or "")
                about = " ".join(head.get("description", "").split()) or " ".join(re.findall(r"^#{1,3}[ \t]+(.+)$", body, re.M))[:200]
                tools = set(re.findall(r"\w+|\*", head.get("tools", ""))) if kind == "agent" else set()
                read_only = bool(tools) and not tools & WRITING  # a role that names no tools has them all
                yield re.sub("[-_/]", " ", name), about, kind, name, str(path), source, read_only, "", body


def _parts(text: str) -> tuple[dict[str, str], str]:
    """The keys of the header and the text below it. Many rules have no header."""
    try:
        head = notes.header(text)
    except NewflowError:
        return {}, text
    keys = {key: value if isinstance(value, str) else " ".join(value) for key, value in head.items()}
    return keys, re.split(r"\n(?:---|\.\.\.)[ \t\r]*(?:\n|$)", text, maxsplit=1)[-1]
