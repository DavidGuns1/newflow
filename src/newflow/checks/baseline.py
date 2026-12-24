"""`.newflow/baseline.json`: errors and failing tests from before the installation. They hold nobody, everything else does."""

import json
import os
import time
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from newflow import gitx
from newflow.checks import runners, static
from newflow.checks.analysers import Finding, Identity
from newflow.checks.static import NEVER
from newflow.config import Config
from newflow.errors import NewflowError
from newflow.mask import mask

VERSION = 1
FIELDS = ("tool", "rule", "path", "text")


@dataclass(frozen=True)
class Baseline:
    known: Mapping[Identity, int]  # -> how often it was there
    failing: frozenset[str]  # ids of tests without secrets; only the path for a file that could not be loaded

    def forgives(self, findings: Iterable[Finding]) -> list[Finding]:
        """What remains to be repaired: of several equal findings the last ones, as many as came to the old ones."""
        seen = Counter[Identity]()
        new = []
        for finding in findings:
            seen[finding.identity] += 1
            if finding.tool in NEVER or seen[finding.identity] > self.known.get(finding.identity, 0):
                new.append(finding)
        return new

    def knows(self, test: str) -> bool:
        return mask(test) in self.failing


def make(root: Path, config: Config) -> dict[str, Any]:
    """The state of the project now. NewflowError when an analyser does not run: its old errors would all count as new later."""
    commit = gitx.head(root) or ""
    counts = Counter(finding.identity for finding in static.findings(root, config.static) if finding.tool not in NEVER)
    failing, broken = _tests(root, config)
    return {"version": VERSION, "commit": commit,
            "findings": [{**dict(zip(FIELDS, identity, strict=True)), "count": count} for identity, count in sorted(counts.items())],
            "tests": sorted(failing), "broken": broken}


def load(text: str | None) -> Baseline:
    """None, a project without the file, forgives nothing."""
    if text is None:
        return Baseline({}, frozenset())
    try:
        data = json.loads(text)
        if data["version"] != VERSION:
            raise ValueError(f"version {data['version']} is not known to this NEWFLOW")
        known = {}
        if not isinstance(data["findings"], list):
            raise ValueError("findings has to be a list")
        for row in data["findings"]:
            identity, count = tuple(row[name] for name in FIELDS), row["count"]
            if row.keys() != {*FIELDS, "count"} or not all(isinstance(part, str) for part in identity):
                raise ValueError(f"not a finding: {row}")
            if type(count) is not int or count < 1:  # not isinstance: true is an int for Python
                raise ValueError(f"not a number of findings: {count!r}")
            known[identity] = count
        tests = data["tests"]
        if not isinstance(tests, list) or not all(isinstance(test, str) for test in tests):
            raise ValueError("tests has to be a list of names")
        return Baseline(known, frozenset(tests))
    except (ValueError, LookupError, TypeError, AttributeError) as error:
        raise NewflowError(f"cannot use .newflow/baseline.json: {error!r}", "Restore it: git restore .newflow/baseline.json") from error


def _tests(root: Path, config: Config) -> tuple[set[str], list[str]]:
    """Ids of failing tests, and the suites that say nothing about single tests."""
    began, limit = time.monotonic(), config.limits.minutes * 60.0
    failing: set[str] = set()
    broken = []
    for level in ("unit", "integration", "contract", "e2e"):
        for suite in getattr(config, level):
            if suite.paths and not any((root / suite.cwd / path).exists() for path in suite.paths):
                continue  # the installer names folders for tests that are still to be written
            try:
                result = runners.run(suite, root, coverage=False, timeout=runners.left(began, limit))
                cases, reason = result.cases, result.broken
            except NewflowError as error:
                cases, reason = [], error.message
            for case in cases:
                if case.status == "failed" and suite.runner == "command" and case.id.endswith(suite.command):
                    reason = reason or case.message  # the command as a whole: to forgive it would forgive every test in it, also new ones
                elif case.status == "failed":
                    failing.add(mask(case.id))  # pytest writes the values of a test into its id
            if reason:
                name = suite.command or " ".join((suite.runner, *suite.paths))
                broken.append(_portable(f"{level}, {name}: {reason}", root))
    return failing, broken


def _portable(reason: str, root: Path) -> str:
    """The first line, for a file that goes to other computers: without secrets and without the folders of this one."""
    line = reason.split("\n")[0]
    for folder, short in ((root, "."), (Path(os.path.realpath(root)), "."), (Path.home(), "~")):
        line = line.replace(str(folder), short).replace(folder.as_posix(), short)
    return mask(line)
