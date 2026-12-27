"""`newflow hook <ide>` as the IDEs call it: a process, bytes in, one JSON object or nothing out, always code 0."""

import json
import os
import re
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from newflow import config, ides, paths
from newflow.flow import Flow
from newflow.hooks import entry

NEWFLOW = Path(sys.executable).with_name("newflow.exe" if os.name == "nt" else "newflow")


def hook(ide: str, payload: bytes | dict, cwd: Path) -> subprocess.CompletedProcess[bytes]:
    data = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode()
    return subprocess.run([NEWFLOW, "hook", ide], cwd=cwd, input=data, capture_output=True, check=False)


def silent(run: subprocess.CompletedProcess[bytes]) -> bool:
    return (run.returncode, run.stdout, run.stderr) == (0, b"", b"")


@pytest.fixture
def installed(project: Path) -> Path:
    (project / ".newflow").mkdir()
    (project / ".newflow" / "config.toml").write_text(config.dumps(config.Config()), encoding="utf-8")
    return project


def claude(root: Path, name: str = "PostToolUse", tool: str = "Edit", session: str = "чат", **given: str) -> dict:
    """The tool has worked for a minute, so on a busy computer, too, everything that the test did just now is inside its time."""
    return {"session_id": session, "cwd": str(root), "hook_event_name": name, "tool_name": tool, "tool_input": given, "duration_ms": 60_000}


def rows(root: Path, kind: str | None = None) -> list:
    flow = Flow(root)
    try:
        return flow.rows(kind)
    finally:
        flow.close()


def errors() -> str:
    log = paths.state() / "errors.log"
    return log.read_text(encoding="utf-8") if log.exists() else ""


def test_the_name_of_the_settings_file():
    assert entry.INSTALLED == config.FILE


def test_when_a_process_began():
    code = "import time; from newflow.hooks import entry; now = time.time(); print(entry._began(now, time.process_time()), now)"
    before = time.time()
    began, now = map(float, subprocess.run([sys.executable, "-P", "-c", code], capture_output=True, check=True).stdout.split())
    assert before - 0.1 <= began <= now


def test_who_starts_slowly_was_called_earlier(monkeypatch):
    monkeypatch.setattr(entry, "_began", lambda entered, computed: 100.0)
    assert entry._called(100.25, 0.0) == 99.75
    assert entry._called(105.0, 0.0) == 95.0


# --- a hook that takes too long ---

SLOW = """
import sys, time
from newflow import cli, gitx
from newflow.hooks import entry
entry.LATE = float(sys.argv[1])
if sys.argv[2:]:
    gitx.git = lambda *args, **more: time.sleep(600)  # as in a folder with hundreds of thousands of files
cli.main(["hook", "claude"])
"""


@pytest.mark.parametrize("ide", ides.NAMES)
def test_a_late_hook_speaks_before_the_ide_cuts_it_off(ide):
    files = json.dumps([piece.body for piece in ides.get(ide).pieces()])
    limits = re.findall(r'(?:\\"timeout\\": |"timeout": |const LIMIT = )(\d+)', files)
    assert {int(limit) - 5 for limit in limits} == {entry.LATE}


def test_a_hook_that_is_cut_off_leaves_a_line_in_the_error_log(installed):
    flow = Flow(installed)
    flow.add("dirty", session="чат", ide="claude", files={"src/app.py": [1, 1]}, head="abc")
    flow.close()
    process = subprocess.Popen([sys.executable, "-P", "-c", SLOW, "1", "slow git"], cwd=installed, stdin=subprocess.PIPE)
    try:
        process.stdin.write(json.dumps(claude(installed, tool="Bash", command="python secret.py")).encode())
        process.stdin.close()
        end = time.monotonic() + 100
        while len(rows(installed, "dirty")) < 2 and time.monotonic() < end:
            time.sleep(0.1)
        assert process.poll() is None, "the hook goes on"
    finally:
        process.kill()
        process.wait()
    [line] = errors().splitlines()
    assert " hook claude: " in line
    assert "after shell" in line
    assert "secret.py" not in line
    before, sign = rows(installed, "dirty")  # the second one makes the lock at the end of the answer ask git
    assert (sign.data, sign.session) == (before.data, "чат")


def test_the_watch_over_a_hook_does_not_hold_it(installed):
    payload = json.dumps(claude(installed, tool="Bash", command="python x.py")).encode()
    assert silent(subprocess.run([sys.executable, "-P", "-c", SLOW, "10000"], cwd=installed, input=payload, capture_output=True,
                                 timeout=100, check=False))
    assert errors() == ""


# --- the life of a chat ---


