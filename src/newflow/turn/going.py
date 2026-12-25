"""What the next commit would take along although it must not, and what it would leave behind although the code needs it."""

import os
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import suppress
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

from newflow import gitx, paths, textio
from newflow.checks import changes, gitleaks, ignored
from newflow.checks.report import some
from newflow.flow import Flow, Row

MANY = 2000  # files of one folder: with more of them it holds data or packages
# Made anew on every computer. Build output does not come into the copies for the tests either, so these fail without it
NOT_OURS = ignored.CACHES | ignored.BUILT | {"node_modules", "bower_components", "vendor", "site-packages"}
IMPORT = re.compile(r"""
    ^\s*(?:from\s+[\w.]+\s+import\b|(?:import|using|use|mod|pub\s+(?:mod|use)|source|load|require\w*|include\w*)\b[\s(]|\.\s|\#\s*include\b
        |@(?:import|use|forward)\b|(?:\w+\s+)?"[\w./-]+"\s*$)
    |\bfrom\s*["']|\b(?:require|import)\s*\(|<script\b.*\bsrc\s*=""", re.VERBOSE)
GENERATED = re.compile(r"generated|(?:do not|don't) (?:edit|modify|change)", re.IGNORECASE)
SCRIPTS, TYPED = (".js", ".mjs", ".cjs", ".jsx"), (".ts", ".tsx", ".mts", ".cts")


def in_the_way(root: Path, old: str, tree: str) -> Iterator[str]:
    """For the AI. `old`: what has been decided already, for example the main branch. To take something out of git is always right."""
    here, before = gitx.files(root, tree), gitx.files(root, old)
    if found := gitleaks.env_files(root, (path for path, blob in here.items() if before.get(path) != blob)):
        yield (f"{some(found)}: by this name it holds passwords, and git keeps them for ever. Keep it out: `/{found[0]}` into .gitignore, "
               "`git rm -q --cached --ignore-unmatch <file>`, and only the names of the settings into .env.example. If the owner says that "
               f"nothing in it is secret: a line `{gitleaks.env_print(found[0])}` in .gitleaksignore")
    if found := gitx.lone_repositories(root, old, tree):
        yield (f"{some(found)} is a git repository of its own: the commit would hold its number only, and every clone an empty folder. "
               f"Somebody else's code, only to look at: `/{found[0]}/` into .gitignore. A part of this project: "
               "`git submodule add <address> <folder>`")


def strangers(root: Path, flow: Flow, hook: Row | None, tree: str) -> tuple[list[str], list[str]]:
    """What is not committed and what no chat has written since the last `done`. Without the hooks of a chat nobody can say that.

    First what lay here in the same state when the chat of `hook` began, as long as nobody stages it: somebody else's work. An old file
    that git ignored then as well. After that the rest that the hooks have seen, for example a file that the owner has saved meanwhile, or
    that a program writes in the background.
    On a busy computer the IDE may have cut off the hook at the start of the chat. Then the first one that came through has to do.
    """
    from newflow.hooks import handlers  # late: they need the lock, and that one needs these modules
    from newflow.turn import finish, lock

    signs = flow.rows(session=hook.session) if hook else []
    looks = flow.rows("dirty") if signs else []
    if not looks:
        return [], []
    began = signs[0].at
    first = next((row for row in reversed(looks) if row.at <= began + 1), looks[0]).data
    written = {row.data["path"] for row in flow.rows("edit", after=flow.done_at())}
    going = {*finish.paths_between(root, gitx.head(root) or "", tree)} - written  # no look names a file of the kit or a note
    states = {path: handlers._state(handlers._stat(root / path)) for path in going.difference(gitleaks.env_files(root, going))}
    loose, unseen = (gitx.unstaged(root), _unseen(root, first, tree)) if states else (set(), set())
    theirs = {path for path, state in states.items() if path in loose and (first["files"].get(path) == state or path in unseen)
              and not lock._younger(root, flow, path, began)}
    last = looks[-1].data["files"]
    return sorted(theirs), sorted(path for path, state in states.items() if path not in theirs and last.get(path) == state)


