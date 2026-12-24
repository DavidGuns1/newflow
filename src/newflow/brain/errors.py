"""Finds the error that a note has recorded in the output of a failed command.

The error is looked up in the output, not the other way round. Each of its lines stands for itself, because one says what happened and the
others change from case to case. 70% of its words that tell something must stand close together in the output, and so must those behind
the last colon: there is the cause, before it only who reports it. Paths, numbers and names change too. They decide which note comes
first, and count as words only when nothing else in the line tells anything. Every scan stays linear, an output may hold anything.
"""

import json
import re
import sqlite3
from collections import Counter
from collections.abc import Collection, Iterable, Iterator, Mapping
from typing import NamedTuple

from newflow.mask import COLOUR

SHARE = 0.7
CROWD = 3  # an error of more notes than that is an everyday one
NAMED = 0.1  # more for a note whose names stand in the output as well
LINES, CHARACTERS = 300, 200_000  # of the end of an output
LONGEST = 20, 200  # lines and words of a line, more is no error but a log
SPARE = 3  # so many words more than twice its own may lie between the first and the last word of a line

TABLES = (
    "CREATE TABLE errors (note INTEGER NOT NULL, words TEXT NOT NULL, cause TEXT NOT NULL, must TEXT NOT NULL, names TEXT NOT NULL, "
    "stretch INTEGER NOT NULL, kind TEXT NOT NULL, alone INTEGER NOT NULL)",
    "CREATE INDEX errors_by_note ON errors (note)",
    "CREATE INDEX errors_by_kind ON errors (kind, note)",
    "CREATE TABLE anchors (word TEXT NOT NULL, note INTEGER NOT NULL)",
    "CREATE INDEX anchors_by_word ON anchors (word)",
)

# Failures of every kind print them, so they tell nothing about a cause
EVERYDAY = frozenset(re.findall(r"\w+", """
    a about after again against all also an and any are as at be because been before being between both but by can cannot could couldn did
    didn do does doesn don down during each either every for from had has have here how if in into is isn it its may more must neither no
    nor not of off on only or our out over per please should so some such than that the their then there these they this through to too
    unable until up very via was wasn we were what when where which while who why will with within without won would yet you your
    не на в во из к ко с со и или по за для при от до о об это

    actual actually assert assertion bash build builds built call called cause caused cmd code command compile compiled compiling
    completed core debug detail details err errno error errors exception exit exited expect expected fail failed failing fails failure
    failures fatal file files goroutine got help hint info job js last level line log main make makefile message most note npm occurred
    panic panicked passed powershell process processing py reason received recent returned run running see sh stack started status step
    target task test tests thread throw thrown trace traceback try ts uncaught unhandled using warn warning zsh

    aggregateerror apierror argumenterror argumentexception assertionerror attributeerror axioserror clienterror commanderror
    connectionerror databaseerror eacces eexist elifecycle enoent eperm fetcherror filenotfounderror httperror illegalargumentexception
    illegalstateexception importerror indexerror integrityerror interfaceerror internalerror invalidoperationexception ioerror ioexception
    keyerror modulenotfounderror nameerror networkerror operationalerror oserror permissionerror programmingerror rangeerror
    referenceerror requestexception runtimeerror runtimeexception sqlexception standarderror syntaxerror timeouterror typeerror
    validationerror valueerror winerror
"""))

# These say what is wrong, but not what about: the file, the host or the key named beside them is the point
_GENERIC = re.compile("|".join((
    "access(?: is)? denied|operation not permitted|permission denied|bad request|internal server error|invalid argument",
    "connection refused|connection reset by peer|(?:connection|operation) timed out",
    "cannot find the (?:file|path) specified|file not found|no such file or directory",
    "invalid syntax|syntax error|unexpected (?:eof|identifier|token|end of (?:file|input|json input))",
    "an error occurred|something went wrong|unexpected error|unknown error",
)), re.IGNORECASE)

