"""What a hook does with an event: it writes down the facts, then it looks for hints.

The lock at the end of an answer relies on the facts, so they are never dropped. A hint that is not ready in time is.
"""

import os
import re
import threading
import time
from collections.abc import Callable
from itertools import islice, pairwise
from pathlib import Path
from typing import Any

from newflow import paths
from newflow.errors import NewflowError
from newflow.flow import Flow
from newflow.ides import Event, Reply

HINT_SECONDS = 2.0  # since the call of the IDE, which is waiting for us
SLACK = 2.0  # commits know whole seconds, some file systems two
CODE = (
    ".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".vue", ".svelte", ".astro", ".html", ".css", ".scss",
    ".go", ".rs", ".java", ".kt", ".kts", ".scala", ".swift", ".dart", ".c", ".h", ".cc", ".cpp", ".hpp", ".m", ".mm", ".cs", ".fs",
    ".rb", ".php", ".pl", ".lua", ".r", ".jl", ".ex", ".exs", ".erl", ".hs", ".clj", ".sh", ".bash", ".ps1", ".bat", ".cmd", ".sql")
REMINDER = ("Nobody has asked the past lessons since the last `newflow done`, which does not accept changed code without that: "
            'newflow recall "<owner\'s words + symptom and likely cause in English>"')
MAP_TOKENS = 500
AXES = ".newflow/axes.md"  # questions of the project beside those of the kit
# The provider keeps what a subagent has read for five minutes after its last word, and one that comes back later pays for all of it anew.
# The chat of the owner has an hour
LONGEST, UNSAID = 240.0, 60.0  # seconds; for a command that says nothing about its time


def handle(event: Event, root: Path, flow: Flow, called: Callable[[], float] = time.time) -> Reply:
    """`called` tells when the IDE has called this hook. Finding that out costs 8 ms on Windows, so it happens only when it matters."""
    if event.kind == "start":
        return Reply(context=_start(event, root, flow))
    if event.kind == "stop":
        from newflow.turn import lock
        return lock.on_stop(event, flow)
    if event.kind == "before":
        return Reply(block=_too_long(event, flow))
    if event.tool == "code":
        flow.add("code", session=event.session, ide=event.ide, agent=event.agent, over=True)
        return Reply()

    try:
        named = _failure(event, root, flow)
    finally:  # a fact that cannot be written down does not cost the other one
        edited = _edits(event, root, flow, called)
    hints = (
        lambda: _reminder(event, flow, edited),
        lambda: _axes(event, root, flow, edited),
        lambda: _lesson(event, root, flow, edited, named, called),
        lambda: _code_map(event, root, flow, called),
    )
    return Reply(context="\n\n".join(filter(None, [_guarded(event, hint) for hint in hints])))


def _guarded(event: Event, action: Callable[[], str]) -> str:
    """A part that breaks is recorded and does not take the others with it."""
    try:
        return action()
    except Exception as error:
        from newflow import textio
        textio.append_error(f"hook {event.ide}", error)
        return ""


def _start(event: Event, root: Path, flow: Flow) -> str:
    def look() -> str:
        _remember(event, flow, time.time(), *_look(root))
        return ""

    def repair() -> str:
        from newflow.guard import gitlock
        if gitlock.status(root) and gitlock.is_wanted(root):  # a fresh clone has no git hooks
            gitlock.install(root)
        return ""

    def tell() -> str:
        from newflow.turn import start
        return start.summary(root, flow, event.session)

    def begin() -> str:
        from newflow.turn import start
        start.background(root)
        return ""

    flow.add("start", session=event.session, ide=event.ide, source=event.source)
    return "".join(_guarded(event, part) for part in (look, repair, tell, begin))


