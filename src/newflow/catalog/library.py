"""Third-party texts, once per computer: `library/<name>/<version>/`, and the file `library/<name>/active` with the version in use.

A version is complete, checked and looked through as soon as its folder exists. What the sieve found lies in it as `findings.json`;
whoever hands out texts has to leave out the entries with a finding that is not `weak`.

`library/history.json` holds the versions that every update has replaced, the last one first.
"""

import json
import os
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any

from newflow import paths, textio, tools
from newflow.catalog import filter as sieve
from newflow.catalog.filter import Finding
from newflow.errors import NewflowError

HISTORY = "history.json"
VERSION = re.compile(r"v?\d[\w.+-]*(?<!\.)", re.ASCII)  # the name of a folder, and it comes from the network


def ensure(name: str) -> Path:
    """The version in use. The first call brings the pinned one."""
    version = active(name)
    if version is None:
        pin = _pin(name)
        version = pin["version"]
        download(name, version, pin["url"])
        activate(name, version)
    return _folder(name, version)


def active(name: str) -> str | None:
    """None when nothing usable is switched on."""
    version = (textio.read_text(paths.library(name) / "active") or "").strip()
    return version if VERSION.fullmatch(version) and _folder(name, version).is_dir() else None


def has(name: str, version: str) -> bool:
    return _folder(name, version).is_dir()


def activate(name: str, version: str) -> None:
    if not _folder(name, version).is_dir():
        raise NewflowError(f"{name} {version} is not on this computer")
    textio.write_text(paths.library(name) / "active", f"{version}\n")


def download(name: str, version: str, url: str) -> Path:
    """Bring a version next to the one in use, compare it with that one and look it through. It is not switched on."""
    pin, folder, current = _pin(name), _folder(name, version), active(name)
    pinned = version == pin["version"]
    source = os.environ.get(f"NEWFLOW_SOURCE_{name.upper()}") if pinned else None

    if _is_other(name, version):
        _discard(folder)

    def wanted(file: str) -> bool:
        return file.split("/")[0] in pin["keep"]

    def fill(draft: Path) -> None:
        if source:
            _copy(Path(source), wanted, draft, f"NEWFLOW_SOURCE_{name.upper()}")
        else:
            tools.unpack(url, wanted, draft)

    def inspect(draft: Path) -> None:
        sieve.store(draft, sieve.scan(draft, _folder(name, current) if current else None))

    return tools.bring(folder, fill, pin["digest"] if pinned else "", inspect)


def findings(name: str, version: str | None = None) -> list[Finding]:
    """What the sieve found, by default in the version in use."""
    version = version or active(name)
    return sieve.stored(_folder(name, version)) if version else []


def held(name: str, version: str) -> set[str]:
    """What the sieve holds back in this version: files, and folders of skills."""
    return {finding.entry for finding in findings(name, version) if not finding.weak}


def accept(name: str, version: str, entries: Collection[str]) -> None:
    """The owner has read them: nothing in them counts as suspicious any more."""
    sieve.store(_folder(name, version), [finding for finding in findings(name, version) if finding.entry not in entries])


def switch(versions: Mapping[str, str]) -> None:
    """Switch new versions on with one step, which `back` takes back as a whole."""
    for name, version in versions.items():
        if _is_other(name, version):
            raise NewflowError(f"{name} {version} on this computer is not the content that was checked for this version of the kit",
                               "repeat `newflow update` with the network, it brings the checked one")
    replaced = {name: now for name in versions if (now := active(name))}
    textio.write_json(_history(), [replaced, *steps()])  # first: after a kill in between there is a way back
    for name, version in versions.items():
        activate(name, version)


def back() -> None:
    """To what was in use before the last update."""
    last, *others = steps()
    for name, version in last.items():
        activate(name, version)
    textio.write_json(_history(), others)


def steps() -> list[dict[str, str]]:
    """What the updates have replaced, the last one first. A version that is in use again or gone is no way back."""
    try:
        known = json.loads(textio.read_text(_history()) or "[]")
    except ValueError as error:
        raise NewflowError(f"{_history()} is damaged: {error}", "delete it; only the way back to older versions is lost") from error
    found = [{name: version for name, version in step.items() if version != active(name) and _folder(name, version).is_dir()}
             for step in known]
    return [step for step in found if step]


def old_texts(name: str) -> dict[str, Path]:
    """Entries held back in the version in use, and the version whose text stands in for them. What was new there has none."""
    version = active(name)
    return _old_texts(name, version, _older(name)) if version else {}


def prune(name: str, waiting: str = "") -> None:
    """Remove versions that nobody needs. The one before stays for `back`, and any that has an old text to show, now or after that."""
    now, older = active(name), _older(name)
    if now is None:
        return
    needed = {now, waiting, *older[:1], *(folder.name for folder in _old_texts(name, now, older).values())}
    if older:
        needed |= {folder.name for folder in _old_texts(name, older[0], older[1:]).values()}
    for folder in paths.library(name).iterdir():
        if folder.name not in needed and VERSION.fullmatch(folder.name) and folder.is_dir():
            with suppress(NewflowError):  # another program reads it: the next update removes it
                _discard(folder)


def forget(name: str, version: str) -> None:
    """Put a version away that is not in use. What comes under this number next is brought and looked through anew."""
    if has(name, version):
        _discard(_folder(name, version))


def digest(folder: Path) -> str:
    return tools.digest(folder, without=sieve.FILE)


def _pin(name: str) -> dict[str, Any]:
    known: dict[str, dict[str, Any]] = tools.pins()["libraries"]
    if name not in known:
        raise NewflowError(f"there is no library {name}", f"one of {', '.join(known)}")
    return known[name]


def _folder(name: str, version: str) -> Path:
    if not VERSION.fullmatch(version):
        raise NewflowError(f"{version!r} is not a version of {name}")
    return paths.library(name) / version


def _is_other(name: str, version: str) -> bool:
    """Whether the folder of the pinned version holds something else. It may have come as an update, before anybody had checked it."""
    pin, folder = _pin(name), _folder(name, version)
    return version == pin["version"] and bool(pin["digest"]) and folder.is_dir() and digest(folder) != pin["digest"]


def _history() -> Path:
    return paths.home() / "library" / HISTORY


def _older(name: str) -> list[str]:
    return [step[name] for step in steps() if name in step]


def _old_texts(name: str, version: str, older: Sequence[str]) -> dict[str, Path]:
    """From the last version in use that did not hold the entry back, also when several in a row did."""
    back_there = [(_folder(name, old), held(name, old)) for old in older]
    found = {}
    for entry in sorted(held(name, version)):  # in one order, or the index would be made anew each time
        folder = next((folder for folder, there in back_there if entry not in there), None)
        if folder and (folder / entry).exists():
            found[entry] = folder
    return found


def _discard(folder: Path) -> None:
    """At once and as a whole: half a version must never look like one."""
    with tools._draft(paths.home() / "library") as gone:
        folder.rename(gone)


def _copy(source: Path, wanted: Callable[[str], bool], to: Path, variable: str) -> None:
    if not source.is_dir():
        raise NewflowError(f"{variable} names {source}, which is not a folder")
    for file in source.rglob("*"):
        name = file.relative_to(source).as_posix()
        if not wanted(name):
            continue
        if paths.rel(source, file) != name:  # its real place is another one, whatever kind of link leads there
            raise NewflowError(f"{file} is a link and was refused", f"{variable} must name a folder with real files")
        if file.is_file():
            tools.put(to / name, file.read_bytes(), program=os.access(file, os.X_OK))
