"""What lies in the project, and what of it must stay out of git: dependencies, build results, large files, foreign repositories, keys."""

import json
import re
import stat
import sys
import tempfile
import tomllib
import unicodedata
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path

from newflow import gitx, mask, paths, proc, textio, tools
from newflow.checks import gitleaks
from newflow.errors import NewflowError

MARKS = "# >>> newflow", "# <<< newflow"  # around our lines in .gitignore and .gitattributes
JUNK = ("node_modules", "bower_components", ".venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox",
        ".next", ".nuxt", ".svelte-kit", ".turbo", ".gradle", "graphify-out")
# Folders with these names may hold sources as well. Such a folder is junk when there is a file like this in it: of a bundler with a hash
# in its name, of setuptools, CMake, Cargo, Maven, .NET. A wrong "no" costs less than a wrong "yes", which takes work out of git
_BUILT = re.compile(r"\.min\.\w+$|\.(?:map|whl|tar\.gz)$|^CMakeCache\.txt$|^temp\.[^/]+/|[.-]"
                    r"(?:(?=[a-f]*\d)(?=\d*[a-f])[0-9a-f]{8,64}|(?=\w{0,7}\d\w{0,7}[A-Za-z])(?=\w{0,7}[A-Z])\w{8})(?:\.\w+)?\.(?:m?js|css)$")
_VENV, _DOTNET = re.compile(r"^pyvenv\.cfg$"), re.compile(r"\.(?:dll|exe|pdb)$|^project\.assets\.json$")
MIXED = {"dist": _BUILT, "build": _BUILT, "out": _BUILT, "venv": _VENV, "env": _VENV, "bin": _DOTNET, "obj": _DOTNET,
         "target": re.compile(r"^(?:CACHEDIR\.TAG|\.rustc_info\.json)$|^(?:classes|maven-status)/")}
BIG = 50_000_000  # bytes; gitleaks counts a megabyte as a million
ENV_FILE = re.compile(r"(.*\.env|\.env\..+)(?<!\.example)(?<!\.sample)(?<!\.template)(?<!\.dist)(?<!\.defaults)", re.IGNORECASE | re.DOTALL)
APART = {
    "key": "Похоже, здесь лежат ключи или пароли: {}. Эти файлы внесены в .gitignore и в git не попали. "
           "Ключ в коде лучше перенести в .env. Если это не ключ, уберите строку из .gitignore.",
    "large": "Эти файлы слишком большие для git, они внесены в .gitignore: {}.",
    "repository": "Здесь лежит отдельный репозиторий git, он внесён в .gitignore: {}.",
    "nul": "Файл с именем nul создан по ошибке, git его прочесть не может. Он внесён в .gitignore, его можно удалить: {}.",
}
HELD = {
    "key": "Изменения в этих файлах не сохранены в git, потому что в них, похоже, лежат ключи или пароли: {}. "
           "Ключ в коде лучше перенести в .env, а сам .env в git не держать.",
    "large": "Изменения в этих файлах не сохранены в git: файлы слишком большие, и ключи в них никто не искал: {}.",
    "unread": "Эти файлы не сохранены в git, потому что ключи в них никто не искал: {}. "
              "Их держит другая программа, или они двоичные и больше 5 МБ. Если ключей в них нет, скажите ИИ сохранить их.",
}


LEFT = ("Эти папки похожи на библиотеки или на результат сборки, они внесены в .gitignore и в git не попали: {}. "
        "Если в такой папке ваш код, уберите её строку из .gitignore.")


