"""After the checks: save the lesson and commit exactly what was checked, or say what failed.

All or nothing: until the commit is there, the old texts of the notes lie in undo.json of the run. After a killed process `recover` uses
them. Every function that writes expects its caller to hold `runs.alone`.
"""

import json
import re
import textwrap
import time
from collections.abc import Iterable, Sequence
from contextlib import closing, suppress
from dataclasses import replace
from itertools import count
from pathlib import Path

from newflow import config, gitx, paths, textio
from newflow.brain import notes, store
from newflow.brain.notes import Note
from newflow.checks import changes, plan
from newflow.checks.report import ORDER, Report, Request
from newflow.errors import NewflowError
from newflow.flow import Flow
from newflow.mask import prose
from newflow.turn import draft, runs
from newflow.turn.runs import Run, Status

ATTEMPTS = 3
JOURNAL = "undo.json"
KEEP_REPORTS = 90 * 86_400  # seconds
# In the commit, and in the log of the owner
KINDS = {"fix": ("fix", "исправление"), "feature": ("feat", "новое"), "refactor": ("refactor", "рефакторинг"), "": ("docs", "документация")}


def finish(run: Run, report: Report | None) -> tuple[str, str]:
    """The phase in which the run ends, and what the AI has to know. No report: nothing in this change needs a test."""
    request = run.request()
    root = Path(request.root)
    if changed := _different(root, request.tree):
        return "stale", (f"Changed while the checks were running: {_names(changed)}. The result does not count and nothing was committed. "
                         "Run `newflow done` again.")
    if report:
        remember(root, gitx.code_key(root, request.tree), report)
    try:
        _record(run, request, report)
    except NewflowError as error:
        _undo(run, root)
        by_hook = _different(root, request.tree)
        return "failed", "\n".join(filter(None, [
            f"{'The checks passed, but nothing' if report else 'Nothing'} was committed."
            f"{' The lesson draft is still there.' if request.draft else ''}", error.message, error.hint,
            f"A commit hook of this project changed {_names(by_hook)}. Look at the change, then run `newflow done` again: it checks the "
            "new text." if by_hook else "Mend that, then run `newflow done` again. As long as no file changes, the checks do not repeat."]))
    except BaseException:
        _undo(run, root)
        raise
    return "passed", _settle(run, request)


def failed(run: Run, report: Report) -> str:
    """Count the failure. After the third one in a row of the same level the work is put aside, and the text says so."""
    request = run.request()
    root = Path(request.root)
    broken = [step for step in report.steps if not step.ok]
    level = broken[0].name if broken else "checks"
    theirs = [name for name in request.strangers if any(name in failure for step in broken for failure in step.failures)]
    ask = f" No chat has written {_names(theirs)}: ask the owner before you change that." if theirs else ""
    with closing(Flow(root)) as flow:
        flow.add("level_failed", session=request.session, ide=request.ide, level=level)
        settled = flow.last("settled")
        rows = [row.data["level"] for row in flow.rows("level_failed") if not settled or row.id > settled.id]
        if rows[-ATTEMPTS:] != [level] * ATTEMPTS:
            return f"`{level}` failed and nothing was committed. Mend the cause, then run `newflow done` again.{ask}"
        reached = {step.name: step.ok for step in report.steps}
        lesson = draft.parse(request.draft).note.title if request.draft else request.no_lesson
        path = store.handoff(
            root, did=request.message or lesson, left=f"`{level}` failed {ATTEMPTS} times in a row, so nothing was committed.",
            next="Ask the owner how to go on, or find another way.", draft=True, facts={
                "branch": gitx.branch(root) or "", "tool": request.ide, "passed": ", ".join(name for name, ok in reached.items() if ok),
                "failed": ", ".join(step.name for step in broken), "not reached": ", ".join(name for name in ORDER if name not in reached),
                "failures": "\n".join([failure for step in broken for failure in step.failures][:10])})
        id = notes.ID.findall(path.name)[0]
        store.log(root, f"не закончено: {level} не проходит {ATTEMPTS} раза подряд [[{path.stem}]]")
        flow.add("settled", session=request.session, ide=request.ide, by="draft", until=max(request.until, flow.settled_at()), ref=id)
    return (f"`{level}` has failed {ATTEMPTS} times in a row. Stop: no more attempts, and no weaker tests. What passed, what "
            f"failed and what was not reached is saved in {path.relative_to(root).as_posix()} ({id}). Tell the owner in Russian what does "
            f"not work and why, and ask how to go on.{ask}")


def recover(root: Path) -> None:
    """A run was killed while it finished. Complete it when its commit is there, otherwise put the notes back as they were."""
    run = runs.latest(root)
    journal = json.loads(textio.read_text(run.folder / JOURNAL) or "{}") if run else {}
    if not run or not journal:
        return
    request = run.request()
    if gitx.head(root) not in (None, journal["head"]):
        there = any(journal["note"] in path for path in gitx.files(root, "HEAD")) if journal["note"] else False
        if there or gitx.code_key(root, "HEAD") == gitx.code_key(root, request.tree):
            run.write(Status("passed", text=_settle(run, request)))
            return
    _undo(run, root)


