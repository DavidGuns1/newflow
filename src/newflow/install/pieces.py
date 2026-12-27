"""One change in one file of a foreign project, and the way back.

Before the first change the file is copied to `backups/<time>/` in the state of the project, and `backups/installed.json` remembers which
copy belongs to which file and what we left there. While the file still is what we left, `remove` brings the copy back byte for byte.
After an edit, on another computer or without the state folder only our part goes. When somebody has worked on our part, the file as it
was goes into the copies before we replace that part or take it out.
"""

import hashlib
import json
import os
import re
import stat
import time
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass, replace
from itertools import count
from pathlib import Path, PurePosixPath
from typing import Any

from newflow import gitx, paths, textio
from newflow.errors import NewflowError
from newflow.ides import Piece

RECORD = "installed.json"
ADDED, RENEWED = "chore: add NEWFLOW", "chore: renew NEWFLOW"  # the commits in which the kit saves its files


@dataclass(frozen=True)
class Change:
    """True when the file was changed."""

    done: bool
    copy: Path | None = None  # of the file as it was, when somebody had worked on our part of it

    def __bool__(self) -> bool:
        return self.done


def apply(root: Path, piece: Piece, *, renew: bool = False) -> Change:
    """`renew`: the kit is in the project already, so what lies there is not how the owner had it."""
    path = place(root, piece.path)
    old = textio.read_text(path)
    new = merged(old, piece)
    if new == old:
        return Change(False)
    state = _state(root)
    known = state["files"].get(piece.path)
    copy = _origin(root, piece, old, known, renew)
    kept = _keep(root, piece.path, old) if old and copy is None and _worked_on(root, piece, old, known) else None
    mode = known["mode"] if known and known["copy"] == copy else None if old is None else stat.S_IMODE(path.stat().st_mode)
    state["files"][piece.path] = {"copy": copy, "wrote": _digest(new), "mode": mode, "body": piece.body}
    state["folders"] = sorted({*state["folders"], *(name for name in _folders(piece.path) if not (root / name).exists())})
    textio.write_json(backups(root) / RECORD, state)  # first: after a kill there must be no change that nobody remembers
    textio.write_text(path, new)
    return Change(True, backups(root) / kept if kept else None)


def replaced(piece: Piece, change: Change) -> list[str]:
    """For the owner, when somebody had worked on our part of the file."""
    outside = " Свои правила пишите вне блока NEWFLOW, тогда они останутся." if piece.how == "block" else ""
    return [f"В файле {piece.path} кто-то изменил то, что пишет NEWFLOW, и теперь там снова наш текст.{outside} "
            f"Прежний файл сохранён здесь: {change.copy}"] if change.copy else []


def remove(root: Path, piece: Piece) -> Change:
    """A file that held nothing but our part goes, and so do the folders we made for it."""
    path = place(root, piece.path)
    state = _state(root)
    known = state["files"].pop(piece.path, None)
    old = textio.read_text(path)
    kept = _keep(root, piece.path, old) if old and _worked_on(root, piece, old, known) else None
    new = None if old is None else _without_us(root, piece, old, known)
    if new is not None:
        textio.write_text(path, new)
        if new != old and known and known["mode"] is not None and os.name != "nt":
            # git may have written the file anew since and forgets who could read it. Never open it wider than it is now.
            path.chmod(known["mode"] & stat.S_IMODE(path.stat().st_mode))
    elif old is not None:
        path.unlink()
        for name in reversed(_folders(piece.path)):
            if known and name not in state["folders"]:
                break  # it was there before us
            with suppress(OSError):  # not empty
                (root / name).rmdir()
    if known and state["files"]:
        textio.write_json(backups(root) / RECORD, state)
    elif known:
        (backups(root) / RECORD).unlink()
    return Change(new != old, backups(root) / kept if kept else None)


def present(root: Path, piece: Piece) -> bool:
    text = textio.read_text(place(root, piece.path))
    return text is not None and merged(text, piece) == text


def backups(root: Path) -> Path:
    """Where the copies lie. Closed to other users of the computer from the start: settings may hold keys."""
    folder = paths.project_state(root) / "backups"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder


def written(root: Path) -> set[str]:
    """Files that are exactly as we left them."""
    texts = {name: textio.read_text(root / name) for name in _state(root)["files"]}
    return {name for name, text in texts.items() if text is not None and _digest(text) == _state(root)["files"][name]["wrote"]}


