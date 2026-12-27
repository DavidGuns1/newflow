"""What the IDEs read from us: the files of the installer and the answers of the hooks, as their documentation demands it."""

import json

import pytest

from newflow import cli, ides
from newflow.ides import Event, Piece, Reply

HOOK = {"type": "command", "command": "newflow hook claude", "timeout": 30}


def body(name: str, path: str) -> dict:
    piece = ides.get(name).pieces()[0]
    assert (piece.path, piece.how) == (path, "json")
    assert json.loads(json.dumps(piece.body)) == piece.body
    return piece.body


def test_what_an_event_and_a_piece_need_at_least():
    """The adapter of another IDE may leave the rest out."""
    event = Event("codex", "after", "chat", "/project")
    assert (event.tool, event.paths, event.command, event.query, event.output) == ("", (), "", "", "")
    assert (event.first_stop, event.seconds) == (True, None)
    assert Piece(".codex/hooks.json", "json", {"hooks": {}}) == Piece(".codex/hooks.json", "json", {"hooks": {}}, "", "")


def test_settings_of_claude_code():
    settings = body("claude", ".claude/settings.json")
    assert settings["hooks"] == {
        "SessionStart": [{"hooks": [HOOK]}],
        "PostToolUse": [{"matcher": "Edit|Write|NotebookEdit|Bash|PowerShell|Grep|Glob", "hooks": [HOOK]}],
        "PostToolUseFailure": [{"matcher": "Bash|PowerShell", "hooks": [HOOK]}],
        "Stop": [{"hooks": [HOOK]}],
    }
    assert list(settings) == ["hooks", "permissions", "autoMemoryEnabled"]
    assert list(settings["permissions"]) == ["allow"]


def test_claude_code_may_run_the_commands_of_the_ai_and_no_others():
    allowed = body("claude", ".claude/settings.json")["permissions"]["allow"]
    names = ("find", "show", "map", "start", "recall", "done", "pause", "doctor")
    assert sorted(allowed) == sorted(
        f"{shell}({command} *)" for shell in ("Bash", "PowerShell")
        for command in (*(f"newflow {name}" for name in names), "graphify query", "graphify def", "graphify callers"))
    assert set(names) <= set(cli.AI)
    assert not any(f"newflow {name} " in rule for rule in allowed for name in (*cli.OWNER, *cli.SERVICE, "install"))


def test_hooks_of_cursor():
    hook = {"command": "newflow hook cursor", "timeout": 30}
    settings = body("cursor", ".cursor/hooks.json")
    limit = settings["hooks"]["stop"][0]["loop_limit"]
    assert limit >= 3
    assert settings == {"version": 1, "hooks": {
        "sessionStart": [hook],
        "postToolUse": [{**hook, "matcher": "Shell|Write|Delete|Grep"}],
        "postToolUseFailure": [{**hook, "matcher": "Shell"}],
        "stop": [{**hook, "loop_limit": limit}],
    }}


@pytest.mark.parametrize(("kind", "name"), [("start", "SessionStart"), ("after", "PostToolUse"), ("failed", "PostToolUseFailure")])
def test_answers_to_claude_code(kind, name):
    adapter, event = ides.get("claude"), Event("claude", kind, "chat", ".")
    text = adapter.answer(event, Reply(context='Урок "x"\nline 2 \ud83d'))
    assert json.loads(text) == {"hookSpecificOutput": {"hookEventName": name, "additionalContext": 'Урок "x"\nline 2 \ud83d'}}
    assert text.isascii()  # readable on any console
    assert adapter.answer(event, Reply()) == ""


@pytest.mark.parametrize("kind", ["start", "after", "failed"])
def test_answers_to_cursor(kind):
    adapter, event = ides.get("cursor"), Event("cursor", kind, "chat", ".")
    assert json.loads(adapter.answer(event, Reply(context="Урок"))) == {"additional_context": "Урок"}
    assert adapter.answer(event, Reply()) == ""


@pytest.mark.parametrize(("name", "answer"), [
    ("claude", {"decision": "block", "reason": "run newflow done"}),
    ("cursor", {"followup_message": "run newflow done"}),
])
def test_a_return_at_the_end_of_an_answer(name, answer):
    adapter, event = ides.get(name), Event(name, "stop", "chat", ".")
    assert json.loads(adapter.answer(event, Reply(block="run newflow done"))) == answer
    assert adapter.answer(event, Reply()) == ""


@pytest.mark.parametrize("name", ["claude", "cursor"])
def test_an_ignored_event_gets_no_answer(name):
    assert ides.get(name).answer(Event(name, "ignore", "", ""), Reply(context="hint", block="reason")) == ""


@pytest.mark.parametrize("name", ["claude", "cursor"])
def test_what_the_owner_reads_about_an_ide(name):
    adapter = ides.get(name)
    assert adapter.name == name
    assert adapter.title.isascii()
    assert any("а" <= letter <= "я" for letter in adapter.manual_ru)
    assert bool(adapter.checked) == (name == "claude")  # nobody has run Cursor live
