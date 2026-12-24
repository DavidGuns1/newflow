"""The real Codex against the fake model: which hooks fire, with what, and what its model hears of our answers.

uv run pytest tests/live -m live. Another version: change VERSION, delete the old sample, run, look at the difference of the sample.
"""

import json
from pathlib import Path

import pytest

from live.conftest import PAUSE, a_day, compare, finished, let_go, put, recorded, requests
from live.fake_model import running
from newflow import proc, textio
from newflow.ides.codex import ADAPTER

VERSION = "0.180.0"
CONFIG = """\
model = "{model}"
model_provider = "fake"
check_for_update_on_startup = false
[analytics]
enabled = false
[features]
plugins = false
apps = false
[model_providers.fake]
name = "Fake"
base_url = "{url}/v1"
wire_api = "responses"
"""
PATCH = """\
*** Begin Patch
*** Add File: src/новый файл.py
+n = 1
*** Update File: src/app.py
*** Move to: src/sum.py
@@ def add(a, b):
-    return a + b
+    return b + a
*** End Patch"""
WRONG_PATCH = PATCH.replace("return a + b", "not there").replace("новый файл", "другой")
REPLIES = {"start": {"context": "TOLD-AT-START"}, "after shell": {"context": "TOLD-AFTER-SHELL"},
           "failed shell": {"context": "TOLD-AFTER-FAILURE"}, "after edit": {"context": "TOLD-AFTER-EDIT"}, "stop": {"block": "GO-ON"}}
pytestmark = pytest.mark.live


def in_code_mode(tool, given):
    """The current models have one tool `exec` that runs JavaScript, and it calls the others."""
    return {"tool": "exec", "input": f"const r = await tools.{tool}({json.dumps(given)}); text(r.output ?? r);"}


@pytest.fixture
def codex(npm, sandbox, project, tmp_path):
    put(project, ADAPTER)

    def run(script, *flags, model="gpt-6.1-sol", seconds=110):
        record = tmp_path / "record.jsonl"
        with running(script, record) as server:
            textio.write_text(sandbox / ".codex" / "config.toml", CONFIG.format(model=model, url=server.url))
            # Without its sandbox: on Windows that would set up accounts and rules of the system. The commands are our own.
            result = proc.run([str(npm(f"@openai/codex@{VERSION}") / ".bin" / "codex"), "exec", "--trust", *flags, "--json",
                               "--dangerously-bypass-approvals-and-sandbox", "-C", str(project), "Fix the sum"], project, timeout=seconds)
        assert result.code == 0, result.out
        return requests(record)

    return run


def heard(asked, *texts):
    """The number of the request in which each text reached the model first."""
    bodies = [json.dumps(row["body"], ensure_ascii=False) for row in asked]
    return [next((number for number, body in enumerate(bodies) if text in body), None) for text in texts]


def test_hooks_fire_and_their_answers_arrive(codex, standin, sandbox, project):
    standin.plan(REPLIES)
    asked = codex([[{"text": "Look."}, in_code_mode("exec_command", {"cmd": "echo привет"})],
                   [in_code_mode("exec_command", {"cmd": "git no-such-command"})],
                   [in_code_mode("apply_patch", PATCH)], [in_code_mode("apply_patch", WRONG_PATCH)],
                   [{"text": "Done."}], [{"text": "Really done."}]], "--dangerously-bypass-hook-trust")
    calls = standin.calls()

    assert [(event["kind"], event["tool"], event["first_stop"]) for event in (call["event"] for call in calls)] == [
        ("start", "", True), ("after", "shell", True), ("failed", "shell", True), ("after", "edit", True),
        ("stop", "", True), ("stop", "", False)], "a patch that does not fit calls no hook"
    assert calls[1]["event"]["command"] == "echo привет" and calls[1]["event"]["seconds"] > 0
    assert "no-such-command" in calls[2]["event"]["output"]
    assert calls[3]["event"]["paths"] == [str(project / "src" / name) for name in ("новый файл.py", "app.py", "sum.py")]
    assert {call["event"]["cwd"] for call in calls} == {str(project)} and len({call["event"]["session"] for call in calls}) == 1
    assert [row["kind"] for row in asked] == ["main"] * 6, "the return at the end made the model go on, once"
    assert heard(asked, "TOLD-AT-START", "TOLD-AFTER-SHELL", "TOLD-AFTER-FAILURE", "TOLD-AFTER-EDIT", "GO-ON") == [0, 1, 2, 3, 5]

    rows = []
    for payload in (call["payload"] for call in calls):
        row = {"payload": payload}
        if payload.get("tool_name") == "Bash":
            with Path(payload["transcript_path"]).open(encoding="utf-8") as transcript:
                [item] = [json.loads(line)["payload"]["item"] for line in transcript
                          if '"CommandExecution"' in line and payload["tool_use_id"] in line]
            known = ("type", "id", "status", "aggregated_output", "exit_code", "duration")
            row["transcript"] = {"type": "event_msg", "payload": {"type": "item_completed", "item": {key: item[key] for key in known}}}
        rows.append(row)
    compare(f"codex-{VERSION}.json", rows, project, sandbox)


