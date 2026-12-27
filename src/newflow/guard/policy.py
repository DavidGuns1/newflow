"""What makes the rules of a project weaker, and what of it the owner has accepted."""

import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, fields, replace
from pathlib import Path

from newflow import __version__, config, gitx, paths, textio, tools
from newflow.config import Analyser, Limits, Suite
from newflow.errors import NewflowError

CI = ".github/workflows/newflow.yml"
LEVELS = ("static", "unit", "integration", "contract", "e2e")


@dataclass(frozen=True)
class Snapshot:
    """The texts that say how strict the checks are. None: there is no such file."""

    settings: str | None
    baseline: str | None
    ci: str | None

    @property
    def key(self) -> str:
        """Names exactly this content, whatever line ends git gives the files on Windows."""
        return hashlib.sha256(json.dumps([_lines(text) for text in (self.settings, self.baseline, self.ci)]).encode()).hexdigest()


def protected_paths(root: Path) -> tuple[str, str, str]:
    """In the order of the fields of `Snapshot`."""
    return gitx.SETTINGS, gitx.BASELINE, CI


def ci_file(main: str) -> str:
    """The workflow for GitHub as this version of the kit writes it. `main` is a name, but GitHub reads a pattern there."""
    pattern = re.sub(r"[*?+!\[\]\\]", r"\\\g<0>", main)
    values = {"MAIN": json.dumps(pattern, ensure_ascii=False), "INSTALL": tools.install_kit(__version__)}
    text = (Path(__file__).parents[1] / "data" / "ci.yml").read_text(encoding="utf-8")
    return re.sub(r"@(MAIN|INSTALL)@", lambda place: values[place[1]], text)


def snapshot(root: Path, commit: str = "") -> Snapshot:
    """The rules that count, see `gitx.ruled`, or those of a commit."""
    settings, baseline, ci = (gitx.ruled(root, path, commit) for path in protected_paths(root))
    return Snapshot(settings, baseline, ci)


def weakened(old: Snapshot, new: Snapshot) -> list[str]:
    """What is less strict in `new`, one line each. NewflowError when a text cannot be read.

    Free are one more suite or analyser, one more command before a suite, a higher limit, an entry less in the baseline, the first rules
    of a project, and `ci_file`: every renewal of the kit writes it.
    """
    if old.settings is None:
        return []
    if new.settings is None:
        return [f"{gitx.SETTINGS} is gone, and all rules with it"]
    return list(_weaker(old, new, config.parse(old.settings), config.parse(new.settings)))


def approved(root: Path, rules: Snapshot) -> bool:
    """`newflow approve` writes the key of the rules that the owner has accepted into approvals.json, with what it wants to remember."""
    return rules.key in json.loads(textio.read_text(paths.shared_state(root) / "approvals.json") or "{}")


def _weaker(old: Snapshot, new: Snapshot, was: config.Config, now: config.Config) -> Iterator[str]:
    if was.main != now.main:
        yield f"main: {was.main!r} -> {now.main!r}, another branch would be guarded"
    for limit in (field.name for field in fields(Limits)):
        before, after = getattr(was.limits, limit), getattr(now.limits, limit)
        if after < before:
            yield f"limits.{limit}: {before} -> {after}"
    if was.git_lock and not now.git_lock:
        yield "git_lock: true -> false"
    for name in sorted({*now.asked} - {*was.asked}):
        yield f"asked: {name}"
    for level in LEVELS:
        before, after = Counter(getattr(was, level)), Counter(getattr(now, level))
        for row in before - after:
            if not any(_prepared(row, other) for other in after - before):
                yield f"[[{level}]] removed or changed: {_words(row)}"
    for command in Counter(was.ci_setup) - Counter(now.ci_setup):
        yield f"[ci] setup removed or changed: {command}"
    for entry in _forgiven(new.baseline) - _forgiven(old.baseline):
        yield f"{gitx.BASELINE} forgives more: {' '.join(entry)[:200]}"
    if old.ci is not None and _lines(new.ci) not in (_lines(old.ci), ci_file(now.main)):
        yield f"{CI} was changed"


def _prepared(old: Suite | Analyser, new: Suite | Analyser) -> bool:
    """The same tests with more commands before them, such as a build."""
    return (isinstance(old, Suite) and isinstance(new, Suite) and replace(new, before=old.before) == old
            and not Counter(old.before) - Counter(new.before))


def _forgiven(text: str | None) -> Counter[tuple[str, ...]]:
    from newflow.checks import baseline  # late: it brings everything that runs tests, and the start of a chat does not need that

    if text is None:
        return Counter()
    known, commit = baseline.load(text), json.loads(text).get("commit")
    if commit is None:
        raise NewflowError(f"cannot use {gitx.BASELINE}: it does not say which commit counts as old", "Restore an earlier version.")
    return Counter(known.known) + Counter(("test", name) for name in known.failing) + Counter([("everything up to commit", str(commit))])


def _words(row: Suite | Analyser) -> str:
    return ", ".join(f"{field.name}={getattr(row, field.name)!r}" for field in fields(row) if getattr(row, field.name) != field.default)


def _lines(text: str | None) -> str | None:
    return None if text is None else text.replace("\r\n", "\n")