def _too_long(event: Event, flow: Flow) -> str:
    """Why a subagent must not wait for this. Only its own file sends these events, see `catalog/subagents.py`."""
    longer = (f"A subagent waits at most {LONGEST / 60:.0f} minutes for one command, and this one may take {(event.limit or 0) / 60:.0f}"
              ". Run a smaller part of it. Whatever really needs longer, a build or a large suite, belongs to the calling agent: name the "
              "exact command in your answer and end there")
    if event.tool == "code":  # a script whose calls come one by one: all of them together are one wait
        if event.limit and event.limit > LONGEST:
            return longer
        flow.add("code", session=event.session, ide=event.ide, agent=event.agent)
        return ""
    if event.tool != "shell" or event.limit == 0:
        return ""
    script = next((row for row in reversed(flow.rows("code", session=event.session)) if row.data["agent"] == event.agent), None)
    waited = 0.0 if script is None or "over" in script.data else max(0.0, time.time() - script.at)
    if waited > 2 * LONGEST:  # its end was not reported: no script of ours goes on for that long, every command in it is refused
        waited = 0.0
    if waited + (event.limit or UNSAID) <= LONGEST:
        return ""
    if event.limit and event.limit > LONGEST:
        return longer
    return (f"This script has been running for {waited:.0f} s, and a subagent waits at most {LONGEST / 60:.0f} minutes at a time. Return "
            "what you have now, and go on with the next call")


# --- facts: edits ---

OWN_FILES = ("--no-renames", "--ignore-submodules=all")  # a repository inside this one is a project of its own


def _edits(event: Event, root: Path, flow: Flow, called: Callable[[], float]) -> dict[str, bool]:
    """Writes down the files that this chat has changed. The value says whether it is the first time."""
    seen = None
    if event.tool == "edit" and event.paths and event.kind == "after":
        now = time.time()
        names = [paths.rel(root, path) for path in event.paths]
        found = {name: now for name in names if name and not of_the_kit(name)}
    elif event.tool == "edit" or (event.tool == "shell" and not _only_reads(event.command)):
        seen = (time.time(), *_look(root))
        found = _written(event, root, flow, called(), *seen[1:])
    else:
        return {}
    known = {row.data["path"] for row in flow.rows("edit", session=event.session)}
    for path, at in found.items():
        flow.add("edit", session=event.session, ide=event.ide, at=at, path=path)
    if seen:  # last: if we are killed before this, the next hook finds the same files again
        _remember(event, flow, *seen)
    return {path: path not in known for path in found}


def of_the_kit(path: str) -> bool:
    """In brain/ only what the checks take for a note: a project may have a package of this name."""
    if path.startswith("brain/"):
        from newflow import gitx  # late, because other edits do not need it
        return gitx.is_note(path)
    return path.startswith((".newflow/", "graphify-out/"))


def _look(root: Path) -> tuple[str, dict[str, os.stat_result | None]]:
    """HEAD, and every file that differs from it; None: the file is gone. One call of git for both, because a process costs 35 ms."""
    from newflow import gitx

    head, files = "", {}
    fields = {"1": 8, "u": 10, "?": 1}  # how many of them stand before the path
    for entry in gitx.git(root, "status", "--porcelain=v2", "--branch", "-z", "--untracked-files=all", *OWN_FILES).split("\0"):
        if entry.startswith("# branch.oid "):
            head = entry.split(" ")[2].removeprefix("(initial)")
        elif entry[:1] in fields:
            path = entry.split(" ", fields[entry[0]])[-1]
            if not of_the_kit(path) and not path.endswith("/"):  # a folder here is a repository of its own
                files[path] = _stat(root / path)
    return head, files


def _stat(file: Path) -> os.stat_result | None:
    try:
        return file.lstat()
    except OSError:
        return None


def _state(stat: os.stat_result | None) -> list[int]:
    return [stat.st_mtime_ns, stat.st_size] if stat else [0, 0]


def _remember(event: Event, flow: Flow, at: float, head: str, files: dict[str, os.stat_result | None]) -> None:
    """A row carries the whole list, so there is a new one only when the list has changed."""
    now = {"files": {path: _state(stat) for path, stat in files.items()}, "head": head}
    last = flow.last("dirty")
    if last is None or last.data != now:
        flow.add("dirty", session=event.session, ide=event.ide, at=at, **now)


