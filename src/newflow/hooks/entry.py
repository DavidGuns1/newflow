"""`newflow hook <ide>`: the event of an IDE comes in, one JSON object or nothing goes out.

An error that leaves this module is recorded by `cli`, which ends with code 0 all the same. Every action of the AI waits for this process,
so a module is imported only when it is needed.
"""

import json
import sys
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from newflow import ides, paths
from newflow.errors import NewflowError

if TYPE_CHECKING:
    from newflow.flow import Flow

INSTALLED = ".newflow/config.toml"  # config.FILE; that module takes longer to import than a quiet call has
LATE = 25.0  # seconds since the call of the IDE, which cuts a hook off after 30: every adapter says so


def main(ide: str) -> int:
    entered, computed = time.time(), time.process_time()
    adapter = ides.get(ide)
    payload = json.loads(sys.stdin.buffer.read())  # bytes: Python would read them as cp1251 on a Russian Windows
    if not isinstance(payload, dict):
        raise NewflowError("the input of the hook is not a JSON object")
    event = adapter.parse(payload)
    if event.kind == "ignore":
        return 0
    root = paths.find_root(Path(event.cwd))
    if not (root / INSTALLED).is_file():
        return 0

    from newflow.flow import Flow
    from newflow.hooks import asked, handlers

    flow, called, ended = Flow(root), partial(_called, entered, computed), threading.Event()
    threading.Thread(target=_watch, args=(event, flow, called, ended), daemon=True).start()
    try:
        reply = asked.heard(event, root, flow, called)
        answer = adapter.answer(event, handlers.handle(event, root, flow, called) if reply is None else reply)
    finally:
        ended.set()
        flow.close()  # ends a hint that is late, too
    if answer:
        print(answer, flush=True)
    return 0


def _watch(event: ides.Event, flow: "Flow", called: Callable[[], float], ended: threading.Event) -> None:
    """Writes down that this hook is late, because a hook that was cut off cannot do that any more.

    A busy computer may have needed seconds to start us, and the IDE counts them. To ask for that costs 8 ms, so a quick hook never does.
    """
    if ended.wait(LATE / 2) or ended.wait(max(0.0, called() + LATE - time.time())):
        return
    from newflow import textio

    about = f"{event.kind} {event.tool}".strip()
    textio.append_error(f"hook {event.ide}", f"the hook for `{about}` is not ready after {LATE:.0f} s, and soon the IDE cuts it off. "
                        f"How long does `git status` take in {Path(event.cwd).absolute()}?")
    with suppress(NewflowError):  # the hook has ended just now
        if event.tool in ("edit", "shell") and (known := flow.last("dirty")):  # makes the lock at the end of the answer ask git itself
            flow.add("dirty", session=event.session, ide=event.ide, **known.data)


def _called(entered: float, computed: float) -> float:
    """About when the IDE has called us, which is a moment after the end of the command.

    A shell and launchers run before this process. Together they need less time than Python does until our first line. On a busy computer
    that can be seconds, and counted from the start of this process alone, what the command has written would look too old.
    """
    began = _began(entered, computed)
    return began - (entered - began)


def _began(entered: float, computed: float) -> float:
    """When this process was started."""
    if sys.platform == "win32":
        import ctypes

        times = (ctypes.c_uint64 * 4)()
        places = (ctypes.byref(times, offset) for offset in (0, 8, 16, 24))
        if ctypes.windll.kernel32.GetProcessTimes(ctypes.c_void_p(-1), *places):
            return times[0] / 10_000_000 - 11_644_473_600  # Windows counts from the year 1601
    return entered - computed  # until our first line a process hardly does anything else
