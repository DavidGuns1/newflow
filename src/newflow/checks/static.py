"""Static analysis: all analysers of the settings side by side, and which of their findings are new.

An analyser that did not do its work is a failure and never "nothing found".
"""

import hashlib
import tempfile
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from newflow import gitx
from newflow.checks import copies
from newflow.checks.analysers import ANALYSERS, AT_ONCE, UNREADABLE, Finding, Identity, Job
from newflow.checks.report import Step, some
from newflow.config import FILE, Analyser, Config
from newflow.errors import NewflowError
from newflow.mask import HIDDEN, mask

if TYPE_CHECKING:
    from newflow.checks.baseline import Baseline

SHORT = 160  # characters of a line that are kept as they are
# Not in the baseline: a key stays dangerous and is named every time, and
NEVER = ("gitleaks", "command")  # one exit code does not say which of the errors behind it are old


def findings(root: Path, analysers: Sequence[Analyser]) -> list[Finding]:
    """Everything that is found, old and new. NewflowError when an analyser did not do its work: an empty list would be a lie."""
    found, failures, _ = _analyse(root, gitx.work_tree(root), analysers)
    if failures:
        raise NewflowError("\n".join(failures))
    return [finding for finding in found if finding.holds]


def keys(root: Path, config: Config, before: str) -> tuple[list[str], list[str]]:
    """What gitleaks has against a change since `before` that needs no other check: a text may hold a key as well. And what it notes
    about these files, such as a key that a comment declares a false alarm."""
    tree = gitx.work_tree(root)
    changed = [diff.path for diff in gitx.diff(root, before, tree) if diff.status != "D"]
    found, failures, notes = _analyse(root, tree, [analyser for analyser in config.static if analyser.tool == "gitleaks"], changed=changed)
    return failures + [_told(finding) for finding in found if finding.path in changed], [
        note for note in notes if any(path in note for path in changed)]


def run(root: Path, config: Config, base: "Baseline", before: str = "", *, same_packages: bool = True) -> Step:
    """`base`: what the project had before the installation, from `baseline.load`. `before`: the commit without this change, "" for none."""
    began, tree = time.monotonic(), gitx.work_tree(root)
    diffs = {diff.path: diff for diff in gitx.diff(root, before, tree)}
    found, failures, notes = _analyse(root, tree, config.static, changed=[path for path, diff in diffs.items() if diff.status != "D"])
    places = [f"{one.path}:{one.line} {one.rule.rpartition('.')[2]}" for one in found
              if not one.holds and one.path in diffs and one.line in diffs[one.path].added]
    if places:
        notes.append(f"look whether these places are mistakes, most are not: {some(places)}")
    found = [finding for finding in found if finding.holds]
    new = base.forgives(found)
    if before and any(finding.tool not in NEVER for finding in new):
        base, said = _with_old_code(root, before, diffs, config.static, base, found, same_packages)
        new = base.forgives(found)
        notes += said
    beside = [finding for finding in new if finding.tool == "gitleaks" and finding.path not in diffs]
    if beside:
        notes.append(f"{len(beside)} places in files that this change does not touch look like a key or a password: "
                     f"{some([f'{one.path}:{one.line}' for one in beside])}. They hold nobody here. Name them to the owner once")
        new = [finding for finding in new if finding not in beside]
    failures += map(_told, new)
    if not config.static:
        notes.append(f"no analyser is named in {FILE}")
    counts = {analyser.tool: sum(finding.tool == analyser.tool for finding in found) for analyser in config.static}
    return Step("static", not failures, {"found": counts, "known": len(found) - len(new)}, failures, notes, time.monotonic() - began)


def _told(finding: Finding) -> str:
    return f"{finding.path}:{finding.line}: {finding.tool} {finding.rule}: {finding.message}" if finding.path else finding.message


def _with_old_code(root: Path, before: str, diffs: Mapping[str, gitx.FileDiff], analysers: Sequence[Analyser], base: "Baseline",
                   found: Sequence[Finding], same_packages: bool) -> tuple["Baseline", list[str]]:
    """The baseline together with the errors that the analysers of today find in the code without this change. A newer version of them, or
    of a library, sees more there than the one with which the baseline was made. And a file that got another name keeps its errors."""
    names = {diff.old_path: path for path, diff in diffs.items() if diff.old_path}

    def under(known: Mapping[Identity, int]) -> Counter[Identity]:
        renamed = Counter[Identity]()
        for (tool, rule, path, text), count in known.items():
            renamed[tool, rule, names.get(path, path), text] += count
        return renamed

    base = replace(base, known=under(base.known))
    strange = [finding for finding in base.forgives(found) if finding.tool not in NEVER
               and (finding.path not in diffs or finding.line not in diffs[finding.path].added)]
    tools = sorted({finding.tool for finding in strange})
    if not tools:
        return base, []
    what = f"{' and '.join(tools)}: {len(strange)} errors in lines that this change did not touch"
    if not same_packages:
        return base, [f"{what}. They count as new, because the change brings other packages with it, and those may have caused them."]
    with copies.copy(root, before) as old:
        was, failures, _ = _analyse(root, before, [analyser for analyser in analysers if analyser.tool in tools], old,
                                    changed=[diff.old_path or path for path, diff in diffs.items() if diff.status != "A"])
    if failures:
        return base, [*old.notes, f"{what}. They count as new, because nobody could look whether they were there before: {failures[0]}"]
    both = replace(base, known=under(Counter(finding.identity for finding in was)) | Counter(base.known))
    forgiven = len(base.forgives(found)) - len(both.forgives(found))
    return both, [*old.notes, *([f"{' and '.join(tools)}: {forgiven} errors are not in the baseline, but the code before this change has "
                                 "them as well, so they hold nobody. A newer version of the analyser may find more."] if forgiven else [])]