def _written(event: Event, root: Path, flow: Flow, called: float, head: str, files: dict[str, os.stat_result | None]) -> dict[str, float]:
    """Files that were written, removed or committed while the command ran, and when.

    What the owner has saved before the command is older. What came with `git pull` does not differ from HEAD, and a server has its commits.
    What another chat has written down first stays with it. A file that was moved or unpacked keeps its old time, so `st_ctime` counts too.
    """
    since = called - event.seconds if event.seconds is not None else _last_sign(event, flow, called)
    start = since - SLACK
    before = _before(flow, since)
    taken = {row.data["path"]: row.at for row in flow.rows("edit", after=start) if row.session != event.session}
    found = {}
    for path, stat in files.items():
        if before and before["files"].get(path) == _state(stat):
            continue
        if stat:
            moment = max(stat.st_mtime, stat.st_ctime)
            if moment >= start and moment > taken.get(path, 0.0):
                found[path] = moment
        elif before and path not in taken:
            found[path] = called
    if head and before and before["head"] != head:  # without a known state nobody can say that HEAD has moved
        found |= {path: called for path in _committed(root, start, before["head"]) if path not in taken}
    return found


def _last_sign(event: Event, flow: Flow, called: float) -> float:
    rows = [flow.last(kind, session=event.session) for kind in ("start", "dirty", "edit", "search")]
    return max((row.at for row in rows if row), default=called)


def _before(flow: Flow, moment: float) -> dict[str, Any] | None:
    """The folder as it was when the command began. A younger row comes from another chat and may already contain what our command did."""
    row = flow.last("dirty")
    if row and row.at > moment:
        row = next((row for row in reversed(flow.rows("dirty")) if row.at <= moment), None)
    return row.data if row else None


def _committed(root: Path, since: float, old: str) -> list[str]:
    """Files of the new commits. `newflow done` commits in the background, and what it commits is checked already."""
    from newflow import gitx

    names = gitx.git(
        root, "log", "--ignore-missing", "--no-merges", "--no-show-signature", "--invert-grep", "--grep=^Newflow-Change: ",
        f"--since={int(since)}", "--format=", "--name-only", "-z", *OWN_FILES, "HEAD", *([f"^{old}"] if old else []), "--not", "--remotes")
    return [name for name in names.split("\0") if name and not of_the_kit(name)]


# --- facts: failures ---

ERROR = re.compile(r"error|err!|exception|traceback|fail|fatal|panic|denied|refused|timed? ?out|cannot|can't|could not|unable|not found"
                   r"|no such|undefined|unresolved|ошибк|исключени|не удал|не найден|отказано|невозможно", re.IGNORECASE)
ERROR_LINES, ERROR_BYTES = 300, 2048


def _failure(event: Event, root: Path, flow: Flow) -> list[str]:
    """Writes down what a failed command complained about. Returns the files of the project that it named."""
    if event.kind != "failed" or event.tool != "shell" or not event.output:
        return []
    from newflow.mask import COLOUR, mask

    output = COLOUR.sub("", "\n".join(event.output[-200_000:].splitlines()[-ERROR_LINES:]))
    named = _named(root, event.cwd, output)
    flow.add("failure", session=event.session, ide=event.ide, command=mask(event.command)[:1000], errors=_errors(mask(output)), files=named)
    return named


def _errors(output: str) -> list[str]:
    """The last lines that look like an error, each of them once."""
    lines = dict.fromkeys(line.strip()[:300] for line in reversed(output.splitlines()) if ERROR.search(line[:1000]))
    kept: list[str] = []
    room = ERROR_BYTES
    for line in lines:
        room -= len(line.encode(errors="replace")) + 1
        if room < 0:
            break
        kept.append(line)
    return kept[::-1]


