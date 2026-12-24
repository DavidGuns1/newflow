"""A model server that plays a script, so that a real IDE program can be tried without a login and without a paid model.

usage: python tests/live/fake_model.py [--port 0] --script FILE.json --record FILE.jsonl

It prints its port and serves on 127.0.0.1 until it is stopped. Each protocol answers as a stream or as one object:

  Anthropic Messages        ANTHROPIC_BASE_URL=http://127.0.0.1:<port>   ANTHROPIC_API_KEY=test
  OpenAI Responses          base_url = "http://127.0.0.1:<port>/v1"
  OpenAI Chat Completions   base_url = "http://127.0.0.1:<port>/v1"

The script is a list of answers, an answer is a list of parts:

  [[{"text": "I change the file."}, {"tool": "Bash", "input": {"command": "echo 1"}}],
   [{"text": "Ready."}]]

A text instead of an object as `input` makes a free-form call, the kind Codex uses for `apply_patch`.

{"tool": "Bash", "input": {"command": "wait"}, "while": "not ready"}: this answer is given as often as the last result says "not ready",
perhaps never.

Every request of the main conversation gets the next answer. Side requests (titles, summaries, token counts, the list of models) get a
harmless one and do not use up the script. FILE.jsonl gets one line for each request, before it is answered:
`kind` is `main`, `side` or `over` (the script was too short), `answer` the number of the answer, `path`, `body`. Never the headers: they
could hold a real key.
"""

import argparse
import json
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

Part = dict[str, Any]
Event = dict[str, Any]
USAGE = {"input_tokens": 10, "output_tokens": 10, "total_tokens": 20}


class FakeModel(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, script: list[list[Part]], record: Path, port: int = 0) -> None:
        check(script)
        record.parent.mkdir(parents=True, exist_ok=True)
        record.touch()
        super().__init__(("127.0.0.1", port), Handler)
        self.script, self.record = script, record
        self.played = self.requests = 0
        self.before = ""  # the last request of the main conversation
        self.lock = threading.Lock()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}"

    def choose(self, path: str, body: Any, *, main: bool) -> tuple[int, list[Part]]:
        """The number of the request and the answer to it."""
        with self.lock:
            self.requests += 1
            number, kind, parts = None, "side", [{"text": "ok"}]
            again = main and self._again(json.dumps(body, ensure_ascii=False))
            if main and self.played < len(self.script):
                number, kind, parts = self.played, "main", self.script[self.played]
                self.played += not again
            elif main:
                kind, parts = "over", [{"text": "The script of the fake model is over."}]
            with self.record.open("a", encoding="utf-8", newline="\n") as file:
                file.write(json.dumps({"kind": kind, "answer": number, "path": path, "body": body}, ensure_ascii=False) + "\n")
            return self.requests, parts

    def _again(self, body: str) -> bool:
        """Whether the present answer waits for something. A request holds the whole conversation, so a new result says it once more."""
        before, self.before = self.before, body
        while self.played < len(self.script) and (sign := self.script[self.played][0].get("while")):
            if body.count(sign) > before.count(sign):
                return True
            self.played += 1
        return False


@contextmanager
def running(script: list[list[Part]], record: Path) -> Iterator[FakeModel]:
    """The same server inside a test."""
    with FakeModel(script, record) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield server
        server.shutdown()


def check(script: Any) -> None:
    ok = isinstance(script, list) and all(
        isinstance(answer, list) and all(isinstance(part, dict) and ("text" in part) != ("tool" in part) for part in answer)
        for answer in script)
    if not ok:
        raise ValueError('the script must be a list of answers, each a list of {"text": ...} and {"tool": ..., "input": ...}')


def is_main(body: Any) -> bool:
    """Only the conversation itself offers tools to the model. Codex puts them into the first item of `input` for its newer models."""
    if not isinstance(body, dict):
        return False
    given = body.get("input")
    return bool(body.get("tools")) or (isinstance(given, list) and any(item.get("type") == "additional_tools" for item in given))