# These say nothing at all: a tool prints them after any failure
_TRAILER = re.compile("|".join((
    # the end of a program
    r"exit(?:ed)? (?:with )?(?:code|status)|exited with|non-?zero (?:exit )?(?:code|status)|did not complete successfully",
    "subcommand failed|most recent call last|during handling of the above exception, another exception occurred",
    "see the inner exception for details",
    r"the above exception was the direct cause of the following exception|(?:unhandled|emitted) '?error'? event(?: on \w+ instance)?",
    # package managers
    r"a complete log of this run can be found in|lifecycle script|this is probably not a problem with npm|failed at the \S+ \S+ script",
    "there is likely additional logging output above|for documentation about this command|subprocess-exited-with-error",
    "this error originates from a subprocess|is likely not a problem with pip|encountered error while generating package metadata",
    "an error occurred while installing|bundler cannot continue|succeeds before bundling|to their original content",
    # compilers and builds
    r"build stopped|with an exception|what went wrong|run with --[\w-]+(?: or --[\w-]+)? option to get .*|get more help at",
    r"a failure occurred while executing|execution failed for task|failed to execute goal|due to (?:\d+ )?previous errors?",
    "for more information.*|run with `rust_backtrace.*|ld returned|failed to solve|configuring incomplete, errors occurred|see also",
    r"to see the full stack trace.*|re-run maven using.*|the following build commands failed|webpack \S+ compiled with",
    # tests, git
    r"short test summary info|interrupted: \d+ errors? during collection|importing test module|make sure your test modules/packages have.*",
    "test suite failed to run|could not read from remote repository|make sure you have the correct access rights|and the repository exists",
)), re.IGNORECASE)

# Lines that show a place in the code: frames of a stack, a line of source with its number, the statement that failed
_PLACE = re.compile(r"""\s*+ (?: at\s | File\ " | LINE\ \d++: | --> | ❯ | (?: >\s*+ )? (?: \d++\s*+ )? [|│] )""", re.VERBOSE)

_PIECE = re.compile(r"""[^\s'"`‘’“”«»(){}\[\]<>,;|=]+""")
_QUOTES = {"''", '""', "``", "`'", "‘’", "“”", "«»"}
_CODE = re.compile(r"[A-Z]{1,6}-?\d{3,6}|[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+|E[A-Z]{4,}|[45]\d\d")
_CLASS = re.compile(r"[a-zа-яё][A-ZА-ЯЁ]|[A-ZА-ЯЁ]{2}[a-zа-яё]")
_SIGNS = ".!?*-+#&@%$~_…"


def read(text: str) -> Iterator[tuple[str, str]]:
    """The words of a text in lower case, each with its kind: a `word`; a `code` such as E0502, 413 or CERT_EXPIRED; a `class`, here
    `.pooltimeout` for httpx.PoolTimeoutError; a `name`: what stands in quotes, a path or an address (its last part), a file, an
    identifier, a version. Other numbers are left out."""
    for found in _PIECE.finditer(text):
        start, end = found.span()
        quoted = text[max(start - 1, 0):start] + text[end:end + 1] in _QUOTES
        piece = found[0].strip("\\").replace("\\", "/")
        if "/" in piece:
            yield from _name(piece.rstrip("/.:").rpartition("/")[2].partition(":")[0])
            continue
        for part in piece.split(":"):
            part = part.strip(_SIGNS)
            last = part.rpartition(".")[2]
            said = last if last[:1].isupper() else part  # of the full name of a class only the last part tells something
            if said.lower() in EVERYDAY:
                yield said.lower(), "word"
            elif quoted:
                yield from _name(part)
            elif _CODE.fullmatch(part):
                yield part.lower(), "code"
            elif re.search(r"\d|_", part) or said == part and ("." in part or part[:1].islower() and part != part.lower()):
                yield from _name(part)
            elif said != part or _CLASS.search(part):
                yield from _name(re.sub("(?:Error|Exception)$", "", said) or said, "class", ".")
            else:
                yield from ((word, "word") for word in re.findall(r"[a-zа-яё]{2,}", part.lower()))


def _name(text: str, kind: str = "name", mark: str = "") -> Iterator[tuple[str, str]]:
    name = re.sub(r"[^a-zа-яё\d@._-]", "", text.strip(_SIGNS).lower())
    if len(name) > 1 and re.search(r"[^\d@._-]", name) and not re.search(r"@v?\d", name):  # a package and its version
        yield mark + name, kind


def places(text: str) -> dict[str, list[int]]:
    found: dict[str, list[int]] = {}
    for place, (word, _) in enumerate(read(text)):
        found.setdefault(word, []).append(place)
    return found


def share(words: Collection[str], stretch: int, where: Mapping[str, Iterable[int]]) -> float:
    """The part of different words that stands in one stretch of the output."""
    stands = sorted((place, word) for word in words for place in where.get(word, ()))
    inside: Counter[str] = Counter()
    first = best = 0
    for place, word in stands:
        inside[word] += 1
        while place - stands[first][0] >= stretch:
            gone = stands[first][1]
            inside[gone] -= 1
            if not inside[gone]:
                del inside[gone]
            first += 1
        best = max(best, len(inside))
    return best / len(words)


