"""Tests of the Node test runner, and what all the JavaScript runners share."""

import json
import os
import posixpath
import re
import shutil
import tempfile
import time
from collections.abc import Iterable, Iterator, Mapping, Sequence
from fnmatch import fnmatch
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from newflow import proc
from newflow.checks.runners import Case, TestRun, ended, left, merge, repo_path, tail, v8
from newflow.config import Suite

DATA = Path(__file__).parents[2] / "data"
NPM = "npm install --save-dev"
MANAGERS = {"pnpm-lock.yaml": "pnpm add --save-dev", "yarn.lock": "yarn add --dev", "bun.lock": "bun add --dev",
            "bun.lockb": "bun add --dev", "package-lock.json": NPM}
TEST = re.compile(r"(?:.+[._-]test|test-.+|test)\.[cm]?[jt]s")  # what Node itself takes for a test, besides everything in a folder `test`


def run(suite: Suite, where: Path, *, coverage: bool, only: Sequence[str], stop_first: bool, timeout: float,
        env: Mapping[str, str]) -> TestRun:
    began = time.monotonic()
    cwd = where / suite.cwd
    files = sorted({_inner(suite, test).partition("::")[0] for test in only}) or list(_files(suite, cwd))
    files = [name for name in files if (cwd / name).is_file()]
    if not files:  # Node would look for others
        return TestRun(False, [], f"no test files in {', '.join(only or suite.paths) or suite.cwd}\n", 0.0)
    with tempfile.TemporaryDirectory(prefix="newflow-", ignore_cleanup_errors=True) as name:
        folder = Path(name)
        reporter = Path(shutil.copy(DATA / "node_reporter.mjs", folder)).as_uri()
        command = ["node", "--test", f"--test-reporter={reporter}{'?stop' * stop_first}", "--test-reporter-destination=stderr",
                   "--test-reporter=spec", "--test-reporter-destination=stdout"]
        if pattern := title_pattern(only, "^"):
            command.append(f"--test-name-pattern={pattern}")
        env = environment(where, cwd, env)
        done = proc.run([*command, *(re.sub(r"[\[*?{]", r"[\g<0>]", file) for file in files)], cwd,  # they are patterns
                        env=v8.measured(folder, env) if coverage else env, timeout=timeout)
        log = folder / "log"
        result = summary("the Node test runner", suite, where, only, stop_first, _cases(log, where, cwd), log, done, timeout)
        if coverage and not result.broken and not done.timed_out:
            v8.add_lines(result, folder, where, env, left(began, timeout))
    return result


def _files(suite: Suite, cwd: Path) -> Iterator[str]:
    for start in suite.paths or (".",):
        if (cwd / start).is_file():
            yield posixpath.normpath(start)
        for name, folders, files in os.walk(cwd / start):
            folders[:] = sorted(inner for inner in folders if inner not in ("node_modules", ".git"))
            place = Path(name).relative_to(cwd).as_posix()
            for file in sorted(files):
                path = posixpath.normpath(f"{place}/{file}")
                tests = "test" in path.split("/")[:-1] and re.search(r"\.[cm]?[jt]s$", file) and not file.endswith(".d.ts")
                if (tests or TEST.fullmatch(file)) and _belongs(suite, path):
                    yield path


def _cases(log: Path, where: Path, cwd: Path) -> list[Case]:
    cases: dict[str, Case] = {}
    errors: dict[str, str] = {}
    for note in _notes(log):
        if "stderr" in note:
            errors[case_id([note["file"]], where, cwd)] = tail(note["stderr"])
        elif "status" in note:
            name = case_id(note["end"], where, cwd)
            cases[name] = merge(cases.get(name), Case(name, note["status"], note["seconds"], message(note["message"], where, cwd)))
    return [Case(case.id, case.status, case.seconds, errors.get(case.id, case.message)) for case in cases.values()]


# --- for all JavaScript runners: starting ----------------------------------------------------------------------------


def _folders(where: Path, cwd: Path) -> Iterator[Path]:
    """Where a program of the project looks for packages, without what lies outside of the project."""
    for folder in (cwd, *cwd.parents):
        yield folder
        if folder == where:
            break


