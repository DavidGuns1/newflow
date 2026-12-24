"""The real OpenCode, versions 1 and 2, against the fake model. How to run and renew: see test_live_codex.py."""

import json
import re
import shutil
import subprocess
import threading
import time
import urllib.request
from contextlib import contextmanager

import pytest

from live.conftest import PAUSE, a_day, compare, finished, let_go, put, recorded, requests, until
from live.fake_model import running
from newflow import proc, textio
from newflow.brain import store
from newflow.ides.opencode import ADAPTER

V1, V2 = "1.19.6", "2.6.7"
REPLIES = {"start": {"context": "TOLD-AT-START"}, "after shell": {"context": "TOLD-AFTER-SHELL"},
           "failed shell": {"context": "TOLD-AFTER-FAILURE"}, "after edit": {"context": "TOLD-AFTER-EDIT"},
           "after search": {"context": "TOLD-AFTER-SEARCH"}, "stop": {"block": "GO-ON"}}
PATCH = "*** Begin Patch\n*** Update File: src/app.py\n@@\n-    return a + b\n+    return b + a\n*** End Patch"
SECONDS = 300  # its first start in a new home takes more than a minute on a slow Windows computer
pytestmark = pytest.mark.live


def script(project, shell, path):
    app = str(project / "src" / "app.py")
    return [[{"text": "Look."}, {"tool": shell, "input": {"command": "echo 1", "description": "one"}}],
            [{"tool": shell, "input": {"command": "git no-such-command", "description": "fail"}}],
            [{"tool": "write", "input": {path: str(project / "src" / "новый файл.py"), "content": "n = 1\n"}}],
            [{"tool": "read", "input": {path: app}}],
            [{"tool": "edit", "input": {path: app, "oldString": "a + b", "newString": "b + a"}}],
            [{"tool": "edit", "input": {path: app, "oldString": "not there", "newString": "x"}}],
            [{"tool": "grep", "input": {"pattern": "def add"}}],
            [{"text": "Done."}], [{"text": "Really done."}]]


def configure(home, url, model="fake-model"):
    provider = {"npm": "@ai-sdk/openai-compatible", "name": "Fake", "options": {"baseURL": f"{url}/v1", "apiKey": "test"},
                "models": {model: {"name": "Fake", "tool_call": True, "limit": {"context": 200000, "output": 8000}}}}
    textio.write_json(home / ".config" / "opencode" / "opencode.json", {
        "model": f"fake/{model}", "small_model": f"fake/{model}", "autoupdate": False, "share": "disabled", "provider": {"fake": provider}})


@pytest.fixture
def quiet(monkeypatch):
    for name in ("AUTOUPDATE", "MODELS_FETCH", "LSP_DOWNLOAD"):
        monkeypatch.setenv(f"OPENCODE_DISABLE_{name}", "1")


def check(calls, asked, project, failed_edit):
    events = [call["event"] for call in calls]
    edit_failed = [("failed", "edit", True)] if failed_edit else []
    assert [(event["kind"], event["tool"], event["first_stop"]) for event in events] == [
        ("start", "", True), ("after", "shell", True), ("failed", "shell", True), ("after", "edit", True), ("after", "edit", True),
        *edit_failed, ("after", "search", True), ("stop", "", True), ("stop", "", False)]
    assert [event["paths"] for event in events if event["paths"]] == [[str(project / "src" / name)] for name in ("новый файл.py", "app.py")]
    assert "no-such-command" in events[2]["output"] and events[2]["seconds"] > 0
    assert {event["cwd"] for event in events} == {str(project)} and len({event["session"] for event in events}) == 1
    main = [json.dumps(row["body"], ensure_ascii=False) for row in asked if row["kind"] != "side"]
    assert len(main) == 9 and "over" not in {row["kind"] for row in asked}, "the return at the end made the model go on, once"
    first = [next(number for number, body in enumerate(main) if text in body) for text in (
        "TOLD-AT-START", "TOLD-AFTER-SHELL", "TOLD-AFTER-FAILURE", "TOLD-AFTER-EDIT", "TOLD-AFTER-SEARCH", "GO-ON")]
    assert first == [0, 1, 2, 3, 7, 8]
    assert all("TOLD-AT-START" in body for body in main)


