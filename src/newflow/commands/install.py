"""`newflow install`, for the AI. The lines that begin with OWNER: it passes on."""

import argparse
from contextlib import suppress

from newflow import paths
from newflow.commands import show
from newflow.install import installer


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--dry-run", action="store_true", help="only show what would change")
    parser.add_argument("--private-brain", action="store_true", help="keep the notes in brain/ out of git")


def run(args: argparse.Namespace) -> int:
    lines = installer.install(paths.find_root(), dry_run=args.dry_run, private_brain=args.private_brain, tell=_tell)
    if lines[-1:] == [installer.INSTALLED]:  # the page of the link reaches some AIs as a summary only, this they get word for word
        _tell("\n" + show.our_own("install").rstrip("\n"))
    return int(any(line.startswith((installer.UNFINISHED, installer.MISSING)) for line in lines))


def _tell(line: str) -> None:
    with suppress(OSError):  # the reader may have left, as `head` does: the installation goes on
        print(line, flush=True)
