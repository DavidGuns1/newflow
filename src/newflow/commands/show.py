"""`newflow show <name>`: one text of the library as it is, and the folder it lies in. Two texts are our own."""

import argparse
import textwrap
from pathlib import Path

import newflow
from newflow import textio
from newflow.catalog import index
from newflow.errors import NewflowError

# The memory of ECC in the pinned version: its own notes, "instincts" and saved sessions. Two memories would drift apart
MEMORY = frozenset((
    "ck", "continuous-learning", "continuous-learning-v2", "unified-memory",
    "evolve", "instinct-export", "instinct-import", "instinct-status", "learn", "learn-eval", "projects", "promote", "prune",
    "resume-session", "save-session", "sessions",
))
OURS = {"flow": "flow.md", "install": "next.md"}
INSTEAD = """\
This belongs to the memory of ECC, which is not used here. NEWFLOW has one memory, the folder brain/ of the project:
- ask past lessons: newflow recall "<symptom and likely cause>"
- save a lesson: newflow done, it saves the lesson together with the change
- stop in the middle: newflow pause
- see what was left unfinished: newflow start
"""


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("name", help="a name from `newflow find` or `newflow map`; `flow`: how to run a large task; "
                                     "`install`: what is left to do after the installation")
    parser.add_argument("--kind", choices=list(index.PLACES), help="when two kinds have the same name")
    parser.add_argument("--file", help="another file of a skill, such as scripts/run.py")


def run(args: argparse.Namespace) -> int:
    if args.name in OURS:
        print(our_own(args.name), end="")
        return 0
    entry = _entry(args.name, args.kind)
    if entry.source == "ecc" and entry.name in MEMORY:
        print(INSTEAD, end="")
        return 0
    folder = entry.path.parent
    others = [path.relative_to(folder).as_posix() for path in sorted(folder.rglob("*"))
              if path.is_file() and path != entry.path] if entry.kind == "skill" else []
    short = textwrap.shorten(" ".join(others), 400, placeholder=" ...")
    if args.file:
        file = Path(args.file).as_posix()
        if file not in others:  # so no path leads out of the folder
            raise NewflowError(f"{entry.name} has no file {args.file}", f"its files: {short}" if others else "only a skill has more files")
        print(_text(folder / file), end="")
        return 0
    print(f"folder: {folder}", *([f"files: {short}"] if others else []), "", _text(entry.path), sep="\n", end="")
    return 0


def our_own(name: str) -> str:
    return (Path(newflow.__file__).parent / "data" / OURS[name]).read_text(encoding="utf-8")


def _entry(name: str, kind: str | None) -> index.Entry:
    found = index.get(name, kind)
    if not found:
        close = ", ".join(entry.name for entry in index.find(name))
        raise NewflowError(f"the library has no {kind or 'text'} with the name {name}",
                           f"close to it: {close}" if close else "see all names: newflow map")
    entry = found[0]
    if len(found) > 1:
        raise NewflowError(f"{entry.name} is the name of a {' and a '.join(other.kind for other in found)}",
                           f"say which one: newflow show {entry.name} --kind {entry.kind}")
    if entry.held:
        raise NewflowError(f"{entry.name} is held back: {entry.held}",
                           f"only the owner can accept it, after reading it: newflow update --accept {entry.name}")
    return entry


def _text(path: Path) -> str:
    text = textio.read_text(path)
    if text is None:
        raise NewflowError(f"{path} is gone", "delete the folder of this version and run `newflow install` again")
    return text if text.endswith("\n") else text + "\n"
