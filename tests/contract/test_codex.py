"""What Codex sends and what it understands. `samples/codex-*.json` was recorded from the real program by tests/live."""

import json
from pathlib import Path

import pytest

from newflow.ides import Event, Reply
from newflow.ides.codex import ADAPTER

RECORDED = json.loads((Path(__file__).parent / "samples" / "codex-0.180.0.json").read_text(encoding="utf-8"))
COMMON = {"session_id": "thr_123", "cwd": "/workspace", "model": "gpt-6.1-sol", "transcript_path": None}  # the fields of the documentation


def documented(event, **fields):
    return {**COMMON, "hook_event_name": event, **fields}


def shell(tmp_path, *lines, response="boom\r\n", ident="call_7"):
    """A finished command together with the transcript Codex has written so far."""
    transcript = tmp_path / "rollout.jsonl"
    transcript.write_text("".join(line if isinstance(line, str) else json.dumps(line, ensure_ascii=False) + "\n" for line in lines),
                          encoding="utf-8")
    return documented("PostToolUse", tool_name="Bash", tool_use_id=ident, tool_input={"command": "pytest"}, tool_response=response,
                      transcript_path=str(transcript))


def completed(code, ident="call_7", output="boom"):
    item = {"type": "CommandExecution", "id": ident, "aggregated_output": output, "exit_code": code,
            "duration": {"secs": 2, "nanos": 500_000_000}}
    return {"type": "event_msg", "payload": {"type": "item_completed", "item": item}}


def test_a_recorded_chat(tmp_path):
    events = []
    for row in RECORDED:
        payload = dict(row["payload"])
        transcript = tmp_path / "rollout.jsonl"
        transcript.write_text(json.dumps(row.get("transcript", {}), ensure_ascii=False) + "\n", encoding="utf-8")
        events.append(ADAPTER.parse({**payload, "transcript_path": str(transcript)}))

    assert [(event.kind, event.tool, event.first_stop) for event in events] == [
        ("start", "", True), ("after", "shell", True), ("failed", "shell", True), ("after", "edit", True),
        ("stop", "", True), ("stop", "", False)]
    assert {(event.ide, event.session, event.cwd) for event in events} == {
        ("codex", "00000000-0000-0000-0000-000000000001", "C:\\Мой проект")}
    assert (events[1].command, events[1].output, events[1].seconds) == ("echo привет", "привет\r\n", 0.4654422)
    assert (events[2].output, events[2].seconds) == ("boom\r\n", 0.169024)
    assert events[3].paths == tuple(str(Path("C:\\Мой проект", name)) for name in (
        "src/новый файл.py", "src/app.py", "src/old.py", "src/moved.py", "src/gone.py"))


@pytest.mark.parametrize("source", ["startup", "resume", "clear", "compact", "fork"])
def test_a_start(source):
    assert ADAPTER.parse(documented("SessionStart", source=source)) == Event("codex", "start", "thr_123", "/workspace", source=source)


@pytest.mark.parametrize("event", ["PreToolUse", "SubagentStop", "SubagentStart", "SessionEnd", "Interrupt", "SomethingNew"])
def test_other_events_are_ignored(event):
    assert ADAPTER.parse(documented(event)).kind == "ignore"
    assert ADAPTER.parse({}).kind == "ignore"


def test_a_known_event_without_its_fields_is_an_error():
    with pytest.raises(KeyError, match="session_id"):
        ADAPTER.parse({"hook_event_name": "Stop"})


def test_only_the_headers_of_a_patch_name_files():
    patch = ("*** Begin Patch\r\n*** Update File: a b.py\r\n@@\r\n *** Add File: context.py\r\n-*** Delete File: old.py\r\n"
             "+*** Move to: new.py\u2028*** Add File: line separator.py\r\n*** Add File: /elsewhere/c.py\r\n+x\r\n"
             "*** Update File: a b.py\r\n*** End Patch")
    event = ADAPTER.parse(documented("PostToolUse", tool_name="apply_patch", tool_input={"command": patch}, tool_response="Exit code: 0\n"))
    assert event.paths == (str(Path("/workspace/a b.py")), str(Path("/elsewhere/c.py")))