def test_an_edit_and_a_command(installed):
    file = installed / "src" / "новый файл.py"
    file.write_text("x = 1\n", encoding="utf-8")
    run = hook("claude", claude(installed, file_path=str(file)), installed / "src")
    assert run.returncode == 0
    answer = json.loads(run.stdout)["hookSpecificOutput"]
    assert answer["hookEventName"] == "PostToolUse"
    assert "newflow recall" in answer["additionalContext"]

    (installed / "generated.py").write_text("y = 2\n", encoding="utf-8")
    assert silent(hook("claude", claude(installed, tool="Bash", command="python generate.py"), installed))
    assert errors() == ""
    assert [(row.session, row.ide, row.data["path"]) for row in rows(installed, "edit") if row.data["path"] != "src/новый файл.py"] == [
        ("чат", "claude", "generated.py")]
    assert rows(installed, "edit")[0].data == {"path": "src/новый файл.py"}


def test_the_life_of_a_chat_in_cursor(installed):
    base = {"conversation_id": "chat-1", "cursor_version": "1.7.2", "workspace_roots": [str(installed)]}
    file = installed / "src" / "app.py"
    assert silent(hook("cursor", {**base, "hook_event_name": "sessionStart", "session_id": "chat-1"}, installed))
    file.write_text("x = 1\n", encoding="utf-8")
    write = {**base, "hook_event_name": "postToolUse", "tool_name": "Write", "tool_input": {}, "cwd": str(installed), "duration": 60_000}
    answer = hook("cursor", write, installed).stdout
    assert errors() == ""
    assert "newflow recall" in json.loads(answer)["additional_context"]
    assert silent(hook("cursor", {**base, "hook_event_name": "stop", "status": "aborted", "loop_count": 0}, installed))
    assert [(row.kind, row.session, row.ide) for row in rows(installed)] == [
        (kind, "chat-1", "cursor") for kind in ("start", "dirty", "edit", "dirty", "reminded", "axes")]
    assert errors() == ""


def test_what_cursor_sends_to_the_command_of_claude_code(installed):
    payload = claude(installed, file_path=str(installed / "src" / "app.py")) | {"cursor_version": "1.7.2"}
    assert silent(hook("claude", payload, installed))
    assert rows(installed) == []


def test_a_project_without_the_kit(project):
    assert silent(hook("claude", claude(project, file_path="src/app.py"), project))
    assert silent(hook("cursor", {"hook_event_name": "stop", "status": "completed"}, project.parent))
    assert not paths.state().exists()


@pytest.mark.parametrize("payload", [b"", b"{broken", b"[1]", b"null", '{"cwd": "ё"}'.encode("cp1251")])
def test_a_broken_payload_is_recorded(installed, payload):
    assert silent(hook("claude", payload, installed))
    assert errors().count("hook claude: ") == 1


def test_an_unknown_event_is_nothing_special(installed):
    assert silent(hook("claude", claude(installed, "SomethingNew"), installed))
    assert silent(hook("claude", b"{}", installed))
    assert errors() == ""


def test_an_unknown_ide_does_not_break_anything(installed):
    assert silent(hook("vim", b"{}", installed))
    assert "hook vim: NewflowError: unknown IDE 'vim'" in errors()


def test_calls_at_the_same_time_lose_nothing(installed):
    def call(number: int) -> int:
        return hook("claude", claude(installed, file_path=f"src/{number}.txt"), installed).returncode

    with ThreadPoolExecutor(4) as pool:
        assert set(pool.map(call, range(20))) == {0}
    assert sorted(row.data["path"] for row in rows(installed, "edit")) == sorted(f"src/{number}.txt" for number in range(20))
    assert errors() == ""


@pytest.mark.parametrize("payload", [
    lambda root: claude(root, tool="Bash", command="ls"),
    lambda root: claude(root, file_path="README.md"),
    lambda root: claude(root.parent, file_path="README.md"),
    lambda root: claude(root, "Stop"),
])
def test_a_call_with_nothing_to_say_loads_nothing_heavy(installed, payload):
    code = "import sys; from newflow import cli; cli.main(['hook', 'claude']); print(*sys.modules, file=sys.stderr)"
    unmeasured = {name: value for name, value in os.environ.items() if name != "COVERAGE_PROCESS_CONFIG"}  # coverage is heavy itself
    run = subprocess.run([sys.executable, "-P", "-c", code], cwd=installed, input=json.dumps(payload(installed)).encode(),
                         env=unmeasured, capture_output=True, check=True)
    modules = set(run.stderr.decode().split())
    assert "newflow.ides.claude" in modules
    # pathlib itself brings urllib.parse in
    assert not modules & {"argparse", "tomllib", "urllib.request", "http.client", "ssl", "subprocess", "newflow.gitx", "newflow.config"}


@pytest.mark.perf
@pytest.mark.parametrize("name", ["edit", "quiet command", "other command"])
def test_a_hook_call_is_quick(installed, name, capsys):
    given = {"edit": {"file_path": "src/app.py"}, "quiet command": {"tool": "Bash", "command": "ls -la"},
             "other command": {"tool": "Bash", "command": "npm test"}}[name]
    times = []
    for _ in range(30):
        began = time.perf_counter()
        hook("claude", claude(installed, **given), installed)
        times.append((time.perf_counter() - began) * 1000)
    with capsys.disabled():
        print(f"\n{name}: median {statistics.median(times):.0f} ms, maximum {max(times):.0f} ms")
    assert statistics.median(times) <= 200
