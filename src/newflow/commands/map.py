"""`newflow map`: the names of everything in the library, for the case that `newflow find` did not help."""

import argparse
import textwrap

from newflow.catalog import index


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--kind", choices=list(index.PLACES))


def run(args: argparse.Namespace) -> int:
    for kind, names in index.names().items():
        if names and args.kind in (None, kind):
            print(f"{kind} ({len(names)}):", textwrap.fill(" ".join(names), 140, break_long_words=False, break_on_hyphens=False), sep="\n")
    return 0
