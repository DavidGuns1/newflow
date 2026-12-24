"""Cursor. Written from its documentation, never run live.

Which product: on 2026-12-24 https://cursor.com/docs/hooks leads to https://docs.grok.com/build/agents-window/hooks. These pages call the
product Grok Build and the window Agents Window. The folder `.cursor/` and the field `cursor_version` (their example: 1.7.2) are the same.
The Terminal UI of Grok Build reads `.grok/hooks/` and is not covered here.

Relied on: project hooks start in the project folder, `postToolUse` comes for every tool. The fields of `tool_input` are documented for
Shell only, so a Write without a known field is looked up through git.

Known fault: up to version 3.7.36 the `additional_context` of `postToolUse` did not reach the model (https://forum.cursor.com/t/155689).
Then lessons do not arrive in Cursor. The facts and the lock do not depend on it.
"""

import json
from typing import Any

from newflow.ides import Adapter, Event, Piece, Reply, seconds, text

HOOK = {"command": "newflow hook cursor", "timeout": 30}
KINDS = {"sessionStart": "start", "postToolUse": "after", "postToolUseFailure": "failed", "stop": "stop"}
TOOLS = {"Shell": "shell", "Write": "edit", "Delete": "edit", "Grep": "search"}


class Cursor:
    name = "cursor"
    title = "Cursor"
    manual_ru = "Откройте папку как доверенную (Trust): в недоверенной папке Cursor не запускает хуки проекта."
    checked = ""

    def pieces(self) -> list[Piece]:
        from newflow.catalog import subagents  # not at the top: every hook call loads this module
        return [Piece(".cursor/hooks.json", "json", {"version": 1, "hooks": {
            "sessionStart": [HOOK],
            "postToolUse": [{**HOOK, "matcher": "|".join(TOOLS)}],
            "postToolUseFailure": [{**HOOK, "matcher": "Shell"}],
            # Cursor counts the returns of a whole chat and stops after 5; the lock itself allows three per answer
            "stop": [{**HOOK, "loop_limit": 100}],
        }}), *subagents.pieces(self.name)]

    def parse(self, payload: dict[str, Any]) -> Event:
        session, cwd = text(payload, "conversation_id", "session_id"), text(payload, "cwd")
        kind = KINDS.get(text(payload, "hook_event_name"), "ignore")
        if kind == "stop" and payload.get("status") != "completed":  # a return would start the AI again that the owner has just stopped
            kind = "ignore"
        if payload.get("failure_type") == "permission_denied":  # nothing ran
            kind = "ignore"
        if kind not in ("after", "failed"):
            return Event("cursor", kind, session, cwd, first_stop=not payload.get("loop_count"))
        given = payload.get("tool_input")
        tool = TOOLS.get(text(payload, "tool_name"), "other")
        output = "" if payload.get("is_interrupt") else text(payload, "error_message")
        if kind == "after" and tool == "shell" and (failed := _failed(text(payload, "tool_output"))):
            kind, output = "failed", failed
        path = text(given, "file_path", "path") if tool == "edit" else ""
        return Event(
            "cursor", kind, session, cwd, tool=tool, paths=(path,) if path else (), command=text(given, "command"),
            query=text(given, "pattern"), output=output, seconds=seconds(payload.get("duration")),
        )

    def answer(self, event: Event, reply: Reply) -> str:
        if event.kind == "ignore":
            return ""
        if event.kind == "stop":
            return json.dumps({"followup_message": reply.block}) if reply.block else ""
        return json.dumps({"additional_context": reply.context}) if reply.context else ""


def _failed(result: str) -> str:
    """What a command printed that ended with an error. For Cursor its tool may have worked all the same."""
    try:
        answer = json.loads(result)
    except ValueError:
        return ""
    if not isinstance(answer, dict) or not answer.get("exitCode"):
        return ""
    return "\n".join(filter(None, (text(answer, "stdout"), text(answer, "stderr")))) or f"Exit code {answer['exitCode']}"


ADAPTER: Adapter = Cursor()
