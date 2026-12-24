"""`newflow recall "<symptom, likely cause>"`: what the notes of this project and of the others say about it."""

import argparse

from newflow import config, paths
from newflow.brain import hints, search
from newflow.errors import NewflowError
from newflow.flow import Flow
from newflow.mask import mask
from newflow.turn import draft

DRAFT_ROOM = 30  # tokens


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("query", nargs="+", help="the words of the owner, then the symptom and the likely cause in English")


def run(args: argparse.Namespace) -> int:
    query = " ".join(args.query)
    if not search.words(query):
        raise NewflowError("recall: nothing to look for", 'name the symptom and the likely cause: newflow recall "<text>"')
    root = paths.find_root()
    text, ids = hints.fit(search.recall(root, query), hints.AT_ONCE - DRAFT_ROOM)
    flow = Flow(root)
    try:
        flow.add("recall", query=mask(query)[:2000], ids=ids)
        lesson = draft.create(root, flow) if config.load(root) else None  # nothing is put into a folder without the kit
    finally:
        flow.close()
    print(text or "No past lesson fits.")
    if lesson:
        print(f"Draft of the lesson of this work: {paths.rel(root, lesson)}")
    return 0
