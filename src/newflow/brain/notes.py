"""A note is one Markdown file with a flat YAML header. The owner edits it in Obsidian, so reading forgives nearly everything.

`dump` is for new files. A note that exists is changed with `rewrite`, which replaces single keys and leaves the rest of the file alone.
"""

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from newflow import textio
from newflow.errors import NewflowError

Value = str | list[str]

ID = re.compile(r"[LDH]-[0-9]{8}-[0-9]{4}(?:-[0-9]+)?")
ALWAYS = ("id", "type", "status", "scope", "date", "tool", "ru", "keywords", "error", "files", "test", "helped")
WHEN_SET = ("repeats", "supersedes", "superseded_by", "branch", "source")
LABELS = {"symptom": "Symptom", "cause": "Cause", "fix": "Fix", "failed": "Did not work"}


@dataclass
class Note:
    id: str = ""
    type: str = "fix"  # fix | feature | refactor | decision | handoff
    status: str = "active"  # active | outdated, for a handoff open | draft | closed
    scope: str = "project"  # project | general
    date: str = ""
    tool: str = ""
    ru: str = ""
    keywords: list[str] = field(default_factory=list)
    error: str = ""
    files: list[str] = field(default_factory=list)
    test: str = ""
    helped: int = 0
    repeats: str = ""
    supersedes: str = ""
    title: str = ""
    symptom: str = ""
    cause: str = ""
    fix: str = ""
    failed: str = ""
    body: str = ""  # the text outside the four labelled ones
    path: Path | None = None
    general: bool = False  # lies in the vault for all projects
    superseded_by: str = ""
    branch: str = ""  # of a handoff
    source: str = ""  # of a general copy: "<key of the project>/<id of the note>"
    extra: dict[str, str] = field(default_factory=dict)  # keys of the owner and of plugins, with the text after the colon as it stands


def load(path: Path) -> Note:
    text = textio.read_text(path)
    if text is None:
        raise NewflowError(f"{path}: the note is gone")
    return parse(text, path)


def parse(text: str, path: Path | None = None) -> Note:
    """Only a file without a header is refused. A missing key gets its default; without `id` the name of the file is the id."""
    raw, body = _split(text, path)
    note = Note(path=path)
    for name, part in _parts(body).items():
        setattr(note, name, part)
    for key in (*ALWAYS, *WHEN_SET):
        if key in raw:
            setattr(note, key, _like(getattr(note, key), _value(raw.pop(key))))
    for key in ("repeats", "supersedes", "superseded_by"):  # the owner may have made a link of it
        if found := ID.search(getattr(note, key)):
            setattr(note, key, found[0])
    note.id = note.id or (path.stem if path else "")
    if "aliases" in raw and _value(raw["aliases"]) == [note.ru]:
        del raw["aliases"]
    note.extra = raw
    return note


def header(text: str) -> dict[str, Value]:
    """All keys of the header with their values, also of a file that is no note, such as the lesson draft."""
    return {key: _value(raw) for key, raw in _split(text, None)[0].items()}


def dump(note: Note) -> str:
    """The text of a new file. Empty lines inside a labelled text are dropped, because there an empty line ends it."""
    head: dict[str, object] = {key: getattr(note, key) for key in ALWAYS}
    head |= {key: getattr(note, key) for key in WHEN_SET if getattr(note, key)}
    if note.ru and "aliases" not in note.extra:
        head["aliases"] = [note.ru]
    lines = ["---", *(f"{key}: {_written(value)}" for key, value in head.items())]
    lines += [*(f"{key}:{raw}" for key, raw in note.extra.items()), "---", f"# {' '.join(note.title.split())}".rstrip()]
    for name, label in LABELS.items():
        rows = getattr(note, name).strip().split("\n")
        code = code_lines(rows)
        if text := "\n".join(row for number, row in enumerate(rows) if number in code or row.strip()):
            lines.append(f"**{label}:**" + ("\n" if text.startswith(("```", "~~~")) else " ") + text)
    if body := note.body.strip("\n"):
        lines += ["", body]
    return "\n".join(lines) + "\n"


def rewrite(text: str, changes: Mapping[str, str | int | list[str]], path: Path | None = None) -> str:
    """The text of a note with new values for these keys; a missing key is added. Everything else stays character by character."""
    lines = _lines(text)
    newline = "\r\n" if lines and lines[0].endswith("\r\n") else "\n"
    for key, new in changes.items():
        places, end = _header(lines, path)
        first, last = places.get(key, (end, end))
        lines[first:last] = [f"{key}: {_written(new)}{newline}"]
    return "".join(lines)


