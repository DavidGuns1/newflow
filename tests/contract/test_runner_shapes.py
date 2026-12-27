"""What the engine, the proof and the mutations read from a test run (architecture, section 8)."""

import inspect
from dataclasses import fields
from importlib import import_module

import pytest

from newflow.checks import runners


def test_fields():
    assert [field.name for field in fields(runners.Case)] == ["id", "status", "seconds", "message"]
    assert [field.name for field in fields(runners.TestRun)] == [
        "ok", "cases", "output", "seconds", "executed", "executable", "by_line", "broken"]
    run = runners.TestRun(True, [], "", 0.0)
    assert (run.executed, run.executable, run.by_line, run.broken) == (None, None, None, "")


@pytest.mark.parametrize("runner", ["pytest", "command", "vitest", "jest", "node", "playwright"])
def test_every_runner_takes_what_the_common_call_passes_on(runner):
    common = inspect.signature(runners.run).parameters
    assert list(common) == ["suite", "where", "coverage", "only", "stop_first", "timeout", "env", "wanted"]
    assert {name: common[name].default for name in ("only", "stop_first", "env", "wanted")} == {
        "only": (), "stop_first": False, "env": {}, "wanted": None}
    own = inspect.signature(import_module(f"newflow.checks.runners.{runner}").run).parameters
    assert {name: value.kind for name, value in own.items()} == {
        name: value.kind for name, value in common.items() if name != "wanted" or runner == "pytest"}  # only there files cost time