def _named(root: Path, cwd: str, output: str) -> list[str]:
    """Only places inside the project are looked at: a full path in the output of a foreign program may lead to another computer."""
    plain = output.replace("\\", "/")
    for name in {root.as_posix(), Path(os.path.realpath(root)).as_posix()}:
        plain = re.sub(re.escape(name) + "/", " ", plain, flags=re.IGNORECASE)
    places = dict.fromkeys((root, root / (paths.rel(root, cwd) or "."))) if cwd else (root,)
    words = dict.fromkeys(re.findall(r"[\w@+\[\]./-]+", plain))
    names = (re.sub(r"^(?:\.?/)+", "", word).rstrip(".") for word in words if "." in word and len(word) < 300)
    inside = (name for name in names if name and not {"..", "node_modules", "site-packages"} & set(name.split("/")))
    found = {place / name: None for name in islice(inside, 300) for place in places if (place / name).is_file()}
    return [file.relative_to(root).as_posix() for file in islice(found, 20)]


# --- command lines ---

SIGNS = set("|&;<>()")
NOWHERE = re.compile(r"[012&]?>\s*(?:&\s*[12]|/dev/null|\$null)(?![\w/.])")  # redirections that write no file
READS = re.compile(r"""
    (?: cd | pwd | echo | ls | dir | cat | type | head | tail | wc | grep | rg | newflow
      | graphify \ (?: query | path | explain | affected | def | callers )
      | get-childitem | gci | get-content | gc | select-string | sls | select-object | set-location
      | find (?! .* \ -(?: delete | exec | ok | fprint | fls ) )
      | git (?: \ (?-i:-C) \ \S+ | \ --no-pager )* \ (?: status | log | diff | show ) (?! .* \ --output )
    ) (?: \ | $ )
""", re.VERBOSE | re.IGNORECASE)


def _parts(command: str) -> list[tuple[str, list[str]]]:
    """The programs of a command line, each with the sign before it. Empty when the line cannot be read for sure or writes a file."""
    import shlex

    if len(command) > 2000 or re.search(r"[`{]|\$\(|\\[\"']", command):
        return []
    line = shlex.shlex(NOWHERE.sub(" ", command).replace("\n", " ; "), posix=True, punctuation_chars="".join(SIGNS))
    line.whitespace_split, line.commenters = True, ""
    parts: list[tuple[str, list[str]]] = [("", [])]
    try:
        for word in line:
            if not word or set(word) - SIGNS:
                parts[-1][1].append(word)
            elif word in ("|", "|&", "&&", "||", ";"):
                parts.append((word, []))
            else:
                return []
    except ValueError:  # a quote without its partner
        return []
    return [part for part in parts if part[1]]


def _only_reads(command: str) -> bool:
    """In doubt no: then git is asked, and that costs only time."""
    parts = _parts(command)
    return bool(parts) and all(READS.match(" ".join(words)) for _, words in parts)


def _sought(command: str) -> str:
    """What a `grep`, `rg` or `find` looks for. Behind a pipe they only filter the output of another program."""
    for sign, (program, *words) in _parts(command):
        if sign in ("|", "|&"):
            continue
        if program in ("grep", "rg"):
            return next((word for word in words if not word.startswith("-") and _words(word)), "")
        if program == "find":
            return " ".join(value for option, value in pairwise(words) if option in ("-name", "-iname", "-path", "-ipath"))
    return ""


def _words(pattern: str) -> str:
    """Words for the code map. Signs, escapes like `\\b` and endings like `*.py` say nothing to it."""
    words = re.findall(r"[^\W\d]\w{2,}", re.sub(r"\\[A-Za-z]|\*\.\w+", " ", pattern[:1000]))
    return " ".join(islice(dict.fromkeys(words), 10))


# --- hints ---


def _first(event: Event, flow: Flow, kind: str) -> int:
    """The id of a new row, once per chat, else 0. Several hooks may ask at the same moment: each adds a row, the oldest one wins."""
    if flow.last(kind, session=event.session):
        return 0
    mine = flow.add(kind, session=event.session, ide=event.ide)
    return mine if flow.rows(kind, session=event.session)[0].id == mine else 0


def _reminder(event: Event, flow: Flow, edited: dict[str, bool]) -> str:
    if not any(path.lower().endswith(CODE) for path in edited) or flow.rows("recall", after=flow.settled_at()):
        return ""
    return REMINDER if _first(event, flow, "reminded") else ""


