"""Lines that Node processes executed: the test program itself and every Node program that the tests start."""

import json
import os
import shutil
from collections.abc import Mapping
from pathlib import Path

from newflow import proc
from newflow.checks.runners import TestRun, ended, repo_path, tail
from newflow.checks.runners.istanbul import code_lines

DATA = Path(__file__).parents[2] / "data"


def measured(folder: Path, env: Mapping[str, str]) -> dict[str, str]:
    """An environment in which every Node process writes into `folder` what it executes, also one that is stopped by force."""
    script = Path(shutil.copy(DATA / "v8take.cjs", folder)).as_posix()
    options = env.get("NODE_OPTIONS") or os.environ.get("NODE_OPTIONS", "")
    (folder / "v8").mkdir()
    return {**env, "NODE_V8_COVERAGE": str(folder / "v8"), "NODE_OPTIONS": f'{options} --require "{script}"'.strip()}


def add_lines(result: TestRun, folder: Path, where: Path, env: Mapping[str, str], timeout: float) -> None:
    """Files that no Node process has loaded are left out: whether a browser ran them is not known here."""
    root = os.path.realpath(where)  # Node knows files by their real names
    done = proc.run(["node", str(DATA / "v8lines.mjs"), str(folder / "v8"), root, str(folder / "lines")], where,
                    env={**env, "NODE_OPTIONS": "", "NODE_V8_COVERAGE": ""}, timeout=timeout)
    if done.code:
        result.broken = f"the executed lines are not known, the reader of the V8 coverage {ended(done, timeout)}:\n{tail(done.out)}"
        result.ok = False
        return
    result.executed, result.executable = {}, {}
    for file, executed, executable in json.loads((folder / "lines").read_text(encoding="utf-8")):
        if name := repo_path(where, where, file):
            code = code_lines(Path(file).read_text(encoding="utf-8", errors="replace"))
            result.executed[name], result.executable[name] = code & set(executed), code & set(executable)
