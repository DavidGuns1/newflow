"""What a new chat has to know: which work is not finished here, and what happened while nobody was looking.

The start hook tells it, and `newflow start` in an IDE without hooks.
"""

import re
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import TYPE_CHECKING

from newflow import __version__, config, paths, textio, tokens
from newflow.flow import Flow
from newflow.turn.lock import fit

if TYPE_CHECKING:
    from newflow.turn.runs import Run, Status

ROOM = 150  # tokens
TRAILER = "Newflow-Pause"  # in the commit of `newflow pause --branch`


def summary(root: Path, flow: Flow, session: str = "") -> str:
    """The most important first. What does not fit is left out, and a part that breaks is recorded and does not take the others with it."""
    from newflow.catalog import updates

    unseen: list[tuple[Run, Status]] = []
    parts: tuple[Callable[[], Iterable[str]], ...] = (
        lambda: _result(root, flow, unseen), lambda: _cut_off(root, flow, session), lambda: _handoffs(root), _errors,
        lambda: _branches(root), lambda: _version(root), lambda: [updates.start_line()])
    lines: list[str] = []
    for part in parts:
        with _recorded():
            for line in part():
                if line and tokens.estimate("\n".join([*lines, line])) <= ROOM:
                    lines.append(line)
    for run, status in unseen:  # last: if we are killed before this, the next chat tells it
        with _recorded():
            run.see(status)
    return "\n".join(lines)


@contextmanager
def _recorded() -> Iterator[None]:
    try:
        yield
    except Exception as error:
        textio.append_error("newflow start", error)


def background(root: Path) -> None:
    """Begin what is due: once a week a look through the notes, once a day the question for newer libraries. Nobody waits for them."""
    from newflow import proc

    python = [sys.executable, "-P"]  # -P: a file of the project named like a module of Python must not be run
    here, everywhere = paths.project_state(root), paths.state()
    if (root / "brain").is_dir() and _older(here / "brain-check.json", 7) and _begin(here / "brain-check.begun"):
        proc.spawn([*python, "-m", "newflow", "brain", "check", "--quiet"], root, here / "brain-check.log")
    if (paths.home() / "library").is_dir() and _begin(everywhere / "updates.begun"):
        proc.spawn([*python, "-c", "from newflow.catalog import updates; updates.check()"], everywhere, everywhere / "updates.log")


def _older(file: Path, days: float) -> bool:
    try:
        age = time.time() - file.stat().st_mtime
    except FileNotFoundError:
        return True
    return not 0 <= age < days * 86400  # from the future: the clock was wrong


def _begin(stamp: Path) -> bool:
    """Not tried since yesterday. The attempt counts, not its success: what breaks must not begin again with every chat."""
    due = _older(stamp, 1)
    if due:
        textio.write_text(stamp, "")
    return due


# --- the parts


def _result(root: Path, flow: Flow, unseen: "list[tuple[Run, Status]]") -> Iterator[str]:
    """How the last checks ended, when no chat has heard it."""
    from newflow.turn import runs

    run = runs.latest(root)
    status = run.status() if run else None
    if not run or not status or status.phase == "running" or status.seen:
        return
    from newflow.turn import done, finish

    if (run.folder / finish.JOURNAL).exists():  # it was killed while it wrote its record: that is completed now, or taken back
        with suppress(runs.Busy), runs.alone(root, 1):
            finish.recover(root)
        status = run.status()
    if status.killed and run.request().until <= flow.settled_at():  # that work was recorded in another way
        return
    unseen.append((run, status))
    yield fit(f"The last `newflow done` ended while nobody was waiting: {status.text or done.show(run, status)}", 60)


def _cut_off(root: Path, flow: Flow, session: str) -> Iterator[str]:
    """What another chat has changed without coming to an end: its limit was used up, the IDE was closed. Or it is still at work."""
    rows = [row for row in flow.rows("edit", after=flow.settled_at()) if row.session != session]
    if not rows:
        return
    from newflow import gitx

    status = gitx.git(root, "status", "--porcelain", "-z", "--untracked-files=all", "--no-renames", "--ignore-submodules=all").split("\0")
    changed = {entry[3:] for entry in status}
    if left := [name for name in dict.fromkeys(row.data["path"] for row in rows) if name in changed]:
        who = f"{rows[-1].ide or 'no hooks'}, last edit {time.strftime('%d.%m. %H:%M', time.localtime(rows[-1].at))}"
        more = f" and {len(left) - 3} more" if len(left) > 3 else ""
        yield fit(f"Another chat ({who}) has not finished these files: {', '.join(left[:3])}{more}. `git diff` shows them. "
                  "Ask the owner whether to go on with that.", 60)


def _handoffs(root: Path) -> Iterator[str]:
    from newflow import gitx
    from newflow.brain import store

    found = store.open_handoffs(root)
    here = gitx.branch(root) or "" if found else ""
    found = [note for note in found if note.branch in ("", here)]
    for note in found[:2]:
        step = re.search(r"^\*\*Next:\*\* (.*)$", note.body, re.MULTILINE)
        yield fit(f"Unfinished on this branch, says {note.id} in brain/handoffs: {note.title}{f' Next: {step[1]}' if step else ''}", 45)
    if len(found) > 2:
        yield f"{len(found) - 2} older notes there are open too."


def _branches(root: Path) -> Iterator[str]:
    """As `newflow pause --branch` has left them: whoever goes on there makes a new commit."""
    from newflow import gitx

    listed = gitx.try_git(root, "for-each-ref", "--sort=-committerdate", "--no-merged=HEAD",
                          "--format=%(refname:lstrip=2)%00%(contents:trailers)%00", "refs/heads/") or ""
    fields = listed.split("\0")
    names = [name.strip() for name, trailers in zip(fields[::2], fields[1::2], strict=False) if f"{TRAILER}: " in trailers]
    if names:
        more = f" and {len(names) - 3} more" if len(names) > 3 else ""
        yield fit(f"Put aside on branches: {', '.join(names[:3])}{more}. The way there: `git switch <branch>`.", 40)


def _errors() -> Iterator[str]:
    """Those of the hooks, which nobody sees. Each is told once, by whichever chat begins next; `doctor` shows them for a week.

    Their text stays there: the log is one for all projects, and what a foreign one has written into an error must not reach this chat.
    """
    file = paths.state() / "errors.told"
    found, told = textio.recent_errors(7), textio.read_text(file)
    new = found[len(found) - found[::-1].index(told):] if told in found else found
    if new:
        textio.write_text(file, new[-1])
        day, clock, rest = new[-1].split(" ", 2)
        where = re.match(r"((?:(?:hook|newflow) )?[a-z-]{1,20}): ", rest)
        yield (f"NEWFLOW itself had {len(new)} error{'s' * (len(new) > 1)}, the last one in `{where[1] if where else 'another place'}` "
               f"at {clock[:5]} on {day}. `newflow doctor` shows them.")


def _version(root: Path) -> Iterator[str]:
    file = root / config.VERSION
    if paths.is_link(file.parent) or paths.is_link(file):
        return
    there = (textio.read_text(file) or "").strip()
    if there == __version__ or not re.fullmatch(r"\d{1,4}(?:\.\d{1,4}){2}", there):
        return
    from newflow import tools

    if tools.numbers(there) > tools.numbers(__version__):
        yield f"The project has NEWFLOW {there}, this program is the older {__version__}. For the owner: {tools.install_kit(there)}"
    else:
        yield f"The files of NEWFLOW here are of version {there}, this program is {__version__}: `newflow install` renews and commits them."
