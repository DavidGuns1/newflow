"""Newer releases of the libraries and of the kit: found and looked through in the background, switched on only by the owner.

`state/updates.json` holds for each name: `at`, when the last answer came (or the first question went out), `failed`, why the last look did
not come to an end, `version`, the newest release that is old enough and newer than ours, and `held`, how many texts the sieve holds back.
`commits` has every release newer than ours: `sha`, the commit that its tag names, `seen`, since when this computer knows that, and
`exchanged`, whether the tag named another one before. `commit` is the one of the newer kit.

A release has to wait three days from `seen` on, not from its date on GitHub: a tag can be moved after that date.
"""

import json
import re
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from newflow import __version__, config, paths, proc, textio, tools
from newflow.catalog import library
from newflow.errors import NewflowError

KIT, REPOSITORY = "newflow", "DavidGuns1/newflow"
QUARANTINE = 3 * 86_400  # seconds; a harmful release is mostly noticed by then
SILENCE = 14 * 86_400
PATIENCE = 60  # seconds for one question to git
TAG = re.compile(r"v?\d{1,4}(?:\.\d{1,4}){1,3}", re.ASCII)  # it gets into every chat, and into a command that the owner copies


def check() -> None:
    """For the background, where nobody sees the output: a fault of the kit is recorded here."""
    try:
        look()
    except Exception as error:
        textio.append_error("updates", error)
        raise


def look() -> None:
    """Ask for newer releases, bring those of the libraries next to the versions in use and look them through. Nothing is switched on.

    No network or an odd answer is no fault of the kit, so that only gets into updates.json.
    """
    if _off():
        return
    for name in (*tools.pins()["libraries"], KIT):
        current = _current(name)
        if current is None:  # `newflow install` brings the first one
            continue
        known = _entry(name)
        try:
            known |= {**_newer(name, current, known), "at": time.time(), "failed": ""}
        except NewflowError as error:
            # What follows in quotes may be a name out of the archive: a stranger has chosen it, and an AI reads this in `doctor`
            known["failed"] = re.split("['\"]", error.message)[0].strip()[:200]
        textio.write_json(_file(), {**_known(), name: known})


def versions() -> dict[str, str]:
    """What is newer than ours, by name. Nothing when the owner has switched the question off."""
    if _off():
        return {}
    found = {name: (known["version"], _current(name)) for name, known in _known().items()}
    return {name: version for name, (version, current) in found.items()
            if current and tools.numbers(version) > tools.numbers(current) and (name == KIT or library.has(name, version))}


def waiting() -> str:
    """What the owner has not decided on yet, "" for nothing. `doctor` shows it, so it changes nothing."""
    known = _known()
    found = {name: version for name, version in versions().items() if left(name) != version}
    held = sum(known[name]["held"] for name in found)
    more = f" (suspicious, held back: {held})" if held else ""
    return f"new versions: {', '.join(f'{name} {version}' for name, version in found.items())}{more}" if found else ""


def start_line() -> str:
    """One line for the AI to pass on, at most once a day. Every chat asks for it at its start."""
    told, today = paths.state() / "updates.told", time.strftime("%Y-%m-%d")
    if textio.read_text(told) == today or not (line := waiting()):
        return ""
    textio.write_text(told, today)
    return f"Tell the owner to run `newflow update` in their own terminal, {line}"


def silence() -> str:
    """Whose last answer is two weeks old, and why. "" when all is well."""
    late = {name: known for name, known in _known().items() if time.time() - known["at"] > SILENCE}
    return "" if _off() else "; ".join(
        f"{name}: no answer about newer versions since {time.strftime('%Y-%m-%d', time.localtime(known['at']))}"
        f"{', the last try: ' if known['failed'] else ''}{known['failed']}" for name, known in late.items())


def failures() -> dict[str, str]:
    """Whose last look did not come to an end, and why."""
    return {name: known["failed"] for name, known in _known().items() if known["failed"]}


def notable(name: str) -> dict[str, dict[str, Any]]:
    """What `commits` has of releases that still wait or were exchanged. Only what is newer than ours and not older than the one offered."""
    known, current = _entry(name), _current(name) or ""
    return {tag: commit for tag, commit in known["commits"].items()
            if commit["sha"] and (commit["exchanged"] or _young(commit))
            and tools.numbers(current) < tools.numbers(tag) >= tools.numbers(known["version"])}