def installed(package: str, where: Path, cwd: Path) -> Path | None:
    places = (folder / "node_modules" / package for folder in _folders(where, cwd))
    return next((place for place in places if (place / "package.json").is_file()), None)


def program(package: Path) -> list[str]:
    """Started without npx: that takes a copy of another project when this one has none, and goes through cmd.exe on Windows."""
    scripts = manifest(package)["bin"]
    return ["node", str(package / (scripts if isinstance(scripts, str) else next(iter(scripts.values()))))]


def manifest(package: Path) -> dict[str, Any]:
    found: dict[str, Any] = json.loads((package / "package.json").read_text(encoding="utf-8"))
    return found


def missing(packages: Sequence[str], suite: Suite, where: Path) -> TestRun:
    """The run that did not begin, with the command for the package manager of the project."""
    folder, tool = next(((folder, tool) for folder in _folders(where, where / suite.cwd) for lock, tool in MANAGERS.items()
                         if (folder / lock).is_file()), (where / suite.cwd, NPM))
    place = "" if folder == where else f" in {folder.relative_to(where).as_posix()}"
    names = " and ".join(name.rpartition("@")[0] or name for name in packages)
    text = f"{names} {'are' if len(packages) > 1 else 'is'} not installed for this project. Run{place}: {tool} {' '.join(packages)}"
    return TestRun(False, [], f"{text}\n", 0.0, broken=text)


def environment(where: Path, cwd: Path, env: Mapping[str, str]) -> dict[str, str]:
    """With the commands of the installed packages, as `npm test` gives them to the tests."""
    places = [str(folder / "node_modules" / ".bin") for folder in _folders(where, cwd)]
    return {**env, "PATH": os.pathsep.join([*places, env.get("PATH") or os.environ.get("PATH", "")])}


# --- for all JavaScript runners: which tests -------------------------------------------------------------------------


def _inner(suite: Suite, test: str) -> str:
    path, mark, rest = test.partition("::")
    return posixpath.relpath(path, suite.cwd) + mark + rest


def inner_files(suite: Suite, only: Sequence[str]) -> list[str]:
    """Files and folders for the command line, seen from the folder of the suite."""
    return sorted({_inner(suite, test).partition("::")[0] for test in only}) or [posixpath.normpath(path) for path in suite.paths]


def _belongs(suite: Suite, path: str) -> bool:
    """Whether a file, seen from the folder of the suite, is one of its tests."""
    def among(places: Iterable[str]) -> bool:
        return any(place == "." or path == place or path.startswith(f"{place}/") or fnmatch(path, place)
                   for place in map(posixpath.normpath, places))

    return among(suite.paths or (".",)) and not among(suite.exclude)


def escape(text: str) -> str:
    """For a regular expression of JavaScript; Python's own function also escapes what jest takes for a path separator then."""
    return re.sub(r"[$()*+.?\[\\\]^{|}]", r"\\\g<0>", text)


def file_pattern(suite: Suite, only: Sequence[str], start: str, sep: str = "/") -> str:
    """An expression for the files of the suite below `start`, for programs that take expressions instead of files."""
    def either(places: Iterable[str]) -> str:
        return "|".join(escape(place).replace(r"\*", "[^/]*").replace("/", sep) for place in places)

    files = [place for place in inner_files(suite, only) if place != "."]
    without = f"(?!(?:{either(map(posixpath.normpath, suite.exclude))})(?:{sep}|$))" if suite.exclude else ""
    return f"{start}{sep}{without}" + (f"(?:{either(files)})(?:{sep}|$)" if files else "")


def title_pattern(only: Sequence[str], start: str = "(?:^| )") -> str:
    """An expression for the full names of the asked tests, "" when whole files are asked. `summary` drops others that it lets through."""
    names = [test.split("::")[1:] for test in only]
    if not names or not all(names):
        return ""
    return f"{start}(?:{'|'.join(sorted({'(?: > | )'.join(map(escape, name)) for name in names}))})(?: |$)"


