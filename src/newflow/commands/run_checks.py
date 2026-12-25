"""`newflow run-checks <folder>`: the part of `done` in the background. It owns the result, also when nobody waits for it."""

import argparse
import os
import threading
from contextlib import suppress
from pathlib import Path

from newflow import config, paths, textio
from newflow.checks import engine, static
from newflow.errors import NewflowError
from newflow.turn import finish, runs
from newflow.turn.runs import Run, Status

PATIENCE = 600  # for the lock: others hold it for moments, or as long as the commit hooks of the project run


class _Replaced(Exception):
    """Another process has the run, or a newer run has begun: this one has nothing to say any more."""


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("folder", type=Path, help="made by `newflow done`")


def run(args: argparse.Namespace) -> int:
    run, over = Run(args.folder), threading.Event()
    root = Path(run.request().root)
    with runs.alone(root, PATIENCE):
        status = run.status()
        if not _newest(run, root) or status.phase != "running":
            return 1
        status.pid = os.getpid()
        run.write(status)
    beat = threading.Thread(target=_beat, args=(run, root, status, over), daemon=True)
    beat.start()

    def end(phase: str, text: str) -> int:
        over.set()
        beat.join()  # or its last sign of life could replace the result
        _say(run, root, status, phase=phase, text=text)
        return int(phase != "passed")

    try:
        report, notes = run.report(), list[str]()
        if report is None and status.step != "commit":
            report = engine.run_checks(run.request(), lambda step: _say(run, root, status, step=step))
            textio.write_text(run.folder / "report.json", report.to_json())
        elif report is None:
            keys, notes = static.keys(root, config.load(root) or config.Config(), run.request().base)
            if keys:
                return end("failed", "\n".join(["Nothing was committed:", *keys, "Mend that, then run `newflow done` again."]))
        with runs.alone(root, PATIENCE):
            if report and not report.ok:
                _say(run, root, status)
                return end("failed", finish.failed(run, report))
            _say(run, root, status, step="commit")
            phase, text = finish.finish(run, report)
            return end(phase, "\n".join([text, *notes]))
    except _Replaced:
        return 1
    except NewflowError as error:
        text = f"The checks could not run: {error.message}\n{error.hint}".rstrip()
    except Exception as error:
        textio.append_error("newflow run-checks", error)
        text = f"The checks broke: {type(error).__name__}: {error}\nThis is a fault of the kit, see {paths.state() / 'errors.log'}"
    with suppress(_Replaced):
        end("crashed", text)
    return 1


def _say(run: Run, root: Path, status: Status, **news: str) -> None:
    """Somebody may have taken this process for dead, and started the run again or a newer one."""
    if not _newest(run, root) or run.status().pid != status.pid:
        raise _Replaced
    vars(status).update(news)
    run.write(status)


def _newest(run: Run, root: Path) -> bool:
    latest = runs.latest(root)
    return latest is not None and latest.folder.name == run.folder.name


def _beat(run: Run, root: Path, status: Status, over: threading.Event) -> None:
    while not over.wait(runs.BEAT):
        try:
            _say(run, root, status)
        except _Replaced:
            return
        except (NewflowError, OSError) as error:  # the next one comes soon
            textio.append_error("newflow run-checks", error)