def stops(standin):
    return [call["event"]["first_stop"] for call in standin.calls() if call["event"]["kind"] == "stop"]


@contextmanager
def serving(program, project, seconds=SECONDS):
    """A server that stays, as the window has it. `opencode run` with a server of its own closes before a return begins."""
    process = subprocess.Popen([proc.find(str(program), project, {}), "serve", "--port", "0"], cwd=project, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace")
    limit = threading.Timer(seconds, proc.kill_tree, [process.pid])
    limit.start()
    try:
        lines = []
        for line in process.stdout:
            lines.append(line)
            if found := re.search(r"http://[\w.]+:\d+", line):
                break
        else:
            pytest.fail("".join(lines))
        threading.Thread(target=process.stdout.read, daemon=True).start()
        yield found[0]
    finally:
        limit.cancel()
        proc.kill_tree(process.pid)
        process.wait(20)


def post(url, body, seconds=SECONDS):
    request = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=seconds) as answer:
        return json.loads(answer.read() or b"null")


def test_version_2(npm, standin, sandbox, project, tmp_path, quiet, monkeypatch):
    monkeypatch.setenv("OPENCODE_PASSWORD", "test")  # its server demands one, `run` sends the same
    standin.plan({**REPLIES, "stop": {"block": "GO-ON", "wait": 3}})
    put(project, ADAPTER)
    program = npm(f"@opencode/cli@{V2}") / ".bin" / "opencode"
    with running(script(project, "shell", "path"), tmp_path / "record.jsonl") as server:
        configure(sandbox, server.url)
        with serving(program, project) as url:
            result = proc.run([str(program), "run", "--server", url, "--auto", "Fix the sum"], project, timeout=SECONDS)
            assert result.code == 0, result.out
            until(lambda: len(stops(standin)) == 2, 30)
    check(standin.calls(), requests(tmp_path / "record.jsonl"), project, failed_edit=True)
    compare(f"opencode-{V2}.json", [{"payload": call["payload"]} for call in standin.calls()], project, sandbox)


def test_version_1(npm, standin, sandbox, project, tmp_path, quiet):
    standin.plan(REPLIES)
    put(project, ADAPTER)
    shutil.copytree(npm(f"@opencode-ai/plugin@{V1}").parent, project / ".opencode", dirs_exist_ok=True)  # it would load this itself
    record = tmp_path / "record.jsonl"
    prompt = {"parts": [{"type": "text", "text": "Fix the sum"}]}
    wait = {"tool": "bash", "input": {"command": "node -e \"setTimeout(() => {}, 60000)\"", "description": "wait"}}
    with running([*script(project, "bash", "filePath"), [wait], [{"text": "After the break."}]], record) as server:
        configure(sandbox, server.url)
        with serving(npm(f"opencode-ai@{V1}") / ".bin" / "opencode", project) as url:
            chat = f"{url}/session/{post(f'{url}/session', {})['id']}"
            post(f"{chat}/message", prompt)
            until(lambda: len(stops(standin)) == 2)
            calls, asked = standin.calls(), requests(record)

            standin.plan({})
            post(f"{chat}/prompt_async", prompt)
            until(lambda: sum(row["kind"] == "main" for row in requests(record)) == 10)
            post(f"{chat}/abort", {})
            post(f"{chat}/message", prompt)
            until(lambda: len(stops(standin)) == 3)
    check(calls, asked, project, failed_edit=False)
    compare(f"opencode-{V1}.json", [{"payload": call["payload"]} for call in calls], project, sandbox)
    assert stops(standin) == [True, False, True], "an answer the owner interrupted is not returned to work"


