"""OpenCode: a plugin that hands events to `newflow hook opencode` and puts the answers back. The JSON between them is our own.

Checked with the real programs of both versions: hooks fire, a context reaches the next request, a return at the end continues the chat.
Version 1 tells nothing about a tool that failed by itself. A return needs a server that stays, as behind the window: `opencode run` of
version 1 and `run --standalone` of version 2 close with the first answer.
"""

import json
from pathlib import Path
from typing import Any

from newflow.ides import Adapter, Event, Piece, Reply
from newflow.ides.codex import patched

TOOLS = {"bash": "shell", "shell": "shell", "grep": "search", "glob": "search"}  # the plugin sends these and the ones that edit


class OpenCode:
    name, title = "opencode", "OpenCode"
    manual_ru = ""
    checked = "2026-12-24, OpenCode 2.6.7 / 1.19.6, Windows, Linux, macOS"

    def pieces(self) -> list[Piece]:
        from importlib.resources import files

        from newflow.catalog import subagents  # not at the top: every hook call loads this module
        plugin = files("newflow").joinpath("data", "opencode.js").read_text(encoding="utf-8")
        return [Piece(".opencode/plugins/newflow.js", "own", plugin), *subagents.pieces(self.name)]

    def parse(self, payload: dict[str, Any]) -> Event:
        kind = payload.get("event", "")
        if kind not in ("start", "after", "stop"):
            return Event(self.name, "ignore", "", "")
        session, cwd = payload["session"], payload["cwd"]
        if kind != "after":
            return Event(self.name, kind, session, cwd, first_stop=not payload.get("again"))
        given, tool = payload["input"], TOOLS.get(payload["tool"], "edit")
        paths: tuple[str, ...] = ()
        if payload.get("failed") or payload.get("exit"):
            kind = "failed"
        elif tool == "edit":
            paths = patched(given["patchText"], cwd) if "patchText" in given else (str(Path(cwd, given.get("filePath") or given["path"])),)
        return Event(self.name, kind, session, cwd, tool, paths, command=given.get("command", ""), query=given.get("pattern", ""),
                     output=payload.get("output") or "", seconds=payload.get("seconds"))

    def answer(self, event: Event, reply: Reply) -> str:
        return json.dumps({"context": reply.context, "block": reply.block}) if reply.context or reply.block else ""


ADAPTER: Adapter = OpenCode()
