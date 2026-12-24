"""Where things live. Every hook call passes here, so no program is started and nothing heavy is imported.

One folder can have several names: a mapped drive, a junction, a symlink. Folders are compared and hashed by their real path.

A path can also name a foreign server: Windows sends it the login of the user as soon as anybody looks whether the file exists.
So a path out of a project or a report is first judged by its text, see `_is_foreign`.
"""

import os
import sys
from pathlib import Path

from newflow.errors import NewflowError


def home() -> Path:
    return Path(os.environ.get("NEWFLOW_HOME") or Path.home() / ".newflow")


def state() -> Path:
    return home() / "state"


def library(name: str) -> Path:
    return home() / "library" / name


def brain_home() -> Path:
    return home() / "brain"


def _short(path: str) -> str:
    r"""Some programs send the long form: \\?\C:\a is C:\a, \\?\UNC\server\a is \\server\a."""
    if path[:8].upper() == "\\\\?\\UNC\\":
        return "\\\\" + path[8:]
    return path[4:] if path.startswith("\\\\?\\") and path[5:6] == ":" else path


def _real(path: str | Path) -> str:
    real = _short(os.path.realpath(path))
    if sys.platform == "darwin":  # macOS takes both spellings of й and ё for one name, git answers with the composed one
        import unicodedata
        real = unicodedata.normalize("NFC", real)
    return real


def _share(path: str | Path) -> str:
    r"""\\server\share of a network path, "" for a place on this computer."""
    text = _short(str(path))
    return "\\".join(os.path.normcase(text).split("\\")[:4]) if os.name == "nt" and text.startswith("\\\\") else ""


def _is_foreign(root: Path, path: Path) -> bool:
    """Does the path lead to a server where the project itself does not lie?"""
    share = _share(path)
    return share not in ("", _share(root)) and share != _share(_real(root))


def is_link(path: Path) -> bool:
    """Also for a junction: everybody may create one on Windows, and `is_symlink` does not report it."""
    try:
        path.readlink()
    except (OSError, ValueError):  # ValueError: a file that OneDrive has marked in a similar way
        return False
    return True


def find_root(start: Path | None = None) -> Path:
    """The project as git sees it, under the name the caller uses: cmd.exe cannot work in the real path of a network drive."""
    start = start or Path.cwd()
    real = Path(_real(start))
    root = next((folder for folder in (real, *real.parents) if (folder / ".git").exists()), None)
    named = Path(os.path.normpath(start.absolute()))
    if root is None:
        return named
    return next((folder for folder in (named, *named.parents) if _real(folder) == str(root)), root)


def common_dir(root: Path) -> Path:
    """The git folder shared by all linked worktrees. Before `git init`: the place where git will put it."""
    git = root / ".git"
    if git.is_file():
        pointer = _line(git)
        if not pointer.startswith("gitdir: "):
            raise NewflowError(f"{git} does not name a git folder", "git cannot work here either: see `git status`")
        git = _place(root, git, root / pointer.removeprefix("gitdir: "))
    shared = git / "commondir"
    return Path(_real(_place(root, shared, git / _line(shared)) if shared.is_file() else git))


def _line(file: Path) -> str:
    return os.fsdecode(file.read_bytes()).rstrip("\r\n")


def _place(root: Path, pointer: Path, target: Path) -> Path:
    if _is_foreign(root, target):
        raise NewflowError(f"{pointer} leads to a network folder",
                           "if the project is yours, clone it to this computer; if a stranger made it, do not work in it")
    return target


def key(path: Path) -> str:
    import hashlib
    return hashlib.sha256(os.fsencode(os.path.normcase(_real(path)))).hexdigest()[:12]


def project_state(root: Path) -> Path:
    return state() / "projects" / key(root)


def shared_state(root: Path) -> Path:
    return state() / "projects" / key(common_dir(root))


def rel(root: Path, path: str | Path) -> str | None:
    """Name inside the project with "/", None when the file lies outside. A relative path counts from the root."""
    if _is_foreign(root, root / path):
        return None
    try:
        return Path(_real(root / path)).relative_to(_real(root)).as_posix()
    except ValueError:
        return None
