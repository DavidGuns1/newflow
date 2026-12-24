"""Health of the notes: links that lead nowhere, files that are gone, doubles. It only looks and changes nothing."""

import os
import posixpath
import re
from collections.abc import Iterator
from pathlib import Path, PureWindowsPath
from urllib.parse import unquote

from newflow import paths
from newflow.brain import notes, store
from newflow.brain.notes import Note
from newflow.errors import NewflowError

_LINK = re.compile(r"\[\[([^\[\]\n]+)\]\]|\]\(<?([^()\s<>]+)>?\)")
_AWAY = ("outdated", "closed")
GONE, _BEHIND, _HERE = range(3)


def run(folder: Path) -> list[str]:
    """One line for every finding in this vault: `<project>/brain`, or `brain_home()` with the lessons for all projects."""
    root = folder.parent
    try:
        here, findings = _read(folder)
    except NewflowError as error:  # the vault or a folder in it is a link, so there is nothing to look at
        return [error.message]
    general = [] if folder == paths.brain_home() else _read(paths.brain_home())[0]
    ids = {note.id for _, note in here}
    known = {id.casefold() for id in (*ids, *(note.id for _, note in general))}
    for path, link in store.walk(folder):
        known |= {path.name.casefold(), path.stem.casefold()}
        if link:
            findings.append(f"{path.relative_to(root).as_posix()}: is a link, and links are not followed")

    for name, note in here:
        named = {key: getattr(note, key) for key in ("repeats", "supersedes", "superseded_by")}
        dead = [f"{key} {id}" for key, id in named.items() if id and id.casefold() not in known]
        if note.status not in _AWAY:
            files = {file: look(root, file) for file in note.files}
            unknown = dict.fromkeys(link for link in _links(note) if posixpath.basename(link).casefold() not in known)
            links = {link: _follow(root, name, link) for link in unknown}
            if gone := [file for file, state in files.items() if state == GONE]:
                findings.append(f"{name}: files that no longer exist: {', '.join(gone)}")
            if behind := [place for place, state in {**files, **links}.items() if state == _BEHIND]:
                findings.append(f"{name}: behind a link, not looked up: {', '.join(behind)}")
            dead += [link for link, state in links.items() if state == GONE]
        findings += [f"{name}: dead link: {link}" for link in dead]

    findings += _doubles(here)
    mine = paths.key(paths.common_dir(root)) + "/"
    findings += [f"general copy {copy.id}: the note it was made from is not here, it was deleted or is on another branch"
                 for _, copy in general if here and copy.status not in _AWAY and copy.source.startswith(mine)
                 and copy.source.removeprefix(mine) not in ids]
    return [" ".join(line.split()) for line in findings]


def _read(folder: Path) -> tuple[list[tuple[str, Note]], list[str]]:
    """Every note with the name of its file, and what cannot be read."""
    found, damaged = [], []
    for file in store.note_files(folder):
        name = file.relative_to(folder.parent).as_posix()
        try:
            found.append((name, notes.load(file)))
        except NewflowError as error:
            damaged.append(f"{name}: cannot be read: {error.message.replace(str(file), '').strip(': ')}")
        except OSError as error:
            damaged.append(f"{name}: cannot be read: {error.strerror}")
    return found, damaged


def _links(note: Note) -> Iterator[str]:
    """Where the links of a note lead, apart from web addresses and what only looks like a link in code."""
    for text in (note.symptom, note.cause, note.fix, note.failed, note.body):
        lines = text.split("\n")
        code = notes.code_lines(lines)
        for number, line in enumerate(lines):
            for wiki, address in () if number in code else _LINK.findall(re.sub(r"`[^`]*`", "", line)):
                target = re.split(r"[|#]", wiki)[0].rstrip("\\").strip() if wiki else unquote(address.partition("#")[0])
                if target and not re.match(r"[A-Za-z][A-Za-z0-9+.-]+:", target):
                    yield target


def _follow(root: Path, name: str, link: str) -> int:
    """A link counts from the folder of its note or from the project."""
    from_note = posixpath.normpath(posixpath.join(posixpath.dirname(name), link))
    return max(look(root, place) for place in (link, from_note, f"{link}.md"))


def look(root: Path, name: str) -> int:
    r"""Only inside the project and never through a link: the repository may be a stranger's, and Windows sends the login of the user
    to any server that a name or a link leads to, as \\server\share does."""
    place = PureWindowsPath(name)
    if place.drive or place.root or any(part == ".." or ":" in part for part in place.parts):
        return GONE
    step = root
    for part in Path(name).parts:
        if step != root and paths.is_link(step):
            return _BEHIND
        step /= part
        if not os.path.lexists(step):
            return GONE
    return _HERE


def _doubles(found: list[tuple[str, Note]]) -> list[str]:
    """Notes that say the same. One that names the other in `repeats` or `supersedes` is no double."""
    groups: dict[tuple[str, str], list[tuple[str, Note]]] = {}
    for name, note in found:
        for key in ("id",) if note.status in _AWAY or note.type == "handoff" else ("id", "title", "error"):
            if text := " ".join(getattr(note, key).casefold().split()):
                groups.setdefault((key, text), []).append((name, note))
    same: dict[tuple[str, ...], list[str]] = {}
    for (key, _), group in groups.items():
        ids = {note.id for _, note in group}
        names = tuple(name for name, note in group if not ids & {note.repeats, note.supersedes})
        if len(names) > 1:
            same.setdefault(names, []).append(key)
    return [f"doubles with the same {' and '.join(keys)}: {', '.join(names)}" for names, keys in same.items()]
