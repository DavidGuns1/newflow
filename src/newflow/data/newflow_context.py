"""The pytest plugin of NEWFLOW. It works in the Python of the project: 3.9 or newer, without NEWFLOW.

It writes down at once what happens to every test, because after a crash or a time limit pytest itself reports nothing. And it tells
coverage which test is running, also in the programs that this test starts. These programs get the time to write down their last lines
(`sitecustomize.py`) before a test stops them, and before the whole run ends. Its files lie next to it, in a folder made for one run.
"""

from __future__ import annotations

import functools
import itertools
import json
import os
import signal
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from time import monotonic, sleep  # these very ones, even when a test replaces them
from typing import Any

import pytest

HERE = Path(__file__).parent
PROGRAMS = str(HERE / "start")  # where the other programs find `sitecustomize.py`
START = Path.cwd()
ONLY = frozenset(json.loads((HERE / "only").read_text(encoding="utf-8")))  # ids or their beginnings; empty: all tests
LOG = (HERE / "log").open("a", encoding="utf-8")
ASK = (HERE / "ask").open("wb", buffering=0)  # the number of the newest question to all measured programs
NUMBERS = itertools.count(1)
ASKING = threading.Lock()
HANGING: set[Path] = set()  # programs that gave no answer in their time: nobody waits for them again
if sys.platform != "win32":  # with one of these a program ends, or the starter of a program that is stopped harder then
    ENDS = [(number,) for number in (signal.SIGKILL, signal.SIGTERM, signal.SIGINT, signal.SIGQUIT, signal.SIGHUP)]

for stream in (sys.stdout, sys.stderr):  # only these two: a variable of the environment would change the programs under test as well
    stream.reconfigure(encoding="utf-8", errors="backslashreplace", line_buffering=True)  # type: ignore[union-attr]


def note(**what: Any) -> None:
    LOG.write(json.dumps(what) + "\n")
    LOG.flush()


def place(path: str | Path) -> str:
    try:
        return Path(os.path.relpath(path, START)).as_posix()
    except ValueError:  # on another drive
        return Path(path).as_posix()


@pytest.hookimpl(hookwrapper=True)  # goes around pytest-cov, which starts in this hook
def pytest_load_initial_conftests(early_config: pytest.Config, args: list[str]) -> Iterator[None]:
    options = early_config.known_args_namespace
    if hasattr(options, "no_cov"):
        options.no_cov = True
        args.append("--no-cov")
    if hasattr(options, "numprocesses"):
        args.append("-n0")
    early_config.pluginmanager.register(Watch(early_config.rootpath), "newflow-watch")
    yield


class Watch:
    def __init__(self, root: Path) -> None:
        self.root = root  # where the ids of pytest begin; ours begin in the folder where it was started
        self.now = ""
        self.coverage: Any = None
        if (HERE / "rc").exists():
            import coverage
            note(coverage=coverage.version_info[:3])
            if coverage.version_info < (7, 10, 3):
                raise pytest.UsageError("coverage is too old")
            self.coverage = coverage.Coverage.current()
            keep_last_lines()

    def name(self, nodeid: str) -> str:
        path, mark, rest = nodeid.partition("::")
        return place(self.root / path) + mark + rest

    def switch(self, name: str) -> None:
        if self.coverage and name != self.now:
            self.coverage.switch_context(name)
            self.coverage.set_option("run:context", name)
            os.environ["COVERAGE_PROCESS_CONFIG"] = self.coverage.config.serialize()  # what a new process measures itself with
        self.now = name

    def pytest_collectstart(self, collector: pytest.Collector) -> None:
        note(load=self.name(collector.nodeid))

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        if not report.passed:
            self.result(report, "load", 0.0)

    def pytest_collection_modifyitems(self, config: pytest.Config, items: list[pytest.Item]) -> None:
        if ONLY:
            config.hook.pytest_deselected(items=[item for item in items if not self.wanted(item)])
            items[:] = [item for item in items if self.wanted(item)]

    def wanted(self, item: pytest.Item) -> bool:
        name = self.name(item.nodeid)
        parts = name.partition("[")[0].split("::")
        return name in ONLY or any("::".join(parts[:count]) in ONLY for count in range(1, len(parts) + 1))

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_protocol(self, item: pytest.Item) -> Iterator[None]:
        name = self.name(item.nodeid)
        note(start=name)
        self.switch(name)
        yield
        self.switch("")

    @pytest.hookimpl(hookwrapper=True)
    def pytest_fixture_setup(self, fixturedef: pytest.FixtureDef[Any]) -> Iterator[None]:
        name = self.now
        if fixturedef.scope != "function":
            self.switch("")  # it runs in the first test that needs it, but all the others depend on it as well
        yield
        self.switch(name)

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        self.result(report, report.when or "", report.duration)

    @pytest.hookimpl(trylast=True)  # the last fixtures are taken down in this hook as well
    def pytest_sessionfinish(self) -> None:
        if self.coverage:
            ask_for_last_lines()  # what a test has left running is stopped with us

    def result(self, report: pytest.TestReport | pytest.CollectReport, when: str, seconds: float) -> None:
        note(test=self.name(report.nodeid), when=when, outcome=report.outcome, seconds=seconds, message=message(report))