def kit_commit() -> str:
    """What the tag of the newer kit has named for three days."""
    return str(_entry(KIT)["commit"])


def leave(versions: Mapping[str, str]) -> None:
    """The owner went back from these. They are not announced again, only shown when the owner asks."""
    textio.write_json(_file(), _known() | {name: {**_entry(name), "left": version} for name, version in versions.items()})


def left(name: str) -> str:
    return str(_known().get(name, {}).get("left", ""))


def _newer(name: str, current: str, known: dict[str, Any]) -> dict[str, object]:
    """What the tags name gets into `known` at once: it counts also when a later step fails."""
    pin, commits, ready = tools.pins()["libraries"].get(name), known["commits"], list[str]()
    repository = "/".join(pin["url"].split("/")[3:5]) if pin else REPOSITORY
    found = _releases(repository)
    found |= dict.fromkeys(commits.keys() - found.keys(), "")  # withdrawn, which is as much a change of the content as any other
    for tag, sha in found.items():
        if tools.numbers(tag) <= tools.numbers(current):
            continue
        if pin and tag == pin["version"]:  # the kit knows what has to be in it
            ready.append(tag)
            continue
        seen = commits.get(tag)
        if not seen or seen["sha"] != sha:
            if known["version"] in (tag, tag.removeprefix("v")):
                known |= {"version": "", "held": 0}
            if seen and known.get("left") == tag:  # the owner went back from something else
                del known["left"]
            library.forget(name, tag)
            commits[tag] = {"sha": sha, "seen": time.time(), "exchanged": bool(seen)}
        commits[tag]["seen"] = min(commits[tag]["seen"], time.time())  # from the future: the clock was wrong
        if sha and not _young(commits[tag]):
            ready.append(tag)
    version = max(ready, key=tools.numbers, default="")
    if pin is None or not version:
        return {"version": version.removeprefix("v"), "held": 0, "commit": commits[version]["sha"] if version and not pin else ""}
    url = pin["url"] if version == pin["version"] else f"https://codeload.github.com/{repository}/tar.gz/{commits[version]['sha']}"
    try:
        library.download(name, version, url)
    except NewflowError as error:  # the address names a commit, which tells nobody the version
        raise NewflowError(f"{version}: {error.message}", error.hint) from error
    library.prune(name, version)  # one that waited until now, and that the owner never switched on
    return {"version": version, "held": len(library.held(name, version))}


def _young(commit: Mapping[str, Any]) -> bool:
    seen: float = commit["seen"]
    return time.time() - seen < QUARANTINE


def _releases(repository: str) -> dict[str, str]:
    """Tags and the commits they name now. Git has no limit on such questions, as the API of GitHub has, and needs no login."""
    url = f"https://github.com/{repository}"
    # No helper and no window may ask for a password: GitHub wants one for a repository that is gone
    answer = proc.run(["git", "-c", "credential.helper=", "ls-remote", "--tags", url], paths.home(),
                      env={"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": ""}, timeout=PATIENCE)
    if answer.code:
        end = f"gave no answer within {PATIENCE} seconds" if answer.timed_out else f"ended with code {answer.code}"
        raise NewflowError(f"git ls-remote {url} {end}")
    named = {ref.removeprefix("refs/tags/"): sha for sha, _, ref in (line.partition("\t") for line in answer.out.splitlines())}
    # A signed tag is an object of its own, the line with ^{} names its commit
    found = {tag: named.get(f"{tag}^{{}}", sha) for tag, sha in named.items() if TAG.fullmatch(tag)}
    for tag, sha in found.items():
        if not re.fullmatch("[0-9a-f]{40}", sha):
            raise NewflowError(f"{url} did not name the commit of {tag}")
    return found


def _current(name: str) -> str | None:
    return __version__ if name == KIT else library.active(name)


def _off() -> bool:
    return config.machine().updates == "off"


def _file() -> Path:
    return paths.state() / "updates.json"


def _entry(name: str) -> dict[str, Any]:
    return {"at": time.time(), "failed": "", "version": "", "held": 0, "commit": "", "commits": {}, **_known().get(name, {})}


def _known() -> dict[str, Any]:
    """A damaged file is as good as none: the next look writes it anew."""
    try:
        known = json.loads(textio.read_text(_file()) or "{}")
    except (ValueError, NewflowError):
        return {}
    return known if isinstance(known, dict) else {}
