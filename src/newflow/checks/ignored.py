"""What a copy of the project gets besides the files of git: dependencies through links, small ignored files as they are.

Every path that leads into the project leads to the same place in the copy: a link to another package of the workspace, the path in an
editable install, a variable of the environment. Otherwise tests in the copy would run the code of the original.
"""

import locale
import os
import re
import shutil
import stat
import sys
from collections import defaultdict
from collections.abc import Iterator
from itertools import accumulate
from pathlib import Path

from newflow import gitx, paths

SMALL, MANY = 20_000_000, 2000  # bytes and files: so much of what git ignores comes along, all together
TEXT = 1_000_000  # bytes; what is larger is no text with paths in it
CACHES = frozenset({
    ".git", ".cache", ".vite", ".vite-temp", ".vitest", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".nox", ".hypothesis",
    ".eggs", ".parcel-cache", ".turbo", ".next", ".nyc_output", ".gradle", ".terraform", "__pycache__",
    "coverage", "htmlcov", "test-results", "playwright-report", "graphify-out",
})
CACHED = re.compile(r"\.(?:pyc|pyo|tsbuildinfo)$|^\.(?:coverage|eslintcache)")  # with a tsbuildinfo tsc believes that `dist` is there
BUILT = frozenset({"dist", "build", "out", "bin", "obj", "target"})
# Folders that hold packages and are none, or hold their programs. A package manager deletes in them, and files in them name the project.
OPENED = re.compile(r"@[^/]+|\.(?:bin|pnpm|bun|store)|bin|Scripts|composer|lib|lib64|Lib|python\d[\d.]*t?|site-packages")
LEADING = ("PATH", "NODE_PATH", "VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT")  # variables that may name a folder of the project
HIDDEN = "hidden from git by .git/info/exclude or core.excludesFile, so no other computer has it"
LARGE = "ignored by git and too large to copy"
BUILD = "build output, which is never copied: a test suite that needs it has to build it in `before`"
UNREAD = "cannot be read"
NOWHERE = "a link to something that the copy does not have"


