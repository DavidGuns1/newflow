"""`newflow brain check`. The start of a chat runs it in the background once a week, `doctor` shows what it found."""

import argparse
import time

from newflow import paths, textio
from newflow.brain import check


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("action", choices=["check"], help="look for dead links, lost files, doubles and damaged notes")
    parser.add_argument("--quiet", action="store_true", help="print nothing, only store the result for `newflow doctor`")


def run(args: argparse.Namespace) -> int:
    root = paths.find_root()
    findings = [*check.run(root / "brain"), *(f"general: {line}" for line in check.run(paths.brain_home()))]
    textio.write_json(paths.project_state(root) / "brain-check.json", {"at": time.time(), "findings": findings})
    if not args.quiet:
        print(*findings, sep="\n", end="\n" if findings else "")
    return 0
