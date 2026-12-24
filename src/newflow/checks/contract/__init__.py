"""The interface that others rely on: what the code offers, what changed in it, and what such a change must bring along.

A snapshot maps names for people to entries. A name is the kind and an address: `python function shop.cart.total`,
`http GET /orders/{id}`, `cli shop export --format`, `table orders.total`. The code is read, never run.
What the script does not find, the AI keeps in `.newflow/contract/manual.toml`:

    "http GET /orders/{id}" = "One order"                                                 # describes an entry of the code,
                                                                                          # however that writes the parameter
    "queue order.paid" = { signature = "id, total", about = "Sent after the payment" }    # adds an entry
"""

import json
import re
import time
import tomllib
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from functools import cache
from importlib import import_module
from pathlib import PurePosixPath

from newflow.checks.changes import TOOL_FOLDERS
from newflow.checks.report import Step

MANUAL = ".newflow/contract/manual.toml"
# File name or extension -> the module here that reads it: `entries(files: Mapping[str, bytes]) -> Iterable[tuple[str, Entry]]`.
# It gets all its files at once, sorted by path. When two languages know the same table, the first one here keeps the plain name.
LANGUAGES = {".sql": "sql", ".prisma": "sql", ".py": "python", "pyproject.toml": "python",
             **dict.fromkeys((".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"), "javascript")}
ASIDE = {"tests", "test", "__tests__", "e2e", "docs", "examples",
         "node_modules", "vendor", "site-packages", ".venv", "venv", "dist", "build", *TOOL_FOLDERS}
NEXT_JS = re.compile(r"(?:^|(?<=/))(?:app/(?:.*/)?route|pages/api/.*)\.[jt]sx?$")  # folders are the address: app/docs/route.ts is /docs
DESCRIBED = ("http", "cli")
PARAMETER = re.compile(r"\{[^{}]*\}|<[^<>]*>|\[\[?[^\[\]]*\]\]?|(?<=/):\w+")  # {id}, <int:id>, [id], [[...id]], :id
UNREADABLE = "unreadable"
UNSURE = "unsure "  # begins the names of places


@dataclass(frozen=True)
class Entry:
    kind: str  # first word of its name; "unreadable" for a file whose interface is unknown
    signature: str  # what others rely on
    about: str  # description, "" = none; of an unreadable file the reason
    where: str  # "path:first-last" is code that runs when a test uses it; "path:line" a declaration, which runs on import


@dataclass(frozen=True)
class Diff:
    added: list[str]
    changed: list[str]
    removed: list[str]
    undescribed: list[str]  # new and changed routes and commands without a description


def snapshot(read: Callable[[str], bytes | None], paths: Iterable[str]) -> dict[str, Entry]:
    files: dict[str, dict[str, bytes]] = {}
    for path in sorted(paths):
        place = PurePosixPath(path)
        language = LANGUAGES.get(place.name) or LANGUAGES.get(place.suffix)
        if language and not _aside(place) and (content := read(path)) is not None:
            files.setdefault(language, {})[path] = content
    found: dict[str, Entry] = {}
    for language in dict.fromkeys(LANGUAGES.values()):
        if language in files:
            for key, entry in import_module(f"{__name__}.{language}").entries(files[language]):
                _add(found, key, entry)
    _add_manual(found, read(MANUAL))
    return found


def unreadable(path: str, line: int, reason: str) -> tuple[str, Entry]:
    """Takes the place of the entries of a file. It fails the step, unless the file was like that before."""
    return f"{UNREADABLE} {path}", Entry(UNREADABLE, "", reason, f"{path}:{line}")


def unsure(path: str, line: int, name: str, reason: str) -> tuple[str, Entry]:
    """A place that may belong to the interface while the rest of its file is certain. Always a note: honest work must not wait for it."""
    return f"{UNSURE}{path} {name}", Entry(UNREADABLE, "", reason, f"{path}:{line}")