def test_a_patch_that_was_not_applied_changed_nothing():
    patch = "*** Begin Patch\n*** Update File: a.py\n*** End Patch"
    event = ADAPTER.parse(documented("PostToolUse", tool_name="apply_patch", tool_input={"command": patch},
                                     tool_response="Exit code: 1\nWall time: 0 seconds\nOutput:\nno"))
    assert (event.kind, event.tool, event.paths) == ("failed", "edit", ())


@pytest.mark.parametrize("lines", [
    [completed(1)],
    [completed(0, "call_6"), {"type": "response_item", "payload": {"id": "call_7"}}, completed(1), completed(0, "call_77"), '{"cut'],
    ['{"half of a line\n', completed(1, output="я" * 300_000), completed(0, "call_8", "about call_7")],
])
def test_the_exit_code_comes_from_the_transcript(tmp_path, lines):
    event = ADAPTER.parse(shell(tmp_path, *lines))
    assert (event.kind, event.tool, event.command, event.output, event.seconds) == ("failed", "shell", "pytest", "boom\r\n", 2.5)


def test_only_the_end_of_a_long_transcript_is_read(tmp_path):
    long = [completed(0, f"call_{number}", "я" * 1000) for number in range(100, 3100)]
    assert ADAPTER.parse(shell(tmp_path, *long, completed(1))).kind == "failed"
    assert ADAPTER.parse(shell(tmp_path, completed(1), *long)).kind == "after"


@pytest.mark.parametrize("lines", [[], ["not json CommandExecution call_7\n"], [{"payload": {"item": "CommandExecution call_7"}}],
                                   [completed(None)], ['["CommandExecution", "call_7"]\n']])
def test_a_command_without_a_known_exit_code_did_not_fail(tmp_path, lines):
    event = ADAPTER.parse(shell(tmp_path, *lines))
    assert (event.kind, event.tool, event.output) == ("after", "shell", "boom\r\n")


@pytest.mark.parametrize("transcript", [None, "", "missing.jsonl"])
def test_there_may_be_no_transcript(tmp_path, transcript):
    payload = {**shell(tmp_path), "transcript_path": transcript and str(tmp_path / transcript)}
    assert (ADAPTER.parse(payload).kind, ADAPTER.parse(payload).seconds) == ("after", None)


def test_answers_have_the_documented_shape():
    def answer(kind, reply):
        return ADAPTER.answer(Event("codex", kind, "s", "."), reply)

    assert json.loads(answer("start", Reply(context="Урок 1"))) == {
        "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "Урок 1"}}
    for kind in ("after", "failed"):
        assert json.loads(answer(kind, Reply(context="a\n\"b\""))) == {
            "hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": "a\n\"b\""}}
    assert json.loads(answer("stop", Reply(block="Run `newflow done`."))) == {"decision": "block", "reason": "Run `newflow done`."}
    assert [answer(kind, Reply()) for kind in ("start", "after", "failed", "stop", "ignore")] == [""] * 5
    assert answer("start", Reply(context="Урок 1")).isascii(), "the console of the IDE may have any code page"


def test_the_files_for_the_project():
    hooks, rules, *_ = ADAPTER.pieces()
    assert (hooks.path, hooks.how, rules.path, rules.how) == (".codex/hooks.json", "json", ".codex/rules/newflow.rules", "own")
    # Codex asks the owner for trust again when this changes. Change it only when there is no other way.
    call = {"hooks": [{"type": "command", "command": "newflow hook codex", "timeout": 30}]}
    assert hooks.body == {"hooks": {"SessionStart": [call], "PostToolUse": [{"matcher": "^(Bash|apply_patch)$", **call}], "Stop": [call]}}
    allowed = rules.body.split("prefix_rule(")[1].split("not_match")[0]
    assert '"done"' in allowed and not [name for name in ("approve", "promote", "update", "uninstall") if name in allowed]
    assert "/hooks" in ADAPTER.manual_ru
