"""`newflow pause`: write down where the work stopped, and with `--branch` take the work out of the folder as well.

No file can get lost on the way to the branch. First everything is in a commit, and only the notes have changed until then. After that git
brings the folder back as in every change of branches: it compares each file, and refuses to replace one that is not in the commit. Only
what was staged and then changed again is kept as it lies in the folder, not as it was staged.
"""

import re
import time
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from itertools import count
from pathlib import Path

from newflow import config, gitx, textio
from newflow.brain import notes, store
from newflow.brain.notes import Note
from newflow.errors import NewflowError
from newflow.turn import done, draft, finish, going, runs
from newflow.turn.lock import listed
from newflow.turn.start import TRAILER

NO_HOOKS = ("-c", "core.hooksPath=/dev/null")  # unfinished work passes no check, and a hook of the project could change the folder
GOING = {"MERGE_HEAD": "merge", "CHERRY_PICK_HEAD": "cherry-pick", "REVERT_HEAD": "revert",
         "rebase-merge": "rebase", "rebase-apply": "rebase"}


def pause(root: Path, did: str, left: str, next: str, branch: str | None) -> str:
    """The text for the AI. `branch`: None to stay here, "" for a name that we choose. All that is missing comes in one NewflowError."""
    with closing(done._flow(root)) as flow, runs.alone(root, 20):
        finish.recover(root)
        until = time.time()  # before the look at the folder: a later edit must not count as recorded
        here = gitx.branch(root) or ""
        files, refusal = _changed(root)
        problems = []
        if branch is None or flow.rows("edit", after=flow.settled_at()):
            missing = [option for option, text in (("--did", did), ("--left", left), ("--next", next)) if not text]
            problems += [f"{', '.join(missing)} missing: write for somebody who has not seen this chat"] if missing else []
        if branch is not None:
            problems += _in_the_way(root, here, branch)
            if refusal:
                problems.append(refusal)
            else:
                tree = gitx.work_tree(root)
                problems += going.in_the_way(root, gitx.head(root) or "", tree)
                problems += going.refusal(going.strangers(root, flow, done._last_hook(flow), tree)[0])
            if not (files or refusal or did or left or next):
                problems.append("there is nothing to put aside: no file differs from the last commit")
        if problems:
            raise NewflowError("\n- ".join(["cannot pause yet:", *problems]), "Nothing was changed. Mend all of it.")

        if run := runs.latest(root):
            run.stop("The work was put aside with `newflow pause`.")
        hook = done._last_hook(flow)
        session, ide = (hook.session, hook.ide) if hook else ("", "")
        facts = {"branch": here, "tool": ide, "files": f"unknown, {refusal}" if refusal else listed(files)}
        if branch is None:
            path = store.handoff(root, did=did, left=left, next=next, facts=facts, draft=False)
            note, name = notes.load(path), here
            store.log(root, f"пауза: {note.title} [[{path.stem}]]")
        else:
            note, name = _to_branch(root, branch, (did, left, next), facts)
        flow.add("settled", session=session, ide=ide, by="pause", until=until, ref=note.id)
        if branch is not None:  # the work is recorded now, also when the folder cannot go back
            return _back(root, name, here)
    return (f"Saved as {note.id} in {path.relative_to(root).as_posix()}. Nothing is committed, the changes stay in the folder. "
            "Tell the owner in Russian where the work stopped.")


def _changed(root: Path) -> tuple[list[str], str]:
    """The files that differ from the last commit, or why git cannot tell."""
    try:
        return [diff.path for diff in gitx.diff(root, gitx.head(root) or "", gitx.work_tree(root))], ""
    except NewflowError as error:
        return [], error.message


def _in_the_way(root: Path, here: str, name: str) -> Iterator[str]:
    """Why the work cannot go to a branch now."""
    places = gitx.git(root, "rev-parse", *(part for place in GOING for part in ("--git-path", place))).split("\n")
    going = sorted({what for what, place in zip(GOING.values(), places, strict=True) if (root / place).exists()})
    yield from (f"a {what} is not finished: first `git {what} --continue` or `git {what} --abort`" for what in going)
    if not going and gitx.git(root, "ls-files", "-u"):
        yield "there are open conflicts: resolve them and `git add` the files"
    if not going and not here:
        yield "no branch is checked out that the folder could go back to: first `git switch <branch>`"
    if gitx.head(root) is None:
        yield "there is no commit yet that the folder could go back to"
    elif gitx.read(root, "HEAD", config.FILE) is None:
        yield "the files of NEWFLOW are not committed yet and would leave the folder together with the work: commit them first"
    if name and gitx.try_git(root, "check-ref-format", "--branch", name) != name:
        yield f"{name!r} cannot be the name of a branch"
    elif name and gitx.try_git(root, "show-ref", "--verify", "-q", f"refs/heads/{name}") is not None:
        yield f"there is a branch {name} already: take another name"


