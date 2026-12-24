"""The fake model is a tool of the live tests. These tests need no IDE and run always."""

import json
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

PROGRAM = Path(__file__).parent / "fake_model.py"
SCRIPT = [
    [{"text": "Меняю файл."}, {"tool": "Bash", "input": {"command": "echo «1»"}}, {"tool": "Read", "input": {}}],
    [{"text": "Ready."}],
]
TOOLS = [{"name": "Bash"}]
PATHS = {"anthropic": "/v1/messages?beta=true", "responses": "/v1/responses", "chat": "/v1/chat/completions"}


@pytest.fixture
def model(tmp_path):
    started = []

    def start(script=SCRIPT):
        (tmp_path / "script.json").write_text(json.dumps(script), encoding="utf-8")
        command = [sys.executable, str(PROGRAM), "--port", "0", "--script", str(tmp_path / "script.json"),
                   "--record", str(tmp_path / "нет" / "record.jsonl")]
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        started.append(process)
        return process, process.stdout.readline().strip()

    yield start
    for process in started:
        process.kill()
        process.communicate()


def ask(port, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data, {"Content-Type": "application/json", "x-api-key": "sk-secret"})
    with urllib.request.urlopen(request, timeout=20) as answer:
        return answer.headers["Content-Type"], answer.read().decode()


