"""The lock at the end of an answer: what this chat has changed gets a record before the AI may stop.

It can only ask the AI to go on, at most three times per answer. Then it writes the record itself, as a draft, and lets go. An error or a
slow computer lets go too: the lock in git and CI still stand. Most answers change nothing, so without a sign of a change neither git nor
a large module is started.
"""

import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from newflow import paths, tokens
from newflow.errors import NewflowError
from newflow.flow import Flow
from newflow.ides import Event, Reply

RETURNS = 3  # per answer
ROOM = 80  # tokens
MANY = 100  # files between main and here. To read what changed in them takes 25 ms each: beyond this, documentation counts as code
SECONDS = 7.0  # the IDE gives a hook 30 in all, but at the end of every answer somebody sits and waits
WAIT = ("The checks of `newflow done` are still running. Get their result before you end the answer: repeat `newflow done --wait` until it "
        "gives one.")


@dataclass(frozen=True)
class _Open:
    """What stands between the AI and the end of its answer."""

    text: str
    files: tuple[str, ...] = ()  # without a record
    returns: int = RETURNS
    trouble: NewflowError | None = None


def on_stop(event: Event, flow: Flow) -> Reply:
    said: list[str] = []
    late = threading.Event()

    def judge() -> None:
        try:
            said.append(_answer(event, flow))
        except Exception as error:
            if not late.is_set():  # then the hook has ended and closed the flow
                _record(event, error)

    thread = threading.Thread(target=judge, daemon=True)
    thread.start()
    thread.join(SECONDS)
    if thread.is_alive():
        late.set()
        _record(event, f"the lock at the end of an answer was not ready after {SECONDS:.0f} s and let the AI go")
    return Reply(block=said[0] if said else "")


def _record(event: Event, error: Exception | str) -> None:
    from newflow import textio
    textio.append_error(f"hook {event.ide}", error)


def _answer(event: Event, flow: Flow) -> str:
    now = time.time()  # before the look at the folder: a later edit must not count as recorded
    number, returned = _count(event, flow)
    found = _open(event, flow)
    again = found is not None and returned < found.returns
    if again:
        flow.add("returned", session=event.session, ide=event.ide, answer=number)  # first: without this row it would never end
    elif found and found.files:
        _draft(event, flow, found.files, now)
    if returned and not again:
        flow.add("released", session=event.session, ide=event.ide, answer=number)
    if found and found.trouble:
        _record(event, found.trouble)
    return found.text if found and again else ""


def _count(event: Event, flow: Flow) -> tuple[int, int]:
    """The number of this answer, and how often it was returned already.

    `first_stop` begins a new answer, and so does a stop after we have let the AI go: Cursor counts the returns of the whole chat, so there
    that flag never comes back. As long as nothing at all has happened since our last return, it is still the same answer, whatever the IDE
    says: otherwise a wrong flag would hold the AI for ever.
    """
    rows = flow.rows("returned", session=event.session)
    if not rows:
        return 1, 0
    last, number = rows[-1], int(rows[-1].data["answer"])
    since = [row.kind for row in flow.rows(session=event.session, after=last.at - 1) if row.id > last.id]
    if "released" in since or (event.first_stop and since):
        return number + 1, 0
    return number, sum(row.data["answer"] == number for row in rows)


def _open(event: Event, flow: Flow) -> _Open | None:
    edited = set(flow.edits(event.session))
    starts = [row.at for row in flow.rows("start", session=event.session)]
    since = max(starts[0], flow.settled_at()) if starts else None
    rows = [] if since is None else flow.rows(after=since)
    if any(row.session not in ("", event.session) for row in rows):
        since = None  # with another chat at work nobody can say whose a change is that no hook has written down
    # A command has changed something. The look at the start of a chat is no such sign
    looked = any(row.kind == "dirty" and not any(0 <= row.at - at < 1 for at in starts) for row in rows)
    if not edited and not (looked and since is not None):
        return None

    from newflow.turn import runs

    root = paths.find_root(Path(event.cwd))
    run = runs.latest(root)
    if run and run.status().phase == "running":
        return _Open(WAIT) if edited or run.request().session == event.session else None
    try:
        files = _without_record(root, flow, edited, since)
    except NewflowError as error:  # nobody can say what is changed. The AI may be able to mend that, but is not held for it
        return _Open(_trouble(error.message), returns=1, trouble=error)
    return _Open(_missing(files), tuple(files)) if files else None


