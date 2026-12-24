"""`newflow done`: the only way for a change to become finished."""

import argparse

from newflow import paths
from newflow.turn import done, draft


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--wait", action="store_true", help="wait for the checks that are running, repeat it as long as the exit code is 3")
    parser.add_argument("--change", choices=draft.CHANGES, default="", help="instead of `change` in the lesson draft")
    parser.add_argument("--no-lesson", metavar="WHY", default="", help="there is nothing to learn from this change, and why")
    parser.add_argument("--proof", metavar="FILE=TEST", action="append", default=[],
                        help="the test that notices a change in a style, a markup, a settings or a migration file; may be repeated")
    parser.add_argument("--message", default="", help="message of the commit, otherwise the title of the lesson")


def run(args: argparse.Namespace) -> int:
    root = paths.find_root()
    code, text = done.wait(root) if args.wait else done.done(
        root, done.Wishes(args.change, args.no_lesson.strip(), args.message.strip(), tuple(args.proof)))
    print(text)
    return code
