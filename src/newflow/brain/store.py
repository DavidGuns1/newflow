"""Notes on the disk: `<project>/brain`, and `brain_home()` with the lessons for all projects.

One lock of this computer guards every change, because several chats may finish at the same moment.
"""

import os
import re
import sqlite3
import textwrap
import time
import unicodedata
from collections.abc import Callable, Collection, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import fields, replace
from itertools import accumulate, chain, count
from pathlib import Path

from newflow import paths, textio
from newflow.brain import notes
from newflow.brain.notes import Note
from newflow.errors import NewflowError
from newflow.mask import HIDDEN, prose

FOLDERS = ("lessons", "decisions", "handoffs")
PLACES = {"decision": ("decisions", "D"), "handoff": ("handoffs", "H")}  # everything else is a lesson
WAIT_SECONDS = 30


def save(root: Path, note: Note) -> Path:
    """Write a new note. `note` itself gets its id, date and path, and its texts are masked from here on.

    A note that comes with an id is written once: saving it again only finishes what a killed process left undone.
    """
    if note.id and not re.fullmatch(notes.ID.pattern, note.id):
        raise NewflowError(f"not the id of a note: {note.id!r}", "leave it empty, the kit gives one")
    from newflow import config  # here and below, because every hook call that looks for a lesson loads this module
    settings = config.load(root)
    share = settings is not None and settings.share and note.scope == "general" and note.type != "handoff"
    hide = _hider(root) if share else None
    project = paths.key(paths.common_dir(root))
    note.files = [name for file in note.files if (name := paths.rel(root, file))]
    _mask(note)
    folder, letter = PLACES.get(note.type, ("lessons", "L"))
    with _alone():
        old = find(root, note.supersedes) if note.supersedes else None
        if old:
            note.supersedes = old.id
        elif note.supersedes:
            raise NewflowError(f"supersedes: there is no note {note.supersedes}", "`newflow recall` shows the ids")
        there = [file for file in note_files(root / "brain") if note.id and _id(file) == note.id]
        note.id = note.id or f"{letter}-{time.strftime('%Y%m%d-%H%M')}"
        note.date = note.date or time.strftime("%Y-%m-%d")
        path = note.path = there[0] if there else _put(root / "brain", folder, note)

        old_copy = _copy(f"{project}/{old.id}") if old and not old.general else old
        copy = None
        if hide:
            source = f"{project}/{note.id}"
            copy = _copy(source)
            if copy is None:
                copy = _general(note, hide, source, old_copy.id if old_copy else "")
                copy.path = _put(paths.brain_home(), "lessons", copy)
        if old and not old.general:
            _mark(old, status="outdated", superseded_by=note.id)
        if old_copy:
            _mark(old_copy, status="outdated", **({"superseded_by": copy.id} if copy else {}))
    return path


def mark(note: Note, **changes: str | int) -> Note:
    """Change keys in the header of the note's file and nothing else there. Returns the note as it is now."""
    with _alone():
        return _mark(note, **changes)


def find(root: Path, id: str) -> Note | None:
    """The note with this id, of the project or else a general one, whatever the owner calls its file."""
    id = found[0] if (found := notes.ID.search(id)) else id
    for vault in (root / "brain", paths.brain_home()):
        for wanted in (id, ""):  # the name of the file tells, unless the owner has changed it
            for note in _notes(vault, wanted.__eq__):
                if note.id == id:
                    return note
    return None


def note_files(vault: Path) -> list[Path]:
    """All notes of a vault, also in folders the owner has added. Links are left out."""
    files = (file for folder in FOLDERS for file, link in walk(place(vault, folder)) if not link and file.name.endswith(".md"))
    return sorted(files, key=str)


def place(vault: Path, *names: str) -> Path:
    """The path of a folder or file in a vault. Everything that reads or writes there asks here first.

    A project may be the work of a stranger, and a link in its vault would lead the next line of `log.md` into the home folder,
    or into a git hook, where it is run as a command. So that vault has no links. The general one is the owner's and may be a link.
    """
    steps = list(accumulate(names, Path.joinpath, initial=vault))
    if vault != paths.brain_home():
        for step in steps:  # from the top, because the system follows a link on the way to what lies behind it
            if paths.is_link(step):
                raise NewflowError(f"{step} is a link, and the notes of a project are not read or written through one",
                                   "put a real folder or file in its place and repeat")
    return steps[-1]


def walk(folder: Path) -> Iterator[tuple[Path, bool]]:
    """Every file below the folder and every link, which is not followed: `True` marks it. Obsidian does not show names with a dot."""
    with suppress(FileNotFoundError, NotADirectoryError), os.scandir(folder) as entries:
        for entry in entries:
            path, inner = folder / entry.name, entry.is_dir(follow_symlinks=False)
            if entry.name.startswith("."):
                continue
            if entry.is_symlink() or (inner and paths.is_link(path)):
                yield path, True
            elif inner:
                yield from walk(path)
            elif entry.is_file(follow_symlinks=False):
                yield path, False


