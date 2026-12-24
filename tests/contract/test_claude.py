"""What Claude Code sends. `samples/claude-*.json` was recorded from the real program by tests/live."""

import json
from pathlib import Path

from newflow.ides.claude import ADAPTER

RECORDED = json.loads((Path(__file__).parent / "samples" / "claude-2.1.357.json").read_text(encoding="utf-8"))


def test_a_recorded_chat():
    events = [ADAPTER.parse(row["payload"]) for row in RECORDED]
    assert [(event.kind, event.tool, event.first_stop) for event in events] == [
        ("start", "", True), ("after", "shell", True), ("failed", "shell", True), ("after", "edit", True), ("after", "edit", True),
        ("after", "search", True), ("stop", "", True), ("stop", "", False)]
    assert {(event.ide, event.session, event.cwd) for event in events} == {
        ("claude", "00000000-0000-0000-0000-000000000001", "C:\\Мой проект")}
    assert events[0].source == "startup"
    assert events[1].command == "echo привет" and events[1].seconds > 0
    assert events[2].output.startswith("Exit code 1\ngit: 'no-such-command' is not a git command")
    assert [event.paths for event in events[3:5]] == [("C:\\Мой проект\\src\\app.py",), ("C:\\Мой проект\\src\\новый файл.py",)]
    assert events[5].query == "def add"
