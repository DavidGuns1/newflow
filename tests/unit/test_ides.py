"""What Claude Code and Cursor send, as their documentation shows it, and what it means for us."""

import json
import sys
from types import ModuleType

import pytest

from newflow import ides, paths
from newflow.errors import NewflowError
from newflow.ides import Event, Reply

CLAUDE = {"session_id": "abc123", "transcript_path": "/Users/x/.claude/t.jsonl", "cwd": "/Users/x/project", "permission_mode": "default"}
CURSOR = {
    "conversation_id": "chat-1", "generation_id": "g", "model": "m", "model_id": "m", "model_params": [{"id": "effort", "value": "max"}],
    "cursor_version": "1.7.2", "workspace_roots": ["/project"], "user_email": None, "transcript_path": None,
}


def claude(name: str, **fields: object) -> Event:
    return ides.get("claude").parse({**CLAUDE, "hook_event_name": name, **fields})


def cursor(name: str, **fields: object) -> Event:
    return ides.get("cursor").parse({**CURSOR, "hook_event_name": name, **fields})


def test_claude_start():
    event = claude("SessionStart", source="resume", model="claude-opus-5", seconds_since_last_response=5400, context_tokens=182340)
    assert event == Event("claude", "start", "abc123", "/Users/x/project", source="resume")


@pytest.mark.parametrize(("tool", "given", "path"), [
    ("Write", {"file_path": "/path/to/file.txt", "content": "file content"}, "/path/to/file.txt"),
    ("Edit", {"file_path": "C:\\Мой проект\\src\\index.ts", "old_string": "a", "new_string": "b"}, "C:\\Мой проект\\src\\index.ts"),
    ("NotebookEdit", {"notebook_path": "/path/to/a.ipynb", "new_source": "x"}, "/path/to/a.ipynb"),
])
def test_claude_edit(tool, given, path):
    event = claude("PostToolUse", tool_name=tool, tool_input=given, tool_response={"filePath": path, "type": "create"}, duration_ms=12)
    assert event == Event("claude", "after", "abc123", "/Users/x/project", tool="edit", paths=(path,), seconds=0.012)


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_claude_command(tool):
    given = {"command": "npm run build", "description": "Build", "timeout": 120000, "run_in_background": False}
    answer = {"stdout": "ok", "stderr": "", "interrupted": False, "isImage": False}
    event = claude("PostToolUse", tool_name=tool, tool_input=given, tool_response=answer)
    assert event == Event("claude", "after", "abc123", "/Users/x/project", tool="shell", command="npm run build")


def test_claude_failed_command():
    fields = {"tool_name": "Bash", "tool_input": {"command": "npm test", "description": "Run test suite"}, "tool_use_id": "toolu_01ABC123",
              "error": "Exit code 1\nError: Cannot find module 'express'", "duration_ms": 4187}
    event = claude("PostToolUseFailure", **fields, is_interrupt=False)
    assert event == Event("claude", "failed", "abc123", "/Users/x/project", tool="shell", command="npm test",
                          output="Exit code 1\nError: Cannot find module 'express'", seconds=4.187)
    assert claude("PostToolUseFailure", **fields, is_interrupt=True).output == ""  # the owner stopped it, that is no error of the project


@pytest.mark.parametrize(("tool", "given"), [
    ("Grep", {"pattern": "TODO.*fix", "path": "/path/to/dir", "-i": True}),
    ("Glob", {"pattern": "**/*.ts", "path": "/path/to/dir"}),
])
def test_claude_search(tool, given):
    event = claude("PostToolUse", tool_name=tool, tool_input=given, tool_response={"filenames": []}, duration_ms=5)
    assert (event.kind, event.tool, event.query, event.paths) == ("after", "search", given["pattern"], ())


def test_claude_message_of_the_owner():
    assert claude("UserPromptSubmit", prompt="Новый FLOW") == Event("claude", "prompt", "abc123", "/Users/x/project", prompt="Новый FLOW")


@pytest.mark.parametrize(("tool", "given", "wanted"), [
    ("Bash", {"command": "pytest", "timeout": 600_000}, {"tool": "shell", "limit": 600.0}),
    ("PowerShell", {"command": "pytest"}, {"tool": "shell", "limit": None}),
    ("Bash", {"command": "pytest", "timeout": 600_000, "run_in_background": True}, {"tool": "shell", "limit": 0.0}),
    ("REPL", {"code": "await Bash({command: 'x'})"}, {"tool": "code", "limit": None}),
    ("REPL", {"code": "await Bash({command: 'x'})", "timeout": 600_000}, {"tool": "code", "limit": 600.0})])
def test_claude_before_a_command_of_a_subagent(tool, given, wanted):
    event = claude("PreToolUse", tool_name=tool, tool_input=given, agent_id="a1", agent_type="newflow-specialist")
    assert event == Event("claude", "before", "abc123", "/Users/x/project", agent="a1", **wanted)
    refused = json.loads(ides.get("claude").answer(event, Reply(block="too long")))["hookSpecificOutput"]
    assert refused == {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "too long"}
    assert ides.get("claude").answer(event, Reply()) == ""


@pytest.mark.parametrize(("name", "kind"), [("PostToolUse", "after"), ("PostToolUseFailure", "failed")])
def test_claude_end_of_a_script(name, kind):
    event = claude(name, tool_name="REPL", tool_input={"code": "1"}, agent_id="a1")
    assert (event.kind, event.tool, event.agent) == (kind, "code", "a1")


