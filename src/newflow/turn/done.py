"""`newflow done`: name everything that is missing at once, or have the change checked, recorded and committed in the background."""

import os
import secrets
import time
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path

from newflow import config, gitx, mask, textio
from newflow.checks.report import Request, render
from newflow.errors import NewflowError
from newflow.flow import Flow, Row, covered
from newflow.turn import draft, finish, runs
from newflow.turn.draft import Draft
from newflow.turn.runs import Run, Status

# Seconds for one call, because an IDE cuts off a long command. Codex leaves it in the background after 10 seconds, or after the
# `yield_time_ms` of the call, at most 30 000
WAIT, WAIT_CODEX = 100.0, 25.0
LARGEST = 100 * 1024 * 1024  # bytes; GitHub refuses every push with a larger file in it
AGAIN = "Nothing else is to be done now: repeat `newflow done --wait` until it gives the result."
BEGUN = "The checks are running. No result below? `newflow done --wait` waits for it (in Codex with `yield_time_ms` 30000)."


@dataclass(frozen=True)
class Wishes:
    change: str = ""
    no_lesson: str = ""  # the reason
    message: str = ""
    proof: tuple[str, ...] = ()  # file=test


def done(root: Path, wishes: Wishes) -> tuple[int, str]:
    """Exit code and text for the AI. What is missing comes as a NewflowError."""
    with closing(_flow(root)) as flow:
        end = time.monotonic() + _patience(flow)
        try:
            with runs.alone(root, max(5.0, end - time.monotonic())):
                answer = _begin(root, flow, wishes)
        except runs.Busy:
            return 3, f"Another `newflow done` is at work here. {AGAIN}"
    return (0, answer) if answer else _wait(root, end, asked=True)


def wait(root: Path) -> tuple[int, str]:
    with closing(_flow(root)) as flow:
        end = time.monotonic() + _patience(flow)
    return _wait(root, end, asked=False)


def show(run: Run, status: Status) -> str:
    """The result in words for the AI."""
    try:
        report = run.report()
    except NewflowError:  # of another version of the kit
        report = None
    parts = [render(report) if report else "", status.text]
    if status.killed:
        output = run.folder / "output.txt"
        said = output.read_bytes().decode("utf-8", "replace").strip() if output.exists() else ""
        parts += [f"The checks were interrupted{f' at `{status.step}`' if status.step else ''}: their process is gone. "
                  "`newflow done` starts them again.", *mask.end(said, 4000).splitlines()[-10:]]
    return "\n".join(filter(None, parts))


def _flow(root: Path) -> Flow:
    if config.load(root) is None:
        raise NewflowError(f"NEWFLOW is not installed in {root}", "newflow install")
    return Flow(root)


def _patience(flow: Flow) -> float:
    given = os.environ.get("NEWFLOW_WAIT")
    if given:
        try:
            seconds = float(given)
        except ValueError:
            seconds = -1
        if not 0 <= seconds <= 86400:  # nan as well
            raise NewflowError(f"NEWFLOW_WAIT must be a number of seconds, not {given!r}")
        return seconds
    last = _last_hook(flow)
    return WAIT_CODEX if last and last.ide == "codex" else WAIT


def _last_hook(flow: Flow) -> Row | None:
    """A command does not know its chat, but the newest sign of an IDE tells which one is at work."""
    rows = (flow.last(kind) for kind in ("start", "edit", "dirty", "failure", "search", "reminded", "returned"))
    return max((row for row in rows if row and row.ide), key=lambda row: row.id, default=None)


def _wait(root: Path, end: float, asked: bool) -> tuple[int, str]:
    """`asked`: this call knows that the result belongs to it. Otherwise an old one must not look like news."""
    last, told = "", False
    while run := runs.latest(root):
        status = run.status()
        if status.phase == "running":
            if time.monotonic() >= end:
                return 3, f"The checks are still running{f' (`{status.step}`)' if status.step else ''}. {AGAIN}"
            if not told:
                textio.say(BEGUN)
            asked = told = True
            time.sleep(0.2)
        elif status.seen and not asked:
            last = f". The last one, shown before: {status.text}" if status.text else ""  # maybe to another chat that waited as well
            break
        else:
            text = show(run, status)
            run.see(status)
            return int(status.phase != "passed"), text
    raise NewflowError(f"no checks are running here, and there is no new result{last}", "`newflow done` starts them")