def _to_branch(root: Path, name: str, said: tuple[str, str, str], facts: dict[str, str]) -> tuple[Note, str]:
    """All that is in the folder, with the handoff, becomes a commit on a new branch. Only the notes change meanwhile, and not the index."""
    did, left, next = said
    earlier = [note for note in store.open_handoffs(root) if note.branch in ("", facts["branch"])]
    name = name or _free_name(root, left or did or (earlier[0].title if earlier else ""))
    lesson = textio.read_text(draft.path(root)) or ""
    if draft._untouched(lesson):
        lesson = ""
    changing = [draft.path(root), root / "brain" / "log.md", *(note.path for note in earlier if note.path)]
    with _or_as_before(changing) as new:
        for note in earlier:  # what they speak of moves too
            store.mark(note, branch=name)
        if any(said) or lesson or not earlier:
            facts = {**facts, "branch": name, "came from": facts["branch"], **({"lesson draft": lesson} if lesson else {})}
            new.append(store.handoff(root, did=did, left=left or "Unfinished changes, put aside without a description.", next=next,
                                     facts=facts, draft=not any(said)))
            note = notes.load(new[0])
        else:
            note = earlier[0]
        if lesson:  # it belongs to this work: the next one in the folder must not be recorded with it
            draft.drop(root, lesson)
        store.log(root, f"отложено в ветку {name}: {note.title} [[{note.path.stem if note.path else note.id}]]")
        message = f"wip: {note.title}\n\n{TRAILER}: {note.id}\n"
        commit = gitx.git(root, *NO_HOOKS, *_identity(root), "commit-tree", gitx.work_tree(root), "-p", "HEAD", input=message)
        gitx.git(root, *NO_HOOKS, "update-ref", "-m", "newflow pause", f"refs/heads/{name}", commit, "")  # "": only if it is not there
    return note, name


@contextmanager
def _or_as_before(files: Sequence[Path]) -> Iterator[list[Path]]:
    """When something breaks inside, these files get their old text back, and those that were put into the list are deleted."""
    before = {file: textio.read_text(file) for file in files}
    new: list[Path] = []
    try:
        yield new
    except BaseException:
        for file, text in [*before.items(), *((file, None) for file in new)]:
            if text is None:
                file.unlink(missing_ok=True)
            elif textio.read_text(file) != text:
                textio.write_text(file, text)
        raise


def _back(root: Path, name: str, here: str) -> str:
    """The folder holds what the branch holds, so for git this is a mere change from that branch to the old one."""
    steps = (["symbolic-ref", "HEAD", f"refs/heads/{name}"], ["reset", "-q"], ["switch", "-q", here])  # `reset` changes the index only
    try:
        for step in steps:
            gitx._patiently(root, [*NO_HOOKS, *step])
    except NewflowError as error:
        again = ", then ".join(" ".join(["git", *step]) for step in steps)
        raise NewflowError(f"everything is saved on the branch {name}, but the folder is not back at {here}: {error.message}",
                           f"When no other program changes the files: {again}") from error
    files, refusal = _changed(root)
    rest = f"\nStill different there, look at them: {refusal or listed(files)}" if files or refusal else ""
    return (f"The unfinished work is on the branch {name}, with its handoff. The folder is back at the last commit of {here}. "
            f"The way back to the work: `git switch {name}`. Tell the owner in Russian where it is.{rest}")


def _free_name(root: Path, title: str) -> str:
    slug = "-".join(re.findall(r"[a-z0-9]+", title.lower()))[:40].strip("-") or time.strftime("%Y-%m-%d-%H%M")
    taken = gitx.git(root, "for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads/wip/").lower().split("\n")
    names = (f"wip/{slug}{f'-{number}' if number > 1 else ''}" for number in count(1))
    return next(name for name in names if name not in taken)


def _identity(root: Path) -> list[str]:
    """Git refuses to commit where it does not know its user."""
    known = gitx.try_git(root, "config", "--get-regexp", r"^user\.(name|email)$") or ""
    return [part for key, value in (("user.name", "NEWFLOW"), ("user.email", "newflow@localhost")) if key not in known
            for part in ("-c", f"{key}={value}")]
