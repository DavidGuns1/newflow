"""Keeps the executed lines of programs that are stopped hard. Python 3.9 or newer imports a file of this name at every start.

Coverage writes when a program ends by itself; Windows gives a stopped one no such moment, and neither does SIGKILL. So a thread writes
down what is new, again and again, into a file of its own. It only reads what coverage has collected: `Coverage.save` called beside the
running program loses lines in every version before 7.18. `newflow_context.py` asks for the last lines, `coverage_lines.py` reads them.

The program does not know about us. It may fork, or close all files that it finds open and use their numbers for its own.
"""

from __future__ import annotations

import _thread
import json
import os
import signal
import sys
import warnings
from importlib.machinery import PathFinder
from importlib.util import module_from_spec
from pathlib import Path
from time import sleep  # this very one, even when the program replaces it later
from typing import Any

FOLDER = Path(__file__).parent  # nothing else lies in it, for it is on the path of every program
HERE = FOLDER.parent
PERIOD = 0.1
held: tuple[int, Path] | None = None  # the open file that says that we live


def begin() -> None:
    let_go()  # after a fork: the file of the parent, who would live as long as we do
    coverage = sys.modules.get("coverage")
    running = coverage and coverage.Coverage.current()
    if running and Path(running.get_option("run:data_file")).parent == HERE:  # and not a measurement of somebody else
        if sys.platform != "win32":
            # What Python 3.12 says about a fork beside a second thread, but this one holds nothing that the new process could wait for.
            warnings.filterwarnings("ignore", r"This process .* is multi-threaded", DeprecationWarning)
        alive = HERE / f"alive-{os.getpid()}"
        hold(alive)
        # Not a `threading.Thread`: a program that waits for all its threads must not see this one.
        _thread.start_new_thread(write_down, (running, HERE / f"lines-{os.getpid()}", alive))


def hold(file: Path) -> None:
    """As long as this program runs, nobody can delete the file (Windows) or lock it (elsewhere): so the one who asks knows that we live."""
    global held
    try:
        if sys.platform == "win32":
            held = os.open(file, os.O_CREAT | os.O_WRONLY), file
        else:
            import fcntl
            draft = file.with_name(f"new-{os.getpid()}")  # it gets its name when it is locked, or we could be taken for dead
            held = os.open(draft, os.O_CREAT | os.O_WRONLY, 0o600), file
            fcntl.flock(held[0], fcntl.LOCK_EX | fcntl.LOCK_NB)
            draft.rename(file)
    except OSError:  # no more files, or a disk without locks: then nobody asks us, and the last tenth of a second may be missing
        let_go()


def let_go() -> None:
    global held
    if held:
        number, file = held
        held = None
        try:
            if os.path.samestat(os.fstat(number), file.stat()):  # else it belongs to the program now
                os.close(number)
        except OSError:
            pass


def write_down(coverage: Any, file: Path, alive: Path) -> None:
    if sys.platform != "win32":
        signal.pthread_sigmask(signal.SIG_BLOCK, signal.valid_signals())  # they are meant for the threads of the program
    known: dict[str, set[int]] = {}
    answered = b""
    try:
        while True:
            sleep(PERIOD)
            asked = question()  # before the look at the lines, so the answer covers everything up to the question
            now = {name: lines - known.get(name, set()) for name, lines in coverage._collector.data.copy().items()}
            new = {name: list(lines) for name, lines in now.items() if lines}
            if new and not add(file, [coverage.get_option("run:context"), new]):
                continue
            for name, lines in new.items():
                known.setdefault(name, set()).update(lines)
            if asked != answered and answer(alive, asked):
                answered = asked
    except Exception as error:  # a coverage that works differently: the reader of the file says so
        add(file, f"{type(error).__name__}: {error}")
    finally:
        let_go()


def question() -> bytes:
    try:
        return (HERE / "ask").read_bytes()
    except OSError:  # nobody has asked yet
        return b""


def answer(file: Path, asked: bytes) -> bool:
    """By the name of the file: its number may belong to the program now."""
    try:
        with file.open("r+b", buffering=0) as out:
            out.write(asked)
    except OSError:
        return False
    return True


def add(file: Path, what: object) -> bool:
    """One line in one piece. False: another program holds the file at the moment, the next round tries again."""
    try:
        with file.open("ab", buffering=0) as out:
            out.write(json.dumps(what).encode() + b"\n")
    except OSError:
        return False
    return True


def load_hidden() -> None:
    """The file of this name that Python would have taken without ours: of the project, or of the system."""
    after = [Path(place) for place in sys.path].index(FOLDER) + 1
    spec = PathFinder.find_spec(__name__, sys.path[after:])
    if spec and spec.loader:
        module = module_from_spec(spec)
        sys.modules[__name__] = module
        spec.loader.exec_module(module)


begin()
if sys.platform != "win32":
    os.register_at_fork(after_in_child=begin)  # a thread does not survive a fork
load_hidden()