@pytest.fixture(params=[V1, V2])
def opencode(npm, sandbox, project, tmp_path, quiet, monkeypatch, request):
    """`run` needs the tools of the model, and a function that says whether the chat has come to its end."""
    put(project, ADAPTER)
    old, record = request.param == V1, tmp_path / "record.jsonl"
    if old:
        shutil.copytree(npm(f"@opencode-ai/plugin@{V1}").parent, project / ".opencode", dirs_exist_ok=True)
    else:
        monkeypatch.setenv("OPENCODE_PASSWORD", "test")
    program = npm(f"opencode-ai@{V1}" if old else f"@opencode/cli@{V2}") / ".bin" / "opencode"
    path = "filePath" if old else "path"
    tools = (lambda file: {"tool": "read", "input": {path: str(project / file)}},
             lambda file, was, now: {"tool": "edit", "input": {path: str(project / file), "oldString": was, "newString": now}},
             lambda command: {"tool": "bash" if old else "shell", "input": {"command": command, "description": "x"}})

    def run(script, ended, seconds=SECONDS):
        with running(script(*tools), record) as server:
            configure(sandbox, server.url)
            with serving(program, project, seconds) as url:
                if old:
                    chat = f"{url}/session/{post(f'{url}/session', {})['id']}"
                    post(f"{chat}/message", {"parts": [{"type": "text", "text": "Fix the sum"}]}, seconds)
                else:
                    result = proc.run([str(program), "run", "--server", url, "--auto", "Fix the sum"], project, timeout=seconds)
                    assert result.code == 0, result.out
                until(lambda: ended([row for row in requests(record) if row["kind"] == "main"]), seconds)
                time.sleep(3)  # one more return would come now
        return [row for row in requests(record) if row["kind"] != "side"]

    return run


@pytest.mark.parametrize(("then", "check", "turns"), [([PAUSE, "Really done."], recorded, 4), (["Done."] * 4, let_go, 5)])
def test_with_the_real_newflow_no_answer_ends_without_a_record(kit, opencode, then, check, turns):
    """After three returns it ends with a draft."""
    def script(read, edit, shell):
        answers = [[shell(part) if part == PAUSE else {"text": part}] for part in then]
        return [[read("src/app.py")], [edit("src/app.py", "a + b", "b + a")], [{"text": "Done."}], *answers]

    check(opencode(script, lambda asked: store.open_handoffs(kit) and len(asked) == turns + 1)[1:], kit)


def test_with_the_real_newflow_an_answer_ends_after_all_tests(opencode, shop):
    finished(opencode(a_day, lambda asked: asked[-1]["answer"] == 10, 900), shop)


@pytest.mark.parametrize(("package", "flags"), [(f"opencode-ai@{V1}", ["--auto"]), (f"@opencode/cli@{V2}", ["--standalone", "--auto"])])
def test_models_that_edit_with_patches(npm, standin, sandbox, project, tmp_path, quiet, package, flags):
    put(project, ADAPTER)
    if "opencode-ai" in package:
        shutil.copytree(npm(f"@opencode-ai/plugin@{V1}").parent, project / ".opencode", dirs_exist_ok=True)
    record = tmp_path / "record.jsonl"
    for tool in ("apply_patch", "patch"):
        with running([[{"tool": tool, "input": {"patchText": PATCH}}], [{"text": "Done."}]], record) as server:
            configure(sandbox, server.url, "gpt-5")
            result = proc.run([str(npm(package) / ".bin" / "opencode"), "run", *flags, "Fix the sum"], project, timeout=SECONDS)
        assert result.code == 0, result.out
        offered = {item["function"]["name"] for row in requests(record) if row["kind"] == "main" for item in row["body"]["tools"]}
        if tool in offered:
            break
    assert tool in offered, (offered, result.out)
    assert [call["event"]["paths"] for call in standin.calls() if call["event"]["tool"] == "edit"] == [[str(project / "src" / "app.py")]]
