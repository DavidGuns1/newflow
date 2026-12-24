"""Codex: hooks of the project and a rule that lets the commands of the kit leave its sandbox.

Checked with the real program: a hook the owner has not trusted is skipped without a word; the payload of a shell command holds its output
but no exit code. The exit code and the duration are in the transcript of the chat, which Codex may change: then the command counts as good.
"""

import json
import os
from pathlib import Path
from typing import Any

from newflow.ides import Adapter, Event, Piece, Reply

HOOK = {"hooks": [{"type": "command", "command": "newflow hook codex", "timeout": 30}]}
# Codex remembers the hash of a hook the owner has trusted and skips a changed one: this text must stay as it is.
HOOKS: dict[str, Any] = {"hooks": {"SessionStart": [HOOK], "PostToolUse": [{"matcher": "^(Bash|apply_patch)$", **HOOK}], "Stop": [HOOK]}}
RULES = """\
# NEWFLOW writes this file anew, own rules belong into another file beside it.
# NEWFLOW: these commands may leave the sandbox. `newflow done` writes to .git and to the home folder.
# The commands of the owner (approve, promote, update, uninstall) are left out on purpose.
prefix_rule(
    pattern = ["newflow", ["done", "pause", "recall", "start", "find", "show", "map", "doctor"]],
    decision = "allow",
    match = ["newflow done --wait", "newflow recall price"],
    not_match = ["newflow approve", "newflow update --accept", "newflow uninstall"],
)
"""
KINDS = {"SessionStart": "start", "PostToolUse": "after", "Stop": "stop"}
PATCH_HEADERS = ("*** Add File: ", "*** Update File: ", "*** Move to: ", "*** Delete File: ")
TAIL = 2_000_000  # bytes at the end of a transcript


class Codex:
    name, title = "codex", "Codex"
    manual_ru = ("Codex: откройте проект, разрешите ему доверять, введите /hooks и подтвердите хуки `newflow hook codex`. "
                 "Пока это не сделано, Codex молча их пропускает.")
    checked = "2026-12-24, Codex CLI 0.180.0, Windows, Linux, macOS"

    def pieces(self) -> list[Piece]:
        from newflow.catalog import subagents  # not at the top: every hook call loads this module
        return [Piece(".codex/hooks.json", "json", HOOKS), Piece(".codex/rules/newflow.rules", "own", RULES), *subagents.pieces(self.name)]

    def parse(self, payload: dict[str, Any]) -> Event:
        kind = KINDS.get(payload.get("hook_event_name", ""), "ignore")
        if kind == "ignore":
            return Event(self.name, kind, "", "")
        session, cwd = payload["session_id"], payload["cwd"]
        if kind != "after":
            return Event(self.name, kind, session, cwd, first_stop=not payload.get("stop_hook_active"), source=payload.get("source") or "")
        command, output = payload["tool_input"].get("command", ""), payload.get("tool_response")
        if not isinstance(output, str):
            output = json.dumps(output, ensure_ascii=False)
        if payload["tool_name"] == "apply_patch":
            if output.startswith("Exit code: ") and not output.startswith("Exit code: 0"):
                return Event(self.name, "failed", session, cwd, "edit", output=output)
            return Event(self.name, kind, session, cwd, "edit", patched(command, cwd), output=output)
        if payload["tool_name"] != "Bash":
            return Event(self.name, kind, session, cwd, "other", output=output)
        code, seconds = _finished(payload.get("transcript_path") or "", payload["tool_use_id"])
        return Event(self.name, "failed" if code else kind, session, cwd, "shell", command=command, output=output, seconds=seconds)

    def answer(self, event: Event, reply: Reply) -> str:
        if event.kind == "stop":
            return json.dumps({"decision": "block", "reason": reply.block}) if reply.block else ""
        if not reply.context:
            return ""
        name = "SessionStart" if event.kind == "start" else "PostToolUse"
        return json.dumps({"hookSpecificOutput": {"hookEventName": name, "additionalContext": reply.context}})


def patched(patch: str, cwd: str) -> tuple[str, ...]:
    """Files named by the headers of a patch. A line of their content starts with a space, + or -."""
    named = (line.removeprefix(header).strip() for line in patch.split("\n") for header in PATCH_HEADERS if line.startswith(header))
    return tuple(dict.fromkeys(str(Path(cwd, path)) for path in named))


def _finished(transcript: str, ident: str) -> tuple[int | None, float | None]:
    """Exit code and seconds of a command, None when the transcript does not tell."""
    try:
        with Path(transcript).open("rb") as file:
            file.seek(max(0, file.seek(0, os.SEEK_END) - TAIL))
            lines = file.read().split(b"\n")
    except OSError:
        return None, None
    for line in reversed(lines):
        if b'"CommandExecution"' in line and ident.encode() in line:
            try:
                item = json.loads(line)["payload"]["item"]
                if item["id"] == ident:
                    return item["exit_code"], item["duration"]["secs"] + item["duration"]["nanos"] / 1e9
            except (ValueError, LookupError, TypeError):
                continue
    return None, None


ADAPTER: Adapter = Codex()
