"""Takes the place of `newflow` on PATH: keeps every call as a file of its own and answers from a plan, through the adapter of the kit.

plan.json: {"start": {"context": "..."}, "after shell": {...}, "failed shell": {...}, "stop": {"block": "..."}}. An end of an answer that
follows our own return gets no reply. A text instead of a reply is printed as it is; "hang" never answers; "wait" is a number of seconds.
"""

import json
import os
import sys
import time
from dataclasses import asdict
from importlib import import_module
from pathlib import Path

from newflow.ides import Reply
from newflow.textio import write_json

folder, args = Path(sys.argv[1]), sys.argv[2:]
call = {"args": args, "cwd": str(Path.cwd()), "pid": os.getpid()}
answer, wait = "", 0
if args[:1] == ["hook"]:
    call["payload"] = json.loads(sys.stdin.buffer.read())
    adapter = import_module(f"newflow.ides.{args[1]}").ADAPTER
    event = adapter.parse(call["payload"])
    call["event"] = asdict(event)
    plan = json.loads((folder / "plan.json").read_text(encoding="utf-8"))
    reply = plan.get(f"{event.kind} {event.tool}".strip(), {}) if event.first_stop else {}
    wait = 0 if isinstance(reply, str) else reply.pop("wait", 0)
    answer = reply if isinstance(reply, str) else adapter.answer(event, Reply(**reply))
write_json(folder / "calls" / f"{time.time_ns()}-{os.getpid()}.json", call)
time.sleep(600 if answer == "hang" else wait)
sys.stdout.write(answer)