@dataclass(frozen=True)
class Survey:
    work: list[str]  # changed and new files that a commit may take
    ignored: list[str]  # files and folders that git leaves out already
    junk: list[str]  # folders with dependencies or build results that git would take: "node_modules" everywhere, "/web/dist" only there
    apart: dict[str, list[str]]  # why, a key of APART -> new files and folders that must not get into git
    staged: list[str]  # those of them that are staged already
    held: dict[str, list[str]]  # why, a key of HELD -> files whose change stays uncommitted, and git goes on showing it
    old: list[str]  # under git, unchanged, with a key
    later: list[str] = field(default_factory=list)  # names of JUNK that git would take when such a folder comes, and nobody has decided on

    def lines(self) -> list[str]:
        """For .gitignore. The first tests bring the first dependencies, and that is after the kit: their names are there before them."""
        return [*(f"{name}/" for name in self.later), *self.rules()]

    def rules(self) -> list[str]:
        """What of that is about something in the folder now."""
        return [*(f"{pattern(name[1:]) if name[0] == '/' else name}/" for name in self.junk),
                *(pattern(name) for names in self.apart.values() for name in names)]

    def withheld(self) -> set[str]:
        """Nobody commits these, not even with our part in them."""
        return {name for names in (*self.apart.values(), *self.held.values()) for name in names}

    def told(self) -> list[str]:
        """For the owner."""
        lines = [LEFT.format(some([f"{name}/" for name in self.junk], len(self.junk)))] if self.junk else []
        lines += [text.format(some(self.apart[why])) for why, text in APART.items() if self.apart.get(why)]
        lines += [text.format(some(self.held[why])) for why, text in HELD.items() if self.held.get(why)]
        if self.old:
            lines.append(f"Похоже, ключ уже лежит в истории git: {some(self.old)}. Замените его на новый у сервиса, который его выдал: "
                         "старый виден каждому, у кого есть репозиторий.")
        return [f"OWNER: {line}" for line in lines]


def look(root: Path, leaks: Mapping[str, str] = {}) -> Survey:
    """`leaks` is the answer of `keys`."""
    with view(root) as at:
        states = changed(root, at)
        tracked = _listed(root, at, "--cached")
        ignored = _listed(root, at, "--others", "--ignored", "--exclude-standard", "--directory")
    new = [name for name, state in states.items() if state == "??"]
    seen, used = ({folder for name in names for folder in name.split("/")[:-1]} for names in (new, tracked))
    decided = used | _mentioned(root, [*tracked, *new])
    junk = [*(name for name in JUNK if name in seen - used), *(name for name in generated(new) if name.rpartition("/")[2] not in decided)]
    found = Survey([], ignored, junk, {}, [], {}, [name for name in tracked if name not in states and _secret(name, leaks)],
                   [name for name in JUNK if name not in used and not _settled(root, name)])
    for name, state in states.items():
        if _inside(name, junk):
            continue
        why = _reason(root, name, leaks)
        if why in APART and state[0] in "?A":
            found.apart.setdefault(why, []).append(name)
            found.staged.extend([name] if state[0] == "A" else [])
        elif why:
            found.held.setdefault(why, []).append(name)
        elif state != "AD":  # staged and then deleted: there is nothing to commit
            found.work.append(name)
    return found