def _unseen(root: Path, look: Mapping[str, Any], tree: str) -> set[str]:
    """Files that this look does not name, and of which git did not have the content then, also not under another name.

    If such a file is older than the look, git ignored it then, and the rule has gone since. Or somebody has moved it here: on Windows it
    keeps its age. Nobody can tell the one from the other, and to ask once too often is better than to give away a table with clients."""
    from newflow.hooks import handlers

    is_known = gitx.try_git(root, "cat-file", "-e", f"{look['head']}^{{tree}}") is not None  # not so in a new repository
    had = {*gitx.files(root, look["head"] if is_known else "").values()}
    return {path for path, blob in gitx.files(root, tree).items()
            if blob not in had and path not in look["files"] and not handlers.of_the_kit(path)}


def refusal(theirs: Sequence[str]) -> Iterator[str]:
    if theirs:
        yield (f"{some(theirs)}: as far as the hooks know no chat has written that, it lay here before this chat began, and the commit "
               "would take it along. Ask the owner in Russian whose work it is. It belongs to this change: `git add <file>`. It is "
               "private, or a program has left it there: `/<file>` into .gitignore. It is a draft for later: `git stash push -u -- "
               "<file>`, and `git stash pop` after the result of `newflow done`. Never delete it. Nobody answers: `newflow pause` commits "
               "nothing and moves nothing")


def hidden(root: Path, old: str, tree: str) -> Iterator[str]:
    """Modules that the code needs since this change, and that git ignores because of a rule for their folder, such as `lib/` out of a
    template. Here all tests pass, and every clone is broken."""
    found = {path: entry for path, entry in _ignored(root) if _is_module(path)}
    if not found:
        return
    now = _Code(root, tree, found)
    needed = {path: by for path in found if (by := now.importer(path))}
    if not needed:
        return
    before = _Code(root, old, list(needed))
    # What the old code imports as well is meant so, unless git had that module then
    needed = {path: by for path, by in needed.items() if not before.importer(path) or (before.has(path) and not now.has(path))}
    lines = {line.strip() for line in (textio.read_text(root / ".gitignore") or "").splitlines()}
    asked = "".join(f"{path}\0" for path in needed if f"/{path}" not in lines)
    fields = gitx.git(root, "check-ignore", "-v", "-z", "--stdin", input=asked).split("\0") if asked else []
    rules = {path: (place, line, pattern) for place, line, pattern, path in zip(*(iter(fields),) * 4, strict=False)
             if not _is_about(pattern, path) and not _is_generated(root / path)}
    if rules:
        name, (place, line, pattern) = next(iter(rules.items()))
        yield (f"{some([*rules])}: {needed[name]} imports that, and git ignores it ({place}:{line} `{pattern}`). So the tests pass here, "
               "and every clone would be broken. Settings or passwords of this computer? The code has to work without them, and a line "
               f"`/{name}` in .gitignore says that it is meant so. A part of the program? {_way_back(root, place, found[name], {*rules})}")


def _is_about(pattern: str, path: str) -> bool:
    """A rule for this very file, not for its folder."""
    last = pattern.rstrip("/").rpartition("/")[2]
    return not pattern.endswith("/") and bool(last.strip("*")) and fnmatchcase(path.rpartition("/")[2], last)


def _way_back(root: Path, place: str, entry: str, needed: set[str]) -> str:
    """What brings these modules into git. `place`: the file with the rule, `entry`: what git leaves out because of it.

    One line for the whole folder, but only when nothing else than code comes with it: a table with clients may lie there too. It has to
    stand where git listens to it: a .gitignore in a folder beats the one above it, and that one beats the rules of this computer.
    """
    said = gitx.git(root, "ls-files", "-o", "-z", "--exclude-standard", "-x", _line(entry), "--", f":(top,literal){entry}")
    along = [path for path in said.split("\0") if path]
    others = [path for path in along if path not in needed and not changes.is_code(path)]
    if others:
        return f"`git add -f <file>`, but not the whole folder: {some(others)} lie{'s' * (len(others) == 1)} there too"
    if needed.isdisjoint(along):
        return "`git add -f <file>`"
    folder = f"{place.rpartition('/')[0]}/"
    is_inner = entry.startswith(folder)
    return f"A line `{_line(entry.removeprefix(folder))}` at the end of {place if is_inner else '.gitignore'}: then git takes {some(along)}"