def add(db: sqlite3.Connection, note: int, error: str) -> None:
    """Only the rarest words lead to a line, 30% of them and one more: when 70% are there, one of these always is."""
    lines = _lines(error)
    for row in [row for line in lines if (row := _row(line))] or [_whole("\n".join(lines))]:
        if not row.words:
            continue
        db.execute("INSERT INTO errors VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                   (note, *map(" ".join, (row.words, row.cause, row.must, row.names)), row.stretch, row.kind, row.alone))
        used = dict(db.execute("SELECT value, (SELECT count(*) FROM (SELECT 1 FROM anchors WHERE word = value LIMIT 100)) "
                               "FROM json_each(?)", (json.dumps(list(row.words)),)))
        rare = sorted(row.words, key=lambda word: (used[word], word))
        db.executemany("INSERT INTO anchors VALUES (?, ?)", [(word, note) for word in rare[:len(rare) * 3 // 10 + 1]])


def _lines(error: str) -> list[str]:
    """Those that do not show a place in the code, or all when there is nothing else."""
    lines, place = [], None
    for line in COLOUR.sub("", error).split("\n"):
        depth = len(line) - len(line.lstrip())
        if place is not None and depth > place:  # Python shows the source below a place
            continue
        place = depth if line.lstrip().startswith('File "') else None
        if line.strip() and not _PLACE.match(line):
            lines.append(line)
    return (lines or [error])[:LONGEST[0]]


class Row(NamedTuple):
    words: set[str]  # 70% of them must stand close together
    cause: set[str]  # and 70% of these
    must: set[str]  # and all of these somewhere
    names: set[str]  # they lift the note
    stretch: int
    kind: str  # two errors that differ only in a name are of one kind
    alone: bool  # it proves something without the same file


def _row(line: str) -> Row | None:
    """None when the line tells nothing that other failures would not say too."""
    parts = [list(read(part)) for part in re.split(r":\s", line)]
    said = [word for part in parts for word in part][:LONGEST[1]]
    must = {word for word, _ in said if word.isdigit()}
    names = {word for word, kind in said if kind == "name"}
    marks = {word for word, kind in said if kind in ("class", "code")} - must
    words = {word for word, _ in said} - names - marks - EVERYDAY
    if len(words) < 2 or sum(kind == "word" for _, kind in said) < 3:
        words |= marks  # the shorter a message, the more it matters who says it
    else:
        names |= marks
    stretch = 2 * len(said) + SPARE
    if len({word for word, _ in read(_TRAILER.sub(" ", _GENERIC.sub(" ", line)))} & words - must) > 1 or words and words <= marks:
        cause = set[str]()
        for part in reversed(parts):
            cause |= {word for word, _ in part} & words
            if len(cause) > 1:
                break
        return Row(words, cause, must, names, stretch, " ".join(word for word, _ in said if word not in names), True)
    if names and any(kind != "name" for _, kind in said) and not _TRAILER.search(line):  # the name is the point
        return Row({word for word, _ in said}, set(), must | names, names, stretch, " ".join(word for word, _ in said), True)
    return None


def _whole(error: str) -> Row:
    said = list(read(error))[:LONGEST[1]]
    words = {word for word, _ in said} if any(kind != "name" for _, kind in said) else set[str]()
    return Row(words, set(), set(), set(), 2 * len(said) + SPARE, " ".join(word for word, _ in said), False)


def find(db: sqlite3.Connection, output: str, same_file: Collection[int] = ()) -> dict[int, float]:
    """Notes whose error stands in the output, with its share. `same_file`: the notes about a file that has to do with this failure.

    Other notes come only when the match proves something: the error is not an everyday one, its line says more than every failure does,
    the cause stands there too, and every code in it.
    """
    where = places("\n".join(COLOUR.sub("", output[-CHARACTERS:]).split("\n")[-LINES:]))
    rows = db.execute("SELECT note, words, cause, must, names, stretch, kind, alone FROM errors WHERE note IN "
                      "(SELECT note FROM anchors WHERE word IN (SELECT value FROM json_each(?)))", (json.dumps(list(where)),))
    everyday = {kind for kind, in db.execute("SELECT kind FROM errors GROUP BY kind HAVING count(DISTINCT note) > ?", (CROWD,))}
    found: dict[int, float] = {}
    for note, *texts, stretch, kind, alone in rows:
        near = note in same_file
        if not near and (not alone or kind in everyday):
            continue
        words, cause, must, names = (text.split() for text in texts)
        if sum(word in where for word in words) / len(words) < SHARE or (part := share(words, stretch, where)) < SHARE:
            continue
        if not near and (not all(word in where for word in must) or cause and share(cause, stretch, where) < SHARE):
            continue
        if names:
            part += NAMED * sum(name in where for name in names) / len(names)
        found[note] = max(part, found.get(note, 0.0))
    return found