def _analyse(root: Path, tree: str, analysers: Sequence[Analyser], copy: copies.Copy | None = None, *,
             changed: Sequence[str] | None = None) -> tuple[list[Finding], list[str], list[str]]:
    """Findings, reasons why an analyser did not do its work, notes. `copy`: where the files of `tree` lie, when not in the project."""
    if not analysers:
        return [], [], []
    # gitleaks always looks at the whole project; and what the settings name twice counts once
    analysers = list(dict.fromkeys(Analyser("gitleaks") if analyser.tool == "gitleaks" else analyser for analyser in analysers))
    files = gitx.files(root, tree)
    # No PYTHONPATH: the analysers do not run the code of the project, and a module of it could stand in the way of one of theirs
    env = {name: value for name, value in copy.env.items() if name != "PYTHONPATH"} if copy else {}
    found: set[Finding] = set()  # two analysers may look at the same file
    failures: list[str] = []
    notes: list[str] = []
    secret: set[tuple[str, int]] = set()
    with tempfile.TemporaryDirectory(prefix="newflow-", ignore_cleanup_errors=True) as name:
        jobs = [Job(root, tree, files, analyser, Path(name, str(number)), copy.path if copy else root, env, changed)
                for number, analyser in enumerate(analysers)]
        with ThreadPoolExecutor(AT_ONCE) as pool:
            answers = list(pool.map(_attempt, jobs))
    for job, answer in zip(jobs, answers, strict=True):
        notes += dict.fromkeys(map(mask, job.notes))
        if isinstance(answer, str):
            failures.append(answer)
        else:
            found.update(answer)
            secret |= job.secret
    lines = {path: jobs[0].lines(path) for path in {finding.path for finding in found} if path}
    ordered = sorted(found, key=lambda finding: (finding.path, finding.line, finding.tool, finding.rule, finding.message))
    done = [_finished(finding, lines.get(finding.path, []), (finding.path, finding.line) in secret) for finding in ordered]
    # Nobody looks at a new line in a file that cannot be read. So it is known by its whole content, and every change makes it new.
    done = [replace(finding, text=files.get(finding.path, "")[:16]) if finding.rule == UNREADABLE else finding for finding in done]
    return done, failures, notes


def _attempt(job: Job) -> list[Finding] | str:
    """The findings with their places in the project but without text yet, or why there are none."""
    try:
        job.folder.mkdir()
        answer = []
        for finding in ANALYSERS[job.analyser.tool](job):
            path = job.place(finding.path) if finding.path else ""
            if path is not None:
                message = finding.message
                if job.at != job.root:
                    message = message.replace(str(job.at), str(job.root)).replace(job.at.as_posix(), job.root.as_posix())
                answer.append(replace(finding, path=path, message=mask(message)))
        return answer
    except NewflowError as error:
        reason, hint = error.message, error.hint
    except (LookupError, TypeError, ValueError, AttributeError) as error:
        reason, hint = f"its answer has an unknown form: {error!r}", "Look whether the project brings its own version of this tool."
    where = f" in {job.analyser.cwd}" if job.analyser.cwd != "." else ""
    return mask(f"{job.analyser.tool}{where} checked nothing: {reason}\n{hint}")


def _finished(finding: Finding, lines: Sequence[str], secret: bool) -> Finding:
    """With the text of its line. A line with a key is not shown, nor what another tool says about it: that may quote the key."""
    if secret:
        message = finding.message if finding.tool == "gitleaks" else "this line holds a key: take it out first"
        return replace(finding, text=HIDDEN, message=message)
    line = lines[finding.line - 1] if 0 < finding.line <= len(lines) else ""
    text = mask(" ".join(line.split()) or " ".join(finding.message.split()))
    if len(text) > SHORT:  # minified code
        text = f"{text[:SHORT - 20]} {hashlib.sha256(text.encode('utf-8', 'surrogateescape')).hexdigest()[:16]}"
    return replace(finding, text=text)
