"""`newflow uninstall`, for the owner."""

import argparse

from newflow import paths
from newflow.guard import owner
from newflow.install import installer


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--dry-run", action="store_true", help="only show what would change")


def run(args: argparse.Namespace) -> int:
    root = paths.find_root()
    plan = installer.uninstall(root, dry_run=True)
    if not args.dry_run:
        owner.confirm(plan)
        plan = installer.uninstall(root)
    print(*plan, sep="\n")
    return 0
