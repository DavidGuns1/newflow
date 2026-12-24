"""`newflow verify`: the answer to GitHub (`--ci`) or to a git hook. What git tells the hook comes on stdin, one update on a line."""

import argparse
import sys

from newflow import gitx, paths
from newflow.errors import NewflowError
from newflow.guard import gitlock


def add_arguments(parser: argparse.ArgumentParser) -> None:
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--ci", action="store_true", help="repeat every check, in GitHub Actions only")
    what.add_argument("--hook", choices=gitlock.NAMES, help="answer this git hook")
    parser.add_argument("--main", help="the main branch; without it the settings of the project tell")
    parser.add_argument("given", nargs="*", help="the arguments that git gave the hook")


def run(args: argparse.Namespace) -> int:
    root = paths.find_root()
    if args.ci:
        from newflow.guard import ci
        return ci.verify(root)
    main = args.main or gitx.main_branch(root)
    lines = sys.stdin.buffer.read().decode("utf-8", "surrogateescape").split("\n")
    updates = [line.split(" ") for line in lines if line]
    if args.hook == "pre-push":
        from newflow.guard import push
        refused = push.check(root, main, args.given[0] if args.given else "", updates)
    else:
        refused = gitlock.check(root, main, updates)
    if refused:
        raise NewflowError(refused)
    return 0
