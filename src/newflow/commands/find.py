"""`newflow find "<task>"`: at most five lines, about 170 tokens."""

import argparse

from newflow.catalog import index

WIDTH = 110  # characters of a description


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("query", nargs="+", help="the task in English, or a name")
    parser.add_argument("--kind", choices=list(index.PLACES))


def run(args: argparse.Namespace) -> int:
    found = index.find(" ".join(args.query), kind=args.kind)
    for entry in found:
        about = entry.description if len(entry.description) <= WIDTH else entry.description[:WIDTH - 3] + "..."
        print(f"{entry.kind} {entry.name}{' (read-only)' if entry.read_only else ''}: {about}")
    if not found:
        print("nothing found. The library is in English: ask in English and with other words, or see all names: newflow map")
    return 0
