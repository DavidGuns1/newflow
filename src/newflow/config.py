"""Settings: `.newflow/config.toml` of a project and `config.toml` of this computer."""

from dataclasses import MISSING, asdict, dataclass, fields, is_dataclass
from pathlib import Path
from typing import Any, get_args, get_origin

from newflow import paths, textio
from newflow.errors import NewflowError

CHOICES = {
    "runner": ("pytest", "vitest", "jest", "node", "playwright", "command"),
    "tool": ("ruff", "mypy", "tsc", "eslint", "semgrep", "gitleaks", "command"),
    "updates": ("ask", "off"),
}
ON_REQUEST = ("claude",)  # its hooks see what the owner writes
FILE = ".newflow/config.toml"
LISTS = ("static", "unit", "integration", "contract", "e2e")
RARE = ("git_lock", "asked")  # stand in the file only where they differ from what is usual
VERSION = ".newflow/version"  # of the kit that wrote its files in the project last
HEAD = """\
# Settings of NEWFLOW for this project.
# Limits, and the checks and test commands already listed here, change only through `newflow approve` of the owner.
# Adding another [[static]], [[unit]], [[integration]], [[contract]] or [[e2e]] is free, and so is a command that has to run before the
# tests, for example a build: before = ["npm run build"].

"""


@dataclass(frozen=True)
class Suite:
    runner: str
    paths: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    cwd: str = "."
    python: str = ""  # how to start Python, "" = find out
    command: str = ""  # this and the two reports are for runner "command"
    junit: str = ""
    lcov: str = ""
    before: tuple[str, ...] = ()  # commands to run first, e.g. a build
    env: tuple[str, ...] = ()  # "NAME=value"


@dataclass(frozen=True)
class Analyser:
    tool: str
    cwd: str = "."
    paths: tuple[str, ...] = ()
    command: str = ""


@dataclass(frozen=True)
class Limits:
    unit_lines: int = 80
    mutation_killed: int = 60
    mutants: int = 50
    minutes: int = 15


@dataclass(frozen=True)
class Config:
    main: str = ""
    language: str = "ru"
    share: bool = True
    brain_in_git: bool = True
    git_lock: bool = True  # False: nothing guards the main branch and GitHub checks nothing, because others work there without the kit
    asked: tuple[str, ...] = ()  # IDEs in which a chat works with the kit only after the words of the owner, see hooks/asked.py
    limits: Limits = Limits()
    static: tuple[Analyser, ...] = ()
    unit: tuple[Suite, ...] = ()
    integration: tuple[Suite, ...] = ()
    contract: tuple[Suite, ...] = ()
    e2e: tuple[Suite, ...] = ()
    ci_setup: tuple[str, ...] = ()  # in the file: [ci] setup


@dataclass(frozen=True)
class Machine:
    updates: str = "ask"


@dataclass(frozen=True)
class _Ci:
    setup: tuple[str, ...] = ()


def load(root: Path) -> Config | None:
    """None: the kit is not installed here.

    The kit writes beside this file. A link would lead those files out of the project, so everything that asks for settings stops at one.
    """
    file = root / FILE
    for step in (file.parent, file):
        if paths.is_link(step):
            raise NewflowError(f"{step} is a link, and NEWFLOW does not work through one", "put a real folder or file in its place")
    text = textio.read_text(file)
    return None if text is None else parse(text)


def parse(text: str) -> Config:
    data = _toml(text, FILE)
    ci: _Ci = _convert(_Ci, data.pop("ci", {}), f"{FILE}: ci")
    if "ci_setup" in data:
        raise NewflowError(f"{FILE}: ci_setup: unknown key", "write it as [ci] with setup = [...]")
    config: Config = _convert(Config, {**data, "ci_setup": list(ci.setup)}, FILE)
    if unknown := [name for name in config.asked if name not in ON_REQUEST]:
        raise NewflowError(f"{FILE}: asked: {unknown[0]!r} cannot wait for the words of the owner", f"possible: {', '.join(ON_REQUEST)}")
    return config


def extended(text: str, more: Config) -> str:
    """The file with the rows of `more` at its end. TOML lets a list go on there, and what people have written stays as it is."""
    rows = {name: [_changed(row) for row in getattr(more, name)] for name in LISTS}
    data: dict[str, object] = {name: found for name, found in rows.items() if found}
    if more.ci_setup and "ci" not in _toml(text, FILE):
        data["ci"] = {"setup": more.ci_setup}
    return f"{text.rstrip()}\n\n{textio.dump_toml(data)}".lstrip() if data else text


def dumps(config: Config) -> str:
    data: dict[str, object] = {}
    for field in fields(Config):
        value = getattr(config, field.name)
        if field.name == "limits":
            data["limits"] = asdict(value)
        elif field.name == "ci_setup":
            data |= {"ci": {"setup": value}} if value else {}
        elif field.name in RARE:
            data |= {field.name: value} if value != field.default else {}
        elif not isinstance(value, tuple):
            data[field.name] = value
        elif value:  # an empty list in the file would forbid adding [[unit]] by hand
            data[field.name] = [_changed(row) for row in value]
    return HEAD + textio.dump_toml(data)


def _changed(row: Suite | Analyser) -> dict[str, object]:
    return {field.name: getattr(row, field.name) for field in fields(row) if getattr(row, field.name) != field.default}


def machine() -> Machine:
    file = paths.home() / "config.toml"
    settings: Machine = _convert(Machine, _toml(textio.read_text(file) or "", str(file)), str(file))
    return settings


def _toml(text: str, name: str) -> dict[str, Any]:
    import tomllib  # here, because a hook in a project without the kit must not pay for it
    try:
        return tomllib.loads(text.removeprefix("\ufeff"))
    except tomllib.TOMLDecodeError as error:
        raise NewflowError(f"{name}: {error}", "write paths with /, a backslash starts an escape in TOML") from error


_KINDS = {str: "a text in quotes", bool: "true or false", int: "a whole number"}


def _convert(kind: Any, value: Any, place: str) -> Any:
    """The TOML value as the type of a dataclass field. `place` starts with the file and names the key."""
    if is_dataclass(kind):
        return _table(kind, value, place)
    if get_origin(kind) is tuple:
        item = get_args(kind)[0]
        if not isinstance(value, list):
            raise NewflowError(f"{place}: must be a list", f"write [[{place.split()[-1]}]]" if is_dataclass(item) else 'write ["a", "b"]')
        return tuple(_convert(item, row, f"{place} #{number}") for number, row in enumerate(value, 1))
    if type(value) is not kind:  # not isinstance: true is an int for Python
        raise NewflowError(f"{place}: must be {_KINDS[kind]}")
    return value


def _table(kind: Any, value: Any, place: str) -> Any:
    if not isinstance(value, dict):
        raise NewflowError(f"{place}: must be a table")
    known = {field.name: field for field in fields(kind)}
    found = {}
    for name, item in value.items():
        if name not in known:
            raise NewflowError(f"{place}: {name}: unknown key", f"known keys: {', '.join(known)}".replace("ci_setup", "ci"))
        found[name] = _convert(known[name].type, item, f"{place}: {name}")
        if name in CHOICES and item not in CHOICES[name]:
            raise NewflowError(f"{place}: {name}: unknown value {item!r}", f"one of {', '.join(CHOICES[name])}")
    for name, field in known.items():
        if field.default is MISSING and name not in found:
            raise NewflowError(f"{place}: {name} is missing", f"one of {', '.join(CHOICES[name])}")
    return kind(**found)