def _line(path: str) -> str:
    """The rule for .gitignore that ends another one. For git `[id]` is one letter, for Next.js it is a folder."""
    return "!/" + re.sub(r"[\\*?\[]", r"\\\g<0>", path)


def _ignored(root: Path) -> Iterator[tuple[str, str]]:
    """Files that git ignores, without those that every computer makes for itself. With each of them the folder that git leaves out."""
    for listed in gitx.git(root, "ls-files", "-o", "-i", "--exclude-standard", "--directory", "-z").split("\0"):
        waiting, count = [listed] if listed else [], 0
        while waiting and count < MANY:
            entry = waiting.pop()
            name, place = entry.rstrip("/").rpartition("/")[2], root / entry
            if not entry.endswith("/"):
                count += 1
                yield entry, listed
            elif not (name in NOT_OURS or name.startswith(".") or paths.is_link(place) or (place / "pyvenv.cfg").is_file()):
                with suppress(OSError), os.scandir(place) as inner:  # nobody may look into it, or it has just gone
                    waiting += [f"{entry}{one.name}{'/' * one.is_dir(follow_symlinks=False)}" for one in inner]


def _is_generated(file: Path) -> bool:
    try:
        with file.open("rb") as text:
            return bool(GENERATED.search(text.read(1000).decode("utf-8", "replace")))
    except OSError:  # nobody may read it, or it has just gone
        return False


def _is_module(path: str) -> bool:
    code = changes.is_code(path) or path.endswith(".json")  # JavaScript imports these too
    return code and not NOT_OURS.intersection(path.split("/")[:-1]) and bool(_called(path))


def _called(path: str) -> str:
    """The word by which an import calls this module: a package has the name of its folder, and so has all of Go."""
    folder, _, name = path.rpartition("/")
    stem, _, ending = name.rpartition(".")
    if ending == "json":
        return name
    return folder.rpartition("/")[2] if stem in ("__init__", "index", "mod") or ending == "go" else stem


class _Code:
    """The code of one tree, and where it imports these modules."""

    def __init__(self, root: Path, tree: str, modules: Iterable[str]) -> None:
        self.known: dict[str, set[str]] = {}  # word -> endings of the files that are called so
        for path in gitx.files(root, tree):
            if changes.is_code(path):
                self.known.setdefault(_called(path), set()).add(os.path.splitext(path)[1])  # noqa: PTH122
        words = [part for path in modules for part in ("-e", _called(path))]
        said = gitx.try_git(root, "grep", "-I", "-w", "-F", "-z", "--no-line-number", "--no-column", "--no-color", "--full-name", *words,
                            tree) if tree else None  # without any such line git ends with 1
        rows = [row.partition("\0") for row in (said or "").split("\n")]
        self.lines = [(name.removeprefix(f"{tree}:"), line) for name, _, line in rows
                      if (changes.is_code(name) or name.endswith((".html", ".htm"))) and IMPORT.search(line)]

    def has(self, path: str) -> bool:
        return _called(path) in self.known

    def importer(self, path: str) -> str:
        """A file that imports this module, "" for none. Another one with its name is meant, unless the line names the folder too."""
        twins, folder = self.known.get(_called(path), set()), path.rpartition("/")[0].rpartition("/")[2]
        if path.endswith(SCRIPTS) and not twins.isdisjoint(TYPED):  # it is compiled from that one
            return ""
        words = [_called(path), *([folder] if twins else [])]
        return next((name for name, line in self.lines if all(re.search(rf"\b{re.escape(word)}\b", line) for word in words)), "")
