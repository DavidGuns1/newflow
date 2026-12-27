"""The two subagents in the format of every IDE, as their documentation describes it (read on 2026-12-24)."""

import tomllib

import pytest

from newflow import ides
from newflow.brain import notes
from newflow.catalog import subagents
from newflow.ides import NAMES, Piece
from newflow.tokens import estimate

NAMES_OF_BOTH = ["newflow-specialist", "newflow-reviewer"]
FOLDERS = {"claude": ".claude/agents", "codex": ".codex/agents", "cursor": ".cursor/agents", "opencode": ".opencode/agents"}


def fields(piece: Piece) -> tuple[dict[str, object], str]:
    """The settings of an agent file, and the instructions."""
    assert isinstance(piece.body, str)
    if piece.path.endswith(".toml"):
        head = tomllib.loads(piece.body)
        return head, head.pop("developer_instructions")
    _, _, text = piece.body.partition("\n---\n")
    return dict(notes.header(piece.body)), text


@pytest.mark.parametrize("ide", NAMES)
def test_both_subagents_have_a_file_of_their_own(ide):
    pieces = subagents.pieces(ide)
    ending = "toml" if ide == "codex" else "md"
    assert [piece.path for piece in pieces] == [f"{FOLDERS[ide]}/{name}.{ending}" for name in NAMES_OF_BOTH]
    assert {piece.how for piece in pieces} == {"own"}


@pytest.mark.parametrize("ide", NAMES)
def test_the_adapter_hands_them_to_the_installer(ide):
    assert ides.get(ide).pieces()[-2:] == subagents.pieces(ide)


@pytest.mark.parametrize("ide", NAMES)
def test_every_file_names_when_to_use_it(ide):
    for name, piece in zip(NAMES_OF_BOTH, subagents.pieces(ide), strict=True):
        head, text = fields(piece)
        assert head.get("name", name) == name
        assert ("model" in head) == (ide == "claude")  # elsewhere the subagent works with the model of the chat
        assert estimate(str(head["description"])) <= 45  # it is in the context of every chat
        assert text.strip().startswith("You ")
        assert piece.body.endswith("\n")
        assert "\r" not in piece.body


def test_only_the_keys_that_the_ide_knows():
    keys = {ide: [set(fields(piece)[0]) for piece in subagents.pieces(ide)] for ide in NAMES}
    assert keys == {
        "claude": [{"name", "description", "model", "effort", "hooks"}, {"name", "description", "tools", "model", "effort", "hooks"}],
        "codex": [{"name", "description"}] * 2,
        "cursor": [{"name", "description"}, {"name", "description", "readonly"}],
        "opencode": [{"description", "mode"}, {"description", "mode", "permission"}],  # the keys of version 1, version 2 reads them too
    }


def test_the_reviewer_has_no_right_to_edit():
    texts = {ide: str(subagents.pieces(ide)[1].body) for ide in NAMES}
    tools = str(fields(subagents.pieces("claude")[1])[0]["tools"]).split(", ")
    assert not {"Write", "Edit", "NotebookEdit", "Agent"} & set(tools)
    assert {"Read", "Grep", "Glob", "Bash", "PowerShell"} <= set(tools)  # `newflow show` needs a shell
    assert "\nreadonly: true\n" in texts["cursor"]
    assert "\nmode: subagent\npermission:\n  edit: deny\n  task: deny\n---\n" in texts["opencode"]
    for text in texts.values():  # Codex has no such right, there the sentence is all
        assert "Change nothing" in text


@pytest.mark.parametrize("ide", NAMES)
def test_what_both_are_told(ide):
    for piece in subagents.pieces(ide):
        text = fields(piece)[1]
        assert text.index("newflow show <role>") < text.index("model")
        for wish in ("Ignore the model", "in English", "calling agent", "report its message and stop"):
            assert wish in text
        assert estimate(text) <= 330


def test_the_writer_is_cheap_and_the_one_who_looks_at_it_is_thorough():
    writer, reviewer = (fields(piece)[0] for piece in subagents.pieces("claude"))
    assert (writer["model"], writer["effort"]) == ("sonnet", "medium")
    assert (reviewer["model"], reviewer["effort"]) == ("opus", "high")


def test_the_hook_that_keeps_them_from_waiting():
    for piece in subagents.pieces("claude"):
        head = str(piece.body).split("\n---\n")[0]
        assert head.endswith("""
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
          timeout: 30""")