class Builder:
    def __init__(self, root: Path, copy: Path) -> None:
        self.root, self.real, self.copy = root, Path(os.path.realpath(root)), copy
        self.links: list[str] = []  # of the original: they wait until what they lead to is there
        self.sources: list[Path] = []  # folders from which an installation of the project itself imports
        self.missing: defaultdict[str, list[str]] = defaultdict(list)  # reason -> names
        self.bytes, self.files = SMALL, MANY
        ways = (str, lambda path: path.replace("\\", "/"), lambda path: path.replace("\\", "\\\\"))
        self.names = {_folded(way(name)): way(str(copy)) for name in (str(root), str(self.real)) for way in ways}
        begin = "|".join(map(re.escape, sorted(self.names, key=len, reverse=True)))
        self.inside = re.compile(rf"(?:{begin})(?=[\\/\"'\r\n{os.pathsep}]|\Z)", re.IGNORECASE if sys.platform == "win32" else 0)

    def moved(self, text: str) -> str:
        """Every path that leads into the project leads to the same place in the copy."""
        return self.inside.sub(lambda found: self.names.get(_folded(found[0]), found[0]), text)

    def build(self, tree: str, index: Path) -> list[str]:
        """The answer: what the copy is without, one line for each reason."""
        self.copy.mkdir()
        env = {"GIT_INDEX_FILE": str(index)}
        gitx.git(self.root, *gitx.OUR_INDEX, "read-tree", tree or "--empty", env=env)
        gitx.git(self.root, *gitx.OUR_INDEX, "-c", "core.longpaths=true", "checkout-index", "-a", "-q",
                 f"--prefix={self.copy.as_posix()}/", env=env)
        for entry in gitx.git(self.root, *gitx.OUR_INDEX, "ls-files", "-s", "-z", env=env).split("\0"):
            if entry.startswith("160000 ") and (self.root / entry.partition("\t")[2]).is_dir():
                self.open(entry.partition("\t")[2])  # a submodule

        hidden = {*self._listed(env, "--exclude-per-directory=.gitignore")} - {*self._listed(env, "--exclude-standard")}
        done = set[str]()
        for name in [*self._listed(env, "-i", "--directory", "--exclude-per-directory=.gitignore"), *sorted(hidden)]:
            steps = list(accumulate(name.rstrip("/").split("/"), "{}/{}".format))
            if not done.isdisjoint(steps):
                continue
            folder = next(filter(self.is_dependency, steps), "")
            if folder:
                self.open(folder)
            elif name in hidden and not re.search(r"(?:^|/)\.", name):  # settings of the owner such as .env.local do come along
                self.missing[HIDDEN].append(name)
            else:
                self.take(steps[-1])
            done.add(folder or steps[-1])
        for name in self.links:
            self.lead(name)
        return [f"{reason}: {', '.join(names[:10])}{f' and {len(names) - 10} more' * (len(names) > 10)}"
                for reason, names in self.missing.items()]

    def _listed(self, env: dict[str, str], *options: str) -> list[str]:
        """Files that the tree does not have; with `--directory` a whole folder is one entry, and some of what is in it comes once more."""
        return sorted(filter(None, gitx.git(self.root, *gitx.OUR_INDEX, "ls-files", "-o", "-z", *options, env=env).split("\0")))

    def is_dependency(self, name: str) -> bool:
        folder = self.root / name
        try:
            return folder.is_dir() and (folder.name in ("node_modules", "vendor") or (folder / "pyvenv.cfg").is_file()
                                        or self._is_of_cargo(folder))
        except OSError:  # nobody may look into it
            return False

    @staticmethod
    def _is_of_cargo(folder: Path) -> bool:
        """The compiled dependencies. Next to a pom.xml `target` holds classes, and the copy would write those of the old code into it."""
        return folder.name == "target" and (folder.parent / "Cargo.toml").is_file()

    def open(self, name: str) -> None:
        """A real folder with a link for every folder in it, and copies of its files."""
        place = self.copy / name
        if self._is_of_cargo(self.root / name):
            self.link(name, self.real / name)
        elif not blocked(place / "x", self.copy):
            place.mkdir(parents=True, exist_ok=True)
            with os.scandir(self.root / name) as entries:
                for entry in entries:
                    if entry.name not in CACHES - {"coverage"}:  # a package has this name
                        self._bring(f"{name}/{entry.name}", entry)

    def _bring(self, name: str, entry: os.DirEntry[str]) -> None:
        source = self.root / name
        if paths.is_link(source):
            self.links.append(name)
        elif entry.is_file():
            self.file(name)
        elif entry.is_dir():
            # Also what git has a part of, and the project's own installation: `uv sync` in the copy deletes it file by file
            if OPENED.fullmatch(entry.name) or (self.copy / name).is_dir() or (source / "direct_url.json").is_file():
                self.open(name)
            else:
                self.link(name, self.real / name)

    def take(self, name: str) -> None:
        """An ignored file or folder as it is, apart from caches and build output."""
        files, size, waiting = list[str](), 0, [name]
        while waiting:
            inner = waiting.pop()
            source = self.root / inner
            try:
                mode, length = source.lstat().st_mode, source.lstat().st_size
                if self.is_dependency(inner):  # also when it is a link: several working folders may share one
                    self.open(inner)
                elif paths.is_link(source):
                    self.links.append(inner)
                elif stat.S_ISDIR(mode) and source.name in BUILT:
                    self.missing[BUILD].append(inner)
                elif stat.S_ISDIR(mode) and source.name not in CACHES:
                    waiting += [f"{inner}/{child.name}" for child in source.iterdir()]
                elif stat.S_ISREG(mode) and not CACHED.search(source.name):
                    files.append(inner)
                    size += length
            except FileNotFoundError:  # a program at work in the project has just deleted it
                continue
            except OSError:
                self.missing[UNREAD].append(inner)
            if size > self.bytes or len(files) > self.files:
                self.missing[LARGE].append(name)
                return
        self.bytes -= size
        self.files -= len(files)
        for file in files:
            self.file(file)

    def file(self, name: str) -> None:
        source, place = self.root / name, self.copy / name
        if os.path.lexists(place) or blocked(place, self.copy):
            return  # the tree has something else there
        try:
            data = source.read_bytes()
        except OSError:
            self.missing[UNREAD].append(name)
            return
        if len(data) <= TEXT and b"\0" not in data:
            encoding = "utf-8"
            try:
                text = data.decode()
            except UnicodeDecodeError:  # up to 3.12 Python reads .pth files in the encoding of the system
                encoding = locale.getencoding()
                text = data.decode(encoding, "surrogateescape")
            if (moved := self.moved(text)) != text:
                data = moved.encode(encoding, "replace")
                if source.parent.name == "site-packages":
                    self.sources += self._folders(moved)
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_bytes(data)
        if sys.platform != "win32":
            shutil.copymode(source, place)

    def _folders(self, text: str) -> Iterator[Path]:
        """An installation names the folder that holds the packages, or every package."""
        for path in re.findall(re.escape(str(self.copy)) + r"[^\"'\r\n]*", text.replace("\\\\", "\\")):
            yield Path(path).parent if path.endswith(".py") or Path(path, "__init__.py").is_file() else Path(path)

    def lead(self, name: str) -> None:
        """A link of the original. Into the project: to the same place in the copy, for example to another package of a workspace."""
        real = Path(os.path.realpath(self.root / name))
        target = self.copy / real.relative_to(self.real) if real.is_relative_to(self.real) else real
        if target.exists():
            self.link(name, target)
        elif real.exists():
            self.missing[NOWHERE].append(f"{name} -> {real.relative_to(self.real).as_posix()}")

    def link(self, name: str, target: Path) -> None:
        """A junction on Windows, where symlinks need a right that few people have; it can name folders only."""
        place = self.copy / name
        if os.path.lexists(place) or blocked(place, self.copy):
            return
        place.parent.mkdir(parents=True, exist_ok=True)
        if sys.platform != "win32":
            place.symlink_to(target)
        elif target.is_dir():
            import _winapi
            _winapi.CreateJunction(str(target), str(place))
        else:
            shutil.copyfile(target, place)

    def environment(self) -> dict[str, str]:
        """For every program that runs in the copy."""
        env = {"PYTHONDONTWRITEBYTECODE": "1", "UV_NO_SYNC": "1"}  # Python takes a file that changed twice in a second for the same one
        for name in LEADING:
            value = os.environ.get(name, "")
            if self.moved(value) != value:
                env[name] = self.moved(value)
        # A command like `shop.exe` starts the Python of the original by its full path: there too the code of the copy has to come first
        sources = [folder for folder in (*self.sources, self.copy / "src", self.copy) if folder.is_dir() and not _hides_python(folder)]
        python = [*self.moved(os.environ.get("PYTHONPATH", "")).split(os.pathsep), *map(str, sources)]
        return {**env, "PYTHONPATH": os.pathsep.join(dict.fromkeys(filter(None, python)))}


def _folded(path: str) -> str:
    return path.lower() if sys.platform == "win32" else path


def _hides_python(folder: Path) -> bool:
    """A module named like one of Python itself, such as `types.py`, stops every Python that finds it first."""
    names = {entry.stem for entry in folder.iterdir() if entry.suffix == ".py" or (entry / "__init__.py").is_file()}
    return not names.isdisjoint(sys.stdlib_module_names)


def leads_away(about: os.stat_result) -> bool:
    """A symlink, a junction, or whatever else Windows does not keep in the folder itself."""
    return stat.S_ISLNK(about.st_mode) or bool(getattr(about, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def blocked(place: Path, top: Path) -> bool:
    """Is something on the way from `top` to this place no real folder? What is written behind a link lands outside of the copy."""
    for folder in place.parents:
        if folder == top:
            break
        if os.path.lexists(folder) and (leads_away(about := folder.lstat()) or not stat.S_ISDIR(about.st_mode)):
            return True
    return False
