"""`newflow pause`: the change is not finished, and whoever goes on has to know where it stopped."""

import argparse

from newflow import paths
from newflow.turn import pause


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--did", metavar="TEXT", default="", help="what is done")
    parser.add_argument("--left", metavar="TEXT", default="", help="what is not done, or does not work yet")
    parser.add_argument("--next", metavar="TEXT", default="", help="the first step for whoever goes on")
    parser.add_argument("--branch", metavar="NAME", nargs="?", const="",
                        help="move everything that is not committed to a new branch, and bring the folder back to its last commit")


def run(args: argparse.Namespace) -> int:
    branch = None if args.branch is None else args.branch.strip()
    print(pause.pause(paths.find_root(), args.did.strip(), args.left.strip(), args.next.strip(), branch))
    return 0