def events(text):
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: {")]


def record(tmp_path):
    return [json.loads(line) for line in (tmp_path / "нет" / "record.jsonl").read_text(encoding="utf-8").splitlines()]


def heard(protocol, text):
    """What a client puts together from the stream: the text, then the tool calls as (name, input)."""
    said, calls = "", {}
    for event in events(text):
        if protocol == "anthropic":
            if event["type"] == "content_block_start" and event["content_block"]["type"] == "tool_use":
                calls[event["index"]] = [event["content_block"]["name"], ""]
            delta = event.get("delta", {})
            said += delta.get("text", "")
            if "partial_json" in delta:
                calls[event["index"]][1] += delta["partial_json"]
        elif protocol == "responses":
            if event["type"] == "response.output_text.delta":
                said += event["delta"]
            if event["type"] == "response.output_item.done" and event["item"]["type"] == "function_call":
                calls[event["output_index"]] = [event["item"]["name"], event["item"]["arguments"]]
        else:
            for choice in event["choices"]:
                said += choice["delta"].get("content") or ""
                for call in choice["delta"].get("tool_calls", []):
                    entry = calls.setdefault(call["index"], ["", ""])
                    entry[0] += call["function"].get("name", "")
                    entry[1] += call["function"]["arguments"]
    return said, [(name, json.loads(given)) for name, given in calls.values()]


@pytest.mark.parametrize("protocol", PATHS)
def test_the_script_is_played_in_order_as_a_stream(model, tmp_path, protocol):
    _, port = model()
    body = {"model": "fake-1", "stream": True, "tools": TOOLS, "messages": [{"role": "user", "content": "Почини"}]}

    kind, first = ask(port, PATHS[protocol], body)
    _, second = ask(port, PATHS[protocol], body)

    assert kind.startswith("text/event-stream")
    assert heard(protocol, first) == ("Меняю файл.", [("Bash", {"command": "echo «1»"}), ("Read", {})])
    assert heard(protocol, second) == ("Ready.", [])
    assert [(row["kind"], row["answer"]) for row in record(tmp_path)] == [("main", 0), ("main", 1)]
    assert record(tmp_path)[0]["body"] == body
    assert "sk-secret" not in json.dumps(record(tmp_path)), "a key never reaches the record"


def test_how_each_protocol_ends_an_answer(model):
    _, port = model([SCRIPT[0], SCRIPT[1]] * 3)
    ends = {name: [ask(port, path, {"stream": True, "tools": TOOLS})[1] for _ in range(2)] for name, path in PATHS.items()}

    stops = [event["delta"]["stop_reason"] for text in ends["anthropic"] for event in events(text) if event["type"] == "message_delta"]
    assert stops == ["tool_use", "end_turn"]
    assert [events(text)[-1]["type"] for text in ends["anthropic"]] == ["message_stop"] * 2
    assert [events(text)[-1]["type"] for text in ends["responses"]] == ["response.completed"] * 2
    assert [event["choices"][0]["finish_reason"] for text in ends["chat"] for event in events(text) if event["choices"]
            and event["choices"][0]["finish_reason"]] == ["tool_calls", "stop"]
    assert all(text.endswith("data: [DONE]\n\n") for text in ends["chat"])


def test_without_a_stream_the_answer_is_one_object(model):
    _, port = model([SCRIPT[0]] * 3)
    whole = {name: json.loads(ask(port, path, {"tools": TOOLS})[1]) for name, path in PATHS.items()}

    assert [part["type"] for part in whole["anthropic"]["content"]] == ["text", "tool_use", "tool_use"]
    assert [item["type"] for item in whole["responses"]["output"]] == ["message", "function_call", "function_call"]
    message = whole["chat"]["choices"][0]["message"]
    assert (message["content"], len(message["tool_calls"])) == ("Меняю файл.", 2)


def test_a_tool_that_takes_free_text(model):
    _, port = model([[{"tool": "apply_patch", "input": "*** Begin Patch\n*** End Patch"}]])
    done = [event["item"] for event in events(ask(port, PATHS["responses"], {"stream": True, "tools": TOOLS})[1])
            if event["type"] == "response.output_item.done"]
    assert [(item["type"], item["name"], item["input"]) for item in done] == [
        ("custom_tool_call", "apply_patch", "*** Begin Patch\n*** End Patch")]


def test_an_answer_that_waits_is_given_as_long_as_the_last_result_says_so(model):
    wait = {"tool": "Bash", "input": {"command": "wait"}, "while": "not ready"}
    _, port = model([[{"text": "Begin."}], [wait], [{"text": "Again."}], [wait], [wait], [{"text": "Ready."}]])
    said, results = [], ["Почини", "still not ready", "not ready", "result", "not ready", "result"]
    for number in range(len(results)):
        _, text = ask(port, PATHS["chat"], {"stream": True, "tools": TOOLS, "messages": results[:number + 1]})
        said.append(heard("chat", text)[0] or "wait")
    assert said == ["Begin.", "wait", "wait", "Again.", "wait", "Ready."]


def test_side_requests_do_not_use_up_the_script(model, tmp_path):
    _, port = model()
    assert json.loads(ask(port, "/v1/messages/count_tokens", {"tools": TOOLS})[1])["input_tokens"] > 0
    assert json.loads(ask(port, "/v1/models")[1])["data"]
    for protocol, path in PATHS.items():
        assert heard(protocol, ask(port, path, {"stream": True, "messages": []})[1])[1] == []  # a title or a summary offers no tools
    with pytest.raises(urllib.error.HTTPError, match="404"):
        ask(port, "/api/telemetry", {"event": 1})

    assert {row["kind"] for row in record(tmp_path)} == {"side"}
    assert heard("chat", ask(port, PATHS["chat"], {"stream": True, "tools": TOOLS})[1])[0] == "Меняю файл."


def test_codex_offers_its_tools_inside_the_conversation(model, tmp_path):
    _, port = model()
    given = [{"type": "additional_tools", "role": "developer", "tools": [{"type": "namespace", "name": "functions"}]}, {"type": "message"}]
    assert heard("responses", ask(port, PATHS["responses"], {"stream": True, "input": given})[1])[0] == "Меняю файл."
    assert heard("responses", ask(port, PATHS["responses"], {"stream": True, "input": given[1:]})[1])[0] == "ok"
    assert [row["kind"] for row in record(tmp_path)] == ["main", "side"]


def test_a_script_that_is_too_short_is_visible_in_the_record(model, tmp_path):
    _, port = model([[{"text": "one"}]])
    for _ in range(2):
        said, calls = heard("anthropic", ask(port, PATHS["anthropic"], {"stream": True, "tools": TOOLS})[1])
    assert "script" in said and calls == []
    assert [(row["kind"], row["answer"]) for row in record(tmp_path)] == [("main", 0), ("over", None)]


@pytest.mark.parametrize("script", [{"text": "not a list"}, [{"text": "an answer is a list"}], [[{"say": "unknown part"}]]])
def test_a_wrong_script_is_refused_at_once(model, script):
    process, port = model(script)
    assert (port, process.wait(20)) == ("", 2)
    assert "script" in process.stderr.read()
