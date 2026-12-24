"""Renew src/newflow/data/pins.json: compute the digests of the versions named there from the network.

usage: uv run python tools/pin.py

For a newer version change "version" in that file, for the Python tools also "before", the day up to which their dependencies count.
Then run this, read what the sieve found, look into the difference and run `uv run pytest -m network`.
"""

import json
import re
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from newflow import proc, textio, tools
from newflow.catalog import filter as sieve
from newflow.errors import NewflowError


def renew(name: str, pin: dict[str, Any], wanted: Callable[[str], bool]) -> list[sieve.Finding]:
    repo = "/".join(pin["url"].split("/")[3:5])
    pin["url"] = f"https://codeload.github.com/{repo}/tar.gz/{commit(repo, pin['version'])}"
    with tempfile.TemporaryDirectory() as folder:
        tools.unpack(pin["url"], wanted, Path(folder))
        pin["digest"] = tools.digest(Path(folder))
        files = sum(path.is_file() for path in Path(folder).rglob("*"))
        print(f"{name} {pin['version']}: {files} files, digest {pin['digest']}")
        return sieve.scan(Path(folder))


def commit(repo: str, version: str) -> str:
    """A tag can be moved to another commit, so the address names the commit."""
    if re.fullmatch(r"[0-9a-f]{40}", version):
        return version
    tag = f"refs/tags/{version}"
    answer = proc.run(["git", "ls-remote", f"https://github.com/{repo}", tag, f"{tag}^{{}}"], Path.cwd(), timeout=60)
    found = re.findall(r"^([0-9a-f]{40})\trefs/tags/", answer.out, re.MULTILINE)
    if answer.code or not found:
        raise NewflowError(f"{repo} has no tag {version}: {answer.out}")
    return str(found[-1])  # the second line of a signed tag is the commit


def library(name: str, pin: dict[str, Any]) -> None:
    found = renew(name, pin, lambda file: file.split("/")[0] in pin["keep"])
    print(f"  {sum(finding.weak for finding in found)} deletion commands")
    for finding in found:
        if not finding.weak:
            print(f"  HELD BACK {finding.path}:{finding.line} {finding.rule}: {finding.text}")


def main() -> int:
    pins = tools.pins()
    for name, pin in pins["libraries"].items():
        library(name, pin)
    renew("semgrep-rules", pins["semgrep-rules"], tools.is_rule)
    pin = pins["gitleaks"]
    pin["url"] = f"https://github.com/gitleaks/gitleaks/releases/download/v{pin['version']}"
    prefix = f"gitleaks_{pin['version']}_"
    with tools.fetch(f"{pin['url']}/{prefix}checksums.txt") as sums:
        pin["sha256"] = {file.removeprefix(prefix): value for value, file in map(str.split, sums.read().decode().splitlines())}
    print(f"gitleaks {pin['version']}: {len(pin['sha256'])} files")
    textio.write_text(Path(tools.__file__).parent / "data" / "pins.json", json.dumps(pins, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