def message(report: pytest.TestReport | pytest.CollectReport) -> str:
    if report.passed:
        return ""
    if isinstance(report.longrepr, tuple):  # skipped: file, line, reason
        return str(report.longrepr[2])
    crash = getattr(report.longrepr, "reprcrash", None)
    if not crash:
        return report.longreprtext
    entries: Any = report.longrepr.reprtraceback.reprentries  # type: ignore[union-attr]
    last = (getattr(entries[-1], "reprfileloc", None) if entries else None) or crash  # `crash` itself may lie inside of unittest
    return f"{place(START / last.path)}:{last.lineno}: {crash.message}"


# --- programs that a test stops hard ---------------------------------------------------------------------------------


def keep_last_lines() -> None:
    changes: list[tuple[Any, str, Callable[..., Any]]] = [(subprocess.Popen, "__init__", with_our_start), (os, "kill", after_last_lines)]
    if sys.platform == "win32":
        import _winapi  # subprocess and multiprocessing both stop their programs through it, elsewhere through `os.kill`
        changes.append((_winapi, "TerminateProcess", after_last_lines))
    else:
        changes.append((os, "killpg", after_last_lines))
    for owner, name, change in changes:
        setattr(owner, name, change(getattr(owner, name)))


def after_last_lines(stop: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(stop)
    def ask_and_stop(*args: Any) -> Any:
        if sys.platform == "win32" or args[1:] in ENDS:
            ask_for_last_lines()
        return stop(*args)

    return ask_and_stop


def ask_for_last_lines() -> None:
    """Every measured program writes down what it has executed up to now, not only the one to stop: that may just be the starter of the
    one that does the work."""
    with ASKING:
        number = b"%d" % next(NUMBERS)
        ASK.seek(0)
        ASK.write(number)
        waiting = [file for file in HERE.glob("alive-*") if file not in HANGING]
        end = monotonic() + 5  # for a program that hangs
        for _ in range(500):  # counted as well: some libraries stop also this clock
            waiting = [file for file in waiting if silent(file, number)]
            if not waiting or monotonic() > end:
                break
            sleep(0.01)
        HANGING.update(waiting)


def silent(file: Path, number: bytes) -> bool:
    """The program of this file runs and has not answered yet."""
    try:
        if file.read_bytes() == number:
            return False
        if sys.platform == "win32":
            file.unlink()  # refused as long as the program runs, because it keeps this file open
        else:
            import fcntl
            with file.open("rb") as other:
                fcntl.flock(other, fcntl.LOCK_SH | fcntl.LOCK_NB)  # refused as well, because the program has locked it
    except OSError as error:
        return isinstance(error, (PermissionError, BlockingIOError))
    return False


def with_our_start(start: Callable[..., None]) -> Callable[..., None]:
    """A test may give its program a PYTHONPATH of its own; Python has to find `sitecustomize.py` there as well."""
    @functools.wraps(start)
    def add_and_start(program: Any, *args: Any, **kwargs: Any) -> None:
        if len(args) <= 10:  # else `env` is given by its place, and this program goes without
            kwargs["env"] = added(kwargs.get("env"))
        start(program, *args, **kwargs)

    return add_and_start


def added(env: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    given = os.environ if env is None else env
    places = os.fsdecode(given.get("PYTHONPATH", ""))
    if "COVERAGE_PROCESS_CONFIG" not in given or PROGRAMS in places.split(os.pathsep):
        return env
    return {**given, "PYTHONPATH": os.pathsep.join(filter(None, [PROGRAMS, places]))}
