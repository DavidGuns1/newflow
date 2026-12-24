"""Tests of a project with vitest."""

import shutil
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

from newflow import proc
from newflow.checks.runners import TestRun, jest, node
from newflow.config import Suite

PROVIDERS = {"v8": "@vitest/coverage-v8", "istanbul": "@vitest/coverage-istanbul"}


def run(suite: Suite, where: Path, *, coverage: bool, only: Sequence[str], stop_first: bool, timeout: float,
        env: Mapping[str, str]) -> TestRun:
    cwd = where / suite.cwd
    package = node.installed("vitest", where, cwd)
    providers = [name for name, needed in PROVIDERS.items() if node.installed(needed, where, cwd)]
    if not package:
        return node.missing(["vitest", *[PROVIDERS["v8"]] * (coverage and not providers)], suite, where)
    if coverage and not providers:  # it has to have the version of vitest itself
        return node.missing([f"{PROVIDERS['v8']}@{node.manifest(package)['version']}"], suite, where)
    with tempfile.TemporaryDirectory(prefix="newflow-", ignore_cleanup_errors=True) as name:
        folder = Path(name)
        reporter = shutil.copy(node.DATA / "running.cjs", folder)
        command = [*node.program(package), "run", "--passWithNoTests", "--reporter=default", "--reporter=json",
                   f"--outputFile.json={folder / 'report'}", f"--reporter={reporter}"]
        if stop_first:
            command.append("--bail=1")
        if titles := node.title_pattern(only, "^"):
            command.append(f"--testNamePattern={titles}")
        if coverage:  # thresholds are for all tests together, this may be a part of them
            command += ["--coverage.enabled", "--coverage.reporter=json", f"--coverage.reportsDirectory={folder / 'coverage'}",
                        "--coverage.reportOnFailure", "--coverage.allowExternal", "--coverage.thresholds=false"]
            if len(providers) == 1:
                command.append(f"--coverage.provider={providers[0]}")
        for place in suite.exclude:
            command += [f"--exclude={place}", f"--exclude={place.rstrip('/')}/**"]
        # parts of paths: it runs a file in another folder of this name too, `summary` leaves it out
        command += [f"{place}/" if (cwd / place).is_dir() else place for place in node.inner_files(suite, only) if place != "."]
        done = proc.run(command, cwd, env=node.environment(where, cwd, {"CI": "1", **env}), timeout=timeout)
        return jest.finish("vitest", suite, where, only, stop_first, folder, done, timeout, coverage)
