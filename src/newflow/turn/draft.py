"""The draft of the current lesson, `.newflow/local/lesson.md`: the script makes it, the AI fills it in, `done` makes a note of it."""

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from newflow import textio
from newflow.brain import notes, store
from newflow.brain.notes import Note
from newflow.errors import NewflowError
from newflow.flow import Flow

NAME = ".newflow/local/lesson.md"
CHANGES = ("fix", "feature", "refactor")
WORDS = 120
LISTED = 10  # errors, and lessons
RUSSIAN = re.compile("[а-яё]", re.IGNORECASE)
ERRORS = "# error: the message this lesson is about, if there was one: the part that few other errors have. From this list:"
SHOWN = "# helped: ids of the lessons from this list that helped"
EMPTY = f"""\
---
# Fill this in, then run `newflow done`. Lines with # up here are only for you.
# Below: a title after the #, then the text. In English, at most {WORDS} words together.
# change: fix, feature or refactor
change:
# note: lesson, or decision (why this way and not another)
note: lesson
# scope: project, or general when it is about a library, a tool or a system and not about this project
scope: project
# ru: one sentence in Russian, as the owner would say it
ru:
# keywords: English and Russian words that somebody would search for, colloquial ones too: [pay, tap, кнопка, не нажимается]
keywords: []
{ERRORS}
error:
{SHOWN}
helped: []
# repeats: id of the old lesson when the same trouble came back. supersedes: id of a lesson that is wrong now
repeats:
supersedes:
# proof: the test that notices a change, for each style, markup, settings and migration file: ["src/a.css=tests/e2e/a.spec.ts::name"]
proof: []
---
#
**Symptom:**
**Cause:**
**Fix:**
**Did not work:**
"""


@dataclass(frozen=True)
class Draft:
    text: str
    change: str
    kind: str  # lesson | decision
    helped: list[str]  # ids
    proof: dict[str, str]  # file -> test
    note: Note  # only what the AI writes


def path(root: Path) -> Path:
    return store.place(root / ".newflow", "local", "lesson.md")


def create(root: Path, flow: Flow) -> Path:
    """Make the draft. As long as nobody has written into it, its lists of errors and lessons are brought up to date."""
    file = path(root)
    text = textio.read_text(file)
    if text is None or _untouched(text):
        since = flow.settled_at()
        errors = [error for row in reversed(flow.rows("failure", after=since)) for error in reversed(row.data["errors"])]
        ids = [id for kind in ("recall", "shown") for row in flow.rows(kind, after=since) for id in row.data["ids"]]
        lessons = [f"{note.id} {note.title}" for id in list(dict.fromkeys(ids))[-LISTED:] if (note := store.find(root, id))]
        quoted = [json.dumps(_line(error)[:300], ensure_ascii=False) for error in errors]  # may be copied into the header as it is
        fresh = EMPTY.replace(ERRORS, _listed(ERRORS, list(dict.fromkeys(quoted))[:LISTED])).replace(SHOWN, _listed(SHOWN, lessons))
        textio.write_text(file, notes.whole(fresh))
    return file


def load(root: Path) -> Draft | None:
    """None when there is no draft, or nobody has written into it."""
    text = textio.read_text(path(root))
    if text is None or _untouched(text):
        return None
    try:
        return parse(text)
    except NewflowError as error:
        raise NewflowError(f"{NAME} has lost its header between two lines ---",
                           "Delete the file and run `newflow done`: it makes a new one.") from error


def parse(text: str) -> Draft:
    head, note = notes.header(text), notes.parse(text)
    change, kind = (_line(" ".join(_list(head.get(key, "")))) for key in ("change", "note"))
    return Draft(
        text, change, kind or "lesson", helped=_split(_list(head.get("helped", ""))), proof=pairs(_list(head.get("proof", ""))),
        note=Note(scope=note.scope, ru=note.ru, keywords=_split(note.keywords), error=note.error, repeats=note.repeats,
                  supersedes=note.supersedes, title=note.title, symptom=note.symptom, cause=note.cause, fix=note.fix, failed=note.failed,
                  body=note.body))


def pairs(named: Iterable[str]) -> dict[str, str]:
    """`file=test`. What has no `=` comes back without a test, and `problems` tells."""
    return {file.strip(): test.strip() for file, _, test in (_line(pair).partition("=") for pair in named)}


def problems(root: Path, draft: Draft) -> list[str]:
    """Everything that is missing or wrong, so that one correction is enough."""
    note = draft.note
    parts = (note.symptom, note.cause, note.fix, note.failed, note.body)
    words = sum(len(part.split()) for part in (note.title, *parts))
    is_fix = draft.change == "fix" and draft.kind == "lesson"
    ids = [("helped", id) for id in draft.helped] + [("repeats", note.repeats), ("supersedes", note.supersedes)]
    checks = [
        (draft.change in CHANGES, f"change: one of {', '.join(CHANGES)}"),
        (draft.kind in ("lesson", "decision"), "note: lesson or decision"),
        (note.scope in ("project", "general"), "scope: project or general"),
        (RUSSIAN.search(note.ru), "ru: one sentence in Russian, as the owner would say it"),
        (RUSSIAN.search(" ".join(note.keywords)), "keywords: English and also Russian words, or the owner's question finds nothing"),
        (note.title, "title: one line in English after the #"),
        (note.cause and note.fix if is_fix else any(parts), "text: a fix needs **Cause:** and **Fix:**" if is_fix else "text: it is empty"),
        (words <= WORDS, f"text: {words} words, at most {WORDS} are allowed"),
        *((not id or store.find(root, id), f"{key}: there is no note {id}, `newflow recall` shows the ids") for key, id in ids),
    ]
    return [problem for fine, problem in checks if not fine] + unpaired(draft.proof)


def unpaired(proof: Mapping[str, str]) -> list[str]:
    return [f"proof: {file or test!r} must be file=test" for file, test in proof.items() if not (file and test)]


def drop(root: Path, text: str) -> None:
    """Delete the draft, unless somebody has written another one since."""
    file = path(root)
    now = textio.read_text(file)
    if now is not None and (now == text or _untouched(now)):
        file.unlink()


def _untouched(text: str) -> bool:
    return re.sub(r"^#   .*\n", "", text.replace("\r\n", "\n"), flags=re.MULTILINE) == EMPTY


def _listed(title: str, lines: list[str]) -> str:
    return "\n".join([title, *(f"#   {_line(line)}" for line in lines)])


def _line(text: str) -> str:
    return " ".join(text.split())


def _list(value: notes.Value) -> list[str]:
    return value if isinstance(value, list) else [value] if value else []


def _split(items: list[str]) -> list[str]:
    """Also takes `a, b` without brackets."""
    return list(dict.fromkeys(word for item in items for part in item.split(",") if (word := _line(part))))
