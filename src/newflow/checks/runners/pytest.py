"""Tests of a Python project: its own pytest and its own coverage, watched by `data/newflow_context.py`."""

import json
import os
import posixpath
import re
import shlex
import shutil
import tempfile
import time
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from newflow import paths, proc
from newflow.checks.runners import STATUS, Case, TestRun, ended, left, merge, tail
from newflow.config import Suite

DATA = Path(__file__).parents[2] / "data"
PACKAGES = 'pytest "coverage>=7.10.3"'  # the first coverage that measures the programs a test starts
OWN_PYTHON = f"uv venv, then uv pip install {PACKAGES} and the packages of this project"
FOREIGN = {".git", "node_modules", "__pycache__", "site-packages"}
ARGUMENTS = 6000  # characters; uv and poetry may be .cmd files, and cmd.exe takes no more than 8000
# ctrace: the other core forgets which test executed a line when an earlier one did too. The exceptions are those of coverage itself without
# the comment `pragma: no cover`: whoever writes the code must not decide what needs no test.
SETTINGS = r"""[run]
core = ctrace
patch = subprocess, _exit
sigterm = true
[report]
exclude_lines =
    ^\s*(((async )?def .*?)?[\])]+(\s*->.*?)?:\s*)?\.\.\.\s*(#|$)
    ^\s*if (typing\.)?TYPE_CHECKING:
"""


@dataclass
class Log:
    """What the plugin wrote down. Its ids begin in the folder of the suite, these ones in the project."""

    cases: dict[str, Case] = field(default_factory=dict)
    ran: int = 0  # tests that were started
    running: str = ""  # the one that did not end
    loading: str = ""
    coverage: list[int] = field(default_factory=list)


def run(suite: Suite, where: Path, *, coverage: bool, only: Sequence[str], stop_first: bool, timeout: float,
        env: Mapping[str, str], wanted: Collection[str] | None = None) -> TestRun:
    began = time.monotonic()
    cwd = where / suite.cwd
    files = _files(suite, cwd, only)
    if files is None:
        return TestRun(False, [], f"nothing of this exists: {', '.join(only or suite.paths)}\n", 0.0)
    python = interpreter(suite, where)
    with tempfile.TemporaryDirectory(prefix="newflow-", ignore_cleanup_errors=True) as name:
        folder = Path(name)
        shutil.copy(DATA / "newflow_context.py", folder)
        (folder / "only").write_text(json.dumps([_inner(suite, test) for test in only]), encoding="utf-8")
        command = [*python, "-m"]
        ours = [name]
        if coverage:
            (folder / "start").mkdir()  # apart from the plugin, which must be the one of this run: a test may start a run as well
            shutil.copy(DATA / "sitecustomize.py", folder / "start")
            ours.append(str(folder / "start"))
            (folder / "rc").write_text(SETTINGS, encoding="utf-8")
            command += ["coverage", "run", "--rcfile", str(folder / "rc"), "--data-file", str(folder / "data"), "-m"]
        command += ["pytest", "-p", "newflow_context", "--color=no", "--tb=short", f"--maxfail={int(stop_first)}"]
        command += ["--continue-on-collection-errors"] * (not stop_first)
        command += [f"--ignore-glob={path}" for path in suite.exclude] + files
        env = {**env, "PYTHONPATH": _before("PYTHONPATH", os.pathsep.join(ours), env)}
        programs = (cwd / python[0]).parent
        if (programs.parent / "pyvenv.cfg").is_file():  # as in an activated environment: tests start its commands by their names
            env["PATH"] = _before("PATH", str(programs), env)
        done = proc.run(command, cwd, env=env, timeout=timeout)

        log = _read(folder / "log", suite)
        if log and log.running:
            how = f"it {ended(done, timeout)}" if done.timed_out else f"the whole test process {ended(done, timeout)} in this test"
            log.cases[log.running] = merge(log.cases.get(log.running), Case(log.running, "failed", 0.0, how))
        result = TestRun(False, list(log.cases.values()) if log else [], done.out, done.seconds)
        result.broken = _broken(log, done, timeout, install_command(python, where, named=bool(suite.python)))
        if coverage and log and not (result.broken or log.running):
            _add_lines(result, suite, where, [*python, str(DATA / "coverage_lines.py")], folder, env, left(began, timeout), wanted)
    result.ok = not (done.code or result.broken) and bool(result.cases) and all(case.status != "failed" for case in result.cases)
    return result


# --- starting --------------------------------------------------------------------------------------------------------


def _before(variable: str, folder: str, env: Mapping[str, str]) -> str:
    return os.pathsep.join(filter(None, [folder, env.get(variable) or os.environ.get(variable)]))


def _outer(suite: Suite, test: str) -> str:
    path, mark, rest = test.partition("::")
    return posixpath.normpath(posixpath.join(suite.cwd, path)) + mark + rest


def _inner(suite: Suite, test: str) -> str:
    path, mark, rest = test.partition("::")
    return posixpath.relpath(path, suite.cwd) + mark + rest


def _files(suite: Suite, cwd: Path, only: Sequence[str]) -> list[str] | None:
    """What pytest has to load; the plugin chooses the tests in it. None: nothing of it exists, and without names pytest would take all."""
    def existing(names: Sequence[str]) -> list[str]:
        return [name for name in names if (cwd / name.partition("::")[0]).exists()]

    files = existing(sorted({_inner(suite, test).partition("::")[0] for test in only}) or suite.paths)
    if not files and (only or suite.paths):
        return None
    return files if len(" ".join(files)) < ARGUMENTS else existing(suite.paths)


