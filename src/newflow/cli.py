"""The command `newflow`. Every hook call passes here, so a module is imported only when it is needed.

A command is a module with `add_arguments(parser)` and `run(args) -> int`. Exit codes: 0 done, 1 refused or failed,
2 wrong usage, 3 still running.
"""

import errno
import io
import os
import sys
from collections.abc import Sequence

from newflow import __version__
from newflow.errors import NewflowError

AI = {
    "install": "set up this project, or repair what is missing",
    "doctor": "what is installed, what works and what it costs",
    "find": 'look for an expert, checklist or command: find "<task>"',
    "show": "print one of them by name, with its folder",
    "map": "print the names of all of them",
    "start": "what was left unfinished here, for an IDE without hooks",
    "recall": 'ask past lessons before a fix: recall "<symptom, cause>"',
    "done": "run the six test levels, save the lesson, commit",
    "pause": "write down what is done and what is left",
}
OWNER = {
    "uninstall": "take the kit out of this project",
    "update": "look through a new version of the library and enable it",
    "approve": "accept weaker rules, or one change without tests",
    "promote": "turn a lesson into a permanent rule",
}
SERVICE = {
    "verify": "check commits, for git and CI",
    "brain": "look through the notes for dead links: brain check",
    "hook": "answer an event of an IDE: hook <ide>",
    "run-checks": "the part of `done` that runs in the background",
}
COMMANDS = {name: (f"newflow.commands.{name.replace('-', '_')}", line) for name, line in {**AI, **OWNER, **SERVICE}.items()}
COMMANDS["hook"] = ("newflow.hooks.entry", SERVICE["hook"])
# Everything but tab and line feed, and the marks that turn the direction of writing
CONTROL = dict.fromkeys([*range(9), *range(11, 32), *range(127, 160), *range(0x202A, 0x202F), *range(0x2066, 0x206A)])


def main(argv: Sequence[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")
            _tame(stream)
    if args[:1] == ["hook"]:
        return _hook(args[1:])
    try:
        code = _command(args)
        if sys.stdout:
            sys.stdout.flush()
        return code
    except NewflowError as error:
        return _fail(error.message, error.hint)
    except KeyboardInterrupt:
        print("newflow: stopped", file=sys.stderr)
        return 1
    except Exception as error:
        if _reader_left(error):
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())  # or Python complains again at its exit
            return 1
        from newflow import paths, textio
        textio.append_error(f"newflow {args[0]}", error)
        return _fail(f"{type(error).__name__}: {error}", f"this is a fault of the kit, see {paths.state() / 'errors.log'}")


def _tame(stream: io.TextIOWrapper) -> None:
    """A name or a note of a foreign project must not move the cursor, or rewrite the line that the owner confirms."""
    write = stream.write
    stream.write = lambda text: write(text.translate(CONTROL))  # type: ignore[method-assign]


def _command(args: list[str]) -> int:
    if not args or args[0] not in COMMANDS:
        return _overview(args)
    import argparse
    from importlib import import_module

    name = args[0]
    path, line = COMMANDS[name]
    try:
        module = import_module(path)
    except ModuleNotFoundError as error:
        if error.name != path:
            raise
        raise NewflowError(f"`{name}` is not part of version {__version__}") from error
    parser = argparse.ArgumentParser(prog=f"newflow {name}", description=line)
    module.add_arguments(parser)
    code: int = module.run(parser.parse_args(args[1:]))
    return code


def _overview(args: list[str]) -> int:
    if args == ["--version"]:
        print(f"newflow {__version__}")
        return 0
    lines = ["usage: newflow <command> [options], details: newflow <command> --help"]
    for title, group in (("", AI), ("only the owner, in a terminal of their own:", OWNER), ("called by the kit itself:", SERVICE)):
        lines += [title, *(f"  {name:<11} {line}" for name, line in group.items())]
    if args in (["-h"], ["--help"]):
        print("\n".join(lines))
        return 0
    print(*([f"newflow: unknown command: {args[0]}"] if args else []), *lines, sep="\n", file=sys.stderr)
    return 2


def _hook(args: list[str]) -> int:
    if len(args) != 1 or args[0].startswith("-"):
        print("usage: newflow hook <ide>", file=sys.stderr)
        return 2
    try:
        from importlib import import_module
        code: int = import_module(COMMANDS["hook"][0]).main(args[0])
        return code
    except Exception as error:  # a broken hook must not stop the IDE, `doctor` shows the record
        from newflow import textio
        textio.append_error(f"hook {args[0]}", error)
        _debug()
        return 0


def _fail(message: str, hint: str) -> int:
    """Masked, because an error may quote what npm or a test has printed."""
    from newflow.mask import mask

    text = "\n".join([f"newflow: {message}", *([f"hint: {hint}"] if hint else [])])
    print(mask(mask(text).translate(CONTROL)), file=sys.stderr)  # a control mark may part a key from a word, or split it
    _debug()
    return 1


def _debug() -> None:
    if os.environ.get("NEWFLOW_DEBUG") == "1":
        import traceback
        traceback.print_exc()


def _reader_left(error: Exception) -> bool:
    """`newflow map | head -5` closes our output. Windows calls that an invalid argument, but names no file."""
    if isinstance(error, BrokenPipeError):
        return True
    return os.name == "nt" and isinstance(error, OSError) and error.errno == errno.EINVAL and error.filename is None