def report_file(root: Path, key: str) -> Path:
    return paths.shared_state(root) / "reports" / f"{key}.json"


def remember(root: Path, key: str, report: Report) -> None:
    """For the lock of the main branch. Old ones go: each holds the whole interface of the project, and every `done` leaves one."""
    file = report_file(root, key)
    textio.write_text(file, report.to_json())
    for other in file.parent.glob("*.json"):
        with suppress(OSError):  # another worktree is doing the same
            if other != file and time.time() - other.stat().st_mtime > KEEP_REPORTS:
                other.unlink()


def checked(root: Path, key: str) -> Report | None:
    """The passing report for this state of the code. One of another version of the kit does not count."""
    text = textio.read_text(report_file(root, key))
    try:
        report = Report.from_json(text) if text else None
    except NewflowError:
        return None
    return report if report and report.ok else None


def needs(root: Path, old: str, new: str, change: str) -> plan.Plan:
    """What the difference of two trees has to prove."""
    return plan.make(root, changes.collect(root, old, new, config.load(root) or config.Config()), change)


def paths_between(root: Path, old: str, new: str) -> set[str]:
    return {path for change in gitx.diff(root, old, new) for path in (change.path, change.old_path) if path}


# --- all or nothing


def _record(run: Run, request: Request, report: Report | None) -> None:
    root, head = Path(request.root), gitx.head(Path(request.root)) or ""
    lesson = draft.parse(request.draft) if request.draft else None
    note = _note(root, head, request, report, lesson) if lesson else None
    helped = [found for id in (lesson.helped if lesson else []) if (found := store.find(root, id))]
    replaced = [found for found in [store.find(root, note.supersedes)] if found] if note and note.supersedes else []
    # A pause that was written while the checks were running is about other files, one of a branch that is still open about other work
    elsewhere = (gitx.try_git(root, "for-each-ref", "--format=%(refname:lstrip=2)", "--no-merged=HEAD", "refs/heads/") or "").split("\n")
    handoffs = [found for found in store.open_handoffs(root) if found.path and (not found.branch or found.branch not in elsewhere)
                and not request.until < found.path.stat().st_mtime <= time.time() + 1]  # later still: the clock was set back
    log, interface = store.place(root / "brain", "log.md"), store.place(root / ".newflow", "contract", "interface.json")
    touched = [log, interface, *(found.path for found in (*helped, *replaced, *handoffs) if found.path)]
    journal = {"head": head, "note": note.id if note else "", "old": _texts(touched), "new": {}}
    textio.write_json(run.folder / JOURNAL, journal)

    for step in report.steps if report else []:
        if step.name == "contract" and "interface" in step.facts:
            textio.write_text(interface, step.facts["interface"])
    if note:
        store.save(root, note)
    for found in helped:
        store.mark(found, helped=found.helped + 1)
    for found in handoffs:
        store.mark(found, status="closed", closed_by=note.id if note else request.id)
    subject = _subject(request, note)
    store.log(root, _log_line(request, note, subject))
    textio.write_json(run.folder / JOURNAL, {**journal, "new": _texts(touched)})

    known = paths_between(root, head, request.tree)
    going = [path for path in paths_between(root, head, gitx.work_tree(root)) if path in known or gitx.is_note(path)]
    if not going:  # the change was committed by hand, and the notes are kept out of git
        return
    commit = gitx.commit(root, _message(request, note, subject), sorted(going))
    if gitx.code_key(root, commit) != gitx.code_key(root, request.tree):
        _take_back(root, head, commit, going)
        raise NewflowError("The commit did not contain what was checked, so it was taken back.")


def _settle(run: Run, request: Request) -> str:
    root = Path(request.root)
    head = gitx.head(root) or ""
    journal = json.loads(textio.read_text(run.folder / JOURNAL) or "{}")
    with closing(Flow(root)) as flow:
        flow.add("settled", session=request.session, ide=request.ide, by="done", until=max(request.until, flow.settled_at()), ref=head)
    draft.drop(root, request.draft)
    (run.folder / JOURNAL).unlink(missing_ok=True)
    done = f"Committed as {head[:10]} on {gitx.branch(root)}." if head != journal["head"] else "There was nothing left to commit."
    if head != journal["head"] and request.strangers:
        done += f" Tell the owner that this is in it too, although no chat has written it: {_names(request.strangers)}."
    return f"Done. {done} " + (f"The lesson is {journal['note']}." if journal["note"] else f"No lesson: {_line(request.no_lesson)}.")