def keys(root: Path, found: Survey) -> dict[str, str]:
    """Path -> "key" where gitleaks finds something like one, "unread" where nobody can look."""
    skip = [rf"^{re.escape(_plain(name[1:]))}(/|$)" if name[0] == "/" else rf"(^|/){re.escape(name)}(/|$)" for name in found.junk]
    skip += [rf"^{re.escape(_plain(name).rstrip('/'))}(/|$)" for name in found.ignored]
    rules = _rules(root / ".gitleaks.toml")
    with tempfile.TemporaryDirectory() as folder:
        report, settings = Path(folder, "report.json"), Path(folder, "config.toml")
        settings.write_text(textio.dump_toml({**rules, "allowlists": [{"paths": skip}]} if skip else rules), encoding="utf-8")
        done = proc.run([str(tools.gitleaks()), "dir", ".", "--no-banner", "--no-color", "--redact", "--exit-code", "0",
                         "--max-target-megabytes", str(BIG // 1_000_000), "--config", str(settings), "--report-format", "json",
                         "--report-path", str(report)], root, timeout=1800)
        if done.code or not report.is_file():
            raise NewflowError(f"gitleaks could not look for keys in the project: {proc.why(done, mask.end(done.out, 500))}",
                               "repair .gitleaks.toml if it is named there, then repeat")
        leaks = {_plain(finding["File"].replace("\\", "/")): "key" for finding in json.loads(report.read_text(encoding="utf-8")) or []}
    unread: list[str] = []
    leaks |= {_plain(finding["File"]): "key" for finding in gitleaks.behind_nul(root, _contents(root, found, unread), unread, rules)}
    return {**{_plain(name): "unread" for name in unread}, **leaks}


def _rules(own: Path) -> Mapping[str, object]:
    """Those of the project count too, except when they lead to another file: it may lie on a server, and Windows logs in there."""
    if paths.is_link(own) or not own.is_file():
        return gitleaks.ALL
    try:
        tables = tomllib.loads(textio.read_text(own) or "")
    except ValueError as error:
        raise NewflowError(f"{own.name}, the rules of this project for gitleaks, is damaged: {error}", "repair it, then repeat") from error
    if any(re.match(r"extend\.(?:path|url)\b", name) for name in _keys(tables)):
        print(f"newflow: {own.name} leads to another file, so only the usual rules look for keys", file=sys.stderr)
        return gitleaks.ALL
    return {"extend": {"path": str(own)}}


def _keys(table: Mapping[str, object], above: str = "") -> Iterator[str]:
    """All names in the settings as gitleaks reads them: in any case, and a dot in a name divides it."""
    for name, value in table.items():
        yield f"{above}{name}".lower()
        if isinstance(value, dict):
            yield from _keys(value, f"{above}{name}.")


def _contents(root: Path, found: Survey, unread: list[str]) -> Iterator[tuple[str, str, bytes]]:
    """For `gitleaks.behind_nul`. gitleaks leaves out what it cannot open and does not say so: these files get into `unread`."""
    for name in names(root, found.junk):
        try:
            about = (root / name).lstat()
            if stat.S_ISREG(about.st_mode) and about.st_size <= BIG:
                yield "", name, (root / name).read_bytes()
        except (FileNotFoundError, NotADirectoryError):
            continue  # deleted
        except OSError:
            unread.append(name)


def kept_out(root: Path, found: Survey, rules: Collection[str]) -> list[str]:
    """Files that `rules`, our lines in .gitignore, name because of a key, and that are still there. Another .gitignore may show them."""
    there = [*found.ignored, *(name for names in found.apart.values() for name in names)]
    return [name for name in there if pattern(name) in rules and _reason(root, name, {}) in ("", "key")]


def names(root: Path, junk: Collection[str] | None = None) -> list[str]:
    """The files that are under git or would be, without `junk`: by itself everything that looks like dependencies and build results."""
    with view(root) as at:
        listed = _listed(root, at, "--cached", "--others", "--exclude-standard")
    return sources(listed, junk)


def sources(listed: Sequence[str], junk: Collection[str] | None = None) -> list[str]:
    without = {*JUNK, *generated(listed)} if junk is None else {*junk}
    return [name for name in dict.fromkeys(listed) if not _inside(name, without)]


def generated(names: Iterable[str]) -> list[str]:
    """Folders with a name of MIXED that hold results of a build, as "/web/dist"."""
    found = set()
    for name in names:
        parts = name.split("/")
        for depth, folder in enumerate(parts[:-1], 1):
            if folder in MIXED and MIXED[folder].search("/".join(parts[depth:])):
                found.add(f"/{'/'.join(parts[:depth])}")
                break
    return sorted(folder for folder in found if not _inside(folder[1:], found))


def _mentioned(root: Path, names: Iterable[str]) -> set[str]:
    """Those names of MIXED that a .gitignore of the project mentions in any way: its owner has decided. Our own lines do not count."""
    texts = [_own_rules(root, name) for name in (".gitignore", *(name for name in names if name.endswith("/.gitignore")))]
    return {name for name in MIXED if any(re.search(rf"(?<![\w.]){name}(?!\.?\w)", text) for text in texts)}  # .env and env.py are others


def _settled(root: Path, name: str) -> bool:
    """The project hides such a folder wherever it comes up, or wants one of them in git. Text tells: git is silent about a folder that
    does not exist yet, and a rule of this computer alone does not count."""
    folder = re.escape(name)
    return re.search(rf"^(?:(?:\*\*/)?{folder}/?|!(?:.*/)?{folder}(?:/.*)?)\s*$", _own_rules(root, ".gitignore"), re.M) is not None


def _own_rules(root: Path, file: str) -> str:
    """A .gitignore without our lines."""
    if not paths.is_link(root / file):
        with suppress(OSError):
            return textio.drop_block((root / file).read_bytes().decode("utf-8", "replace"), *MARKS)
    return ""


def _inside(name: str, junk: Collection[str]) -> bool:
    folders = name.split("/")[:-1]
    return any(folder in junk or f"/{'/'.join(folders[:depth])}" in junk for depth, folder in enumerate(folders, 1))


def changed(root: Path, at: Sequence[str] = ()) -> dict[str, str]:
    """Path -> the two letters of `git status`. A foreign repository is one path that ends with a slash."""
    listed = gitx.git(root, *at, "status", "--porcelain", "-z", "--untracked-files=all", "--ignore-submodules=dirty", "--no-renames")
    return {entry[3:]: entry[:2] for entry in listed.split("\0") if entry}


def ignores(root: Path, *files: str) -> bool:
    with view(root) as at:
        return gitx.try_git(root, *at, "check-ignore", *files) is not None


@contextmanager
def view(root: Path) -> Iterator[Sequence[str]]:
    """Options for git. A folder without a repository is seen through an empty one in the temporary folder: a look changes nothing."""
    if (root / ".git").exists():
        yield ()
        return
    with tempfile.TemporaryDirectory() as folder:
        gitx.git(root, "init", "-q", "--template=", folder)
        yield "--git-dir", str(Path(folder, ".git")), "--work-tree", str(root)


def pattern(name: str) -> str:
    """The line of .gitignore for this file only. What such a line cannot hold, a line break for example, becomes a question mark."""
    line = re.sub(r"[\x00-\x1f\x7f\udc80-\udcff]", "?", re.sub(r"[\\*?\[]", r"\\\g<0>", name))
    return "/" + re.sub(r" $", r"\\ ", line)


def some(files: Sequence[str], most: int = 10) -> str:
    """For a report. A line break in a name must not start a line there that looks like ours."""
    shown = ", ".join(re.sub(r"[\x00-\x1f\x7f\udc80-\udcff]", "?", name) for name in files[:most])
    return f"{shown} (+{len(files) - most})" if len(files) > most else shown


def _listed(root: Path, at: Sequence[str], *which: str) -> list[str]:
    return [name for name in gitx.git(root, *at, "ls-files", "-z", *which).split("\0") if name]


def _reason(root: Path, name: str, leaks: Mapping[str, str]) -> str:
    """Why a file must not get into a commit, "" when it may."""
    if name.endswith("/"):
        return "repository"
    if proc.WINDOWS and name.lower().rpartition("/")[2] == "nul":
        return "nul"
    try:
        size = (root / name).lstat().st_size
    except (FileNotFoundError, NotADirectoryError):  # deleted, or its path is too long for Windows: then git names it
        return ""
    return "key" if _secret(name, leaks) else "large" if size > BIG else leaks.get(_plain(name), "")


def _secret(name: str, leaks: Mapping[str, str]) -> bool:
    return leaks.get(_plain(name)) == "key" or ENV_FILE.fullmatch(name.rpartition("/")[2]) is not None


def _plain(name: str) -> str:
    """As gitleaks writes it: each byte that is not UTF-8 is a replacement mark. macOS has two spellings of й."""
    return unicodedata.normalize("NFC", re.sub(r"[\udc80-\udcff]", "\ufffd", name))
