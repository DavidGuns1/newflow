"""The git hooks that keep unchecked code out of the main branch of this clone, and keys out of a push.

They stop haste and shortcuts, not somebody who rewrites .git on purpose: that is left to CI.
"""

import os
import re
import shlex
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from newflow import config, gitx, paths, textio
from newflow.errors import NewflowError

if TYPE_CHECKING:
    from newflow.guard import policy

NAMES = ("reference-transaction", "pre-push")
KEPT = ".before-newflow"
MARK = b"# Hook of NEWFLOW:"
START, END = "# git hooks of newflow", "# end of git hooks of newflow"  # in info/exclude


def install(root: Path) -> list[str]:
    """Returns lines for the report of the installer. NewflowError when the main branch stays without its lock."""
    folder, script = _folder(root), _script(root)
    shared, lines = _shared(root, folder), []
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for name in NAMES:
            hook = folder / name
            if name in shared:
                continue
            if os.path.lexists(hook) and not _is_ours(hook):
                _keep(hook)
                lines.append(f"git hook {name}: the one that was here runs first, it is now {name}{KEPT}")
            if _install(hook, script):
                lines.append(f"git hook {name}: installed")
        _hide(root, folder)
    except OSError as error:
        raise NewflowError(f"cannot write the git hooks into {folder}: {error.strerror or error}") from error
    return [*lines, *filter(None, shared.values())]


def is_wanted(root: Path) -> bool:
    """Whether the settings that count want the git hooks and the checks on GitHub. An edit of the working folder switches neither off."""
    text = gitx.ruled(root, gitx.SETTINGS)
    return text is None or config.parse(text).git_lock


def wanted(root: Path) -> list[str]:
    """`install`, unless the settings say that nothing guards the main branch here."""
    return install(root) if is_wanted(root) else [f"OWNER: {line}" for line in remove(root)]


def remove(root: Path) -> list[str]:
    """Puts back what was there before, and says so to the owner. No settings of the project are read: they may be what is broken."""
    lines = []
    places = [paths.common_dir(root) / "hooks", *_inside(root, _configured(root))]
    folders = {os.path.realpath(place): place for place in places}
    try:
        for hook in [folder / name for folder in folders.values() for name in NAMES]:
            kept = hook.with_name(hook.name + KEPT)
            if _is_ours(hook):
                hook.unlink()
                lines.append(f"Git-хук {hook.name} убран.")
            if os.path.lexists(kept) and not os.path.lexists(hook):
                kept.replace(hook)
                lines.append(f"Ваш прежний git-хук {hook.name} снова на месте.")
            lines += [f"Ещё один прежний git-хук остался, он не работает: {left}" for left in sorted(hook.parent.glob(f"{kept.name}*"))]
        _hide(root, None)
    except OSError as error:
        raise NewflowError(f"не получилось убрать git-хуки: {error}") from error
    return lines


def status(root: Path) -> str:
    """What is wrong, "" when nothing is."""
    try:
        folder, script = _folder(root), _script(root)
        shared = _shared(root, folder)
        wrong = [name for name in NAMES if name not in shared and not _is_installed(folder / name, script)]
    except NewflowError as error:
        return error.message
    missing = f"git hooks are missing or were changed: {', '.join(wrong)}" if wrong else ""
    return "; ".join(filter(None, [missing, *shared.values()]))


def check(root: Path, main: str, updates: Sequence[Sequence[str]]) -> str | None:
    """Why git must not make these updates: old value, new value, ref. It asks when it holds the lock on all of them."""
    server = re.compile(rf"refs/remotes/[^/]+/{re.escape(main)}", re.IGNORECASE)
    arriving = [new for _, new, ref in updates if server.fullmatch(ref) and new.strip("0") and not new.startswith("ref:")]
    for old, new, ref in updates:
        if is_main(ref, main) and (refused := check_update(root, old, new, f"refs/heads/{main}", arriving)):
            return refused
    return None


def is_main(ref: str, main: str) -> bool:
    """On Windows and macOS `git checkout MAIN` works on `main` under this name."""
    return ref.lower() == f"refs/heads/{main}".lower()