def _aside(path: PurePosixPath) -> bool:
    """Tests, documentation, settings of tools and code of others: nobody relies on them through this project."""
    name, folders = path.name, NEXT_JS.sub("", str(path)).split("/")[:-1]
    return (not ASIDE.isdisjoint(folders) or name.startswith("test_") or name in ("tests.py", "conftest.py")
            or path.stem.endswith(("_test", ".test", ".spec", ".min", ".d")))


def _add(found: dict[str, Entry], key: str, entry: Entry) -> None:
    """Never lose an entry: two programs of one repository may both answer `GET /health`, a property may have a setter."""
    if key in found and _file(found[key]) != _file(entry):
        key += f" ({_file(entry)})"
    if first := found.get(key):
        both = dict.fromkeys(signature for signature in (first.signature, entry.signature) if signature)
        entry = replace(entry, signature=" | ".join(both), about=first.about or entry.about)
    found[key] = entry


def _add_manual(found: dict[str, Entry], content: bytes | None) -> None:
    """The code is the better witness: a line of the AI never replaces what was found there."""
    try:
        lines = tomllib.loads((content or b"").decode("utf-8-sig"))
    except (ValueError, RecursionError) as error:
        found.update([unreadable(MANUAL, 1, str(error))])
        return
    routes: dict[str, list[str]] = {}
    for name, entry in found.items():
        if entry.kind == "http":
            routes.setdefault(_address(name), []).append(name)
    for key, value in lines.items():
        same = routes.get(_address(key), [])
        name = same[0] if key not in found and len(same) == 1 else key
        told = {"about": value} if isinstance(value, str) else value
        if len(key.split()) < 2 or not isinstance(told, dict) or not told.keys() <= {"signature", "about"} \
                or not all(isinstance(text, str) for text in told.values()):
            problem = f'{key!r}: write "<kind> <name>" = "description", or = {{ signature = "...", about = "..." }}'
        elif name in found:
            found[name] = replace(found[name], about=found[name].about or told.get("about", ""))
            continue
        elif "signature" in told:
            found[key] = Entry(key.split()[0], told["signature"], told.get("about", ""), MANUAL)
            continue
        else:
            problem = f"{key!r} is not in the code: remove the line, or give it a signature to add it"
        found[f"{UNREADABLE} {MANUAL} {key}"] = Entry(UNREADABLE, "", problem, MANUAL)


def _address(route: str) -> str:
    """The same for `/orders/{id}`, `/orders/<int:number>/`, `/orders/:id` and `/orders/[id]`."""
    return PARAMETER.sub("{}", route).rstrip("/")


def _file(entry: Entry) -> str:
    return entry.where.rpartition(":")[0] or entry.where


def to_json(entries: Mapping[str, Entry]) -> str:
    """The text of interface.json. One line per entry and no line numbers: a pull request shows exactly what changed."""
    rows = [f"  {_json(key)}: {_json({'signature': entry.signature, 'about': entry.about, 'file': _file(entry)})}"
            for key, entry in sorted(entries.items())]
    return "{\n" + ",\n".join(rows) + "\n}\n"


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False).encode(errors="backslashreplace").decode()  # half an emoji becomes \ud83d


def compare(old: Mapping[str, Entry], new: Mapping[str, Entry]) -> Diff:
    """Only signatures count: moved code and better descriptions are no change."""
    before, now = ({key: entry for key, entry in side.items() if entry.kind != UNREADABLE} for side in (old, new))
    added = sorted(now.keys() - before.keys())
    changed = sorted(key for key in now.keys() & before.keys() if now[key].signature != before[key].signature)
    undescribed = [key for key in sorted(added + changed) if now[key].kind in DESCRIBED and not now[key].about]
    return Diff(added, changed, sorted(before.keys() - now.keys()), undescribed)


