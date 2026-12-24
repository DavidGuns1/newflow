"""`newflow doctor`: one line for everything that has to work."""

import argparse
import json
from dataclasses import asdict

from newflow import paths
from newflow.install import doctor


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="print a list of objects: name, state (ok, warn, fail), text, fix")


def run(args: argparse.Namespace) -> int:
    found = doctor.checks(paths.find_root())
    if args.json:
        print(json.dumps([asdict(check) for check in found], ensure_ascii=False, indent=2))
    else:
        for check in found:
            print(f"{check.state:<4} {check.name:<11} {check.text}" + (f" -> {check.fix}" if check.fix else ""))
    return int(any(check.state == "fail" for check in found))