def interpreter(suite: Suite, where: Path) -> list[str]:
    """How to start the Python in which the project works."""
    cwd = where / suite.cwd
    env = proc.environment()
    if suite.python:
        return [suite.python] if proc.find(suite.python, cwd, env) else shlex.split(suite.python.replace("\\", "/"))
    for folder in (cwd, *cwd.parents):
        for lock, tool in (("uv.lock", "uv"), ("poetry.lock", "poetry")):
            if (folder / lock).is_file():
                return [tool, "run", "python"]
        for name in (".venv", "venv"):
            program = folder / name / ("Scripts/python.exe" if proc.WINDOWS else "bin/python")
            if program.is_file():
                return [str(program)]
        if folder == where:
            break
    return ["python" if proc.WINDOWS or not proc.find("python3", cwd, env) else "python3"]  # python3 on Windows leads into a shop


def install_command(python: Sequence[str], where: Path, named: bool = False) -> str:
    """The Python of the computer serves every project, and on Linux and macOS it takes no packages: only settings that name it get them."""
    if python[0] in ("python", "python3") and not named:
        return OWN_PYTHON
    tool = {"uv": "uv add --dev", "poetry": "poetry add --group dev"}.get(Path(python[0]).stem)
    if tool is None:
        program = Path(python[0])
        name = program.relative_to(where).as_posix() if program.is_relative_to(where) else python[0]
        name = f'"{name}"' if " " in name else name
        # an environment that uv has made has no pip, and uv is on every computer with the kit
        tool = " ".join([name, *python[1:], "-m pip install"]) if python[1:] else f"uv pip install --python {name}"
    return f"{tool} {PACKAGES}"


# --- what happened ---------------------------------------------------------------------------------------------------


def _read(file: Path, suite: Suite) -> Log | None:
    """None: pytest did not come as far as our plugin."""
    if not file.exists():
        return None
    log = Log()
    for line in file.read_text(encoding="utf-8").splitlines(keepends=True):
        if not line.endswith("\n"):
            break  # the process was stopped while it wrote this
        note = json.loads(line)
        if "load" in note:
            log.loading = _outer(suite, note["load"])
        elif "start" in note:
            log.running = _outer(suite, note["start"])
            log.ran += 1
        elif "coverage" in note:
            log.coverage = note["coverage"]
        else:
            name = _outer(suite, note["test"])
            if note["outcome"] in STATUS:  # and not `rerun` of a plugin that gives a test another chance
                log.cases[name] = merge(log.cases.get(name), Case(name, note["outcome"], note["seconds"], note["message"]))
            if note["when"] == "teardown":
                log.running = ""
    return log


def _broken(log: Log | None, done: proc.Result, timeout: float, install: str) -> str:
    """Why this run proves nothing, "" when its tests say it all."""
    if log is None:
        if re.search(r"No module named '?(coverage|pytest)\b", done.out):
            return f"pytest or coverage is not installed for this project. Run: {install}"
        return f"pytest did not start, the command {ended(done, timeout)}:\n{tail(done.out)}"
    if log.coverage and log.coverage < [7, 10, 3]:
        version = ".".join(map(str, log.coverage))
        return f"coverage {version} of this project cannot measure the programs that tests start. Run: {install}"
    failed = [case for case in log.cases.values() if case.status == "failed"]
    if done.timed_out and not log.running:
        if log.ran:
            return f"the tests ended, but their process did not end within {timeout:.0f} s: a thread or a server is still running"
        return f"loading {log.loading} did not end within {timeout:.0f} s"
    if failed and not log.ran:
        return "\n".join(f"{case.id} cannot be loaded:\n{tail(case.message)}" for case in failed)
    if done.code not in (0, 5) and not failed:  # 5: there are no tests
        return f"pytest {ended(done, timeout)}, although no test failed:\n{tail(done.out)}"
    return ""


# --- lines -----------------------------------------------------------------------------------------------------------


def _add_lines(result: TestRun, suite: Suite, where: Path, command: Sequence[str], folder: Path, env: Mapping[str, str],
               timeout: float, wanted: Collection[str] | None) -> None:
    root = os.path.realpath(where)  # coverage knows files by their real names
    # A file that no test has loaded is known only if it stands here, and each costs about 13 ms: minutes in a project with thousands
    files = _sources(Path(root)) if wanted is None else (str(Path(root, name)) for name in wanted if name.endswith(".py"))
    (folder / "files").write_text(json.dumps(list(files)), encoding="utf-8")
    done = proc.run([*command, str(folder), root], where / suite.cwd, env=env, timeout=timeout)
    if done.code:
        result.broken = f"the executed lines are not known, coverage {ended(done, timeout)}:\n{tail(done.out)}"
        return
    known = {case.id for case in result.cases}
    everyone = {case.id for case in result.cases if case.status != "skipped"}
    result.executed, result.executable, result.by_line = {}, {}, {}
    for path, found in json.loads((folder / "lines").read_text(encoding="utf-8")).items():
        name = paths.rel(where, path)
        if name is None:
            continue
        result.executed[name] = set(found["executed"])
        result.executable[name] = set(found["executable"])
        result.by_line[name] = {}
        for contexts, lines in found["tests"]:
            tests = {_outer(suite, context) for context in contexts}
            result.by_line[name].update(dict.fromkeys(lines, tests if tests <= known else everyone))  # else: executed outside of a test


def _sources(root: Path) -> Iterator[str]:
    """The Python files of the project, without the packages that are installed in it."""
    for name, folders, files in os.walk(root):
        folder = Path(name)
        folders[:] = [inner for inner in folders if inner not in FOREIGN and not (folder / inner / "pyvenv.cfg").exists()]
        yield from (str(folder / file) for file in files if file.endswith(".py"))