def found(root: Path, piece: Piece) -> bool:
    """Whether `remove` has something to do. Nothing is ours behind a link. NewflowError when nobody can read the file."""
    try:
        path = place(root, piece.path)
    except NewflowError:
        return False
    text = textio.read_text(path)
    return text is not None and (piece.how == "own" or without(text, piece) != text)


def free(root: Path, name: str) -> Path:
    """Where one more copy of this file or folder can go."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    places = (backups(root) / f"{stamp}{f'-{number}' if number else ''}" / name for number in count())
    return next(place for place in places if not place.exists())


def place(root: Path, name: str) -> Path:
    """The path of a file in the project. A link on the way may lead out of the project, so nothing is read or written through one."""
    path = root
    parts = name.split("/")
    for number, part in enumerate(parts, 1):
        path = path / part
        if paths.is_link(path):
            raise NewflowError(f"{path} is a link, and NEWFLOW does not write through links", "put a real file or folder there and repeat")
        needed = "folder" if number < len(parts) else "file"
        if path.exists() and path.is_dir() != (needed == "folder"):
            raise NewflowError(f"{path} is in the way: NEWFLOW needs a {needed} there", "move it, then repeat")
    return path


def merged(text: str | None, piece: Piece) -> str:
    """The text of the file with our part in it, the same text when our part is there."""
    if piece.how == "block":
        return textio.put_block(text or "", str(piece.body), piece.start, piece.end)
    if piece.how == "own":
        return text if text is not None and _ours(text, piece) else str(piece.body)
    data = _parsed(text or "", piece.path)
    new = _merge(data, piece.body, piece.path)
    return text if text and new == data else _dumped(new, text or "")


def without(text: str, piece: Piece, before: str = "") -> str | None:
    """The text without our block or our JSON, None when nothing is left. What the text `before` had already is not ours."""
    if piece.how == "block":
        rest = textio.drop_block(text, piece.start, piece.end)
        return rest if rest or rest == text else None
    data = _parsed(text, piece.path)
    left = _rest(data, piece.body, _parsed(before, piece.path))
    if left == data:
        return text
    return _dumped(left, text) if left else None


# --- which text the file had before us -------------------------------------------------------------------------------


def _origin(root: Path, piece: Piece, old: str | None, known: dict[str, Any] | None, renew: bool) -> str | None:
    """The copy to bring back later. "": there was no file. None: nobody knows any more, only our part can go."""
    if old is None:
        return ""
    if known:  # changed since we wrote it, unless a kill came between the record and the file
        return known["copy"] if _digest(old) == known["wrote"] or old == _copy(root, known) else None
    if renew or (piece.how == "block" and without(old, piece) != old):
        return None
    return _keep(root, piece.path, old)


def _without_us(root: Path, piece: Piece, old: str, known: dict[str, Any] | None) -> str | None:
    copy = _copy(root, known)
    if known and _digest(old) == known["wrote"] and (copy is not None or known["copy"] == ""):
        return copy
    return without(old, piece, copy or "") if piece.how != "own" else None


def _worked_on(root: Path, piece: Piece, old: str, known: dict[str, Any] | None) -> bool:
    """Whether somebody has changed our part since the kit wrote it. Not sure means yes: a copy too many does no harm."""
    if (known and _digest(old) == known["wrote"]) or (piece.how != "own" and without(old, piece) == old):
        return False  # as the kit has left it, or not there
    try:
        return not any(merged(old, replace(piece, body=body)) == old for body in _by_us(root, piece, known))
    except NewflowError:  # a list where we had an object
        return True


def _by_us(root: Path, piece: Piece, known: dict[str, Any] | None) -> Iterator[str | dict[str, Any]]:
    """What the kit has written there: this version, the last one here, and the last one it has committed, on another computer perhaps."""
    yield piece.body
    if known and "body" in known:
        yield known["body"]
    # `newflow promote` writes the block as well, and GitHub adds the number of the pull request
    subject = rf"^({ADDED}|{RENEWED}|docs: a permanent rule from [^ ]+)( \(#[0-9]+\))?$"
    commit = gitx.try_git(root, "rev-list", "-1", "--extended-regexp", f"--grep={subject}", "HEAD", "--", piece.path)
    text = (gitx.read(root, commit or "", piece.path) or b"").decode(errors="replace").replace("\r\n", "\n")
    lines = text.split("\n")
    if not text:
        return
    if piece.how == "json":
        yield _parsed(text, piece.path)
    elif piece.how == "own":
        yield text
    elif piece.start in lines and piece.end in lines:
        yield "\n".join(lines[lines.index(piece.start) + 1:lines.index(piece.end)])


def _ours(text: str, piece: Piece) -> bool:
    return text.replace("\r\n", "\n") == piece.body  # git may have changed the line endings


def _keep(root: Path, name: str, text: str) -> str:
    copy = free(root, name)
    textio.write_text(copy, text)
    return copy.relative_to(backups(root)).as_posix()


def _copy(root: Path, known: dict[str, Any] | None) -> str | None:
    return textio.read_text(backups(root) / known["copy"]) if known and known["copy"] else None


def _state(root: Path) -> dict[str, Any]:
    file = paths.project_state(root) / "backups" / RECORD
    try:
        state: dict[str, Any] = json.loads(textio.read_text(file) or '{"files": {}, "folders": []}')
        return state
    except ValueError as error:
        raise NewflowError(f"{file} is damaged: {error}", "delete it and repeat; the copies next to it stay") from error


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _folders(name: str) -> list[str]:
    """From the top."""
    return [folder.as_posix() for folder in reversed(PurePosixPath(name).parents)][1:]


# --- JSON ------------------------------------------------------------------------------------------------------------


def _parsed(text: str, name: str) -> dict[str, Any]:
    bare = text.removeprefix("\ufeff")
    try:
        data = json.loads(bare) if bare.strip() else {}
    except (ValueError, RecursionError) as error:
        raise NewflowError(f"{name} is not valid JSON: {error}", "repair it, then repeat; nothing in it was changed") from error
    if not isinstance(data, dict):
        raise NewflowError(f"{name} must hold a JSON object", "repair it, then repeat; nothing in it was changed")
    return data


def _merge(old: Any, ours: Any, where: str) -> Any:
    if isinstance(ours, list) and isinstance(old, list):
        return [*(entry for entry in old if entry in ours or not _outdated(entry, ours)), *(entry for entry in ours if entry not in old)]
    if isinstance(ours, dict) and isinstance(old, dict):
        return {**old, **{key: _merge(old[key], value, f"{where}: {key}") if key in old else value for key, value in ours.items()}}
    if isinstance(ours, dict | list):
        raise NewflowError(f"{where} must be {'an object' if isinstance(ours, dict) else 'a list'}", "repair it, then repeat")
    return old


def _rest(old: Any, ours: Any, before: Any) -> Any:
    """`old` without what is ours. The version of the format stays as long as something foreign needs it."""
    if isinstance(old, list) and isinstance(ours, list):
        had_before = before if isinstance(before, list) else []
        return [entry for entry in old if entry in had_before or not (entry in ours or _outdated(entry, ours))]
    if not isinstance(old, dict) or not isinstance(ours, dict):
        return old
    had = before if isinstance(before, dict) else {}
    rest = {}
    for key, value in old.items():
        if key != "version" and key not in had and not isinstance(value, dict | list) and key in ours and value == ours[key]:
            continue
        left = _rest(value, ours.get(key), had.get(key))
        if left or left == value or key in had:
            rest[key] = left
    return {} if all(key not in had and value == ours.get(key) for key, value in rest.items()) else rest


def _outdated(entry: Any, ours: list[Any]) -> bool:
    """Ours, as another version of the kit wrote it: all commands in it are ours. Beside the new entry it would run a second time."""
    commands = _commands(entry)
    return bool(commands) and commands <= _commands(ours)


def _commands(part: Any) -> set[str]:
    if isinstance(part, list):
        return {command for entry in part for command in _commands(entry)}
    if not isinstance(part, dict):
        return set()
    own = {part["command"]} if isinstance(part.get("command"), str) else set()
    return own | _commands(list(part.values()))


def _dumped(data: dict[str, Any], like: str) -> str:
    """In the style of the file: its indent, line endings, byte order mark and end."""
    indent = re.search(r"^([ \t]+)\S", like, re.MULTILINE)
    text = json.dumps(data, ensure_ascii=False, indent=indent[1] if indent else 2)
    text = text.encode(errors="backslashreplace").decode()  # half an emoji becomes \ud83d, which is valid JSON
    bare = like.removeprefix("\ufeff").replace("\r\n", "\n")
    text += bare[len(bare.rstrip()):] if bare.strip() else "\n"
    return like[:like.startswith("\ufeff")] + (text.replace("\n", "\r\n") if "\r\n" in like else text)
