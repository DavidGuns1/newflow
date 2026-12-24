"""What our plugin sends from OpenCode and what it understands. tests/live recorded `samples/opencode-*.json` in the real programs."""

import json
from importlib.resources import files
from pathlib import Path

import pytest

from newflow.ides import Event, Reply
from newflow.ides.opencode import ADAPTER

SAMPLES = Path(__file__).parent / "samples"
AFTER = {"event": "after", "session": "ses_1", "cwd": "/project", "tool": "edit", "input": {"filePath": "src/app.py"}, "output": "ok"}
STOP = {"event": "stop", "session": "ses_1", "cwd": "/project", "again": False}


@pytest.mark.parametrize(("version", "failed_edit"), [("1.19.6", []), ("2.6.7", [("failed", "edit", ())])])
def test_a_recorded_chat(version, failed_edit):
    payloads = [row["payload"] for row in json.loads((SAMPLES / f"opencode-{version}.json").read_text(encoding="utf-8"))]
    events = [ADAPTER.parse(payload) for payload in payloads]
    cwd = payloads[0]["cwd"]

    def edited(name):
        return (str(Path(cwd, cwd + "\\src\\" + name)),)

    assert [(event.kind, event.tool, event.paths) for event in events] == [
        ("start", "", ()), ("after", "shell", ()), ("failed", "shell", ()), ("after", "edit", edited("новый файл.py")),
        ("after", "edit", edited("app.py")), *failed_edit, ("after", "search", ()), ("stop", "", ()), ("stop", "", ())]
    assert [event.first_stop for event in events if event.kind == "stop"] == [True, False]
    assert {(event.ide, event.session, event.cwd) for event in events} == {("opencode", payloads[0]["session"], cwd)}
    assert [event.command for event in events if event.tool == "shell"] == ["echo 1", "git no-such-command"]
    assert "no-such-command" in events[2].output and events[2].seconds > 0
    assert [event.query for event in events if event.tool == "search"] == ["def add"]


@pytest.mark.parametrize(("given", "paths"), [
    ({"filePath": "src/app.py"}, ["src/app.py"]), ({"path": "src/app.py"}, ["src/app.py"]),
    ({"patchText": "*** Begin Patch\n*** Add File: a.py\n+1\n*** Update File: b.py\n*** Move to: c.py\n@@\n-1\n+2\n"
                   "*** Delete File: d.py\n*** End Patch"}, ["a.py", "b.py", "c.py", "d.py"])])
def test_the_paths_of_an_edit_are_absolute(given, paths):
    event = ADAPTER.parse({**AFTER, "input": given})
    assert (event.kind, event.tool, event.paths) == ("after", "edit", tuple(str(Path("/project", path)) for path in paths))


@pytest.mark.parametrize(("facts", "kind"), [
    ({}, "after"), ({"exit": 0}, "after"), ({"exit": None, "failed": False}, "after"),
    ({"exit": 2}, "failed"), ({"failed": True}, "failed")])
def test_a_failure_is_an_error_or_an_exit_code(facts, kind):
    event = ADAPTER.parse({**AFTER, "tool": "bash", "input": {"command": "pytest"}, "output": "boom", "seconds": 1.5, **facts})
    assert event == Event("opencode", kind, "ses_1", "/project", "shell", command="pytest", output="boom", seconds=1.5)


def test_a_failed_edit_changed_nothing():
    assert ADAPTER.parse({**AFTER, "failed": True, "output": "not found"}).paths == ()


@pytest.mark.parametrize("payload", [{}, {"event": "later"}, {"event": None}, {**STOP, "event": "ignore"}])
def test_an_event_of_a_newer_plugin_is_ignored(payload):
    assert ADAPTER.parse(payload).kind == "ignore"


@pytest.mark.parametrize("missing", ["session", "cwd", "tool", "input"])
def test_a_payload_without_a_field_is_an_error_and_no_guess(missing):
    with pytest.raises(KeyError, match=missing):
        ADAPTER.parse({key: value for key, value in AFTER.items() if key != missing})


def test_the_answers():
    event = ADAPTER.parse(STOP)
    assert ADAPTER.answer(event, Reply()) == ""
    assert json.loads(ADAPTER.answer(event, Reply(block='Проверь "это"\n'))) == {"context": "", "block": 'Проверь "это"\n'}
    assert json.loads(ADAPTER.answer(ADAPTER.parse(AFTER), Reply(context="hint"))) == {"context": "hint", "block": ""}


def test_the_plugin():
    piece = ADAPTER.pieces()[0]
    assert (piece.path, piece.how) == (".opencode/plugins/newflow.js", "own")
    assert piece.body == files("newflow").joinpath("data/opencode.js").read_text(encoding="utf-8")
