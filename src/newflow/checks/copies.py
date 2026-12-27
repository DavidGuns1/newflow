"""Copies of the project in which tests may break everything.

The files come from git, so an edit made meanwhile does not get in; the rest is described in `ignored`. What a copy links to never loses a
file:

- A dependency folder is a real folder with one link for every package. `npm ci` empties it first, and through one link for the whole
  folder it would empty the original.
- A copy is deleted only after a walk through all of it that met no link. Before that every link is taken away on its own, by a call that
  cannot reach what is behind it. In doubt the copy stays, and that is said.
"""

import os
import stat
import sys
import tempfile
import time
from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from newflow import textio
from newflow.checks import runners
from newflow.checks.ignored import Builder, blocked, leads_away
from newflow.config import Suite
from newflow.errors import NewflowError

PREFIX = "newflow-copy-"
DAY = 24 * 3600
PAUSES = (0.1, 0.5, 2, 5, 0)  # seconds after an attempt to delete: on Windows a scanner or a program that is ending holds files open


@dataclass(frozen=True)
class Copy:
    path: Path  # has the name of the project folder
    env: dict[str, str] = field(default_factory=dict)  # for every program that runs in it
    missing: list[str] = field(default_factory=list)  # what it is without; worth telling when a test fails only here
    notes: list[str] = field(default_factory=list)  # copies that could not be deleted: read it after the end of the `with` block

    def put(self, path: str, data: bytes | None) -> None:
        """Replace a file, None takes it away. Never through a link: behind it is the original."""
        place = Path(os.path.normpath(self.path / path))
        if place == self.path or not place.is_relative_to(self.path) or blocked(place, self.path):
            raise NewflowError(f"{path!r} is not a file of the copy: it lies outside of it or behind a link")
        try:
            if os.path.lexists(place) and leads_away(place.lstat()):
                _drop_link(str(place))
            if data is None:
                place.unlink(missing_ok=True)
                self._drop_empty(place.parent)
                return
            place.parent.mkdir(parents=True, exist_ok=True)
            place.write_bytes(data)
            if sys.platform != "win32" and data.startswith(b"#!"):
                place.chmod(0o755)
        except OSError as error:
            raise NewflowError(f"cannot change {path} in the copy: {error}") from error

    def change(self, files: Mapping[str, bytes | None]) -> None:
        """Several files. The ones that go are first, because a folder may take the place of a file."""
        for path, data in sorted(files.items(), key=lambda file: file[1] is not None):
            self.put(path, data)

    def _drop_empty(self, folder: Path) -> None:
        """Git has no empty folders, and for Python one is a package."""
        while folder != self.path and folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
            folder = folder.parent

    def run(self, suite: Suite, *, coverage: bool = False, only: Sequence[str] = (), stop_first: bool = False,
            timeout: float, wanted: Collection[str] | None = None) -> runners.TestRun:
        """`runners.run` in the copy. The PYTHONPATH of the suite and ours both count."""
        own = [entry.removeprefix("PYTHONPATH=") for entry in suite.env if entry.startswith("PYTHONPATH=")]
        python = os.pathsep.join(filter(None, [*own, self.env["PYTHONPATH"]]))
        return runners.run(suite, self.path, coverage=coverage, only=only, stop_first=stop_first, timeout=timeout,
                           env={**self.env, "PYTHONPATH": python}, wanted=wanted)


@contextmanager
def copy(root: Path, tree: str, overlay: Mapping[str, bytes | None] = {}) -> Iterator[Copy]:
    """The project as it is in `tree`, with the changes of `overlay`; None removes a file."""
    notes = _sweep()
    top = Path(os.path.realpath(tempfile.mkdtemp(prefix=PREFIX)))
    made = Copy(top / (Path(os.path.realpath(root)).name or "project"), notes=notes)
    try:
        try:
            builder = Builder(root, made.path)
            made.missing.extend(builder.build(tree, top / "index"))
            made.change(overlay)
            made.env.update(builder.environment())
        except OSError as error:
            raise NewflowError(f"cannot make a copy of the project for its tests: {error}") from error
        yield made
    finally:
        notes += _remove(top, PAUSES)


# --- deleting one ------------------------------------------------------------------------------------------------------


def _sweep() -> list[str]:
    """Copies of killed runs, once they are a day old: until then a run may still be at work in them."""
    notes = []
    for folder in Path(tempfile.gettempdir()).glob(f"{PREFIX}*"):
        try:
            about = folder.lstat()
        except OSError:  # another run was faster
            continue
        if sys.platform != "win32" and about.st_uid != os.getuid():
            continue
        if stat.S_ISDIR(about.st_mode) and not leads_away(about) and time.time() - about.st_mtime > DAY:
            notes += _remove(folder, (0.5, 0))
    return notes


def _remove(top: Path, pauses: Sequence[float]) -> list[str]:
    """Nothing to say when the folder is gone, else why it was left behind."""
    name = rf"\\?\{top}" if sys.platform == "win32" and top.drive.endswith(":") else str(top)  # so names over 260 characters work too
    why = ""
    for pause in pauses:
        try:
            _attempt(name)
        except OSError as error:
            why = str(error).replace(r"\\\\?\\", "")
        if not os.path.lexists(top):
            return []
        time.sleep(pause)
    said = f"a copy of the project was left behind in {top}: {why}. The project itself lost nothing. A run after a day tries again."
    textio.append_error("copies", said)
    return [said]


def _attempt(top: str) -> None:
    """Delete the folder. No file goes while there is a link anywhere in it."""
    for _ in range(3):
        links, files, folders = _walk(top)
        if not links:
            break
        for link in links:
            _drop_link(link)
    else:
        raise OSError("links appear in it again and again, so a program is still at work there")
    failed: OSError | None = None
    for name in (*files, *reversed(folders)):
        try:
            _delete(name)
        except FileNotFoundError:
            pass  # another run deletes it at the same time
        except OSError as error:
            failed = failed or error
    if failed:
        raise failed


def _walk(top: str) -> tuple[list[str], list[str], list[str]]:
    """Links, files and folders, each folder before what is in it. No step leads through a link."""
    links, files, folders = list[str](), list[str](), [top]
    for folder in folders:  # it grows on the way
        if sys.platform != "win32":
            os.chmod(folder, stat.S_IRWXU)  # noqa: PTH101 - a test may have locked it
        with os.scandir(folder) as entries:
            for entry in entries:
                about = entry.stat(follow_symlinks=False)
                (links if leads_away(about) else folders if stat.S_ISDIR(about.st_mode) else files).append(entry.path)
    return links, files, folders


def _drop_link(path: str) -> None:
    """Neither call can reach what is behind the link, and neither takes a folder with something in it."""
    about = Path(path).lstat()
    if not leads_away(about):
        raise OSError(f"not a link any more: {path}")
    if getattr(about, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_DIRECTORY:
        Path(path).rmdir()
    else:
        Path(path).unlink()


def _delete(name: str) -> None:
    about = Path(name).lstat()
    if stat.S_ISDIR(about.st_mode):
        Path(name).rmdir()
        return
    if sys.platform == "win32" and not about.st_mode & stat.S_IWUSR and about.st_nlink == 1:  # else it is a file of others as well
        Path(name).chmod(stat.S_IWUSR)
    Path(name).unlink()
