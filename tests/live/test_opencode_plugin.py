"""The OpenCode plugin under Node, with imitations of both OpenCode interfaces. The real programs are in test_live_opencode.py."""

import json
import re
import shutil
import time
from pathlib import Path

import pytest

import newflow
from live.conftest import until
from newflow import paths, proc, textio

PLUGIN = Path(newflow.__file__).parent / "data" / "opencode.js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
START = """
import { existsSync, readdirSync } from "node:fs";
const plugin = (await import(process.argv[2])).default, here = process.argv[3], hooks = {}, sent = [], out = {};
const chats = { main: {}, child: { parentID: "main" }, other: { directory: "/other" } };
let refused = false; // our message at the end of an answer
const turn = () => new Promise(setImmediate);
const until = async (ready) => { while (!ready()) await new Promise((go) => setTimeout(go, 20)); };
const calls = (number) => until(() => existsSync(process.argv[4]) && readdirSync(process.argv[4]).length === number);
"""
V2 = START + """
const queue = []; let wake = () => {};
const emit = async (type, sessionID) => { queue.push({ type, data: { sessionID } }); wake(); await turn(); await turn(); };
const end = await plugin.setup({
  location: { directory: here },
  session: {
    get: async ({ sessionID }) => {
      if (!chats[sessionID]) throw new Error("Session not found");
      return { parentID: chats[sessionID].parentID, location: { directory: chats[sessionID].directory ?? here } };
    },
    hook: async (name, call) => { hooks[name] = call; },
    synthetic: async (message) => { if (refused) throw new RangeError(`too long: ${message.text}`); sent.push(message); },
  },
  tool: { hook: async (name, call) => { hooks[name] = call; } },
  event: { async *subscribe({ types, signal }) {
    signal.addEventListener("abort", () => wake());
    while (!signal.aborted) {
      while (queue.length) {
        const event = queue.shift();
        if (event.type === "lost") throw new RangeError("cannot read the message: Почини");
        if (event.type === "closed") return;
        if (types.includes(event.type)) yield event;
      }
      await new Promise((go) => { wake = go; });
    }
  } },
});
const shell = (sessionID) => ({ tool: "shell", sessionID, status: "completed", input: { command: "pytest" }, result: {
  output: { exitCode: 1, wallTimeSeconds: 2.5, output: "упало" }, content: [{ type: "text", text: "упало" }], metadata: { exit: 1 } } });
const answer = async (id) => { // all of it: its start, a command, its end
  await hooks.context({ sessionID: id, system: [] });
  await hooks["execute.after"](shell(id));
  await emit("session.execution.succeeded", id);
};
"""
V1 = START + """
const client = { session: {
  get: async ({ path }) => chats[path.id] ? { data: chats[path.id] }
    : { error: { name: "NotFoundError", data: { message: "Session not found" } } }, // the real client does not throw either
  promptAsync: async (request) => {
    if (refused) return { error: { name: "BadRequest", data: request.body } };
    sent.push(request);
    await hooks["chat.message"]({ sessionID: request.path.id }, { message: request.body, parts: request.body.parts });
  },
} };
Object.assign(hooks, await plugin.server({ client, directory: here }));
const emit = async (type, sessionID) => { await hooks.event({ event: { type, properties: { sessionID } } }); await turn(); };
const shell = async (sessionID, callID) => {
  const input = { tool: "bash", sessionID, callID, args: { command: "pytest" } }, output = { output: "упало", metadata: { exit: 1 } };
  await hooks["tool.execute.before"](input, {}); await hooks["tool.execute.after"](input, output); return output;
};
const answer = async (id) => {
  await hooks["experimental.chat.system.transform"]({ sessionID: id }, { system: [] });
  await shell(id, "1");
  await emit("session.idle", id);
};
"""
PRINT = "\nconsole.log(JSON.stringify({ ...out, sent }));"
both = pytest.mark.parametrize("script", [V2, V1], ids=["version 2", "version 1"])


@pytest.fixture
def play(standin, tmp_path):
    def run(script, limit="30_000"):
        text = PLUGIN.read_text(encoding="utf-8")
        assert "const LIMIT = 30_000;" in text, "OpenCode waits at most 30 seconds for us"
        plugin, driver = tmp_path / "newflow.mjs", tmp_path / "driver.mjs"
        plugin.write_text(text.replace("30_000", limit), encoding="utf-8")
        driver.write_text(script + PRINT, encoding="utf-8")
        result = proc.run(["node", str(driver), plugin.as_uri(), str(tmp_path), str(standin.folder / "calls")], tmp_path, timeout=100)
        assert result.code == 0, result.out
        return json.loads(result.out)  # anything else printed there would be seen by the owner

    return run