def _without_record(root: Path, flow: Flow, edited: set[str], since: float | None) -> list[str]:
    """The files of this chat that need checks and are not as they were on the main branch. `done` decides with the same functions.

    Every call of git is a process, and on Windows some of them take seconds to start: no question without need.
    """
    from newflow import config, gitx
    from newflow.checks import changes, plan
    from newflow.turn import finish

    tree, base = gitx.work_tree(root), gitx.base(root) or ""
    differing = gitx.diff(root, base, tree)
    files = {diff.path for diff in differing if edited & {diff.path, diff.old_path}}
    if since is not None:
        silent = {diff.path for diff in differing if diff.path not in files and _younger(root, flow, diff.path, since)}
        if silent:  # what came with a commit, for example by `git pull`, is young too
            files |= silent & {diff.path for diff in gitx.diff(root, gitx.head(root) or "", tree)}
    if files and len(differing) <= MANY:
        names = {name for diff in differing if diff.path in files for name in (diff.path, diff.old_path) if name}
        found = changes.collect(root, base, tree, config.load(root) or config.Config())
        files = {change.path for change in found
                 if names & {change.path, change.old_path} and not plan.make(root, [change], "fix").nothing}
    if files and finish.checked(root, key := gitx.code_key(root, tree)):
        head = gitx.head(root)
        if head and gitx.code_key(root, head) == key:  # committed by hand, but checked
            return []
    return sorted(files)


def _younger(root: Path, flow: Flow, path: str, since: float) -> bool:
    """No hook has written down whose work this file is: an IDE stops a hook that is too slow. If it is younger, it is this chat's."""
    from newflow.hooks.handlers import of_the_kit

    if of_the_kit(path):
        return False
    try:
        stat = (root / path).lstat()
    except OSError:  # a deleted file has no time, but the look at the start of the chat knows which ones were missing already
        look = next((row for row in reversed(flow.rows("dirty")) if row.at <= since + 1), None)
        return look is None or bool(look.data["files"].get(path) != [0, 0])
    return max(stat.st_mtime, stat.st_ctime) > since


def _draft(event: Event, flow: Flow, files: Sequence[str], now: float) -> None:
    """The record that the AI did not write."""
    from newflow import gitx
    from newflow.brain import notes, store
    from newflow.turn import finish, runs

    root = paths.find_root(Path(event.cwd))
    settled = flow.settled_at()
    try:
        with runs.alone(root, 1):
            finish.recover(root)
            if flow.settled_at() != settled:  # somebody has just recorded it
                return
            path = store.handoff(
                root, did="", left=f"Changed, but neither checked nor recorded: {listed(files[:3])}",
                next="Read `git diff`, then go on with this work or finish it with `newflow done`.", draft=True,
                facts={"branch": gitx.branch(root) or "", "tool": event.ide, "files": listed(files)})
            flow.add("settled", session=event.session, ide=event.ide, by="draft", until=now, ref=notes.ID.findall(path.name)[0])
            store.log(root, f"не закончено: ИИ закончил ответ без записи, сохранён черновик [[{path.stem}]]")
    except runs.Busy:  # another `done` is writing. The next answer is looked at again
        return


# --- what it says


def _missing(files: Sequence[str]) -> str:
    said = ('Changed and not recorded: {}. Finish with `newflow done`, or write down where you stopped: `newflow pause --did "..." '
            '--left "..." --next "..."`.')
    shown: list[str] = []
    text = ""
    for file in files[:5]:
        name = "".join(sign if sign.isprintable() else "?" for sign in file)
        shown.append(name if len(name) <= 40 else f"...{name[-37:]}")  # the end of a path says more
        more = f" and {len(files) - len(shown)} more" if len(files) > len(shown) else ""
        longer = said.format(", ".join(shown) + more)
        if text and tokens.estimate(longer) > ROOM:
            break
        text = longer
    return text


def _trouble(message: str) -> str:
    """`message` comes from git or from the settings. Its first line may only name the command."""
    first, *others = [line for line in message.split("\n") if line.strip()] or [""]
    said = "NEWFLOW cannot see what is changed here, so nothing gets checked: {}. Mend it or tell the owner, then you may end."
    return said.format(fit(others[0] if others and first.endswith(":") else first, ROOM - tokens.estimate(said)))


def fit(text: str, room: int) -> str:
    """One printable line of at most so many tokens. The text may come from a foreign file or program."""
    line = " ".join("".join(sign if sign.isprintable() else " " for sign in text).split())
    while tokens.estimate(line) > room:
        line = f"{line[:len(line) * 9 // 10 - 3]}..."
    return line


def listed(files: Sequence[str]) -> str:
    """For a note."""
    return ", ".join(files[:20]) + (f" and {len(files) - 20} more" if len(files) > 20 else "")
