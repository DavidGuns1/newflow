"""Claude Code. Written from https://code.claude.com/docs/en/hooks.md and permissions.md of 2026-12-23, run live on 2026-12-24.

Subagents send the `session_id` of their chat, so their edits belong to it. Their own end is another event, `SubagentStop`, and is not used.
"""

import json
from typing import Any

from newflow.ides import Adapter, Event, Piece, Reply, seconds, text

HOOK = {"type": "command", "command": "newflow hook claude", "timeout": 30}  # in shell form, because Cursor reads the same file
KINDS = {"SessionStart": "start", "PostToolUse": "after", "PostToolUseFailure": "failed", "Stop": "stop"}
NAMES = {kind: name for name, kind in KINDS.items()}
TOOLS = {
    "Edit": "edit", "Write": "edit", "NotebookEdit": "edit", "Bash": "shell", "PowerShell": "shell", "Grep": "search", "Glob": "search"}
SHELLS = [name for name, tool in TOOLS.items() if tool == "shell"]
ALLOWED = [  # never a command of the owner; ` *` at the end also matches the command without arguments
    *(f"newflow {name} *" for name in ("find", "show", "map", "start", "recall", "done", "pause", "doctor")),
    *(f"graphify {name} *" for name in ("query", "def", "callers")),
]


class Claude:
    name = "claude"
    title = "Claude Code"
    manual_ru = "При первом запуске подтвердите, что доверяете папке: до этого Claude Code не берёт из неё ни хуки, ни разрешения."
    checked = "2026-12-24, Claude Code 2.1.357, Windows, Linux, macOS"

    def pieces(self) -> list[Piece]:
        from newflow.catalog import subagents  # not at the top: every hook call loads this module
        return [Piece(".claude/settings.json", "json", {
            "hooks": {
                "SessionStart": [{"hooks": [HOOK]}],
                "PostToolUse": [{"matcher": "|".join(TOOLS), "hooks": [HOOK]}],
                "PostToolUseFailure": [{"matcher": "|".join(SHELLS), "hooks": [HOOK]}],
                "Stop": [{"hooks": [HOOK]}],
            },
            "permissions": {"allow": [f"{shell}({command})" for shell in SHELLS for command in ALLOWED]},
        }), *subagents.pieces(self.name)]

    def parse(self, payload: dict[str, Any]) -> Event:
        session, cwd = text(payload, "session_id"), text(payload, "cwd")
        kind = KINDS.get(text(payload, "hook_event_name"), "ignore")
        if "cursor_version" in payload:  # Cursor runs these hooks too, and has its own
            kind = "ignore"
        if kind not in ("after", "failed"):
            first = payload.get("stop_hook_active") is not True
            return Event("claude", kind, session, cwd, first_stop=first, source=text(payload, "source"))
        given = payload.get("tool_input")
        path = text(given, "file_path", "notebook_path")
        return Event(
            "claude", kind, session, cwd,
            tool=TOOLS.get(text(payload, "tool_name"), "other"),
            paths=(path,) if path else (),
            command=text(given, "command"),
            query=text(given, "pattern"),
            output="" if payload.get("is_interrupt") else text(payload, "error"),
            seconds=seconds(payload.get("duration_ms")),
        )

    def answer(self, event: Event, reply: Reply) -> str:
        if event.kind == "stop":
            return json.dumps({"decision": "block", "reason": reply.block}) if reply.block else ""
        if event.kind not in NAMES or not reply.context:
            return ""
        return json.dumps({"hookSpecificOutput": {"hookEventName": NAMES[event.kind], "additionalContext": reply.context}})


ADAPTER: Adapter = Claude()