def log(root: Path, line: str) -> None:
    """One line in brain/log.md, which only the owner reads."""
    file = place(root / "brain", "log.md")
    entry = f"- {time.strftime('%Y-%m-%d %H:%M')} {_safe(' '.join(line.split()))}"
    with _alone():
        text = textio.read_text(file) or ""
        newline = "\r\n" if "\r\n" in text else "\n"
        textio.write_text(file, text + (newline if text and not text.endswith("\n") else "") + entry + newline)


def handoff(root: Path, *, did: str, left: str, next: str, facts: Mapping[str, str], draft: bool) -> Path:
    """Where the work stopped. All facts are listed in the text; `branch` and `tool` are fields of the note as well."""
    said = [f"**{label}:** {text.strip()}" for label, text in (("Done", did), ("Left", left), ("Next", next)) if text.strip()]
    listed = ["- {}: {}".format(name, value.strip().replace("\n", "\n  ")) for name, value in facts.items()]
    title = textwrap.shorten(_safe(left or did), 80, placeholder="...") or "Unfinished work"
    return save(root, Note(type="handoff", status="draft" if draft else "open", title=title, body="\n".join([*said, "", *listed]),
                           branch=facts.get("branch", ""), tool=facts.get("tool", "")))


def open_handoffs(root: Path) -> list[Note]:
    """The newest first."""
    handoffs = _notes(root / "brain", lambda id: id[:1] in ("H", ""))
    found = [note for note in handoffs if note.type == "handoff" and note.status in ("open", "draft")]
    return sorted(found, key=lambda note: [int(number) for number in re.findall("[0-9]+", note.id)], reverse=True)


def close_handoffs(root: Path, ref: str) -> None:
    """`ref` names what finished the work: a note or a commit."""
    for note in open_handoffs(root):
        mark(note, status="closed", closed_by=ref)


# --- files

@contextmanager
def _alone() -> Iterator[None]:
    """SQLite serves as the lock: it waits for its turn on every system, and a process that is killed lets go."""
    lock = paths.state() / "brain.lock"
    db = None
    try:
        lock.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(lock, timeout=WAIT_SECONDS, isolation_level=None)
        db.execute("BEGIN EXCLUSIVE")
    except (OSError, sqlite3.Error) as error:
        if db:
            db.close()
        raise NewflowError(f"cannot lock the notes with {lock}: {error}", "another newflow is still writing: repeat in a minute") from error
    try:
        yield
    finally:
        db.close()


def _notes(vault: Path, wanted: Callable[[str], bool]) -> Iterator[Note]:
    """Only files that are wanted by the id in their name are read: in a large vault that takes minutes. A name without an id gives ""."""
    for file in note_files(vault):
        if wanted(_id(file)):
            try:
                note = notes.load(file)
            except (NewflowError, OSError) as error:  # one damaged file must not hide the others
                textio.append_error("brain", error)
                continue
            note.general = vault == paths.brain_home()
            yield note


def _id(file: Path) -> str:
    found = notes.ID.match(file.name)
    return found[0] if found else ""


def _put(vault: Path, folder: str, note: Note) -> Path:
    """Write a new file. The id gets -2, -3 and so on when another note has it."""
    taken = {_id(file) for file, _ in walk(place(vault, folder))}
    start = note.id[:15]  # L-20261224-0900
    note.id = next(id for id in chain([note.id], (f"{start}-{number}" for number in count(2))) if id not in taken)
    path = place(vault, folder, note.id + _slug(note.title) + ".md")
    textio.write_text(path, notes.dump(note))
    return path


def _slug(title: str) -> str:
    """Never begins with a digit: that would look like a part of the id."""
    words = re.findall(r"[^\W_]+", unicodedata.normalize("NFC", title.lower()))
    slug = "-".join(words).lstrip("0123456789-")
    if len(slug) > 50:
        slug = slug[:51].rpartition("-")[0] or slug[:50]
    return "-" + slug if slug else ""


def _mark(note: Note, **changes: str | int) -> Note:
    assert note.path
    above = note.path.parents
    vault = next((folder.parent for folder in above if folder.name in FOLDERS and folder.parent.name == "brain"), above[0])
    path = place(vault, *note.path.relative_to(vault).parts)
    text = textio.read_text(path)
    if text is None:
        raise NewflowError(f"{path}: the note is gone")
    text = notes.rewrite(text, {key: _safe(value) if isinstance(value, str) else value for key, value in changes.items()}, path)
    textio.write_text(path, text)
    return replace(notes.parse(text, path), general=note.general)


def _safe(text: str) -> str:
    return prose(notes.whole(text))


def _mask(note: Note) -> None:
    for item in fields(note):
        value = getattr(note, item.name)
        if isinstance(value, str):
            setattr(note, item.name, _safe(value))
        elif isinstance(value, list):
            setattr(note, item.name, [_safe(text) for text in value])
    note.extra = {key: raw if _safe(f"{key}:{raw}") == f"{key}:{raw}" else f' "{HIDDEN}"' for key, raw in note.extra.items()}


