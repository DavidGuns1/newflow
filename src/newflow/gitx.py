"""Questions to git, and commits."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache, lru_cache
from pathlib import Path

from newflow import proc, textio
from newflow.errors import NewflowError
from newflow.paths import common_dir

_NOT_CODE = re.compile(r"brain/.*\.(?:md|base|canvas)|\.newflow/contract/interface\.json", re.DOTALL)
OLDEST = "2.34"  # Ubuntu 22.04 has it. Before 2.28 there is no lock (reference-transaction), before 2.34 no `git add --sparse`
SETTINGS, BASELINE = ".newflow/config.toml", ".newflow/baseline.json"
SERVER = "refs/remotes/origin/"
PATHS_FROM_INPUT = ("--pathspec-from-file=-", "--pathspec-file-nul")
NO_ADVICE = ("-c", "advice.graftFileDeprecated=false")  # GIT_GRAFT_FILE, see `_environment`, would put 8 lines of it before every error
# For our copy of the index: git looks at every file itself, and no program of the project tells it what changed or rewrites the copy
OUR_INDEX = tuple(part for setting in ("core.safecrlf=false", "core.splitIndex=false", "core.ignoreStat=false", "core.trustCtime=true",
                                       "core.checkStat=default", "core.fsmonitor=", "core.hooksPath=/dev/null") for part in ("-c", setting))
# The tree without files, by the length of the ids that the repository uses. Git knows it without having stored it
EMPTY = {40: "4b825dc642cb6eb9a060e54bf8d69288fbee4904", 64: "6ef19b41225c5369f1c104d45d8d85efa9b057b53b14b4b9b939dd74decc5321"}
# What matters in a patch without context lines; the lines of the content itself begin with + or -
PATCH = re.compile(rb"^(?:(diff --git )|(Binary files )|@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@)", re.MULTILINE)
Patch = tuple[set[int], int, bool]  # of one file: numbers of the added lines, number of removed lines, binary


@dataclass(frozen=True)
class FileDiff:
    path: str
    old_path: str | None
    status: str  # A, M, D, R; a file that became a link is M
    added: frozenset[int]  # line numbers in the new file
    removed: int  # number of lines
    binary: bool  # has no lines to speak of; links and submodules neither


def git(root: Path, *args: str, input: str | None = None, env: Mapping[str, str] | None = None) -> str:
    """The answer of git without its last line break."""
    return _text(_output(root, args, input or "", env))


def try_git(root: Path, *args: str) -> str | None:
    """Like `git`, but None when the command fails."""
    code, out, _ = _call(root, args)
    return None if code else _text(out)


def head(root: Path) -> str | None:
    """None in a repository without commits."""
    return _answer(root, "rev-parse", "--verify", "-q", "HEAD")


def branch(root: Path) -> str | None:
    return _answer(root, "symbolic-ref", "--short", "-q", "HEAD")


def rebasing(root: Path) -> bool:
    """No branch is checked out then, and git refuses to switch to one."""
    return any((root / git(root, "rev-parse", "--git-path", name)).exists() for name in ("rebase-merge", "rebase-apply"))


def main_branch(root: Path) -> str:
    """What the settings that count say, else what git says by itself, else the current branch."""
    return _main(root)[0]


def _main(root: Path) -> tuple[str, list[str]]:
    """The main branch, and the refs of it that exist: here, on the server."""
    from newflow import config  # late: hooks count milliseconds

    refs = _refs(root, f"{SERVER}HEAD", *_both("main"), *_both("master"))
    own = refs.get(f"{SERVER}HEAD", "").removeprefix(SERVER)
    if own and own not in ("main", "master"):
        refs = _refs(root, *_both(own))
    own = own or next((name for name in ("main", "master") if any(ref in refs for ref in _both(name))), "")
    text = _ruled(root, SETTINGS, [ref for ref in _both(own) if ref in refs])
    name = (config.parse(text).main if text is not None else "") or own or branch(root) or "main"
    if name != own:
        refs = _refs(root, *_both(name))
    return name, [ref for ref in _both(name) if ref in refs]


def ruled(root: Path, path: str, commit: str = "") -> str | None:
    """The text of a protected file as it counts, so that nobody changes the rules by editing it in the working folder or on a branch.

    It comes from `commit`, else from the main branch. While the kit is not there: as this branch had it first, whatever it did to it later.
    Only a file that was never committed counts as it lies in the working folder.
    """
    return _decoded(read(root, commit, path), path) if commit else _ruled(root, path, _main_refs(root))


def on_main(root: Path) -> bool:
    """Whether the kit is on the main branch. Then `ruled` answers the same until that branch moves."""
    return any(_object(root, f"{ref}:{SETTINGS}") for ref in _main_refs(root))


def base(root: Path) -> str | None:
    """The newest commit that counts as old: where HEAD left the main branch, or the state before the installation if that is newer."""
    if head(root) is None:
        return None
    main = _main_refs(root)
    fork = _answer(root, "merge-base", "HEAD", *main)  # what the server has on main is old as well
    if _object(root, "MERGE_HEAD"):  # a merge that is not finished yet: what it brings from the main branch is not the work of this one
        other = _answer(root, "merge-base", "MERGE_HEAD", *main)
        fork = other if other and (fork is None or _is_ancestor(root, fork, other)) else fork
    before = _commit_before_installation(root, main)
    if before and (fork is None or _is_ancestor(root, fork, before)) and _is_ancestor(root, before, "HEAD"):
        return before
    return fork


def before_installation(root: Path) -> str | None:
    """The last commit before the kit came, "" when there was none. None: nobody knows it."""
    commit = _commit_before_installation(root, _main_refs(root))
    return commit if not commit or _object(root, f"{commit}^{{tree}}") else None  # a shallow clone may not have it


def work_tree(root: Path) -> str:
    """Id of the working folder as a tree: with untracked files, without ignored ones. Neither the index nor a file is touched."""
    # `>nul` in Git Bash creates a file with this name; git on Windows can neither read it nor go on without it
    everything = ["--", ":/", ":(top,exclude,icase,glob)**/nul"] if proc.WINDOWS else []
    with tempfile.TemporaryDirectory() as folder:
        index = Path(folder, "index")
        top, real, sparse = _git_files(root, "index", "info/sparse-checkout")
        if real.exists():
            shutil.copy2(real, index)  # with its time: a file that is not older than the index is compared by content
        env = {"GIT_INDEX_FILE": str(index)}
        for option, unseen in _flagged(git(top, *OUR_INDEX, "ls-files", "-v", "-z", env=env), top, sparse.exists()).items():
            if unseen:
                git(top, *OUR_INDEX, "update-index", option, "-z", "--stdin", input="\0".join(unseen), env=env)
        _patiently(root, [*OUR_INDEX, "add", "-A", *_beyond(sparse), *everything], env=env)
        return _patiently(root, [*OUR_INDEX, "write-tree"], env=env)


def files(root: Path, tree: str) -> dict[str, str]:
    """Path -> blob id; for a submodule the id of its commit. The tree "" is empty."""
    return {path: name for path, (_, name) in _entries(root, tree).items()}


def sizes(root: Path, blobs: Iterable[str]) -> dict[str, int]:
    """Id -> bytes, without reading them. What is no file here is left out, like the commit of a submodule."""
    listed = git(root, "cat-file", "--batch-check=%(objecttype) %(objectsize) %(objectname)", input="".join(f"{blob}\n" for blob in blobs))
    return {blob: int(size) for size, blob in re.findall(r"^blob (\d+) (\w+)$", listed, re.MULTILINE)}


def read(root: Path, tree: str, path: str) -> bytes | None:
    """The content of a file, None when the tree has no such file. A loop over many files is quick: git stays open for the next one."""
    if not tree:
        return None
    # a question is one line, so a name that contains a line break has to be looked up
    name = files(root, tree).get(path) if "\n" in path or "\r" in path else f"{tree}:{path}"
    found = _object(root, name) if name else None
    if found is None and _object(root, f"{tree}^{{tree}}") is None:
        raise NewflowError(f"git does not know the tree {tree}", "In a shallow clone fetch the whole history.")
    return found[1] if found and found[0] == b"blob" else None


def diff(root: Path, old: str, new: str) -> list[FileDiff]:
    """What changed between two trees or commits; "" is the empty tree. Settings and attributes do not change the answer."""
    return list((_diff if _whole(old, new) else _diff.__wrapped__)(root, old, new))


def _whole(*names: str) -> bool:
    """Whole ids name the same content for ever, so nobody has to ask git twice about them. A name like HEAD moves."""
    return all(re.fullmatch("|[0-9a-f]{40}|[0-9a-f]{64}", name) for name in names)


@lru_cache(4)
def _diff(root: Path, old: str, new: str) -> tuple[FileDiff, ...]:
    empty = EMPTY[len(old or new)] if old + new and _whole(old, new) else git(root, "hash-object", "-t", "tree", "--stdin")
    args = ("diff-tree", "-r", "-M", "-z", "--raw", "-p", "-U0", "--ignore-submodules=none", old or empty, new or empty)
    # GIT_ATTR_SOURCE (since git 2.41) switches .gitattributes off; for whatever else hides lines there is `_hidden_lines`
    # An index that does not exist: with ours git would read the new content from the working folder, with the line ends that it has there
    env = {"GIT_ATTR_SOURCE": empty, "GIT_DIFF_OPTS": "", "GIT_INDEX_FILE": str(common_dir(root) / "newflow-no-index")}
    out = _output(root, args, env=env)

    # First the list ":mode mode id id status", path and, for a rename, new path, each with a zero byte. Then the patches in the same order.
    listed, _, patch = out.partition(b"\0\0")
    fields = iter(listed.split(b"\0") if listed else [])
    changes, blobs = [], []
    for about in fields:
        old_mode, new_mode, old_blob, new_blob, status = about[1:].split()
        path = _text(next(fields))
        old_path, path = (path, _text(next(fields))) if status.startswith(b"R") else (None, path)
        has_lines = all(mode in (b"000000", b"100644", b"100755") for mode in (old_mode, new_mode))
        change = (path, old_path, "M" if status == b"T" else status[:1].decode(), has_lines)
        for _ in range(2 if status == b"T" else 1):  # a file that became a link has two patches
            changes.append(change)
            blobs.append((old_blob.decode(), new_blob.decode()) if has_lines else None)
    patches = _hidden_lines(root, blobs, _patches(patch))
    return tuple({
        path: FileDiff(path, old_path, status, frozenset(added), removed, binary) if has_lines
        else FileDiff(path, old_path, status, frozenset(), 0, True)
        for (path, old_path, status, has_lines), (added, removed, binary) in zip(changes, patches, strict=True)
    }.values())


def _hidden_lines(root: Path, blobs: Sequence[tuple[str, str] | None], patches: list[Patch]) -> list[Patch]:
    """A second look at files that git called binary without a zero byte in them: an attribute or a setting made it say so.

    Two flat trees hold their old and new content under numbers for names, so one more diff does for all of them.
    """
    pairs = {f"{number:07}": pair for number, (pair, (_, _, binary)) in enumerate(zip(blobs, patches, strict=True))
             if binary and pair and all(_is_text(root, blob) for blob in pair)}
    if not pairs:
        return patches
    trees = ["".join(f"100644 blob {pair[side]}\t{name}\n" for name, pair in pairs.items() if pair[side].strip("0")) for side in (0, 1)]
    made = _patiently(root, ["mktree", "--batch"], "\n".join([*trees, ""])).split("\n")
    out = _output(root, ["diff-tree", "-p", "-U0", "--text", *made], env={"GIT_DIFF_OPTS": ""})
    seen = dict(zip(pairs, _patches(out), strict=True))
    return [seen.get(f"{number:07}", patch) for number, patch in enumerate(patches)]


def _is_text(root: Path, blob: str) -> bool:
    """As git itself decides it. A blob that is missing in the repository counts as text here: git will refuse it by name."""
    found = _object(root, blob) if blob.strip("0") else None
    return found is None or b"\0" not in found[1][:8000]


def _patches(patch: bytes) -> list[Patch]:
    found: list[Patch] = []
    for start_of_file, binary, removed, start, count in PATCH.findall(patch):
        if start_of_file:
            found.append((set(), 0, False))
            continue
        added, before, _ = found[-1]
        if not binary:
            added.update(range(int(start), int(start) + int(count or 1)))
        found[-1] = (added, before + (0 if binary else int(removed or 1)), bool(binary))
    return found


def is_note(path: str) -> bool:
    """What `done` writes itself, and the owner in Obsidian: no check depends on it."""
    return _NOT_CODE.fullmatch(path) is not None


def code_key(root: Path, tree: str) -> str:
    """Names the state of the code: equal for two trees that differ only in notes and in the interface file that `done` writes."""
    code = sorted((path, *entry) for path, entry in _entries(root, tree).items() if not is_note(path))
    return hashlib.sha256("".join(f"{part}\0" for entry in code for part in entry).encode("utf-8", "surrogateescape")).hexdigest()


def _entries(root: Path, tree: str) -> dict[str, tuple[str, str]]:
    """Path -> mode (file, program, link, submodule) and id. To be read only: the next one who asks gets the same."""
    return (_listed if _whole(tree) else _listed.__wrapped__)(root, tree)


@lru_cache(4)
def _listed(root: Path, tree: str) -> dict[str, tuple[str, str]]:
    listing = git(root, "ls-tree", "-r", "-z", "--full-tree", tree) if tree else ""
    entries = (entry.split("\t", 1) for entry in listing.split("\0") if entry)
    return {path: (about.split()[0], about.split()[2]) for about, path in entries}


def unstaged(root: Path) -> set[str]:
    """Files with changes that nobody has staged, new files among them."""
    entries = git(root, "status", "--porcelain", "-z", "--untracked-files=all", "--no-renames", "--ignore-submodules=all").split("\0")
    return {entry[3:] for entry in entries if entry[1:2].strip()}


def lone_repositories(root: Path, old: str, new: str) -> list[str]:
    """Repositories in this one that are new there and that .gitmodules does not name: every clone would get an empty folder."""
    known = {path for path, (mode, _) in _entries(root, old).items() if mode == "160000"}
    found = [path for path, (mode, _) in _entries(root, new).items() if mode == "160000" and path not in known]
    listed = try_git(root, "config", "--blob", f"{new}:.gitmodules", "-z", "--get-regexp", r"^submodule\..*\.path$") if found else None
    return sorted({*found} - {entry.partition("\n")[2] for entry in (listed or "").split("\0")})


def lost_links(root: Path, tree: str) -> list[str]:
    """Links that became files, but that `commit` would write as links with the whole text as their target: nobody could clone that.

    It happens where git knows no links, as on Windows: there a link is a small file with its target in it.
    """
    if head(root) is None or _answer(root, "config", "--type=bool", "core.symlinks") != "false":
        return []
    here = _entries(root, tree)
    links = {path: entry for path, entry in _entries(root, "HEAD").items() if entry[0] == "120000"}
    return [path for path, entry in links.items() if path in here and here[path] != entry
            and (here[path][0] != entry[0] or b"\n" in (read(root, tree, path) or b""))]


def commit(root: Path, message: str, paths: Sequence[str]) -> str:
    """Commit these files as they lie in the working folder; what else is staged stays staged. The hooks of the project run.

    During a merge git commits only everything that is staged, so there `paths` are added to it.
    """
    known = {line.split(" ")[0] for line in (_answer(root, "config", "--get-regexp", r"^user\.(name|email)$") or "").split("\n")}
    fallback = {"user.name": "NEWFLOW", "user.email": "newflow@localhost"}
    identity = [part for key, value in fallback.items() if key not in known for part in ("-c", f"{key}={value}")]
    tracked = {entry[2:]: entry[0] for entry in git(root, "ls-files", "-v", "-z").split("\0") if entry}
    if skipped := [path for path in paths if tracked.get(path) in ("S", "s")]:
        raise NewflowError(f"git leaves files with the flag skip-worktree out of every commit: {', '.join(skipped)}",
                           "Undo the change in them, or take the flag away: git update-index --no-skip-worktree <file>")
    present = [path for path in paths if os.path.lexists(root / path)]
    _, *merging, index, sparse = _git_files(root, "MERGE_HEAD", "CHERRY_PICK_HEAD", "index", "info/sparse-checkout")
    add, there = ["add", "-A", *_beyond(sparse), *PATHS_FROM_INPUT], _only({*present, *(tracked.keys() & {*paths})})
    if any(file.exists() for file in merging):
        _patiently(root, add, there)
        _patiently(root, [*identity, "commit", "-q", "-m", message])
    elif _of_another_kind(root, present):
        with tempfile.TemporaryDirectory() as folder:
            copy, ours = ({"GIT_INDEX_FILE": str(Path(folder, name))} for name in ("copy", "ours"))
            shutil.copy2(index, copy["GIT_INDEX_FILE"])
            _patiently(root, add, there, copy)
            now = [entry for entry in git(root, "ls-files", "-s", "-z", env=copy).split("\0") if entry.partition("\t")[2] in {*paths}]
            git(root, "read-tree", "HEAD", env=ours)
            git(root, "update-index", "-z", "--force-remove", "--stdin", input="\0".join(paths), env=ours)
            git(root, "update-index", "-z", "--index-info", input="\0".join(now), env=ours)
            _patiently(root, [*identity, "commit", "-q", "-m", message], env=ours)
        _patiently(root, ["reset", "-q", *PATHS_FROM_INPUT], _only(paths))  # not before: a hook may have refused
    else:
        new = [path for path in present if path not in tracked]
        if new:
            _patiently(root, ["add", *_beyond(sparse), *PATHS_FROM_INPUT], _only(new))
        try:
            _patiently(root, [*identity, "commit", "-q", "-m", message, "--only", *PATHS_FROM_INPUT], _only(paths))
        except NewflowError:
            if new:  # they were not in the index before
                _patiently(root, ["reset", "-q", *PATHS_FROM_INPUT], _only(new))
            raise
    return git(root, "rev-parse", "HEAD")


def _of_another_kind(root: Path, present: Iterable[str]) -> bool:
    """Whether a link of the last commit is a file now, or a file is a folder. `git commit --only` asks that commit what a path is."""
    changed = try_git(root, "diff-index", "--cached", "--name-only", "-z", "--diff-filter=T", "HEAD") or ""
    return not {*changed.split("\0")}.isdisjoint(present) or any(
        (root / path).is_dir() and not (root / path / ".git").exists() for path in present)  # with .git it is a repository in ours


def _both(name: str) -> tuple[str, str]:
    """This branch here and on the server."""
    return f"refs/heads/{name}", f"{SERVER}{name}"


def _refs(root: Path, *names: str) -> dict[str, str]:
    """Those of them that exist, each with the ref it only points to, if it does."""
    listed = git(root, "for-each-ref", "--format=%(refname)%00%(symref)", *names)
    return dict(line.split("\0") for line in listed.split("\n") if line)


def _main_refs(root: Path) -> list[str]:
    """The main branch here and on the server, as far as they exist. None at all is an error, except before the first commit."""
    name, found = _main(root)
    if not found and head(root) is not None:
        raise NewflowError(f"the main branch {name!r} does not exist here",
                           f"Fetch it, or correct `main` in {SETTINGS} where it counts: on the main branch, or in its first commit.")
    return found


def _ruled(root: Path, path: str, main: Sequence[str]) -> str | None:
    """See `ruled`. The kit is on the main branch when its settings are there."""
    places = [ref for ref in main if _object(root, f"{ref}:{SETTINGS}")]
    if places:
        here, server = (read(root, place, path) for place in (places[0], places[-1]))
        return _decoded(server if here != server and _is_ancestor(root, places[0], places[-1]) else here, path)
    if (common_dir(root) / "shallow").exists():
        raise NewflowError(f"this clone is shallow and its main branch has no {SETTINGS}, so nothing shows which rules came first",
                           "git fetch --unshallow origin +refs/heads/*:refs/remotes/origin/*")

    def first_text(commit: str) -> tuple[bytes, bytes] | None:
        """What it was before this commit touched it (main may have lost the kit since the branch left), else what the commit brought."""
        return _object(root, f"{commit}^:{path}") or _object(root, f"{commit}:{path}")

    heads = ["HEAD", "MERGE_HEAD"] if _object(root, "MERGE_HEAD") else ["HEAD"]  # the other side of a merge that is not finished yet
    args = ["rev-list", "--topo-order", "--reverse", "--full-history", *heads, "--not", *main, "--", f":(top,literal){path}"]
    code, out, err = _call(root, args)
    if code and head(root) is not None:
        raise _refusal(args, out, err)
    first, *more = _text(out).split("\n")  # a commit never stands before one it builds on, whatever their dates say
    found = first_text(first) if first else _object(root, f"HEAD:{path}")
    edits: set[str] = set()  # what builds on a commit that brought the file
    for commit in [first, *more] if more else []:
        if commit in edits:
            continue
        if first_text(commit) != found:
            raise NewflowError(f"{path} was brought by {first[:12]} and by {commit[:12]} with different content, and neither came first",
                               "Merge the right one into the main branch: from then on the file there counts.")
        edits.update(git(root, "rev-list", "--ancestry-path", *heads, f"^{commit}").split("\n"))
    return _decoded(found[1], path) if found else textio.read_text(root / path)


def _decoded(content: bytes | None, path: str) -> str | None:
    try:
        return None if content is None else content.decode()
    except UnicodeDecodeError as error:
        raise NewflowError(f"{path} was committed in another encoding than UTF-8", "Save it as UTF-8 and commit it.") from error


def _git_files(root: Path, *names: str) -> list[Path]:
    """The top of the working folder, then where git keeps these files; for a linked worktree not all are in one folder."""
    questions = (part for name in names for part in ("--git-path", name))
    inside, *places = git(root, "rev-parse", "--is-inside-work-tree", "--show-cdup", *questions).split("\n")
    if inside != "true":
        raise NewflowError(f"core.worktree or core.bare in the settings of git keeps it away from {root}",
                           "See git config --show-origin --get-regexp core, and take the wrong one out with git config --unset.")
    return [root / place for place in places]


def _flagged(listed: str, top: Path, sparse: bool) -> dict[str, list[str]]:
    """The files that git was told not to look at, under the option that takes the flag away. The list marks them with a small letter or S.

    What a sparse checkout left out keeps its flag: otherwise it would count as deleted.
    """
    entries = [(entry[0], entry[2:]) for entry in listed.split("\0") if entry[:1] == "S" or entry[:1].islower()]
    return {
        "--no-assume-unchanged": [path for tag, path in entries if tag.islower()],
        "--no-skip-worktree": [path for tag, path in entries if tag in "Ss" and (not sparse or os.path.lexists(top / path))],
    }


def _beyond(sparse: Path) -> list[str]:
    """In a sparse checkout git adds a file outside of the chosen folders only with this option."""
    return ["--sparse"] if sparse.exists() else []


def _only(paths: Iterable[str]) -> str:
    """For PATHS_FROM_INPUT: these files, and no pattern."""
    return "\0".join(f":(top,literal){path}" for path in paths)


def _patiently(root: Path, args: Sequence[str], given: str = "", env: Mapping[str, str] | None = None) -> str:
    """Like `git`, but waits for another git command: one that holds the index, or one that stores the same object (Windows only)."""
    for pause in (0.1, 0.2, 0.5, 1, 2, 0):
        code, out, err = _call(root, args, given, env)
        if not code:
            break
        if not pause or not re.search(r"index\.lock|/objects/[0-9a-f]{2}/[0-9a-f]{38}", err):
            raise _refusal(args, out, err)
        time.sleep(pause)
    return _text(out)


def _commit_before_installation(root: Path, main: Sequence[str]) -> str | None:
    text = _ruled(root, BASELINE, main)
    try:
        commit = None if text is None else json.loads(text)["commit"]
    except (ValueError, KeyError, TypeError) as error:
        raise NewflowError(f"cannot use {BASELINE}: {error!r}",
                           "Restore an earlier version. Once committed, the file counts as it is on the main branch.") from error
    return commit if isinstance(commit, str) and re.fullmatch("|[0-9a-f]{40,64}", commit) else None


def _is_ancestor(root: Path, old: str, new: str) -> bool:
    return try_git(root, "merge-base", "--is-ancestor", old, new) is not None


_reader: tuple[Path, subprocess.Popen[bytes]] | None = None
_reading = threading.Lock()


def _object(root: Path, name: str) -> tuple[bytes, bytes] | None:
    """Kind and content of an object. The process stays open for the next question about the same repository."""
    global _reader
    with _reading:
        if _reader is None or _reader[0] != root or _reader[1].poll() is not None:
            _close_reader()
            _reader = root, subprocess.Popen(
                [_program(os.environ.get("PATH", "")), "cat-file", "--batch"], cwd=root, env=_environment(),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=_window())
        process = _reader[1]
        assert process.stdin and process.stdout
        try:
            process.stdin.write(name.encode("utf-8", "surrogateescape") + b"\n")
            process.stdin.flush()
            answer = process.stdout.readline().split()  # "id kind size", or "name missing"
            if not answer:
                raise BrokenPipeError
            if not answer[-1].isdigit():
                return None
            size = int(answer[-1])
            content = process.stdout.read(size + 1)  # a line break follows the content
            if len(content) <= size:
                raise BrokenPipeError
            return answer[-2], content[:-1]
        except OSError as error:  # git has ended
            _close_reader()
            git(root, "cat-file", "-p", name)  # fails as well, and says why
            raise NewflowError(f"git ended while it was asked about {name}") from error
        except BaseException:
            _close_reader()  # the rest of this answer must not be taken for the next one
            raise


def _close_reader() -> None:
    global _reader
    if _reader:
        _reader[1].kill()
        _reader[1].communicate()  # closes the pipes as well
        _reader = None


def _answer(root: Path, *args: str) -> str | None:
    """None when git says no (code 1). Any other failure is an error: a broken repository must not look like an empty one."""
    code, out, err = _call(root, args)
    if code not in (0, 1):
        raise _refusal(args, out, err)
    return None if code else _text(out)


def _output(root: Path, args: Sequence[str], input: str = "", env: Mapping[str, str] | None = None) -> bytes:
    code, out, err = _call(root, args, input, env)
    if code:
        raise _refusal(args, out, err)
    return out


def _call(root: Path, args: Sequence[str], input: str = "", env: Mapping[str, str] | None = None) -> tuple[int, bytes, str]:
    """Exit code, output, messages. Through files and not pipes: a hook may leave a program behind that holds a pipe open."""
    program = _program(os.environ.get("PATH", ""))
    with tempfile.TemporaryFile() as given, tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        given.write(input.encode("utf-8", "surrogateescape"))
        given.seek(0)
        try:
            code = subprocess.run([program, *NO_ADVICE, *args], cwd=root, env=_environment(env), stdin=given, stdout=out, stderr=err,
                                  creationflags=_window(), check=False).returncode
        except OSError as error:
            raise NewflowError(f"cannot run git in {root}: {error}") from error
        out.seek(0)
        err.seek(0)
        return code, out.read(), err.read().decode("utf-8", "replace")


def _environment(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """Git shows objects and history as they were committed: `git replace` and .git/info/grafts put others in their place, only here."""
    return proc.environment({"GIT_OPTIONAL_LOCKS": "0", "GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": "/dev/null", **(extra or {})})


@cache
def _window() -> int:
    """How to start git without opening a window. It shares our console if there is one: a hidden one of its own costs 15 ms every time."""
    try:
        os.close(os.open("CONOUT$", os.O_RDWR))
    except OSError:
        return proc.NO_WINDOW
    return 0


@cache
def _program(path: str) -> str:
    names = ("git.exe", "git.com") if proc.WINDOWS else ("git",)  # no git.cmd: cmd.exe would read file names in the arguments as commands
    for name in names:
        if found := proc.find(name, Path.cwd(), {"PATH": path}):
            return found
    raise NewflowError("git was not found", "Install it from https://git-scm.com and open a new terminal.")


def _text(out: bytes) -> str:
    return out.decode("utf-8", "surrogateescape").removesuffix("\n")  # keeps names that are not UTF-8


def _refusal(args: Sequence[str], out: bytes, err: str) -> NewflowError:
    from newflow.mask import end  # hooks ask git in a hurry, and mostly it does not refuse

    words = end(f"{err}\n{out.decode('utf-8', 'replace')}", 20_000).split("\n")[-30:]
    words.sort(key=lambda line: line.startswith("warning: "))  # what broke comes first: some readers take one line only
    return NewflowError("\n".join([f"git {' '.join(args)[:80]} failed:", *words]))