def code_lines(lines: Sequence[str]) -> set[int]:
    """Numbers of the lines that belong to a code block. A block that never closes is none."""
    marks = [number for number, line in enumerate(lines) if line.lstrip().startswith(("```", "~~~"))]
    return {number for first, last in zip(marks[::2], marks[1::2], strict=False) for number in range(first, last + 1)}


# --- the header

_KEY = re.compile(r"""("[^"\n]*"|'[^'\n]*'|[^\s#][^\n]*?):(?=\s|$)""")


def _lines(text: str) -> list[str]:
    return re.findall(r"[^\n]*\n|[^\n]+", text)  # splitlines() would also split at characters that are part of the text


def _header(lines: Sequence[str], path: Path | None) -> tuple[dict[str, tuple[int, int]], int]:
    """First line of every key and the line after its last one, and the number of the line that closes the header."""
    places: dict[str, tuple[int, int]] = {}
    key = ""
    if lines and lines[0].removeprefix("\ufeff").rstrip() == "---":
        for number, line in enumerate(lines[1:], 1):
            if line.rstrip() in ("---", "..."):
                return places, number
            if line[0] in " \t]" or line.startswith("- ") or line.rstrip() == "-":
                if key and line.strip():
                    places[key] = (places[key][0], number + 1)
            elif found := _KEY.match(line):
                bare = found[1].strip("\"'")
                key = bare if bare in ALWAYS or bare in WHEN_SET else found[1]
                places[key] = (number, number + 1)
            # comments, empty and broken lines belong to nobody
    raise NewflowError(f"{path or 'the text'}: not a note, it has no header between two lines ---", "restore the header from git")


def _split(text: str, path: Path | None) -> tuple[dict[str, str], str]:
    """The text after the colon for every key, and what follows the header."""
    lines = _lines(text.replace("\r\n", "\n"))
    places, end = _header(lines, path)
    raw = {}
    for key, (first, last) in places.items():
        entry = "".join(lines[first:last]).removesuffix("\n")
        found = _KEY.match(entry)
        raw[key] = entry[found.end():] if found else ""
    return raw, "".join(lines[end + 1:])


# --- values: the part of YAML that people and Obsidian use for flat keys

_QUOTED = re.compile(r""""((?:[^"\\]|\\.)*+)"|'((?:[^']|'')*+)'""", re.DOTALL)
_ITEM = re.compile(r"""\s*+((?:"(?:[^"\\]|\\.)*+"|'(?:[^']|'')*+')?+[^,\]]*+)([,\]]?)""", re.DOTALL)
_ESCAPE = re.compile(r"\\(?:\n[ \t]*|x[0-9A-Fa-f]{2}|u[0-9A-Fa-f]{4}|U[0-9A-Fa-f]{8}|.)|(?<![ \t])[ \t]*\n\s*", re.DOTALL)
_ESCAPES = {"0": "\0", "a": "\a", "b": "\b", "t": "\t", "n": "\n", "v": "\v", "f": "\f", "r": "\r", "e": "\x1b",
            "N": "\x85", "_": "\xa0", "L": "\u2028", "P": "\u2029"}
_PLAIN = re.compile(r"[^\W\d_](?:[\w ./()+'=;-]|:(?=[\w:]))*+(?<! )")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_NOT_TEXT = ("true", "false", "yes", "no", "on", "off", "y", "n", "null")
_UNPRINTABLE = re.compile(r"[\x7f-\x9f\u2028\u2029\ufeff\ufffe\uffff]")


def _written(value: object) -> str:
    if isinstance(value, list):
        return f"[{', '.join(map(_written, value))}]"
    text = str(value)
    if isinstance(value, int) or _DATE.fullmatch(text) or (_PLAIN.fullmatch(text) and text.lower() not in _NOT_TEXT):
        return text
    return _UNPRINTABLE.sub(lambda found: f"\\u{ord(found[0]):04x}", json.dumps(text, ensure_ascii=False))


def _like(default: object, found: Value) -> object:
    if isinstance(default, list):
        return [found] if found and isinstance(found, str) else found or []
    text = found if isinstance(found, str) else "\n".join(found)
    if isinstance(default, int):
        return int(text) if re.fullmatch("[0-9]{1,9}", text) else 0
    return text