def check_update(root: Path, old: str, new: str, ref: str, arriving: Sequence[str] = ()) -> str | None:
    """Why the main branch must not go from `old` to `new`. `arriving` is what the same step writes down as the state of a server.

    `old` may be unknown, git then gives zeros. A pushed work branch is not checked by that: only the main branch of a server counts.
    """
    from newflow.guard import policy  # late, like the rest: the start of a chat needs only `status`

    main = ref.removeprefix("refs/heads/")
    if new.startswith("ref:"):
        return refusal(f"{main} would become another name for {new[4:]}, and nobody checks that", f"git switch {main}, then git merge")
    if not new.strip("0"):
        return None if old.strip("0") else _renamed(root, main)

    here = old if old.strip("0") else gitx.try_git(root, "rev-parse", "--verify", "-q", ref)
    servers = gitx.git(root, "for-each-ref", "--format=%(objectname)", f"refs/remotes/*/{main}").split()
    tips = [tip for tip in dict.fromkeys([here, *servers, *arriving]) if tip]
    if not tips and not gitx.git(root, "for-each-ref", "--count=1"):
        return None  # the first commit of all
    was = (gitx.try_git(root, "reflog", "show", "--format=%H", ref) or "").split()
    known = "".join(f"^{commit}\n" for commit in (*tips, *was))
    if not gitx.git(root, "rev-list", "--ignore-missing", "--max-count=1", "--stdin", input=f"{new}\n{known}"):
        return None

    after = policy.snapshot(root, new)
    try:
        policy.weakened(after, after)
    except NewflowError as error:
        return refusal(f"nobody could read these rules on {main}: {error.message}",
                       f"correct it, or: git checkout {main} -- {gitx.SETTINGS} {gitx.BASELINE}")
    with_rules = [tip for tip in tips if gitx.read(root, tip, gitx.SETTINGS) is not None]
    if not with_rules:  # the kit arrives with this branch: whatever it did to the rules on its way counts
        with_rules = gitx.git(root, "rev-list", "--full-history", new, "--", *policy.protected_paths(root)).split()
        if not with_rules and tips:
            return None  # the kit is not in this project
        if with_rules and (paths.common_dir(root) / "shallow").exists():
            return refusal(f"this clone is shallow, and nothing shows with which rules {main} began",
                           "git fetch --unshallow origin +refs/heads/*:refs/remotes/origin/*")
    accepted = policy.approved(root, after)
    if not accepted and (weaker := [line for commit in with_rules for line in _weaker(root, commit, after)]):
        return refusal(f"weaker rules for {main}: {_some(weaker)}", "only the owner can accept that, in a terminal: newflow approve")
    return _unchecked(root, main, new, tips, policy.protected_paths(root) if accepted else ())


def refusal(why: str, helps: str) -> str:
    """Two lines, whatever is in the name of a file."""
    return f"{' '.join(why.split())}\nhint: {' '.join(helps.split())}"


def _renamed(root: Path, main: str) -> str | None:
    """`git branch -M work main` shows itself only as the removal of a main branch whose old value git does not say. By then `work` is gone.

    git gives up at once when a hook refuses, so the branch has to be back before.
    """
    logs = paths.common_dir(root) / "logs"
    log = logs / "refs" / ".tmp-renamed-log"  # there git keeps the log of the branch until it has its new name
    entries = log.read_bytes().splitlines() if log.exists() else []  # with messages in any encoding
    if not entries:
        return None  # main is deleted, and nothing takes its place
    commit = entries[-1].split(b" ")[1].decode()
    lost = gitx.try_git(root, "symbolic-ref", "-q", "HEAD")
    if lost and gitx.try_git(root, "rev-parse", "--verify", "-q", lost) is None:
        gitx.git(root, "-c", "core.hooksPath=/dev/null", "update-ref", lost, commit)
        (logs / lost).parent.mkdir(parents=True, exist_ok=True)
        log.replace(logs / lost)
        helps = f"git switch {main}, then git merge {shlex.quote(lost.removeprefix('refs/heads/'))}"
    else:
        helps = f"git has already removed the other branch, bring it back: git branch <its name> {commit}. Then merge it into {main}"
    return refusal(f"another branch would take the place of {main}, and nobody checks that", helps)


def _weaker(root: Path, commit: str, after: "policy.Snapshot") -> list[str]:
    from newflow.guard import policy

    try:
        return policy.weakened(policy.snapshot(root, commit), after)
    except NewflowError as error:  # nobody knows how strict they were
        return [error.message]