# --- for all JavaScript runners: what happened -----------------------------------------------------------------------


def _notes(log: Path) -> Iterator[dict[str, Any]]:
    if log.exists():
        for line in log.read_text(encoding="utf-8").splitlines(keepends=True):
            if line.endswith("\n"):  # else the process was stopped while it wrote this
                yield json.loads(line)


def _unfinished(log: Path) -> list[list[str]]:
    """What had begun and did not end, only the innermost: not the groups around a test."""
    running: dict[tuple[str, ...], None] = {}
    for note in _notes(log):
        if "start" in note:
            running[tuple(note["start"])] = None
        elif "end" in note:
            running.pop(tuple(note["end"]), None)
    return [list(one) for one in running if not any(len(other) > len(one) and other[:len(one)] == one for other in running)]


def case_id(names: Sequence[str], where: Path, cwd: Path) -> str:
    file, *rest = names
    return "::".join([repo_path(where, cwd, file) or file, *rest])


def message(text: str, where: Path, cwd: Path) -> str:
    """The error with the line of the project where it happened, instead of the whole stack."""
    lines = text.strip().splitlines()
    stack = next((number for number, line in enumerate(lines) if line.lstrip().startswith("at ")), len(lines))
    head = "\n".join(lines[:stack]).strip()
    for line in lines[stack:]:
        entry = line.strip().removeprefix("at ").removeprefix("async ")
        place, _, column = (entry.partition(" (")[2].removesuffix(")") or entry).rpartition(":")
        name, _, number = place.rpartition(":")
        if name.startswith("file:///"):
            name = unquote(name[8 if proc.WINDOWS else 7:])
        known = column.isdecimal() and number.isdecimal() and Path(name).is_absolute() and "node_modules" not in name
        if known and (path := repo_path(where, cwd, name)):
            return f"{path}:{number}: {head}"
    return head


def _parts(name: str) -> Iterator[str]:
    """file, file::group, file::group::test"""
    pieces = name.split("::")
    return ("::".join(pieces[:count]) for count in range(1, len(pieces) + 1))


def summary(title: str, suite: Suite, where: Path, only: Sequence[str], stop_first: bool, cases: Sequence[Case], log: Path,
            done: proc.Result, timeout: float) -> TestRun:
    """What the run proves. `cases`: all that the program reported; tests that nobody asked for may be among them."""
    found = {case.id: case for case in cases}
    stuck = [case_id(names, where, where / suite.cwd) for names in _unfinished(log)] if done.timed_out else []
    for name in stuck:
        found[name] = merge(found.get(name), Case(name, "failed", 0.0, f"it {ended(done, timeout)}"))
    asked, around = set(only), {part for test in only for part in _parts(test)}
    wanted = [case for case in found.values()
              if (not only or case.id in around or not asked.isdisjoint(_parts(case.id)))
              and _belongs(suite, posixpath.relpath(case.id.partition("::")[0], suite.cwd))]
    failed = [case for case in found.values() if case.status == "failed"]
    files = [case for case in failed if "::" not in case.id]
    wrong = any(case in failed for case in wanted)
    broken = ""
    if stuck and not wrong:
        broken = f"{', '.join(stuck)} {ended(done, timeout)}, the asked tests may not have run"
    elif done.timed_out and not stuck:
        broken = (f"the tests ended, but their process {ended(done, timeout)}: a timer or a server is still running" if cases
                  else f"{title} did not begin with a test within {timeout:.0f} s:\n{tail(done.out)}")
    elif files and not stuck and all(case in files for case in wanted):
        broken = "\n".join(f"{case.id} cannot be loaded:\n{tail(case.message)}" for case in files)
    elif stop_first and failed and not wrong:
        broken = f"{failed[0].id} failed first and ended the run, the asked tests may not have run"
    elif done.code and not failed:
        broken = f"{title} {ended(done, timeout)}, although no test failed:\n{tail(done.out)}"
    return TestRun(bool(wanted) and not wrong and not broken, wanted, done.out, done.seconds, broken=broken)
