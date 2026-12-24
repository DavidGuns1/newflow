"""Reasons not to begin. Each function raises NewflowError for one of them; nothing is written here."""

import os
import re
from collections.abc import Iterable, Sequence
from pathlib import Path, PurePosixPath

from newflow import config, gitx, paths, textio, tools
from newflow.checks import changes
from newflow.errors import NewflowError
from newflow.ides import Piece
from newflow.install import pieces, survey

OUT_OF_GIT = "`git rm -r -q --cached brain`"  # the files stay
WAITING = {"MERGE_HEAD": "merge", "CHERRY_PICK_HEAD": "cherry-pick", "REVERT_HEAD": "revert", "rebase-merge": "rebase",
           "rebase-apply": "rebase"}


def older_program(root: Path, version: str) -> None:
    """A colleague has renewed the kit in the project, and this computer would take it back and commit that."""
    there = (textio.read_text(pieces.place(root, config.VERSION)) or "").strip()
    if re.fullmatch(r"\d+(?:\.\d+){2}", there) and tools.numbers(there) > tools.numbers(version):
        raise NewflowError(f"the project has NEWFLOW {there}, this program is {version}", f"{tools.install_kit(there)}, then repeat")


def strange_place(root: Path) -> None:
    real, home = Path(os.path.realpath(root)), Path(os.path.realpath(Path.home()))
    if real in (home, *home.parents, real.parent):
        raise NewflowError(f"{root} is not the folder of a project",
                           "go into the folder of the project; if a folder above it is under git, run `git init` in the project first")
    answer = gitx.git(root, "version")
    if tools.numbers(answer)[:2] < tools.numbers(gitx.OLDEST):
        raise NewflowError(f"{answer} is too old, {gitx.OLDEST} is needed", "update git, then repeat")


def other_branch(root: Path) -> None:
    main = gitx.main_branch(root)
    for ref, name in ((f"refs/heads/{main}", main), (f"refs/remotes/origin/{main}", f"origin/{main}")):
        # In the history here it is the past: the kit was taken out since, and a merge would bring nothing
        if has_kit(root, ref) and gitx.try_git(root, "merge-base", "--is-ancestor", ref, "HEAD") is None:
            raise NewflowError(f"the branch {name} has NEWFLOW already, the present one does not", f"bring it here: git merge {name}")


def folder_of_notes(root: Path) -> None:
    """On Windows and macOS `Brain` and `brain` are one folder, and git keeps the name that it has seen first: no file in it would count
    as a note, and `newflow done` could not save one."""
    in_git = [name.partition("/")[0] for name in survey.names(root) if "/" in name]
    for name in [*in_git, *(place.name for place in root.iterdir() if place.is_dir())]:
        if name != "brain" and name.lower() == "brain":
            tracked = (root / ".git").exists() and gitx.git(root, "ls-files", "-z", name)
            raise NewflowError(f"NEWFLOW keeps the lessons in the folder brain/, and here it is called {name}/",
                               (f"`git mv {name} brain.tmp`, `git mv brain.tmp brain`, `git commit -m \"{name} is brain now\"`, then repeat"
                                if tracked else "rename it to brain, then repeat") + "; code of the project needs quite another name")


def only_notes(root: Path) -> None:
    """Private notes: git sees nothing of brain/ then, because pictures and attachments lie beside them."""
    if code := code_in_brain(survey.names(root)):
        raise NewflowError(f"{survey.some(code)} is code of the project, and private notes would hide all of brain/ from git",
                           f"keep the notes under git (without `--private-brain`, and `brain_in_git = true` in {config.FILE}), or give the "
                           "folder of the code another name first")


def code_in_brain(names: Iterable[str]) -> list[str]:
    """A project may have a package of this name. A plugin of Obsidian, in a hidden folder there, belongs to the notes."""
    return [name for name in names if name.startswith("brain/") and not name.startswith("brain/.") and changes.is_code(name)]


def out_of_git(root: Path) -> None:
    """Private notes: what git has already does not become private by a line in .gitignore."""
    if (root / ".git").exists() and (public := [*filter(None, gitx.git(root, "ls-files", "-z", "brain").split("\0"))]):
        raise NewflowError(f"these files are under git already: {survey.some(public)}",
                           f"{OUT_OF_GIT}, `git commit -m \"private notes\"`, then repeat; what is in the history stays there")


