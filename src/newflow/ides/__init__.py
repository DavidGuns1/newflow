"""One adapter per IDE: which files it needs, how to read what it sends, how to answer.

The adapter for an IDE is the object ADAPTER in the module of the same name.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from typing import Any, Protocol, cast

from newflow import paths
from newflow.errors import NewflowError

NAMES = ("claude", "codex", "cursor", "opencode")


@dataclass(frozen=True)
class Event:
    ide: str
    kind: str  # start | prompt | before | after | failed | stop | ignore
    session: str
    cwd: str  # "": the folder in which the IDE has started this process
    tool: str = ""  # edit | shell | search | code | other
    paths: tuple[str, ...] = ()  # edited files; an edit without them is looked up through git
    command: str = ""
    query: str = ""
    output: str = ""  # of a failed command, "" when the owner has stopped it
    first_stop: bool = True  # False when this stop follows our own return
    seconds: float | None = None  # how long the command ran, when the IDE says so
    source: str = ""  # of a start: startup, resume, clear, compact
    prompt: str = ""  # what the owner has written
    agent: str = ""  # id of the subagent that wants to use the tool, or whose script is over
    limit: float | None = None  # seconds that it wants to wait for it. 0: not at all, it goes on in the background


@dataclass
class Reply:
    context: str = ""
    block: str = ""


@dataclass(frozen=True)
class Piece:
    """One change in one project file."""

    path: str
    how: str  # own | block | json
    body: str | dict[str, Any]
    start: str = ""
    end: str = ""


class Adapter(Protocol):
    name: str
    title: str
    manual_ru: str  # what the owner does by hand, empty when nothing
    checked: str  # date and version of the last live run, empty when never run live

    def pieces(self) -> list[Piece]: ...

    def parse(self, payload: dict[str, Any]) -> Event: ...

    def answer(self, event: Event, reply: Reply) -> str:
        """Text for stdout, "" for silence."""


def get(name: str) -> Adapter:
    """Built in, or `adapters/<name>.toml` of this computer."""
    if name in NAMES:
        return cast(Adapter, import_module(f"newflow.ides.{name}").ADAPTER)
    file = paths.home() / "adapters" / f"{name}.toml"
    if Path(name).name != name or not file.is_file():
        raise NewflowError(f"unknown IDE {name!r}", f"Known: {', '.join(NAMES)}.")
    return cast(Adapter, import_module("newflow.ides.custom").load(file))


def pieces(adapter: Adapter, asked: Sequence[str] = ()) -> list[Piece]:
    """`asked`: the setting of this name."""
    from newflow.ides import claude  # late: every hook call loads this module

    return claude.ADAPTER.on_request() if adapter.name in asked and adapter.name == "claude" else adapter.pieces()


def forms(adapter: Adapter) -> list[list[Piece]]:
    """What an installation may have written, the largest first."""
    from newflow.ides import claude

    if adapter.name != "claude":
        return [adapter.pieces()]
    return [claude.ADAPTER.every(), claude.ADAPTER.pieces(), claude.ADAPTER.on_request()]


def text(data: object, *names: str) -> str:
    """The first of these fields that holds a text. An IDE may send less than its documentation promises."""
    values = [data.get(name) for name in names] if isinstance(data, dict) else []
    return next((value for value in values if isinstance(value, str) and value), "")


def seconds(milliseconds: object) -> float | None:
    return milliseconds / 1000 if isinstance(milliseconds, int | float) else None