def test_a_model_without_code_mode(codex, standin):
    standin.plan(REPLIES)
    asked = codex([[{"tool": "exec_command", "input": {"cmd": "echo 1"}}],
                   [{"tool": "exec_command", "input": {"cmd": "git no-such-command"}}],
                   [{"text": "Done."}], [{"text": "Really done."}]], "--dangerously-bypass-hook-trust", model="unknown-model")
    assert [call["event"]["kind"] for call in standin.calls()] == ["start", "after", "failed", "stop", "stop"]
    assert heard(asked, "TOLD-AT-START", "TOLD-AFTER-SHELL", "TOLD-AFTER-FAILURE", "GO-ON") == [0, 1, 2, 3]


EDIT = "*** Begin Patch\n*** Update File: src/app.py\n@@\n-    return a + b\n+    return b + a\n*** End Patch"


def test_with_the_real_newflow_no_answer_ends_without_a_record(kit, codex):
    recorded(codex([[in_code_mode("apply_patch", EDIT)], [{"text": "Done."}], [in_code_mode("exec_command", {"cmd": PAUSE})],
                    [{"text": "Really done."}]], "--dangerously-bypass-hook-trust"), kit)


def test_with_the_real_newflow_an_answer_ends_after_three_returns(kit, codex):
    let_go(codex([[in_code_mode("apply_patch", EDIT)], *[[{"text": "Done."}]] * 5], "--dangerously-bypass-hook-trust"), kit)


def test_with_the_real_newflow_an_answer_ends_after_all_tests(codex, shop):
    def patch(path, old, new):
        lines = [*(f"-{line}" for line in old.split("\n")), *(f"+{line}" for line in new.split("\n"))]
        return in_code_mode("apply_patch", "\n".join(["*** Begin Patch", f"*** Update File: {path}", "@@", *lines, "*** End Patch"]))

    def shell(command):  # 10 seconds without the second field, and 30 are the most it gives
        return in_code_mode("exec_command", {"cmd": command, "yield_time_ms": 30_000})

    finished(codex(a_day(lambda path: shell(f"cat {path}"), patch, shell), "--dangerously-bypass-hook-trust", seconds=900), shop)


def test_hooks_the_owner_has_not_trusted_are_skipped(codex, standin):
    codex([[in_code_mode("exec_command", {"cmd": "echo 1"})], [{"text": "Done."}]])
    assert standin.calls() == [], "when this changes, `manual_ru` has to change"


@pytest.mark.parametrize(("command", "decision"), [("done --wait", "allow"), ("recall price", "allow"), ("doctor", "allow"),
                                                   ("approve", None), ("promote L-1", None), ("update --accept", None),
                                                   ("uninstall", None)])
def test_the_rules_let_only_the_commands_of_the_ai_out(npm, project, command, decision):
    put(project, ADAPTER)
    result = proc.run([str(npm(f"@openai/codex@{VERSION}") / ".bin" / "codex"), "execpolicy", "check", "--rules",
                       str(project / ".codex" / "rules" / "newflow.rules"), "--", "newflow", *command.split()], project, timeout=60)
    assert json.loads(result.out.splitlines()[-1]).get("decision") == decision