def no_commit(root: Path) -> None:
    places = gitx.git(root, "rev-parse", *(part for name in WAITING for part in ("--git-path", name))).split("\n")
    for what, place in zip(WAITING.values(), places, strict=True):
        if (root / place).exists():
            raise NewflowError(f"a {what} is not finished here, and the installer has to commit",
                               f"finish or abort the {what}, then repeat")
    if gitx.git(root, "ls-files", "--unmerged"):
        raise NewflowError("there are files with unresolved conflicts, and the installer has to commit", "resolve them, then repeat")
    if gitx.branch(root) is None:
        raise NewflowError("no branch is checked out (detached HEAD), so a commit would be lost", "git switch <branch>, then repeat")


def has_kit(root: Path, ref: str) -> bool:
    return (root / ".git").exists() and gitx.try_git(root, "cat-file", "-e", f"{ref}:{config.FILE}") is not None


def no_room(root: Path, parts: Sequence[Piece], *others: str) -> None:
    """Every file is asked whether our part fits in. `others` are files that we write as a whole."""
    names = [*(part.path for part in parts), *others]
    no_link(root, names)
    for part in parts:
        pieces.merged(textio.read_text(pieces.place(root, part.path)), part)
    if shut := closed(pieces.place(root, name) for name in names):
        raise NewflowError(f"{survey.some(shut)} cannot be written", "change the rights, then repeat")


def closed(files: Iterable[Path]) -> list[str]:
    """What we may not write: these files themselves, or the folder in which one of them lies."""
    places = [place for file in files for place in (file, next(folder for folder in file.parents if folder.exists()))]
    return [str(place) for place in dict.fromkeys(places) if place.exists() and not os.access(place, os.W_OK)]


def no_link(root: Path, names: Iterable[str]) -> None:
    """git for Windows writes a link as a small text file. With our text in it the link leads nowhere, and nobody can clone the project.

    The last commit is asked as well: `git commit <file>` takes from there that it is a link, though a real file is staged already. And it
    fails where a real folder has taken the place of a link, so the folders above our files are looked at too.
    """
    if not (root / ".git").exists():
        return
    listed = f"{gitx.try_git(root, 'ls-tree', '-r', '-z', 'HEAD') or ''}\0{gitx.git(root, 'ls-files', '-s', '-z')}"
    found = re.findall(r"(?:^|\0)120000 (?:blob )?([0-9a-f]+)(?: \d)?\t([^\0]+)", listed)
    links = {os.path.normcase(name): blob for blob, name in found}
    for name in names:
        for place in (name, *map(str, PurePosixPath(name).parents)):
            if blob := links.get(os.path.normcase(place)):
                target = gitx.git(root, "cat-file", "blob", blob).removeprefix("./")
                raise NewflowError(f"{place} is a link in git, and NEWFLOW does not write through links",
                                   _way_out(root, place, target, "file" if place == name else "folder"))


def _way_out(root: Path, name: str, target: str, kind: str) -> str:
    """Commands that work in every shell. The commit has to be a plain one, see above."""
    there, out, add = root / name, f"`git rm -rq --cached --ignore-unmatch {name}`", f"`git add {name}`"
    text = None if there.is_dir() else textio.read_text(there)
    if not paths.is_link(there) and (text or "").strip().removeprefix("./") != target:  # the real one lies there by now, or nothing
        steps = [out, *([add] if there.exists() else [])]
    elif (name, target) == ("AGENTS.md", "CLAUDE.md") and gitx.try_git(root, "ls-files", "--error-unmatch", target) is not None:
        steps = ["`git mv -f CLAUDE.md AGENTS.md`", "write a new CLAUDE.md with the one line `@AGENTS.md`", "`git add CLAUDE.md`"]
    else:  # the target is the text of a stranger, and an AI does what stands here
        source = target if re.fullmatch(r"[\w./-]+", target) else "what it leads to"
        content = "text" if kind == "file" else "files"
        steps = [out, f"delete only the link {name} and put a real {kind} there with the {content} of {source}", add]
    if has_kit(root, "HEAD") and not name.endswith(".md"):
        steps.insert(0, f"`git switch -c real-{kind}`")  # the lock of the main branch lets nothing but texts through
    return ", ".join([*steps, f'`git commit -m "{name} is a {kind}, not a link"`', "then repeat"])
