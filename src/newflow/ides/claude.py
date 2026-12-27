"""Claude Code. Written from https://code.claude.com/docs/en/hooks.md and permissions.md of 2026-12-23, run live on 2026-12-24.

Subagents send the `session_id` of their chat, so their edits belong to it. Their own end is another event, `SubagentStop`, and is not used.
"""

import json
from typing import Any

from newflow.ides import Event, Piece, Reply, seconds, text

HOOK = {"type": "command", "command": "newflow hook claude", "timeout": 30}  # in shell form, because Cursor reads the same file
KINDS = {"SessionStart": "start", "UserPromptSubmit": "prompt", "PreToolUse": "before", "PostToolUse": "after",
         "PostToolUseFailure": "failed", "Stop": "stop"}
NAMES = {kind: name for name, kind in KINDS.items()}
TOOLS = {
    "Edit": "edit", "Write": "edit", "NotebookEdit": "edit", "Bash": "shell", "PowerShell": "shell", "Grep": "search", "Glob": "search"}
CODE = "REPL"  # runs a script of Claude, whose own calls come to the hooks one by one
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
        # Notes for later chats belong into brain/, where every IDE and the owner see them. In a memory of its own Claude makes up rules
        # like "always ask first", and then it keeps to them
        return self._pieces({}, {"autoMemoryEnabled": False})

    def on_request(self) -> list[Piece]:
        """For a project in which a chat works with the kit only after the words of the owner. The other chats keep their memory."""
        return self._pieces({"UserPromptSubmit": [{"hooks": [HOOK]}]}, {})

    def every(self) -> list[Piece]:
        """All that an installation may have written, whatever the settings said then."""
        return self._pieces({"UserPromptSubmit": [{"hooks": [HOOK]}]}, {"autoMemoryEnabled": False})

    def _pieces(self, hooks: dict[str, Any], settings: dict[str, Any]) -> list[Piece]:
        from newflow.catalog import subagents  # not at the top: every hook call loads this module
        return [Piece(".claude/settings.json", "json", {
            "hooks": {
                "SessionStart": [{"hooks": [HOOK]}],
                **hooks,
                "PostToolUse": [{"matcher": "|".join(TOOLS), "hooks": [HOOK]}],
                "PostToolUseFailure": [{"matcher": "|".join(SHELLS), "hooks": [HOOK]}],
                "Stop": [{"hooks": [HOOK]}],
            },
            "permissions": {"allow": [f"{shell}({command})" for shell in SHELLS for command in ALLOWED]},
            **settings,
        }), *subagents.pieces(self.name)]

    def parse(self, payload: dict[str, Any]) -> Event:
        session, cwd = text(payload, "session_id"), text(payload, "cwd")
        kind = KINDS.get(text(payload, "hook_event_name"), "ignore")
        if "cursor_version" in payload:  # Cursor runs these hooks too, and has its own
            kind = "ignore"
        if kind not in ("before", "after", "failed"):
            first = payload.get("stop_hook_active") is not True
            return Event("claude", kind, session, cwd, first_stop=first, source=text(payload, "source"), prompt=text(payload, "prompt"))
        given = payload.get("tool_input")
        name = text(payload, "tool_name")
        if kind == "before":
            asked = given if isinstance(given, dict) else {}
            waits = 0.0 if asked.get("run_in_background") is True else seconds(asked.get("timeout"))
            return Event("claude", kind, session, cwd, tool="code" if name == CODE else TOOLS.get(name, "other"),
                         agent=text(payload, "agent_id"), limit=waits)
        path = text(given, "file_path", "notebook_path")
        return Event(
            "claude", kind, session, cwd,
            tool="code" if name == CODE else TOOLS.get(name, "other"),
            agent=text(payload, "agent_id") if name == CODE else "",
            paths=(path,) if path else (),
            command=text(given, "command"),
            query=text(given, "pattern"),
            output="" if payload.get("is_interrupt") else text(payload, "error"),
            seconds=seconds(payload.get("duration_ms")),
        )

    def answer(self, event: Event, reply: Reply) -> str:
        if event.kind == "stop":
            return json.dumps({"decision": "block", "reason": reply.block}) if reply.block else ""
        if event.kind == "before":
            refused = {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reply.block}
            return json.dumps({"hookSpecificOutput": refused}) if reply.block else ""
        if event.kind not in NAMES or not reply.context:
            return ""
        return json.dumps({"hookSpecificOutput": {"hookEventName": NAMES[event.kind], "additionalContext": reply.context}})


ADAPTER = Claude()