def _undo(run: Run, root: Path) -> None:
    file = run.folder / JOURNAL
    journal = json.loads(textio.read_text(file) or "{}")
    if not journal:
        return
    for name, old in journal["old"].items():
        path = Path(name)
        if journal["new"] and textio.read_text(path) != journal["new"][name]:
            continue  # somebody has changed it since, and that must not be lost
        if old is None:
            path.unlink(missing_ok=True)
        else:
            textio.write_text(path, old)
    source = f"{paths.key(paths.common_dir(root))}/{journal['note']}"
    while journal["note"] and (note := store.find(root, journal["note"])) and note.path and (not note.general or note.source == source):
        note.path.unlink()
    file.unlink()


def _take_back(root: Path, head: str, commit: str, going: Iterable[str]) -> None:
    """The branch goes back to where it was, unless it has moved on. The files stay as they are."""
    others = gitx.git(root, "rev-list", "--parents", "-n", "1", commit).split()[2:]
    gitx.git(root, "update-ref", "-m", "newflow: taken back", *(["HEAD", head] if head else ["-d", "HEAD"]), commit)
    if others:  # it was a merge, and is one again
        merge = root / gitx.git(root, "rev-parse", "--git-path", "MERGE_HEAD")
        merge.write_text("".join(f"{parent}\n" for parent in others), encoding="ascii", newline="\n")
        going = [path for path in going if gitx.is_note(path)]
    gitx.git(root, "reset", "-q", *gitx.PATHS_FROM_INPUT, input="\0".join(f":(top,literal){path}" for path in going))


def _different(root: Path, tree: str) -> list[str]:
    """Checked files that are not as they were checked. New files do not count, unless the change had deleted them. Notes never do."""
    before = gitx.files(root, "HEAD") if gitx.head(root) else {}
    changes = gitx.diff(root, tree, gitx.work_tree(root))
    names = [change.old_path or change.path for change in changes if change.status != "A" or change.path in before]
    return sorted(name for name in names if not gitx.is_note(name))


def _texts(files: Iterable[Path]) -> dict[str, str | None]:
    return {str(file): textio.read_text(file) for file in files}


# --- the note, the log, the message


def _note(root: Path, head: str, request: Request, report: Report | None, lesson: draft.Draft) -> Note:
    old = head if paths_between(root, head, request.tree) else request.base  # everything may be committed already
    plan = needs(root, old, request.tree, request.change)
    letter, kind = ("D", "decision") if lesson.kind == "decision" else ("L", request.change)
    start = f"{letter}-{time.strftime('%Y%m%d-%H%M')}"
    # The id is chosen here and not by `save`: after a kill it tells which note is ours
    id = next(id for number in count(1) if store.find(root, id := start if number == 1 else f"{start}-{number}") is None)
    return replace(lesson.note, id=id, type=kind, tool=request.ide, files=[change.path for change in (*plan.code, *plan.proof)],
                   test=report.tests[0] if report and report.tests else "")


def _said(message: str) -> tuple[str, str]:
    """Subject and body, with an empty line between them."""
    subject, _, body = "\n".join(line.rstrip() for line in message.strip().splitlines()).partition("\n\n")
    return _line(subject), body.strip("\n")


def _subject(request: Request, note: Note | None) -> str:
    said = _said(request.message)[0] or _line(note.title if note else request.no_lesson)
    said = textwrap.shorten(prose(said), 100, placeholder="...")
    return said if re.match(r"[a-z]+(?:\([^()]*\))?!?: ", said) else f"{KINDS[request.change][0]}: {said}"


def _message(request: Request, note: Note | None, subject: str) -> str:
    """The body of the AI stays, also last lines like `Co-Authored-By: ...`; not what begins with `Newflow-`, because CI believes it."""
    body = "\n".join(line for line in prose(_said(request.message)[1]).split("\n") if not line.lower().lstrip().startswith("newflow-"))
    above, _, last = body.strip("\n").rpartition("\n\n")
    if not all(re.match(r"[A-Za-z][\w-]*: \S", line) for line in last.split("\n")):  # git wants all lines of this kind together
        above, last = f"{above}\n\n{last}".strip("\n"), ""
    lines = [f"Newflow-Change: {request.change}"] if request.change else []
    lines += [f"Newflow-Lesson: {note.id}" if note else f"Newflow-No-Lesson: {prose(_line(request.no_lesson))}"]
    lines += [f"Newflow-Proof: {_line(file)}={_line(test)}" for file, test in request.proof.items()]
    return "\n\n".join(filter(None, [subject, above, "\n".join(filter(None, [*lines, last]))]))


def _log_line(request: Request, note: Note | None, subject: str) -> str:
    if note and note.path:
        return f"готово, {KINDS[request.change][1]}: {note.ru} [[{note.path.stem}]]"
    return f"готово, {KINDS[request.change][1]}: {subject}. Без урока: {request.no_lesson}"


def _line(text: str) -> str:
    return " ".join(text.split())


def _names(files: Sequence[str]) -> str:
    return ", ".join(files[:5]) + (f" and {len(files) - 5} more" if len(files) > 5 else "")