def anthropic(parts: list[Part], model: str, number: int) -> tuple[list[Event], Event]:
    content, middle = [], []
    for index, part in enumerate(parts):
        if "tool" in part:
            block = {"type": "tool_use", "id": f"toolu_{number}_{index}", "name": part["tool"], "input": part.get("input", {})}
            empty, delta = {**block, "input": {}}, {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
        else:
            block = {"type": "text", "text": part["text"]}
            empty, delta = {**block, "text": ""}, {"type": "text_delta", "text": part["text"]}
        content.append(block)
        middle += [{"type": "content_block_start", "index": index, "content_block": empty},
                   {"type": "content_block_delta", "index": index, "delta": delta},
                   {"type": "content_block_stop", "index": index}]
    end = {"stop_reason": "tool_use" if calls_tool(parts) else "end_turn", "stop_sequence": None}
    usage = {"input_tokens": 10, "output_tokens": 10}
    whole = {"id": f"msg_{number}", "type": "message", "role": "assistant", "model": model, "content": content, **end, "usage": usage}
    return [{"type": "message_start", "message": {**whole, "content": [], "stop_reason": None}}, *middle,
            {"type": "message_delta", "delta": end, "usage": usage}, {"type": "message_stop"}], whole


def responses(parts: list[Part], model: str, number: int) -> tuple[list[Event], Event]:
    output, middle = [], []
    for index, part in enumerate(parts):
        name = f"{number}_{index}"
        if "text" in part:
            text = {"type": "output_text", "text": part["text"], "annotations": []}
            item = {"type": "message", "id": f"msg_{name}", "role": "assistant", "status": "completed", "content": [text]}
            place = {"item_id": item["id"], "output_index": index, "content_index": 0}
            steps = [{"type": "response.content_part.added", **place, "part": {**text, "text": ""}},
                     {"type": "response.output_text.delta", **place, "delta": part["text"]},
                     {"type": "response.output_text.done", **place, "text": part["text"]},
                     {"type": "response.content_part.done", **place, "part": text}]
            empty = {**item, "content": []}
        else:
            free = isinstance(part.get("input"), str)
            kind, field, event = (("custom_tool_call", "input", "response.custom_tool_call_input") if free
                                  else ("function_call", "arguments", "response.function_call_arguments"))
            given = part["input"] if free else json.dumps(part.get("input", {}))
            item = {"type": kind, "id": f"call_item_{name}", "call_id": f"call_{name}", "name": part["tool"], "status": "completed",
                    field: given}
            place = {"item_id": item["id"], "output_index": index}
            steps = [{"type": f"{event}.delta", **place, "delta": given}, {"type": f"{event}.done", **place, field: given}]
            empty = {**item, field: ""}
        output.append(item)
        middle += [{"type": "response.output_item.added", "output_index": index, "item": {**empty, "status": "in_progress"}}, *steps,
                   {"type": "response.output_item.done", "output_index": index, "item": item}]
    whole = {"id": f"resp_{number}", "object": "response", "created_at": 0, "status": "completed", "model": model, "output": output,
             "usage": {**USAGE, "input_tokens_details": {"cached_tokens": 0}, "output_tokens_details": {"reasoning_tokens": 0}}}
    begun = {**whole, "status": "in_progress", "output": [], "usage": None}
    events = [{"type": "response.created", "response": begun}, *middle, {"type": "response.completed", "response": whole}]
    return [{**event, "sequence_number": place} for place, event in enumerate(events)], whole


def chat(parts: list[Part], model: str, number: int) -> tuple[list[Event], Event]:
    text = "".join(part.get("text", "") for part in parts)
    calls = [{"id": f"call_{number}_{index}", "type": "function",
              "function": {"name": part["tool"], "arguments": json.dumps(part.get("input", {}))}}
             for index, part in enumerate(part for part in parts if "tool" in part)]
    end = "tool_calls" if calls else "stop"
    usage = {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20}
    head = {"id": f"chatcmpl-{number}", "created": 0, "model": model}
    message = {"role": "assistant", "content": text, **({"tool_calls": calls} if calls else {})}
    deltas = [({"role": "assistant", "content": text}, None), *(({"tool_calls": [{"index": index, **call}]}, None)
                                                               for index, call in enumerate(calls)), ({}, end)]
    chunk = {**head, "object": "chat.completion.chunk"}
    events = [{**chunk, "choices": [{"index": 0, "delta": delta, "finish_reason": reason}]} for delta, reason in deltas]
    whole = {**head, "object": "chat.completion", "choices": [{"index": 0, "message": message, "finish_reason": end}], "usage": usage}
    return [*events, {**chunk, "choices": [], "usage": usage}], whole


def calls_tool(parts: list[Part]) -> bool:
    return any("tool" in part for part in parts)


PROTOCOLS = {"/messages": anthropic, "/responses": responses, "/chat/completions": chat}
MODEL = {"id": "fake-model", "type": "model", "object": "model", "display_name": "Fake model", "created_at": "2026-01-01T00:00:00Z",
         "created": 0, "owned_by": "nobody"}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: FakeModel

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        path = urlsplit(self.path).path
        protocol = next((speak for ending, speak in PROTOCOLS.items() if path.endswith(ending)), None)
        number, parts = self.server.choose(self.path, body, main=protocol is not None and is_main(body))
        if path.endswith("/count_tokens"):
            self._object({"input_tokens": 10})
        elif protocol is None:
            self._object({"error": {"type": "not_found_error", "message": f"the fake model has no {path}"}}, 404)
        else:
            events, whole = protocol(parts, str(body.get("model", "fake-model")), number)
            self._stream(events, named=protocol is not chat) if body.get("stream") else self._object(whole)

    def do_GET(self) -> None:
        self.server.choose(self.path, None, main=False)
        if urlsplit(self.path).path.endswith("/models"):
            self._object({"object": "list", "data": [MODEL], "models": [], "has_more": False})
        else:
            self._object({"error": {"type": "not_found_error", "message": f"the fake model has no {self.path}"}}, 404)

    def do_HEAD(self) -> None:
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _object(self, data: Event, status: int = 200) -> None:
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _stream(self, events: list[Event], *, named: bool) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Connection", "close")  # the end of the connection is the end of the stream
        self.end_headers()
        self.close_connection = True
        for event in events:
            self.wfile.write(((f"event: {event['type']}\n" if named else "") + f"data: {json.dumps(event)}\n\n").encode())
        if not named:
            self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self, format: str, *args: Any) -> None:
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--port", type=int, default=0, help="0 takes a free one")
    parser.add_argument("--script", type=Path, required=True)
    parser.add_argument("--record", type=Path, required=True)
    args = parser.parse_args()
    try:
        server = FakeModel(json.loads(args.script.read_text(encoding="utf-8")), args.record, args.port)
    except ValueError as error:
        parser.error(f"{args.script}: {error}")
    print(server.server_port, flush=True)
    with server:
        server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