def _value(raw: str) -> Value:
    """The text after `key:` as YAML reads it. What YAML would refuse comes back as it stands."""
    first, _, rest = raw.partition("\n")
    first = first.strip()
    if re.fullmatch(r"[|>][-+0-9]*", first):
        lines = rest.split("\n")
        depth = min((len(line) - len(line.lstrip(" ")) for line in lines if line.strip()), default=0)
        text = "\n".join(line[depth:] for line in lines).strip("\n")
        return text if first[0] == "|" else _folded(text)
    if first.startswith("["):
        items = _items(raw.strip())
        if items is not None:
            return items
    if not first or first.startswith("#"):
        items = _dashes(rest)
        if items:
            return items
    return _scalar(raw.strip())


def _items(text: str) -> list[str] | None:
    """The items of `[a, "b, c"]`, None when the text only begins with a bracket."""
    items, at, end = [], 1, ","
    while end == ",":
        found = _ITEM.match(text, at)
        assert found  # the pattern matches an empty text as well
        at, end = found.end(), found[2]
        if item := found[1].strip():
            items.append(_scalar(item))
    return items if end == "]" and not _bare(text[at:]) else None


def _dashes(text: str) -> list[str]:
    """The items of a list with one line for each, empty when the text is something else."""
    items: list[list[str]] = []
    depth = 0
    for line in text.split("\n"):
        bare = line.strip()
        indent = len(line) - len(line.lstrip())
        if (bare == "-" or bare.startswith("- ")) and (not items or indent <= depth):
            items.append([bare[1:].strip()])
            depth = indent
        elif items:
            items[-1].append(bare)
        elif bare and not bare.startswith("#"):
            return []
    return [_scalar("\n".join(item)) for item in items]


def _scalar(text: str) -> str:
    quoted = _QUOTED.match(text)
    if quoted and not _bare(text[quoted.end():]):
        if quoted[1] is None:
            return _folded(quoted[2]).replace("''", "'")
        return whole(_ESCAPE.sub(_unescaped, quoted[1]))
    plain = _bare(text)
    return "" if plain in ("~", "null") else plain


def _bare(text: str) -> str:
    """Without comments, on one line."""
    return _folded("\n".join(re.sub(r"(?:^|(?<=\s))#.*", "", line) for line in text.split("\n"))).strip()


def _folded(text: str) -> str:
    """A long value may go on in the next lines: they are joined with a space, an empty line between them is a line break."""
    first, *more = text.split("\n")
    if not more:
        return text
    lines = [first.rstrip(), *(line.strip() for line in more[:-1]), more[-1].lstrip()]
    return re.sub(r"\n+", lambda found: "\n" * (len(found[0]) - 1) or " ", "\n".join(lines))


def _unescaped(found: re.Match[str]) -> str:
    piece = found[0]
    if piece[0] != "\\":
        return "\n" * (piece.count("\n") - 1) or " "
    if piece[1] == "\n":
        return ""
    if len(piece) > 2:
        code = int(piece[2:], 16)
        return chr(code) if code < 0x110000 else "\ufffd"
    return _ESCAPES.get(piece[1], piece[1])


def whole(text: str) -> str:
    """Two halves of an emoji become one character, a lonely half becomes a question mark: no file can hold it."""
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


# --- the text below the header

_LABEL = re.compile(r"(?:[-*] )?\*\*(symptom|cause|fix|did not work)(?::\*\*|\*\*:)[ \t]*(.*)", re.IGNORECASE)
_NAMES = {label.lower(): name for name, label in LABELS.items()}


def _parts(text: str) -> dict[str, str]:
    """Title, labelled texts and the rest as `body`. A label begins its text once, the next label ends it, the last one an empty line."""
    lines = text.split("\n")
    code = code_lines(lines)
    starts: dict[int, tuple[str, str]] = {}
    names = set()
    for number, line in enumerate(lines):
        found = None if number in code else _LABEL.match(line)
        if found and (name := _NAMES[found[1].lower()]) not in names:
            names.add(name)
            starts[number] = name, found[2]
    last = max(starts, default=-1)
    title = next((number for number, line in enumerate(lines[:min(starts, default=len(lines))])
                  if number not in code and (line == "#" or line.startswith("# "))), None)
    parts: dict[str, list[str]] = {"body": []}
    at = "body"
    for number, line in enumerate(lines):
        if number in starts:
            at, line = starts[number]
        elif number == title:
            parts["title"] = [line[1:]]
            continue
        elif number > last and number not in code and not line.strip():
            at = "body"
        parts.setdefault(at, []).append(line)
    return {name: "\n".join(part).strip("\n") if name == "body" else "\n".join(part).strip() for name, part in parts.items()}