# --- the copy for other projects

EVERYDAY = {"api", "app", "backend", "bot", "client", "code", "frontend", "main", "project", "server", "site", "src", "test", "web",
            "бот", "приложение", "проект", "сайт"}  # such a folder name tells nothing, and a lesson needs the word
_PACKAGE = re.compile(r"""(?:^|[{,])[ \t]*"?name"?[ \t]*[:=][ \t]*["']([^"'\n]{1,200})["']""", re.MULTILINE)
_WORD = re.compile(r"[^\s\"'`<>()\[\]{},;|]+")
_COMMIT = re.compile(r"(?<![\w-])(?=[a-f]*[0-9])(?=[0-9]*[a-f])[0-9a-f]{7,64}(?![\w-])")


def _copy(source: str) -> Note | None:
    minute = source.partition("/")[2][:15]  # the number after it may differ
    return next((note for note in _notes(paths.brain_home(), lambda id: id[:15] == minute) if note.source == source), None)


def _general(note: Note, hide: Callable[[str], str], source: str, supersedes: str) -> Note:
    return Note(
        id=note.id, type=note.type, scope="general", date=note.date, tool=note.tool, source=source, supersedes=supersedes,
        ru=hide(note.ru), keywords=[word for word in map(hide, note.keywords) if word.strip("* ")], error=hide(note.error),
        title=hide(note.title), symptom=hide(note.symptom), cause=hide(note.cause), fix=hide(note.fix), failed=hide(note.failed),
        body=hide(note.body))


def _hider(root: Path) -> Callable[[str], str]:
    """Hides the names of this project, paths and commits."""
    places = []  # these may contain spaces, so no rule about words finds them
    for place in {str(root), os.path.realpath(root), str(Path.home())}:
        parts = re.split(r"[\\/]+", place.rstrip("\\/"))
        if len(parts) > 1:
            places.append(("" if parts[0] else r"(?<![\\/])") + r"[\\/]+".join(map(re.escape, parts)))
    known = re.compile(rf"(?:{'|'.join(sorted(places, key=len, reverse=True))})(?![\w-])(?:[\\/]+[^\s\"'`<>|*?]*)?", re.IGNORECASE)
    names = [r"[\W_]?".join(re.findall(r"[^\W_]+", name)) for name in sorted(_names(root), key=len, reverse=True)]
    called = re.compile(rf"(?<![^\W_])@?(?:{'|'.join(names)})(?![^\W_])", re.IGNORECASE)
    with os.scandir(root) as entries:
        folders = {entry.name for entry in entries if entry.is_dir(follow_symlinks=False) or entry.is_symlink()}

    def hide(text: str) -> str:
        text = known.sub(HIDDEN, text) if places else text
        text = _WORD.sub(lambda found: _without_path(found[0], folders), text)
        text = _COMMIT.sub(HIDDEN, text)
        return called.sub(HIDDEN, text) if names else text

    return hide


def _names(root: Path) -> set[str]:
    """What this project is called: its folder, its repositories, its package. With the owner of a repository as well as without."""
    from newflow import gitx
    shared = paths.common_dir(root)
    found = {root.name, Path(os.path.realpath(root)).name, shared.parent.name if shared.name == ".git" else shared.stem}
    remotes = gitx.try_git(root, "config", "--get-regexp", r"^remote\..*\.url$") or ""
    for address in remotes.split("\n"):
        parts = re.split(r"[\\/:]", address.rstrip("/").removesuffix(".git"))
        found |= {parts[-1], "/".join(parts[-2:])}
    for file in ("pyproject.toml", "package.json", "Cargo.toml"):
        with suppress(OSError):
            if not paths.is_link(root / file) and (package := _PACKAGE.search((root / file).read_text(encoding="utf-8", errors="replace"))):
                found |= {package[1], package[1].rpartition("/")[2]}
    return {name for name in found if len(name) > 2 and re.search(r"[^\W\d_]", name) and name.lower() not in EVERYDAY}


def _without_path(word: str, folders: Collection[str]) -> str:
    bare = word.strip("*").rstrip(".:!?*")
    return word.replace(bare, HIDDEN) if bare and _is_path(bare, folders) else word


def _is_path(word: str, folders: Collection[str]) -> bool:
    first, *others = re.split(r"[\\/]+", word)
    if not others or ("://" in word and first != "file:"):
        return False
    if re.search(r"\.[A-Za-z]\w{0,9}(?::.*)?$", others[-1]):
        return True
    if not first:
        return word.startswith("\\\\") or (word[0] == "/" and len(others) > 1)
    return first in folders or bool(re.fullmatch(r"[A-Za-z]:|\.{1,2}|[~@]|file:|%\w+%|\$\w+", first))
