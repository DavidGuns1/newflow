"""An IDE the kit does not know: its own AI describes it in `~/.newflow/adapters/<name>.toml`. The format is in docs/adapters.md."""

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from newflow import textio
from newflow.errors import NewflowError
from newflow.ides import NAMES, Adapter, Event, Piece, Reply

HINT = "the format is in docs/adapters.md of the NEWFLOW repository"
KINDS = ("start", "after", "failed", "stop")
FIELDS = ("event", "session", "cwd", "tool", "paths", "command", "query", "output", "failed", "seconds", "again")
# Part of a path. Windows drops a dot or a space at the end and knows a second, short name with ~ for every file.
PART = re.compile(r'[^\\/:*?"<>|~\x00-\x1f]*[^\\/:*?"<>|~\x00-\x1f. ]')


class Custom:
    checked = ""

    def __init__(self, name: str, data: Mapping[str, Any]) -> None:
        """Every complaint names the file and the key."""
        file = f"{name}.toml"
        _keys(data, file, ("title", "manual_ru", "events", "fields", "tools", "answers", "files"))
        texts = _texts({key: data[key] for key in ("title", "manual_ru") if key in data}, file, ("title", "manual_ru"), ["title"])
        self.name, self.title, self.manual_ru = name, texts["title"], texts.get("manual_ru", "")
        self.events = _names(data.get("events", {}), f"{file}: events", KINDS)
        self.tools = _names(data.get("tools", {}), f"{file}: tools", ("edit", "shell", "search"))
        self.fields = _texts(data.get("fields", {}), f"{file}: fields", FIELDS, ["event", "session", "cwd"] if self.events else [])
        answers = _texts(data.get("answers", {}), f"{file}: answers", KINDS)
        self.answers = {kind: _template(text, f"{file}: answers: {kind}") for kind, text in answers.items()}
        if "stop" in self.answers and "again" not in self.fields:
            raise _wrong(f"{file}: fields: again", "is missing: without it the AI could be sent back to work without end; "
                                                   "when the IDE has no such field, leave `stop` out of [answers]")
        self.files = _pieces(data.get("files", []), f"{file}: files")

    def pieces(self) -> list[Piece]:
        return list(self.files)

    def parse(self, payload: dict[str, Any]) -> Event:
        found = {field: _dig(payload, path) for field, path in self.fields.items()}
        name, tool = found.get("event"), found.get("tool")
        kind = self.events.get(name, "ignore") if isinstance(name, str) else "ignore"
        if kind == "ignore":
            return Event(self.name, kind, "", "")
        for field in ("session", "cwd"):
            if found[field] in (None, ""):
                raise NewflowError(f"{self.name}.toml: fields: {field}: the event {name!r} has no {self.fields[field]}", HINT)
        session, cwd = str(found["session"]), str(found["cwd"])
        if kind in ("start", "stop"):
            return Event(self.name, kind, session, cwd, first_stop=not found.get("again"))
        if found.get("failed"):
            kind = "failed"
        tool = self.tools.get(tool, "other") if isinstance(tool, str) else "other"
        named = found.get("paths") if tool == "edit" and kind == "after" else None
        paths = [str(Path(cwd, path)) for path in (named if isinstance(named, list) else [named]) if path and isinstance(path, str)]
        seconds = found.get("seconds")
        command, query, output = (_text(found.get(field)) for field in ("command", "query", "output"))
        return Event(self.name, kind, session, cwd, tool, tuple(paths), command, query, output,
                     seconds=seconds if isinstance(seconds, int | float) and not isinstance(seconds, bool) else None)

    def answer(self, event: Event, reply: Reply) -> str:
        text = reply.block if event.kind == "stop" else reply.context
        template = self.answers.get(event.kind) or (self.answers.get("after") if event.kind == "failed" else None)
        if not text or template is None:
            return ""
        return template.replace("{text}", text) if isinstance(template, str) else json.dumps(_filled(template, text))


def load(path: Path) -> Adapter:
    import tomllib  # here, because the built-in adapters must not pay for it
    name = path.stem
    if not re.fullmatch(r"[a-z][a-z0-9_-]*", name) or name in NAMES:
        raise NewflowError(f"{path.name}: the name of the file is the name of the IDE: small latin letters, digits, - and _, "
                           f"but none of {', '.join(NAMES)}", HINT)
    text = textio.read_text(path)
    if text is None:
        raise NewflowError(f"unknown IDE {name!r}: {path} does not exist", f"built in: {', '.join(NAMES)}. Describe yours there, {HINT}")
    try:
        return Custom(name, tomllib.loads(text.removeprefix("\ufeff")))
    except tomllib.TOMLDecodeError as error:
        raise NewflowError(f"{path.name}: {error}", HINT) from error