def _begin(root: Path, flow: Flow, wishes: Wishes) -> str:
    """Start the checks, or join those that are there already. A text comes back when nothing is left to do."""
    finish.recover(root)
    _grow(root)
    until = time.time()  # before the look at the folder: a later edit must not count as checked
    tree, base, head = gitx.work_tree(root), gitx.base(root) or "", gitx.head(root) or ""
    key = gitx.code_key(root, tree)
    reasons = list(_in_the_way(root, head, tree))
    lesson, unreadable = None, False
    try:
        lesson = draft.load(root)
    except NewflowError as error:
        unreadable = True
        reasons.append(f"{error.message}. {error.hint}")

    last = runs.latest(root)
    if last and not reasons and _answers(root, last, key, base, lesson, wishes, until):
        return ""
    if not gitx.diff(root, base, tree):
        raise NewflowError(f"there is nothing to check: no file differs from {gitx.main_branch(root)}")
    change = wishes.change or (lesson.change if lesson else "")
    proof = {**(lesson.proof if lesson else {}), **draft.pairs(wishes.proof)}
    plan = finish.needs(root, base, tree, change if change in draft.CHANGES else "fix")
    known = bool(head) and gitx.code_key(root, "HEAD") == key and finish.checked(root, key) is not None
    needed = not (plan.nothing or known)
    recall = _asked_memory(flow)

    if lesson and wishes.no_lesson:
        reasons.append(f"{draft.NAME} is filled in, and --no-lesson says there is no lesson: delete the file, or leave the option out")
    elif lesson:
        reasons += [f"{draft.NAME}: {problem}" for problem in draft.problems(root, replace(lesson, change=change, proof=proof))]
    elif needed:
        if not wishes.no_lesson and not unreadable:
            draft.create(root, flow)
            reasons.append(f'the lesson is missing: fill in {draft.NAME}, or say why there is none with --no-lesson "<why>"')
        if change not in draft.CHANGES and (wishes.no_lesson or unreadable):
            reasons.append(f"--change is missing: {', '.join(draft.CHANGES)}")
        reasons += draft.unpaired(proof)
    if needed and plan.code and not recall:
        reasons.append("nobody has asked the past lessons since the last `newflow done`: "
                       'newflow recall "<owner\'s words + symptom and likely cause in English>"')
    if reasons:
        raise NewflowError("not accepted yet:\n" + "\n".join(f"- {reason}" for reason in reasons),
                           "Mend all of it, then run `newflow done` again.")

    session, ide = (row.session, row.ide) if (row := _last_hook(flow)) else ("", "")
    if not needed and not lesson and not finish.paths_between(root, head, tree):
        flow.add("settled", session=session, ide=ide, by="done", until=until, ref=head)
        return f"Nothing is left to do: {head[:10]} is checked, and the folder has no other change."
    if last:
        last.stop("A newer run has replaced this one.")
    why = wishes.no_lesson or ("" if lesson else "only notes" if known else "nothing in it needs a test")
    run = runs.create(root, Request(
        id=runs.new_id(root), root=str(root), base=base, tree=tree, change=change, proof=proof, until=until, recall=recall,
        draft=lesson.text if lesson else "", no_lesson=why, message=wishes.message, session=session, ide=ide,
        seed=secrets.randbelow(1 << 31)))
    run.start(step="" if needed else "commit")
    return ""


def _grow(root: Path) -> None:
    """The kit may have come into an empty project, or a second language into this one. Nobody would name its analysers and its tests, and
    `static` would pass without them. A new row needs no approval, and it is committed together with the code."""
    from newflow.install import detect  # late: `pause` needs this module too, and none of that

    known, commit = config.load(root), gitx.before_installation(root)
    if known is None or commit is None:
        return
    more, file = detect.later(root, known, commit), root / config.FILE
    text = textio.read_text(file) or ""
    longer = config.extended(text, more)
    if longer == text:
        return
    rows = [f"[[{level}]] {' '.join([row.tool] if isinstance(row, config.Analyser) else [row.runner, *row.paths])}"
            + f" in {row.cwd}" * (row.cwd != ".") for level in config.LISTS for row in getattr(more, level)]
    try:
        setup = config.parse(longer).ci_setup
    except NewflowError:  # `unit = []` and the like cannot go on at the end of the file
        textio.say(f"Missing in {config.FILE}, for what came into the project after the kit, add it by hand: {'; '.join(rows)}")
        return
    textio.write_text(file, longer.replace("\r\n", "\n").replace("\n", "\r\n") if "\r\n" in text else longer)
    news = [*rows, *["[ci] setup"] * (setup != known.ci_setup)]
    textio.say(f"New in {config.FILE}, for what came into the project after the kit: {'; '.join(news)}")
    if missing := [line for line in more.ci_setup if line not in setup]:
        textio.say(f"GitHub has to install it as well, so add this to `[ci] setup` there: {'; '.join(missing)}")