def _axes(event: Event, root: Path, flow: Flow, edited: dict[str, bool]) -> str:
    """What to ask of a change, with the first one of a chat. The project may have questions of its own."""
    if not any(path.lower().endswith(CODE) for path in edited) or not _first(event, flow, "axes"):
        return ""
    from newflow import textio

    own = root / AXES
    more = "" if paths.is_link(own.parent) or paths.is_link(own) else textio.read_text(own) or ""
    ours = (Path(__file__).parents[1] / "data" / "axes.md").read_text(encoding="utf-8")
    return "\n".join(filter(None, [ours.strip(), more.strip()]))


def _lesson(event: Event, root: Path, flow: Flow, edited: dict[str, bool], named: list[str], called: Callable[[], float]) -> str:
    failed = event.kind == "failed" and event.tool == "shell" and event.output
    new = [path for path, first in edited.items() if first]
    if not failed and not new:
        return ""

    def look() -> str:
        from newflow.brain import hints

        about_failure = hints.on_failure(root, flow, event.session, event.output, named) if failed else ""
        about_files = (hints.on_edit(root, flow, event.session, path) for path in new)
        return about_failure or next(filter(None, about_files), "")  # one answer keeps the budget for lessons that come by themselves

    return _in_time(look, called() + HINT_SECONDS)


def _in_time(look: Callable[[], str], until: float) -> str:
    """The answer of `look`, or "" when it takes too long. What a late thread does or breaks after that interests nobody."""
    left = until - time.time()
    if left <= 0:
        return ""
    found: list[str | Exception] = []

    def run() -> None:
        try:
            found.append(look())
        except Exception as error:
            found.append(error)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(left)
    answer = found[0] if found else ""
    if isinstance(answer, Exception):
        raise answer
    return answer


def _code_map(event: Event, root: Path, flow: Flow, called: Callable[[], float]) -> str:
    """What the code map says about the first search of a chat. Graphify needs 1 to 3 seconds: a late answer comes with the next call."""
    last = flow.last("search", session=event.session)
    if last:
        asked, until = last.data, 0.0
    else:
        words = _words(event.query or _sought(event.command)) if event.kind == "after" else ""
        if not words or not (root / "graphify-out" / "graph.json").is_file():
            return ""
        number = _first(event, flow, "search")
        asked, until = _ask(event, root, flow, words, number) if number else {}, called() + HINT_SECONDS
    if "pid" not in asked:
        return ""

    from newflow import proc, tokens

    while proc.alive(asked["pid"]):
        if time.time() >= until:
            return ""
        time.sleep(0.05)
    file = paths.project_state(root) / asked["file"]
    try:
        output = file.read_bytes().decode("utf-8", "replace").replace("\r\n", "\n")
        file.unlink()
    except OSError:  # another hook of this chat takes it at this moment
        return ""
    _, mark, answer = output.partition("Graph: ")
    flow.add("search", session=event.session, ide=event.ide, hint=bool(mark))
    if mark:
        head = f'Code map of this project, `graphify query "{asked["words"]}"`. It comes once per chat, with the first search:'
        return tokens.cut(f"{head}\n{mark}{answer.strip()}", MAP_TOKENS)
    if "No matching nodes" in output:
        return ""
    from newflow.mask import end

    raise NewflowError(f"graphify gave no answer: {end(output, 500)}", "Try it by hand: graphify query <word>")


def _ask(event: Event, root: Path, flow: Flow, words: str, number: int) -> dict[str, Any]:
    from newflow import proc

    # `spawn` hands our environment on. Without the first one Graphify rewrites its skill in the home folder of the owner.
    os.environ.update(GRAPHIFY_NO_AUTO_REFRESH="1", PYTHONUTF8="1")
    program = os.environ.get("NEWFLOW_GRAPHIFY") or "graphify"
    file = f"map-{number}.txt"
    pid = proc.spawn([program, "query", words, "--budget", str(MAP_TOKENS)], root, paths.project_state(root) / file)
    asked: dict[str, Any] = {"hint": False, "pid": pid, "file": file, "words": words}
    flow.add("search", session=event.session, ide=event.ide, **asked)
    return asked
