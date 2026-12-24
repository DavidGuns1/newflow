"""Text files: whole reads and writes, a marked block inside a file of the owner, TOML, the error log."""

import errno
import json
import math
import os
import re
import stat
import sys
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import suppress
from pathlib import Path
from typing import BinaryIO, TypeVar

from newflow import paths
from newflow.errors import NewflowError

LOG_LIMIT = 1_000_000
_T = TypeVar("_T")


def read_text(path: Path) -> str | None:
    """The text exactly as it is, with its line endings and byte order mark. None when there is no such file."""
    data = _patiently(lambda: _bytes(path))
    try:
        return None if data is None else data.decode()
    except UnicodeDecodeError as error:
        raise NewflowError(f"{path} is not in UTF-8", "save the file as UTF-8 and repeat") from error


def write_text(path: Path, text: str) -> bool:
    """Write the text exactly as given, line endings included. Until the new file is complete, the old one stays."""
    data = text.encode()
    target = Path(os.path.realpath(path))  # a symlink stays a symlink
    draft = target.with_name(f".{os.urandom(6).hex()}.newflow-tmp")
    try:
        old = _patiently(lambda: _bytes(target))
        if old == data:
            return False
        target.parent.mkdir(parents=True, exist_ok=True)
        rights = 0o666 if old is None else stat.S_IMODE(target.stat().st_mode)
        if os.name == "nt" and not rights & stat.S_IWRITE:
            raise PermissionError(errno.EACCES, "it is read-only")  # no program will release it, so there is nothing to wait for
        # Never wider rights than at the end: whoever opens the draft in such a moment goes on reading it later.
        with open(draft, "xb", opener=lambda name, flags: os.open(name, flags, rights)) as file:
            if old is None:
                rights = stat.S_IMODE(os.fstat(file.fileno()).st_mode)  # the usual ones here: umask, access list of the folder
                _allow(file, 0o600)
            file.write(data)
            file.flush()
            os.fsync(file.fileno())  # otherwise a power cut can leave a file full of zeros
            _allow(file, rights)
        _patiently(lambda: draft.replace(target))
    except OSError as error:
        raise NewflowError(f"cannot write {path}: {error.strerror or error}",
                           "close the program that has the file open, check the rights, and repeat") from error
    finally:
        with suppress(OSError):  # mostly it is gone already; an error here must not replace the one above
            draft.unlink()
    return True


def _allow(file: BinaryIO, rights: int) -> None:
    if sys.platform != "win32":  # there the folder decides
        with suppress(OSError):  # some disks know no rights
            os.fchmod(file.fileno(), rights)


def _bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        return None
    except PermissionError:
        if path.is_dir():  # Windows has one word for all troubles, and this one does not pass
            raise IsADirectoryError(errno.EISDIR, "it is a folder", str(path)) from None
        raise


def _patiently(action: Callable[[], _T], tries: float = 500) -> _T:
    """Windows refuses a file that another program reads or exchanges at this moment.

    The tries are counted, not the seconds: on a free computer 500 take 10 s, on a busy one 10 s may be a single try,
    because a program without processor time stands still.
    """
    while True:
        try:
            return action()
        except PermissionError:
            tries -= 1
            if os.name != "nt" or tries < 1:
                raise
            time.sleep(0.02)


def write_json(path: Path, data: object) -> bool:
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    return write_text(path, text.encode(errors="backslashreplace").decode())  # half an emoji becomes \ud83d, which is valid JSON


def put_block(text: str, body: str, start: str, end: str) -> str:
    """Replace the block between the two mark lines, or append it.

    How the block was appended tells how the text ended: nothing after the end mark means that it had no final newline.
    """
    lines = text.splitlines(keepends=True)
    place = _block(lines, start, end)
    if place:
        first, last = place
        newline = _newline(lines[first])
        before, after = "".join(lines[:first]), lines[last][len(lines[last].rstrip("\r\n")):] + "".join(lines[last + 1:])
    else:
        newline = _newline(text)
        before, after = text, newline
        if text:
            before += newline
        if text and not text.endswith("\n"):
            before, after = before + newline, ""
    return before + newline.join([start, *body.replace("\r\n", "\n").removesuffix("\n").split("\n"), end]) + after


