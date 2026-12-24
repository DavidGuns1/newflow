"""`newflow start`: what the start hook tells, for an IDE without hooks."""

import argparse
from contextlib import closing

from newflow import paths
from newflow.turn import done, start


def add_arguments(parser: argparse.ArgumentParser) -> None:
    pass


def run(args: argparse.Namespace) -> int:
    root = paths.find_root()
    with closing(done._flow(root)) as flow:
        flow.add("start", source="command")
        print(start.summary(root, flow) or "Nothing is unfinished here.")
    start.background(root)
    return 0