def _wrong(place: str, why: str) -> NewflowError:
    return NewflowError(f"{place}: {why}", HINT)


def _keys(table: Any, place: str, known: Sequence[str]) -> dict[str, Any]:
    if not isinstance(table, dict):
        raise _wrong(place, "must be a table")
    for key in table:
        if key not in known:
            raise _wrong(f"{place}: {key}", f"unknown key, known are {', '.join(known)}")
    return table


def _texts(table: Any, place: str, known: Sequence[str], needed: Sequence[str] = ()) -> dict[str, str]:
    for key, value in _keys(table, place, known).items():
        if not isinstance(value, str) or not value:
            raise _wrong(f"{place}: {key}", "must be a text in quotes")
    for key in needed:
        if key not in table:
            raise _wrong(f"{place}: {key}", "is missing")
    return dict(table)


def _names(table: Any, place: str, known: Sequence[str]) -> dict[str, str]:
    """What the IDE calls things -> our word for them."""
    found: dict[str, str] = {}
    for key, value in _keys(table, place, known).items():
        for name in value if isinstance(value, list) else [value]:
            if not isinstance(name, str) or not name:
                raise _wrong(f"{place}: {key}", 'must be "name" or ["name", "other name"]')
            if name in found:
                raise _wrong(f"{place}: {key}", f"{name!r} is already named under {found[name]}")
            found[name] = key
    return found


def _template(text: str, place: str) -> Any:
    """The parsed JSON of an answer, or its plain text."""
    if "{text}" not in text:
        raise _wrong(place, "must contain {text}")
    try:
        return json.loads(text)
    except ValueError as error:
        if text.lstrip().startswith(("{", "[")) and not text.lstrip().startswith("{text}"):
            raise _wrong(place, f'is no JSON ({error}); {{text}} stands inside quotes: "{{text}}"') from error
        return text


def _filled(template: Any, text: str) -> Any:
    if isinstance(template, dict):
        return {key: _filled(value, text) for key, value in template.items()}
    if isinstance(template, list):
        return [_filled(value, text) for value in template]
    return template.replace("{text}", text) if isinstance(template, str) else template


def _pieces(rows: Any, place: str) -> list[Piece]:
    if not isinstance(rows, list):
        raise _wrong(place, "write [[files]] with two brackets")
    pieces: list[Piece] = []
    for number, row in enumerate(rows, 1):
        here = f"{place} #{number}"
        how = _texts(row, here, ("path", "how", "body", "start", "end"), ["path", "how", "body"])["how"]
        if how not in ("own", "block", "json"):
            raise _wrong(f"{here}: how", "must be own, block or json")
        for mark in ("start", "end") if how == "block" else ():
            if not row.get(mark, "").strip() or "\n" in row[mark]:
                raise _wrong(f"{here}: {mark}", "a block needs one line that marks its start and one for its end")
        parts = row["path"].split("/")
        if not all(PART.fullmatch(part) and part.casefold() != ".git" for part in parts) or parts[0].casefold() in (".newflow", "brain"):
            raise _wrong(f"{here}: path", "must name a file inside the project, with / and without .., not in .git, .newflow or brain")
        if row["path"].casefold() in (piece.path.casefold() for piece in pieces):
            raise _wrong(f"{here}: path", "is already named above")
        body: str | dict[str, Any] = row["body"]
        if how == "json":
            try:
                body = json.loads(row["body"])
            except ValueError as error:
                raise _wrong(f"{here}: body", f"is no JSON: {error}") from error
            if not isinstance(body, dict):
                raise _wrong(f"{here}: body", "must be a JSON object")
        pieces.append(Piece(row["path"], how, body, row.get("start", ""), row.get("end", "")))
    return pieces


def _dig(data: Any, path: str) -> Any:
    """The value at `a.b.0`, None when there is none."""
    for step in path.split("."):
        if isinstance(data, dict):
            data = data.get(step)
        elif isinstance(data, list) and step.isdecimal() and int(step) < len(data):
            data = data[int(step)]
        else:
            return None
    return data


def _text(value: Any) -> str:
    if value is None or isinstance(value, str):
        return value or ""
    return json.dumps(value, ensure_ascii=False)