def payloads(standin, event):
    return [call["payload"] for call in standin.calls() if call["payload"]["event"] == event]


def told():
    """What the plugin has added to the error log. Each line has to be a record for those who read it, `doctor` and the start of a chat."""
    found, lines = [], (textio.read_text(paths.state() / "errors.log") or "").splitlines()
    assert lines == textio.recent_errors(1)
    for line in lines:
        record = re.fullmatch(r"(\S+ \S+) hook opencode: (.+)", line)
        assert record, line
        assert 0 <= time.time() - time.mktime(time.strptime(record[1], "%Y-%m-%d %H:%M:%S")) < 1000, "in the time of this computer"
        assert not re.search("pytest|упало|Закончи|Почини", line), "nothing out of a chat"
        found.append(record[2])
    return found


def test_version_2(play, standin, tmp_path):
    standin.plan({"start": {"context": "С чего начать"}, "failed shell": {"context": "Урок"}, "stop": {"block": "Закончи"}})
    out = play(V2 + """
      out.systems = [];
      for (const sessionID of ["main", "main", "child"]) {
        const request = { sessionID, system: [{ type: "text", text: "base" }] };
        await hooks.context(request); out.systems.push(request.system.map((part) => part.text));
      }
      const event = shell("child"); await hooks["execute.after"](event); out.content = event.result.content.map((part) => part.text);
      await hooks["execute.after"]({ tool: "read", sessionID: "main", status: "completed", input: { path: "a" }, result: { content: [] } });
      await hooks["execute.after"]({ tool: "edit", sessionID: "main", status: "error", input: { path: "a" }, error: { message: "нет" } });
      for (const id of ["child", "other", "main"]) await emit("session.execution.succeeded", id);
      await until(() => sent.length === 1);
      await emit("session.execution.succeeded", "main"); await calls(5);
      await hooks.prompt({ sessionID: "main", prompt: { text: "Закончи" } });
      await emit("session.execution.succeeded", "main");
      await until(() => sent.length === 2);
      end();""")

    assert out["systems"] == [["base", "С чего начать"], ["base", "С чего начать"], ["base"]]
    assert out["content"] == ["упало", "Урок"]
    assert out["sent"] == [{"sessionID": "main", "text": "Закончи"}] * 2
    here = {"cwd": str(tmp_path), "session": "main"}
    assert payloads(standin, "start") == [{"event": "start", **here}], "once per chat, never for a subagent"
    assert payloads(standin, "after") == [
        {"event": "after", **here, "tool": "shell", "input": {"command": "pytest"}, "output": "упало", "failed": False, "exit": 1,
         "seconds": 2.5},
        {"event": "after", **here, "tool": "edit", "input": {"path": "a"}, "output": "нет", "failed": True}]
    assert payloads(standin, "stop") == [{"event": "stop", **here, "again": again} for again in (False, True, False)]
    assert told() == []


def test_version_1(play, standin, tmp_path):
    standin.plan({"start": {"context": "С чего начать"}, "failed shell": {"context": "Урок"}, "stop": {"block": "Закончи"}})
    out = play(V1 + """
      const mine = { agent: "careful", model: { providerID: "p", modelID: "m" } };
      await hooks["chat.message"]({ sessionID: "main" }, { message: mine, parts: [{ type: "text", text: "Почини" }] });
      out.systems = [];
      for (const sessionID of ["main", "main", "child", undefined]) {
        const output = { system: ["base"] };
        await hooks["experimental.chat.system.transform"]({ sessionID }, output); out.systems.push(output.system);
      }
      out.output = (await shell("child", "1")).output;
      await emit("session.idle", "child"); await emit("session.idle", "main");
      await until(() => sent.length === 1);
      await emit("session.idle", "main"); await calls(4);
      await emit("session.error", "main"); await emit("session.idle", "main");
      await hooks["chat.message"]({ sessionID: "main" }, { message: mine, parts: [{ type: "text", text: "Ещё" }] });
      await emit("session.idle", "main");
      await until(() => sent.length === 2);""")

    assert out["systems"] == [["base", "С чего начать"], ["base", "С чего начать"], ["base"], ["base"]]
    assert out["output"] == "упало\n\nУрок"
    body = {"agent": "careful", "model": {"providerID": "p", "modelID": "m"}, "parts": [{"type": "text", "text": "Закончи"}]}
    assert out["sent"] == [{"path": {"id": "main"}, "body": body}] * 2, "the chat goes on with the agent and the model of the owner"
    after = payloads(standin, "after")
    assert 0 <= after[0].pop("seconds") < 60
    here = {"cwd": str(tmp_path), "session": "main"}
    assert after == [{"event": "after", **here, "tool": "bash", "input": {"command": "pytest"}, "output": "упало", "exit": 1}]
    assert payloads(standin, "stop") == [{"event": "stop", **here, "again": again} for again in (False, True, False)]
    assert told() == []


