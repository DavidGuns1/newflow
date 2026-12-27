"""The files of the two subagents that every IDE gets instead of the many roles of the library.

Formats as documented on 2026-12-24. Only the files of Claude Code name a model: elsewhere both work with the model of the chat.
"""

from pathlib import Path

from newflow import textio
from newflow.ides import Piece

ABOUT = {
    "specialist": "Does one task as an expert of the NEWFLOW library. Tell it the name of the role (see `newflow find`) and the task.",
    "reviewer": "Reviews as a read-only expert of the NEWFLOW library and edits nothing. Tell it the name of the role "
                "(see `newflow find`), the task and the changed files.",
}
# What takes the right to edit away, also through a subagent of its own. The shell stays, because `newflow show` needs it.
# Claude Code: a list of what is allowed, so no tool of an MCP server can write either.
# OpenCode: the form of version 1, version 2 translates it (seen in 1.19.6 and 2.6.7).
# Codex: nothing in the file of an agent can narrow the sandbox, only the sentence in the instructions is left.
READ_ONLY = {
    "claude": "tools: Read, Grep, Glob, Bash, PowerShell, WebFetch, WebSearch\n",
    "cursor": "readonly: true\n",
    "opencode": "permission:\n  edit: deny\n  task: deny\n",
}
# Claude Code only. The names mean the newest model of their kind. The one who writes gets a clear task and is looked at afterwards, the one
# who looks at it is the last to do so. The hook keeps them from waiting too long, see `_too_long` in hooks/handlers.py
CLAUDE = {"specialist": "model: sonnet\neffort: medium\n", "reviewer": "model: opus\neffort: high\n"}
WAITS = """\
hooks:
  PreToolUse:
    - matcher: "Bash|PowerShell|REPL"
      hooks:
        - type: command
          command: "newflow hook claude"
          timeout: 30
  PostToolUse:
    - matcher: "REPL"
      hooks:
        - type: command
          command: "newflow hook claude"
          timeout: 30
  PostToolUseFailure:
    - matcher: "REPL"
      hooks:
        - type: command
          command: "newflow hook claude"
          timeout: 30
"""
MARK = "NEWFLOW writes this file anew, own rules belong outside"


def pieces(ide: str) -> list[Piece]:
    return [_piece(ide, role) for role in ABOUT]


def _piece(ide: str, role: str) -> Piece:
    name = f"newflow-{role}"
    text = (Path(__file__).parents[1] / "data" / f"{role}.md").read_text(encoding="utf-8")
    if ide == "codex":
        body = textio.dump_toml({"name": name, "description": ABOUT[role], "developer_instructions": text})
        return Piece(f".codex/agents/{name}.toml", "own", f"# {MARK}\n{body}")
    first = f"description: {ABOUT[role]}\n"
    head = first + "mode: subagent\n" if ide == "opencode" else f"name: {name}\n" + first  # there the name comes from the file
    if role == "reviewer":
        head += READ_ONLY[ide]
    if ide == "claude":
        head += CLAUDE[role] + WAITS
    return Piece(f".{ide}/agents/{name}.md", "own", f"---\n{head}---\n\n{text}\n<!-- {MARK} -->\n")