def _unchecked(root: Path, main: str, new: str, tips: Sequence[str], accepted: Sequence[str]) -> str | None:
    """`accepted` are the files that the owner has looked at. Everything else has to be in a report, unless it needs no test."""
    from newflow.checks import changes, plan
    from newflow.config import Config
    from newflow.turn import finish

    if finish.checked(root, gitx.code_key(root, new)):
        return None
    untested: list[str] = []
    for tip in tips or [""]:
        found = [change for change in changes.collect(root, tip, new, Config()) if change.path not in accepted]
        needing = [change.path for change in found if not gitx.is_note(change.path) and not plan.make(root, [change], "fix").nothing]
        if not needing:
            return None
        untested = untested or needing
    branch = gitx.git(root, "for-each-ref", "--count=1", "--points-at", new, "--format=%(refname:short)", "refs/heads")
    helps = f"git switch {shlex.quote(branch)}, newflow done, then repeat" if branch else "newflow done checks and commits it"
    if not branch and gitx.branch(root) != main:  # `git fetch origin main:main`: before 2.51 git only then writes down what the server has
        helps = f"when a server has sent it: git fetch, then repeat; else: git switch -c <name> {new[:10]}, newflow done, then repeat"
    if gitx.rebasing(root):  # `done` wants a branch
        helps = "git rebase --abort, then merge instead (git pull --no-rebase), and newflow done commits the merge"
    return refusal(f"no passed check for this code, so it does not get to {main}: {_some(untested)}", helps)


def _some(names: Sequence[str]) -> str:
    return ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")


# --- where the hooks are


def _configured(root: Path) -> Path:
    return root / gitx.git(root, "rev-parse", "--git-path", "hooks")


def _inside(root: Path, folder: Path) -> list[Path]:
    own = [place for place in (root, paths.common_dir(root)) if paths.rel(place, folder) is not None]
    return [folder] if own else []


def _folder(root: Path) -> Path:
    folder = _configured(root)
    if not _inside(root, folder):
        own = (paths.common_dir(root) / "hooks").as_posix()
        raise NewflowError(f"nothing guards the main branch: git takes the hooks of this project from {folder}, not its own folder. "
                           f'To give the project hooks of its own: git config core.hooksPath "{own}"')
    return folder


def _script(root: Path) -> str:
    main = gitx.main_branch(root)
    if not re.fullmatch(r"\w[\w./@+=,%-]*", main):  # it goes into a program
        raise NewflowError(f"the git hooks cannot guard a main branch with the name {main!r}")
    pattern = "".join(f"[{letter.upper()}{letter.lower()}]" if letter.isascii() and letter.isalpha() else letter for letter in main)
    values = {"MAIN": main, "PATTERN": pattern, "PYTHON": shlex.quote(Path(sys.executable).as_posix())}
    text = (Path(__file__).parents[1] / "data" / "hooks" / "hook.sh").read_text(encoding="utf-8")
    return re.sub(r"@(MAIN|PATTERN|PYTHON)@", lambda place: values[place[1]], text)


def _shared(root: Path, folder: Path) -> dict[str, str]:
    """Hooks that the team keeps in git, and what is wrong with them. Ours name a program of this computer, so theirs call the check."""
    here = paths.rel(root, folder)
    if here is None or _in_git_folder(root, folder):
        return {}
    listed = gitx.git(root, "ls-files", "-z", "--", *(f":(top,literal){here}/{name}" for name in NAMES)).split("\0")
    return {name: "" if (call := f"newflow verify --hook {name}").encode() in (folder / name).read_bytes()
            else f'{here}/{name} is shared through git and does not call the check, add this line to it: {call} -- "$@"'
            for name in NAMES if f"{here}/{name}" in listed and (folder / name).is_file()}


def _in_git_folder(root: Path, folder: Path) -> bool:
    return paths.rel(paths.common_dir(root), folder) is not None


def _is_ours(hook: Path) -> bool:
    return hook.is_file() and MARK in hook.read_bytes()


def _is_installed(hook: Path, script: str) -> bool:
    return hook.is_file() and hook.read_bytes() == script.encode() and os.access(hook, os.X_OK)


def _install(hook: Path, script: str) -> bool:
    if _is_installed(hook, script):
        return False
    textio.write_text(hook, script)
    hook.chmod(0o755)
    return True


def _keep(hook: Path) -> None:
    kept = hook.with_name(hook.name + KEPT)
    if os.path.lexists(kept) and not (kept.is_file() and hook.is_file() and kept.read_bytes() == hook.read_bytes()):
        number = 1
        while os.path.lexists(older := kept.with_name(f"{kept.name}.{number}")):
            number += 1
        kept.replace(older)
    hook.replace(kept)


def _hide(root: Path, folder: Path | None) -> None:
    """Hooks in the working folder are files of this computer: git must not offer them for a commit."""
    file = paths.common_dir(root) / "info" / "exclude"
    text = textio.read_text(file) or ""
    here = paths.rel(root, folder) if folder and not _in_git_folder(root, folder) else None
    names = "\n".join(f"/{here}/{name}\n/{here}/{name}{KEPT}*" for name in NAMES)
    new = textio.put_block(text, names, START, END) if here else textio.drop_block(text, START, END)
    if new != text:
        textio.write_text(file, new)