def _answers(root: Path, last: Run, key: str, base: str, lesson: Draft | None, wishes: Wishes, until: float) -> bool:
    """Whether the newest run is about this code and these wishes, so that its result is the answer. One that stopped short goes on."""
    status = last.status()
    try:
        request, report = last.request(), last.report()
        if gitx.code_key(root, request.tree) != key:
            return False
    except NewflowError:  # of another version of the kit, or so old that git has dropped its files
        return False
    if status.phase == "passed":
        return not status.seen
    given = {"change": wishes.change, "no_lesson": wishes.no_lesson, "message": wishes.message}
    if (request.base != base or request.draft != (lesson.text if lesson else "")
            or any(value and value != getattr(request, name) for name, value in given.items())
            or not draft.pairs(wishes.proof).items() <= request.proof.items()):
        return False
    if status.killed or (report and report.ok and status.phase != "running"):  # with a passing report only the commit is missing
        last.start(replace(request, until=until), status.step)
        return True
    return status.phase == "running" or not status.seen


def _in_the_way(root: Path, head: str, tree: str) -> Iterator[str]:
    """Why git could not commit this, or should not."""
    if gitx.branch(root) is None:
        way = "`git switch -c <name>`"
        if gitx.rebasing(root):
            way = "`git rebase --abort`, then merge instead (`git pull --no-rebase`), and `newflow done` commits the merge"
        yield f"no branch is checked out, so a commit would get lost: {way}"
    if conflicts := {entry.partition("\t")[2] for entry in gitx.git(root, "ls-files", "-u", "-z").split("\0") if entry}:
        yield f"conflicts of a merge are open in {', '.join(sorted(conflicts))}: resolve them and `git add` the files"
    if links := gitx.lost_links(root, tree):
        yield (f"{', '.join(links)} is a link in git, and here git would commit the new text as the target of the link, which breaks every "
               'clone. Make it a file: `git rm -q --cached -- <file>`, `git add -- <file>`, `git commit -m "a file instead of a link"`')
    lock, end = root / gitx.git(root, "rev-parse", "--git-path", "index.lock"), time.monotonic() + 3
    while lock.exists() and time.monotonic() < end:
        time.sleep(0.1)
    if lock.exists():
        yield f"{lock} stays there: a git command is at work, or was killed. If none is running, delete the file"
    here, before, changed = gitx.files(root, tree), gitx.files(root, head), finish.paths_between(root, head, tree)
    sizes = gitx.sizes(root, {files[path] for files in (here, before) for path in changed & files.keys()})
    if large := sorted(path for path in changed if sizes.get(before.get(path, ""), 0) <= LARGEST < sizes.get(here.get(path, ""), 0)):
        yield (f"{', '.join(large)}: larger than {LARGEST >> 20} MB. GitHub refuses every push with such a file in its history, "
               "also when a later commit deletes it: name it in .gitignore, or use Git LFS")
    if draft.NAME in here:
        yield (f"{draft.NAME} is not ignored by git, or came with the repository: add .newflow/local/ to .gitignore, "
               f"then `git rm --cached --ignore-unmatch {draft.NAME}`")
    listed = gitx.git(root, "ls-files", "-v", "-z").split("\0")
    unseen = {entry[2:] for entry in listed if entry[:1] == "S" or entry[:1].islower()}
    if hidden := unseen & changed:
        yield (f"git was told not to look at {', '.join(sorted(hidden))}, and that is changed: undo the change, or, when it belongs "
               "into the commit, `git update-index --no-assume-unchanged --no-skip-worktree <file>`")


def _asked_memory(flow: Flow) -> bool:
    """Since the last `done`: a pause in between ends no work."""
    ends = [covered(row) for row in flow.rows("settled") if row.data["by"] == "done"]
    return bool(flow.rows("recall", after=ends[-1] if ends else 0.0))
