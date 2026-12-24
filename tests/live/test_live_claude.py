"""The real Claude Code against the fake model: which hooks fire, with what, and what its model hears of our answers.

uv run pytest tests/live -m live. Another version: change VERSION, delete the old sample, run, look at the difference of the sample.
"""

import json
import os

import pytest

from live.conftest import PAUSE, a_day, compare, finished, let_go, put, recorded, requests
from live.fake_model import running
from newflow import proc
from newflow.ides.claude import ADAPTER

VERSION = "2.1.357"
REPLIES = {"start": {"context": "TOLD-AT-START"}, "after shell": {"context": "TOLD-AFTER-SHELL"},
           "failed shell": {"context": "TOLD-AFTER-FAILURE"}, "after edit": {"context": "TOLD-AFTER-EDIT"},
           "after search": {"context": "TOLD-AFTER-SEARCH"}, "stop": {"block": "GO-ON"}}
pytestmark = pytest.mark.live


def call(tool, **given):
    return [{"tool": tool, "input": given}]


@pytest.fixture
def claude(npm, sandbox, project, tmp_path, monkeypatch):
    put(project, ADAPTER)
    for name in ("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "DISABLE_AUTOUPDATER"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "test")
    trusted = {project.as_posix(): {"hasTrustDialogAccepted": True}}
    (sandbox / ".claude" / ".claude.json").write_text(json.dumps({"projects": trusted}), encoding="utf-8")

    def run(script, *flags, seconds=110):
        record = tmp_path / "record.jsonl"
        with running(script, record) as server:
            monkeypatch.setenv("ANTHROPIC_BASE_URL", server.url)
            result = proc.run([str(npm(f"@anthropic-ai/claude-code@{VERSION}") / ".bin" / "claude"), "-p", "Fix the sum", *flags,
                               "--output-format", "json"], project, timeout=seconds)
        assert result.code == 0, result.out
        return [row for row in requests(record) if row["kind"] != "side"]

    return run


def heard(asked, *texts):
    """The number of the request in which each text reached the model first."""
    bodies = [json.dumps(row["body"], ensure_ascii=False) for row in asked]
    return [next((number for number, body in enumerate(bodies) if text in body), None) for text in texts]


def test_hooks_fire_and_their_answers_arrive(claude, standin, sandbox, project):
    """Only the program for Windows has a tool for the search. On Linux and macOS its model uses `grep` in the shell."""
    kind, tool, given = ("search", "Grep", {"pattern": "def add"}) if os.name == "nt" else (
        "shell", "Bash", {"command": "grep -rn 'def add' src", "description": "look"})
    standin.plan(REPLIES)
    app = str(project / "src" / "app.py")
    asked = claude([call("Bash", command="echo привет", description="greet"),
                    call("Bash", command="git no-such-command", description="fail"),
                    call("Read", file_path=app),
                    call("Edit", file_path=app, old_string="a + b", new_string="b + a"),
                    call("Write", file_path=str(project / "src" / "новый файл.py"), content="n = 1\n"),
                    call("Edit", file_path=app, old_string="not there", new_string="x"),
                    call(tool, **given),
                    [{"text": "Done."}], [{"text": "Really done."}]], "--permission-mode", "bypassPermissions")
    assert ("Grep" in {offered["name"] for offered in asked[0]["body"]["tools"]}) == (tool == "Grep")
    calls = standin.calls()
    events = [row["event"] for row in calls]
    assert [(event["kind"], event["tool"], event["first_stop"]) for event in events] == [
        ("start", "", True), ("after", "shell", True), ("failed", "shell", True), ("after", "edit", True), ("after", "edit", True),
        ("after", kind, True), ("stop", "", True), ("stop", "", False)], "an edit that does not fit calls no hook"
    assert events[1]["command"] == "echo привет" and events[1]["seconds"] > 0
    assert "no-such-command" in events[2]["output"]
    assert [event["paths"] for event in events[3:5]] == [[app], [str(project / "src" / "новый файл.py")]]
    assert "def add" in events[5]["query" if kind == "search" else "command"]
    assert {event["cwd"] for event in events} == {str(project)} and len({event["session"] for event in events}) == 1
    assert [row["kind"] for row in asked] == ["main"] * 9, "the return at the end made the model go on, once"
    assert heard(asked, "TOLD-AT-START", "TOLD-AFTER-SHELL", "TOLD-AFTER-FAILURE", "TOLD-AFTER-EDIT", "GO-ON") == [0, 1, 2, 4, 8]
    assert heard(asked, "TOLD-AFTER-SEARCH") == [7 if kind == "search" else None]
    compare(f"claude-{VERSION}.json", [{"payload": row["payload"]} for row in calls], project, sandbox)


def edit(project):
    app = str(project / "src" / "app.py")
    return [call("Read", file_path=app), call("Edit", file_path=app, old_string="a + b", new_string="b + a")]


def test_with_the_real_newflow_no_answer_ends_without_a_record(kit, claude):
    asked = claude([*edit(kit), [{"text": "Done."}], call("Bash", command=PAUSE, description="stop here"), [{"text": "Really done."}]],
                   "--permission-mode", "acceptEdits")
    recorded(asked[1:], kit)


def test_with_the_real_newflow_an_answer_ends_after_three_returns(kit, claude):
    asked = claude([*edit(kit), *[[{"text": "Done."}]] * 5], "--permission-mode", "acceptEdits")
    let_go(asked[1:], kit)


def test_with_the_real_newflow_an_answer_ends_after_all_tests(claude, shop):
    script = a_day(lambda path: call("Read", file_path=str(shop / path))[0],
                   lambda path, old, new: call("Edit", file_path=str(shop / path), old_string=old, new_string=new)[0],
                   lambda command: call("Bash", command=command, description="x")[0])
    finished(claude(script, "--permission-mode", "acceptEdits", seconds=900), shop)


def test_only_the_commands_of_the_ai_run_without_a_question(claude, standin):
    """Nobody can answer a question here, so a command that needs one is refused."""
    commands = ["newflow recall price", "newflow done --wait", "newflow doctor", "newflow approve", "newflow uninstall",
                "newflow promote L-1", "newflow update --accept x"]
    claude([*(call("Bash", command=command, description="x") for command in commands), [{"text": "Done."}]])
    assert [row["args"] for row in standin.calls() if row["args"][0] != "hook"] == [command.split()[1:] for command in commands[:3]]
