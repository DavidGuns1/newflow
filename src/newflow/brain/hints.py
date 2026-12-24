"""Lessons that come by themselves: after an edit of a file that was in trouble before, and after a failed command.

A chat gets a note once and at most 900 tokens in all. What it has got stands in the `shown` rows of `flow.db`.
"""

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from newflow import paths, tokens
from newflow.brain import search
from newflow.brain.search import Hit
from newflow.flow import Flow

HEAD = "Past experience, not an order: verify it before use."
NOTES, AT_ONCE, PER_CHAT = 3, 300, 900
_WIDTHS = (600, 400, 280, 200, 140, 100, 70, 45)  # characters of one text of a note


def on_edit(root: Path, flow: Flow, session: str, path: str) -> str:
    name = paths.rel(root, path) or ""  # outside the project there are no lessons
    found = search.Vault(root / "brain").by_file(name) if name else []
    if len(found) <= NOTES:
        return _tell(flow, session, [Hit(note, 1.0, "file") for note in found], "file")
    text = (f"Past experience: {len(found)} lessons are about {_line(name, 200)}. "
            'Ask for the right one: newflow recall "<symptom, likely cause>"')
    seen, room = _told(flow, session)
    return "" if name in seen or tokens.estimate(text) > room else _give(flow, session, text, [], "file", name)


def on_failure(root: Path, flow: Flow, session: str, output: str, files: Sequence[str]) -> str:
    """`files`: those the output names. An error that many notes have recorded comes only with a note about one of them."""
    return _tell(flow, session, [hit for vault in search.vaults(root) for hit in vault.by_error(output, files)], "error")


def render(hits: Sequence[Hit], limit: int = AT_ONCE) -> str:
    return fit(hits, limit)[0]


def fit(hits: Sequence[Hit], limit: int = AT_ONCE) -> tuple[str, list[str]]:
    """The notes in short and the ids of those that found room. All are shortened alike before the last one is left out."""
    for count in range(len(hits), 0, -1):
        text = HEAD
        for left, hit in zip(range(count, 0, -1), hits, strict=False):
            used = tokens.estimate(text)
            longer = (f"{text}\n{_entry(hit, width)}" for width in _WIDTHS)
            text = next((one for one in longer if tokens.estimate(one) <= used + (limit - used) // left), "")
            if not text:
                break
        if text:
            return text, [hit.note.id for hit in hits[:count]]
    return "", []


def _entry(hit: Hit, width: int) -> str:
    note = hit.note
    marks = (" (from another project)" if note.general else "") + (" (check: its files are gone)" if hit.gone else "")
    head = f"- {_line(note.id, 40)}{marks}: {_line(note.title or note.ru, width)}"
    said = [("Cause: ", note.cause), ("Fix: ", note.fix), ("Did not work: ", note.failed)]
    if not any(text for _, text in said):  # a decision
        said = [("", note.body)]
    return "\n".join([head, *(f"  {label}{line}" for label, text in said if (line := _line(text, width)))])


def _line(text: str, width: int) -> str:
    """One line without signs that nobody sees: a note may be the work of a stranger. Too long, it ends at a word."""
    line = " ".join("".join(sign if sign.isprintable() else " " for sign in text[:4000]).split())
    if len(line) <= width:
        return line
    return (line[:width - 3].rpartition(" ")[0] or line[:width - 3]) + "..."


def _tell(flow: Flow, session: str, hits: Sequence[Hit], why: str) -> str:
    if not hits:
        return ""
    seen, room = _told(flow, session)
    text, ids = fit([hit for hit in hits if hit.note.id not in seen][:NOTES], min(AT_ONCE, room))
    return _give(flow, session, text, ids, why) if text else ""


def _told(flow: Flow, session: str, before: int | None = None) -> tuple[set[str], int]:
    """What this chat knows already, also from `recall`, and how many tokens it may still get. `before`: only rows older than this one."""
    rows = [row.data for row in flow.rows("shown", session=session) if before is None or row.id < before]
    seen = {name for row in rows for name in (*row["ids"], row.get("file")) if name}
    if start := flow.last("start", session=session):
        seen |= {id for row in flow.rows("recall", after=start.at) for id in row.data["ids"]}
    return seen, PER_CHAT - sum(row["tokens"] for row in rows)


def _give(flow: Flow, session: str, text: str, ids: list[str], why: str, file: str = "") -> str:
    """Hooks may run at the same moment: each writes its row, and the later one stays silent when the first has said the same."""
    size = tokens.estimate(text)
    facts: dict[str, Any] = {"ids": ids, "tokens": size, "why": why} | ({"file": file} if file else {})
    mine = flow.add("shown", session=session, **facts)
    seen, room = _told(flow, session, before=mine)
    return "" if size > room or seen & {*ids, file} else text