SILENT = """
  const request = { sessionID: "main", system: [] }; await hooks.context(request); out.system = request.system;
  const event = shell("main"); await hooks["execute.after"](event); out.content = event.result.content.length;
  await hooks["execute.after"](shell("unknown chat")); await hooks.context({ sessionID: "unknown chat", system: [] });
  for (const id of ["main", "unknown chat"]) await emit("session.execution.succeeded", id);
  end();"""


@pytest.mark.parametrize("answer", ["", "Traceback (most recent call last):", "null", "[1]", '{"context": ""}'])
def test_a_useless_answer_changes_nothing(play, standin, answer):
    standin.plan({"start": answer, "failed shell": answer, "stop": answer})
    assert play(V2 + SILENT) == {"system": [], "content": 1, "sent": []}
    assert len(standin.calls()) == 3
    lines = told()
    assert sum("no JSON" in line for line in lines) == answer.startswith("Traceback")
    assert "Session not found" in lines[-1], "of the unknown chat"


@both
@pytest.mark.parametrize("home", [None, "другая папка"])
def test_newflow_is_not_found(play, sandbox, monkeypatch, script, home):
    monkeypatch.setenv("PATH", str(Path(shutil.which("node")).parent))
    monkeypatch.setenv("NEWFLOW_HOME", str(sandbox / home)) if home else monkeypatch.delenv("NEWFLOW_HOME")
    shutil.rmtree(paths.home(), ignore_errors=True)
    assert play(script + 'await answer("main");') == {"sent": []}
    assert not paths.home().exists(), "a colleague may have the project without the kit"
    paths.home().mkdir()
    assert play(script + 'await answer("main"); await answer("main");') == {"sent": []}
    [line] = told()
    assert "`newflow hook opencode` ended with code " in line


@both
def test_a_newflow_that_breaks(play, standin, sandbox, script):
    for name, text in (("newflow.cmd", "@echo Traceback: 1>&2\r\n@echo ModuleNotFoundError: No module named 'x' 1>&2\r\n@exit /b 3\r\n"),
                       ("newflow", "#!/bin/sh\necho \"Traceback:\nModuleNotFoundError: No module named 'x'\" >&2\nexit 3\n")):
        (sandbox / "bin" / name).write_text(text, encoding="utf-8", newline="")
    assert play(script + 'await answer("main"); await answer("main");') == {"sent": []}
    [line] = told()
    assert "ended with code 3" in line
    assert line.endswith("Traceback: ModuleNotFoundError: No module named 'x'")


@both
def test_opencode_refuses_to_tell_about_a_chat(play, standin, script):
    textio.append_error("hook opencode", "a record of Python")
    play(script + 'await answer("gone"); await answer("gone");')
    older, line = told()
    assert (older, standin.calls()) == ("a record of Python", [])
    assert "Session not found" in line


@both
def test_opencode_does_not_take_our_message(play, standin, script):
    standin.plan({"stop": {"block": "Закончи"}})
    assert play(script + 'refused = true; await answer("main");') == {"sent": []}
    [line] = told()
    assert "end of an answer" in line


@pytest.mark.parametrize(("ending", "lines"), [('await emit("lost");', 1), ('await emit("closed");', 1), ("end();", 0)])
def test_the_events_of_version_2_break_off(play, standin, ending, lines):
    play(V2 + ending + "await turn(); await turn();")
    assert ["events of OpenCode" in line for line in told()] == [True] * lines


def test_a_call_that_hangs_is_given_up_and_stopped(play, standin):
    standin.plan({"start": "hang"})
    assert play(V2 + "const request = { sessionID: 'main', system: [] }; await hooks.context(request); out.system = request.system; end();",
                limit="4000") == {"system": [], "sent": []}
    [call] = standin.calls()
    until(lambda: not proc.alive(call["pid"]), 20)
    [line] = told()
    assert "not ready after 4 s" in line
