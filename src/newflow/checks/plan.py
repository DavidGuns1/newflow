"""What a change requires: the table of the design, "Tests of everything new"."""

from dataclasses import dataclass
from pathlib import Path

from newflow.checks.changes import Change
from newflow.errors import NewflowError

_PROOF = ("style", "markup", "settings", "migration")
_NOTHING = ("comments", "docs")
_LIGHT = ("test", "types", "deletion", "moved", "deps", "asset", "service", "unknown")


@dataclass(frozen=True)
class Plan:
    code: list[Change]  # need all six levels
    proof: list[Change]  # each needs a test that notices it
    light: bool  # only existing tests, static and contract
    nothing: bool  # comments, docs
    test_changes: list[str]  # removed, disabled and rewritten tests, shown first in the report
    unknown: list[str]  # nobody looked at these: unknown kinds of files, and code in folders of generated or foreign files


def make(root: Path, changes: list[Change], change_type: str) -> Plan:
    if change_type not in ("fix", "feature", "refactor"):
        raise NewflowError(f"There is no type of change {change_type!r}.", "Use fix, feature or refactor.")
    code = [change for change in changes if change.kind not in (*_PROOF, *_LIGHT, *_NOTHING)]
    proof = [change for change in changes if change.kind in _PROOF]
    nothing = all(change.kind in _NOTHING for change in changes)
    return Plan(code, proof, light=not (code or proof or nothing), nothing=nothing,
                test_changes=[name for change in changes for name in change.tests],
                unknown=[change.path for change in changes if change.kind == "unknown" or (change.kind == "asset" and change.language)])