def step(old: Mapping[str, Entry], new: Mapping[str, Entry], *, tests: Iterable[str] = (),
         executed: Mapping[str, Collection[int]] = {}) -> Step:
    """Judge the difference. `tests`: the texts of the test files of the contract level that passed; `executed`: path -> lines they ran.

    That the tests of the level pass is not checked here.
    """
    begun = time.monotonic()
    diff, texts = compare(old, new), list(tests)
    found = dict(sorted(Counter(entry.kind for entry in new.values() if entry.kind != UNREADABLE).items()))
    notes = ["found: " + (", ".join(f"{count} {kind}" for kind, count in found.items())
                          or f"nothing. What the script does not recognise belongs in {MANUAL}")]
    failures: list[str] = []
    for key, entry in sorted(new.items()):
        if entry.kind == UNREADABLE:
            harmless = key in old or key.startswith(UNSURE)
            unknown = "" if entry.where == MANUAL else "cannot be read, its interface is unknown: "
            (notes if harmless else failures).append(f"{entry.where}: {unknown}{entry.about}")
    for key in diff.undescribed:
        failures.append(f"{key} has no description. Write a docstring, a help text or a comment above it at {new[key].where}, "
                        f'or a line in {MANUAL}: {_json(key)} = "what it does"')
    for key in diff.changed:
        change = f"was {_short(old[key].signature)}, is {_short(new[key].signature)}"
        if _ran(new[key].where, executed) or any(_named(key, text) for text in texts):
            notes.append(f"changed: {key}: {change}")
        else:
            failures.append(f"{key} changed, and no contract test names it or runs it ({new[key].where}): {change}")
    notes += [f"removed: {key} {_short(old[key].signature)}".rstrip() for key in diff.removed]
    facts = {"found": found, "added": diff.added, "changed": diff.changed, "removed": diff.removed, "interface": to_json(new)}
    return Step("contract", not failures, facts, failures, notes, time.monotonic() - begun)


def _short(signature: str) -> str:
    return signature if len(signature) <= 300 else signature[:300] + "..."


def _ran(where: str, executed: Mapping[str, Collection[int]]) -> bool:
    path, _, lines = where.rpartition(":")
    first, dash, last = lines.partition("-")
    return bool(dash) and any(int(first) <= line <= int(last) for line in executed.get(path, ()))


def _named(key: str, test: str) -> bool:
    """Whether a test speaks of an entry: it asks its address, or uses the words of its name."""
    kind, _, name = key.partition(" (")[0].partition(" ")
    said = _words(test)
    if kind == "http":
        method, _, route = name.partition(" ")
        signs = {method, method.lower(), *(("fetch", "urlopen") if method == "GET" else ())}  # these two ask with GET when nobody says more
        return (method in ("ANY", "WEBSOCKET") or not said.isdisjoint(signs)) and _asked(route, test)
    words = [word for word in WORD.findall(name if kind in ("cli", "table") else name.rpartition(" ")[2]) if not word.startswith("__")]
    if kind == "cli":
        return said.issuperset(words[1:] or words)  # a test inside the process does not name the program
    if kind == "table":
        return said.issuperset(words[-2:])
    return bool(words) and words[-1] in said and (len(words) == 1 or not said.isdisjoint(words[:-1]))


WORD = re.compile(r"\w+|--?\w[\w-]*")
ADDRESS = re.compile(r"/[^\s\"'`?#]*")


@cache
def _words(test: str) -> frozenset[str]:
    return frozenset(WORD.findall(test))


@cache
def _addresses(test: str) -> list[list[str]]:
    return [_parts(address) for address in set(ADDRESS.findall(test))]


def _parts(address: str) -> list[str]:
    return [part for part in address.split("/") if part]


def _asked(route: str, test: str) -> bool:
    """`/orders/{id}` is asked by "/orders/5", also behind a host or a prefix that the code of the route does not show."""
    wanted = _parts(route)
    if not wanted:
        return any(f"{quote}/{quote}" in test for quote in "\"'`")
    return any(len(parts) >= len(wanted) and all(want == part or not {"{", "<", ":", "[", "(", "*"}.isdisjoint(want)
                                                 for want, part in zip(wanted, parts[-len(wanted):], strict=True))
               for parts in _addresses(test))
