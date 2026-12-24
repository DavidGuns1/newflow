"""The end of a turn with the real programs: every step comes as the IDE sends it, and the console of the owner is not UTF-8."""

import json
import os
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from newflow import config, paths, textio
from newflow.flow import Flow
from newflow.ides import NAMES

NEWFLOW = Path(sys.executable).with_name("newflow.exe" if os.name == "nt" else "newflow")
FILE = "src/новый файл.py"
LATE = "was not ready"


def event(ide: str, kind: str, root: Path, chat: str = "чат", file: str = FILE, again: bool = False) -> dict[str, Any]:
    """The IDE says that the edit has taken a minute, so on a busy computer, too, everything the test did just now is inside its time."""
    if ide == "opencode":
        more: dict[str, Any] = {"after": {"tool": "write", "input": {"filePath": file}, "seconds": 60}, "stop": {"again": again}}
        return {"event": kind, "session": chat, "cwd": str(root), **more.get(kind, {})}
    path = str(root / file)
    if ide == "cursor":
        name = {"start": "sessionStart", "after": "postToolUse", "stop": "stop"}[kind]
        more = {"start": {"session_id": chat}, "stop": {"status": "completed", "loop_count": int(again)},
                "after": {"tool_name": "Write", "tool_input": {"file_path": path}, "duration": 60_000}}
        return {"conversation_id": chat, "cwd": str(root), "hook_event_name": name, **more[kind]}
    name = {"start": "SessionStart", "after": "PostToolUse", "stop": "Stop"}[kind]
    patch = f"*** Begin Patch\n*** Add File: {file}\n+x = 1\n*** End Patch"
    edit = {"claude": {"tool_name": "Write", "tool_input": {"file_path": path}, "duration_ms": 60_000},
            "codex": {"tool_name": "apply_patch", "tool_input": {"command": patch}, "tool_response": "Exit code: 0"}}[ide]
    more = {"start": {"source": "startup"}, "after": edit, "stop": {"stop_hook_active": again}}
    return {"session_id": chat, "cwd": str(root), "hook_event_name": name, **more[kind]}


def hook(ide: str, payload: dict[str, Any], root: Path) -> Any:
    run = subprocess.run([NEWFLOW, "hook", ide], cwd=root, input=json.dumps(payload, ensure_ascii=False).encode(), capture_output=True,
                         check=True)
    assert run.stderr == b""
    return json.loads(run.stdout) if run.stdout else None


def errors() -> str:
    return textio.read_text(paths.state() / "errors.log") or ""


def stop(ide: str, root: Path, chat: str = "чат", again: bool = False) -> str:
    """What the AI is told instead of the end. When the computer is so busy that the lock runs out of time, it says so: then once more."""
    for _ in range(10):
        late = errors().count(LATE)
        answer = hook(ide, event(ide, "stop", root, chat, again=again), root)
        if errors().count(LATE) == late:
            break
    if answer is None:
        return ""
    if ide in ("claude", "codex"):
        assert answer["decision"] == "block"
        return answer["reason"]
    return answer["followup_message" if ide == "cursor" else "block"]


def newflow(root: Path, *args: str) -> str:
    env = {**os.environ, "PYTHONIOENCODING": "cp866", "PYTHONUTF8": "0"}
    return subprocess.run([NEWFLOW, *args], cwd=root, env=env, capture_output=True, check=True).stdout.decode("utf-8")


@pytest.fixture
def kit(project: Path) -> Path:
    textio.write_text(project / config.FILE, config.dumps(config.Config()))
    textio.write_text(project / ".gitignore", ".newflow/local/\n")
    for args in (["add", "."], ["commit", "-qm", "kit"]):
        subprocess.run(["git", *args], cwd=project, check=True, capture_output=True)
    return project


@pytest.mark.parametrize("ide", NAMES)
def test_no_turn_ends_without_a_record(kit, ide):
    hook(ide, event(ide, "start", kit), kit)
    assert stop(ide, kit) == ""
    textio.write_text(kit / FILE, "x = 1\n")
    hook(ide, event(ide, "after", kit), kit)
    assert FILE in stop(ide, kit)

    assert "handoffs" in newflow(kit, "pause", "--did", "вход", "--left", "выход ещё не работает", "--next", "начать с src/app.py")
    assert stop(ide, kit, again=True) == ""
    assert "выход ещё не работает" in newflow(kit, "start")
    assert [line for line in errors().splitlines() if LATE not in line] == []


def test_two_chats_in_one_folder(kit):
    """Each is asked for its own files, also at the same moment."""
    chats = {"первый": "src/a.py", "второй": "src/b.py"}
    for chat, file in chats.items():
        hook("claude", event("claude", "start", kit, chat), kit)
        textio.write_text(kit / file, f"NAME = {file!r}\n")
        hook("claude", event("claude", "after", kit, chat, file), kit)
    with ThreadPoolExecutor(2) as pool:
        said = dict(zip(chats, pool.map(lambda chat: stop("claude", kit, chat), chats), strict=True))
    assert {chat: [file for file in chats.values() if file in text] for chat, text in said.items()} == {
        chat: [file] for chat, file in chats.items()}


def test_the_look_through_the_notes_begins_with_a_chat(kit):
    (kit / "brain/lessons").mkdir(parents=True)
    hook("claude", event("claude", "start", kit), kit)
    result, end = paths.project_state(kit) / "brain-check.json", time.monotonic() + 100
    while not result.exists() and time.monotonic() < end:
        time.sleep(0.1)
    assert json.loads(result.read_text(encoding="utf-8"))["findings"] == []


@pytest.mark.perf
@pytest.mark.parametrize("name", ["no edit", "one edit"])
def test_the_end_of_an_answer_is_quick(kit, name, capsys):
    times = []
    for number in range(20):
        chat, flow = f"chat {number}", Flow(kit)
        flow.add("start", session=chat, ide="claude", source="startup")
        if name == "one edit":
            textio.write_text(kit / "src/app.py", f"x = {number}\n")
            flow.add("edit", session=chat, ide="claude", path="src/app.py")
        flow.close()
        began = time.perf_counter()
        answer = hook("claude", event("claude", "stop", kit, chat), kit)
        times.append((time.perf_counter() - began) * 1000)
        assert bool(answer) == (name == "one edit")
    with capsys.disabled():
        print(f"\n{name}: median {statistics.median(times):.0f} ms, maximum {max(times):.0f} ms")
    assert statistics.median(times) <= (200 if name == "no edit" else 2000)