def drop_block(text: str, start: str, end: str) -> str:
    """Undo `put_block`: the text comes back character by character, apart from what the owner changed since."""
    lines = text.splitlines(keepends=True)
    place = _block(lines, start, end)
    if not place:
        return text
    first, last = place
    newline = _newline(lines[first])
    before, after = "".join(lines[:first]), "".join(lines[last + 1:])
    if not lines[last].endswith("\n"):
        return before.removesuffix(newline).removesuffix(newline)
    shorter = before.removesuffix(newline)
    return (shorter if shorter.endswith("\n") else before) + after


def _block(lines: list[str], start: str, end: str) -> tuple[int, int] | None:
    marks = [line.strip() for line in lines]  # whole lines only: a sentence may name the marks
    if start not in marks:
        return None
    first = marks.index(start)
    if end not in marks[first:]:
        raise NewflowError(f"the line {start} has no matching {end}", "restore the end line or remove the start line, then repeat")
    return first, marks.index(end, first)


def _newline(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def dump_toml(data: Mapping[str, object]) -> str:
    return "\n".join(_table(data, "")).lstrip("\n") + "\n"


def _table(data: Mapping[str, object], prefix: str) -> Iterator[str]:
    inner: list[tuple[str, str, Iterable[Mapping[str, object]]]] = []
    for name, value in data.items():
        key = name if re.fullmatch(r"[A-Za-z0-9_-]+", name) else _value(name, name)
        path = prefix + key
        if isinstance(value, Mapping):
            inner.append((f"[{path}]", path, [value]))
        elif isinstance(value, list | tuple) and value and all(isinstance(row, Mapping) for row in value):
            inner.append((f"[[{path}]]", path, value))
        else:
            yield f"{key} = {_value(value, path)}"
    for head, path, rows in inner:
        for row in rows:
            yield from ("", head, *_table(row, path + "."))


def _value(value: object, key: str) -> str:
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, int | float):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")
    if isinstance(value, list | tuple):
        return f"[{', '.join(_value(item, key) for item in value)}]"
    raise TypeError(f"{key}: TOML cannot hold {type(value).__name__}")


def say(text: str) -> None:
    """For whoever waits for a long command: at once, and not among its results."""
    with suppress(OSError):  # the reader may have left, as `head` does: the work goes on
        print(text, file=sys.stderr, flush=True)


def append_error(where: str, error: BaseException | str) -> None:
    """Add one record to state/errors.log. It never raises, because its callers are already handling an error.

    A record starts at a line without indent, `<date> <time> <where>: <message>`; everything else in it is indented.
    """
    import traceback

    from newflow.mask import mask

    text = error if isinstance(error, str) else f"{type(error).__name__}: {error}"
    if isinstance(error, NewflowError) and error.hint:
        text += f"\nhint: {error.hint}"
    if isinstance(error, BaseException) and error.__traceback__:
        text += "\n" + "".join(traceback.format_exception(error))
    text = mask(text[:100_000])[:20_000].encode(errors="backslashreplace").decode()
    record = "\n    ".join(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {where}: {text}".splitlines()) + "\n"
    log = paths.state() / "errors.log"
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        _add(log, record.encode())
    except OSError as trouble:
        print(f"newflow: {log} cannot be written ({trouble}). The error was: {record}", file=sys.stderr)


def recent_errors(days: float) -> list[str]:
    """The first line of every record, the oldest first."""
    since = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - days * 86_400))
    log = read_text(paths.state() / "errors.log") or ""
    return [line for line in log.split("\n") if re.match(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d ", line) and line >= since]


def _add(log: Path, record: bytes) -> None:
    """Append under a lock: in the append mode of Windows two processes overwrite each other."""
    with log.open("ab+") as file:
        if sys.platform == "win32":
            import msvcrt
            file.seek(1 << 30)  # far behind the text, because nobody can read a locked byte
            _patiently(lambda: msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1), math.inf)  # to give up is to lose the record
        else:
            import fcntl
            fcntl.flock(file, fcntl.LOCK_EX)
        file.write(record)
        if file.seek(0, os.SEEK_END) > LOG_LIMIT:
            file.seek(-LOG_LIMIT // 2, os.SEEK_END)
            kept = re.split(rb"\n(?=\S)", file.read())[1:]  # without the first one, it is cut
            file.truncate(0)
            file.write(b"\n".join(kept))