def test_claude_stop():
    fields = {"last_assistant_message": "Done", "background_tasks": [], "session_crons": []}
    assert claude("Stop", stop_hook_active=False, **fields) == Event("claude", "stop", "abc123", "/Users/x/project")
    assert claude("Stop", stop_hook_active=True, **fields) == Event("claude", "stop", "abc123", "/Users/x/project", first_stop=False)


def test_what_claude_code_sends_besides():
    for name in ("SubagentStop", "SomethingNew"):
        assert claude(name, tool_name="Bash", tool_input={"command": "ls"}).kind == "ignore"
    assert claude("PostToolUse", tool_name="mcp__memory__write", tool_input={"file_path": "/x"}).tool == "other"


def test_cursor_calling_the_command_of_claude_code_is_ignored():
    """Cursor also runs the hooks of `.claude/settings.json`, with its own payload."""
    fields = {"tool_name": "Write", "tool_input": {"file_path": "/project/a.py"}}
    for name in ("PostToolUse", "postToolUse", "Stop", "stop", "SessionStart"):
        assert ides.get("claude").parse({**CURSOR, "hook_event_name": name, **fields}).kind == "ignore"


@pytest.mark.parametrize("name", ["claude", "cursor"])
@pytest.mark.parametrize("event", ["PostToolUse", "PostToolUseFailure", "Stop", "postToolUse", "postToolUseFailure", "stop", None, 5])
def test_fields_of_a_wrong_kind_are_no_error(name, event):
    odd = {"hook_event_name": event, "session_id": 1, "cwd": None, "tool_name": ["Bash"], "tool_input": "ls", "duration_ms": "5",
           "duration": None, "tool_output": "no JSON", "error": {}, "loop_count": "x", "status": 1}
    for payload in (odd, {**odd, "tool_name": "Shell", "tool_input": {"command": 7}, "tool_output": "[1]"}, {"hook_event_name": event}):
        assert ides.get(name).parse(payload).session == ""


def test_cursor_start():
    event = cursor("sessionStart", session_id="chat-1", is_background_agent=False, composer_mode="agent")
    assert event == Event("cursor", "start", "chat-1", "")


def shell(output: str, **fields: object) -> dict[str, object]:
    return {"tool_name": "Shell", "tool_input": {"command": "npm test"}, "tool_output": output, "tool_use_id": "abc123", "cwd": "/project",
            "duration": 5432, **fields}


def test_cursor_command():
    event = cursor("postToolUse", **shell('{"exitCode":0,"stdout":"All tests passed"}'))
    assert event == Event("cursor", "after", "chat-1", "/project", tool="shell", command="npm test", seconds=5.432)


def test_cursor_command_that_ended_with_an_error():
    """The tool itself worked, so it may arrive as a success."""
    event = cursor("postToolUse", **shell(json.dumps({"exitCode": 1, "stdout": "1 failed", "stderr": "Error: нет файла"})))
    assert (event.kind, event.output) == ("failed", "1 failed\nError: нет файла")


def test_cursor_failure():
    fields = {"tool_name": "Shell", "tool_input": {"command": "npm test"}, "tool_use_id": "abc123", "cwd": "/project",
              "error_message": "Command timed out after 30s", "duration": 5000}
    event = cursor("postToolUseFailure", **fields, failure_type="timeout", is_interrupt=False)
    assert event == Event("cursor", "failed", "chat-1", "/project", tool="shell", command="npm test", output="Command timed out after 30s",
                          seconds=5.0)
    assert cursor("postToolUseFailure", **fields, failure_type="error", is_interrupt=True).output == ""
    assert cursor("postToolUseFailure", **fields, failure_type="permission_denied").kind == "ignore"  # nothing ran


def test_cursor_edit_and_search():
    fields = {"tool_output": "{}", "cwd": "/project", "duration": 20}
    named = cursor("postToolUse", tool_name="Write", tool_input={"file_path": "/project/a.py", "content": "x"}, **fields)
    assert (named.tool, named.paths) == ("edit", ("/project/a.py",))
    for tool in ("Write", "Delete"):  # the documentation does not say which fields these two have
        unknown = cursor("postToolUse", tool_name=tool, tool_input={"something": "else"}, **fields)
        assert (unknown.kind, unknown.tool, unknown.paths, unknown.seconds) == ("after", "edit", (), 0.02)
    assert cursor("postToolUse", tool_name="Grep", tool_input={"pattern": "load_config"}, **fields).query == "load_config"


def test_cursor_stop():
    assert cursor("stop", status="completed", loop_count=0) == Event("cursor", "stop", "chat-1", "")
    assert cursor("stop", status="completed", loop_count=2).first_stop is False
    for status in ("aborted", "error"):  # an answer to these would start the AI again after the owner has stopped it
        assert cursor("stop", status=status, loop_count=0).kind == "ignore"


def test_every_ide_has_its_adapter():
    adapters = {name: ides.get(name) for name in ides.NAMES}
    assert [adapter.name for adapter in adapters.values()] == list(ides.NAMES)
    assert all(adapter.pieces() for adapter in adapters.values())


def test_an_unknown_ide(sandbox):
    for name in ("vim", "../vim", "", "C:\\vim", "\\\\server\\share\\vim"):
        with pytest.raises(NewflowError, match="unknown IDE") as caught:
            ides.get(name)
        assert "claude, codex, cursor, opencode" in caught.value.hint


def test_an_adapter_of_the_owner(sandbox, monkeypatch):
    file = paths.home() / "adapters" / "vim.toml"
    file.parent.mkdir(parents=True)
    file.write_text("", encoding="utf-8")
    custom = ModuleType("newflow.ides.custom")
    custom.load = lambda path: ("adapter from", path)
    monkeypatch.setitem(sys.modules, "newflow.ides.custom", custom)
    assert ides.get("vim") == ("adapter from", file)
