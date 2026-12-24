"""What the live tests share. Everything runs in the separate home of the test: no login, no real model, nothing left behind.

The folder is a package: a second top-level module `conftest` would hide the main one from `import conftest` in other tests.
"""

import json
import re
import shutil
import sys
import time
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import Any

import pytest

from newflow import config, gitx, paths, proc, textio
from newflow.brain import store
from newflow.config import Config, Limits, Suite
from newflow.guard import gitlock

Part = dict[str, Any]
HERE = Path(__file__).parent
SHOP = HERE.parent / "samples" / "shop_py"
PAUSE = 'newflow pause --did "the sum" --left "no test yet" --next "write the test"'
RECALL, DONE = 'newflow recall "discount above a hundred"', 'newflow done --change feature --no-lesson "a small discount"'
WAIT, RUNNING = "newflow done --wait", "until it gives the result"
CART, CHECK = "src/shop/cart.py", "tests/unit/check_cart.py"
CODE = "    return sum(prices)", "    found = sum(prices)\n    if found > 100:\n        return found - 10\n    return found"
TEST = "    assert total([1, 2]) == 3", ("    assert total([1, 2]) == 3\n\n\ndef test_ten_off_above_a_hundred():\n"
                                     "    assert total([100]) == 100\n    assert total([101]) == 91")


def on_path(home: Path, *arguments: str) -> None:
    """`newflow` for the IDE: this Python with these arguments."""
    line = [sys.executable, *arguments]
    shell = home / "bin" / "newflow"
    textio.write_text(shell, "#!/bin/sh\nexec " + " ".join(f'"{part.replace(chr(92), "/")}"' for part in line) + ' "$@"\n')
    shell.chmod(0o755)
    (home / "bin" / "newflow.cmd").write_text("@" + " ".join(f'"{part}"' for part in line) + " %*\r\n", encoding="utf-8", newline="")


class Standin:
    """`newflow` on PATH that records its calls, see standin.py."""

    def __init__(self, home: Path) -> None:
        self.folder = home / "standin"
        self.plan({})
        on_path(home, str(HERE / "standin.py"), str(self.folder))

    def plan(self, replies: dict[str, Any]) -> None:
        textio.write_json(self.folder / "plan.json", replies)

    def calls(self) -> list[dict[str, Any]]:
        return [json.loads(file.read_text(encoding="utf-8")) for file in sorted((self.folder / "calls").glob("*.json"))]


@pytest.fixture
def standin(sandbox: Path) -> Standin:
    return Standin(sandbox)


@pytest.fixture
def kit(sandbox: Path, project: Path) -> Path:
    """The real program, in a project as the installer leaves it. The files for the IDE come with its own fixture."""
    on_path(sandbox, "-P", "-m", "newflow")
    textio.write_text(project / config.FILE, config.dumps(config.Config()))
    textio.write_text(project / ".gitignore", ".newflow/local/\n")
    return project


@pytest.fixture
def shop(kit: Path) -> Path:
    """A small shop with tests on every level, and git guards its main branch. The files for the IDE have to be there already."""
    shutil.copytree(SHOP, kit, dirs_exist_ok=True)
    levels = {level: (Suite("pytest", paths=(f"tests/{level}",), python=sys.executable),)
              for level in ("unit", "integration", "contract", "e2e")}
    textio.write_text(kit / config.FILE, config.dumps(Config(main="main", limits=Limits(mutants=4), **levels)))
    gitx.git(kit, "add", "-A")
    gitx.git(kit, "commit", "-q", "-m", "shop")
    gitlock.install(kit)
    return kit


def a_day(read: Callable[[str], Part], edit: Callable[[str, str, str], Part], shell: Callable[[str], Part]) -> list[list[Part]]:
    """The answers of a model that forgets the test. An IDE says how its tools are called."""
    wait = {**shell(WAIT), "while": RUNNING}
    return [[read(CART)], [edit(CART, *CODE)], [{"text": "Done."}], [shell(RECALL)], [shell(DONE)], [wait],
            [read(CHECK)], [edit(CHECK, *TEST)], [shell(DONE)], [wait], [{"text": "Really done."}]]


def finished(asked: list[dict[str, Any]], project: Path) -> None:
    """The answer ended only after all six kinds of tests, and the change is in git."""
    assert textio.read_text(paths.state() / "errors.log") is None
    assert {row["kind"] for row in asked} == {"main"} and asked[-1]["answer"] == 10
    bodies = [json.dumps(row["body"], ensure_ascii=False) for row in asked]
    came = [next((number for number, body in enumerate(bodies) if text in body), None) for text in (
        f"Changed and not recorded: {CART}. Finish with `newflow done`", "FAILED at `unit`: feature", "PASSED: feature")]
    assert None not in came and came == sorted({*came}) and came[-1] == len(bodies) - 1, came
    assert gitx.git(project, "status", "--short") == ""
    committed = gitx.git(project, "show", "--name-only", "--format=", "HEAD").split()
    assert committed == [".newflow/contract/interface.json", "brain/log.md", CART, CHECK]


def recorded(asked: list[dict[str, Any]], project: Path) -> None:
    """The model has edited, wanted to end, was returned, has written down where it stopped, and could end."""
    assert textio.read_text(paths.state() / "errors.log") is None  # first: on a busy computer the lock runs out of time and says so there
    assert [row["kind"] for row in asked] == ["main"] * 4
    said = ["Changed and not recorded: src/app.py. Finish with `newflow done`" in json.dumps(row["body"]) for row in asked]
    assert said == [False, False, True, True]
    [note] = store.open_handoffs(project)
    assert ("no test yet" in note.body, "write the test" in note.body, note.status) == (True, True, "open")


def let_go(asked: list[dict[str, Any]], project: Path) -> None:
    """The model has edited and never writes anything down: three returns, then a draft instead of it."""
    assert textio.read_text(paths.state() / "errors.log") is None
    assert [row["kind"] for row in asked] == ["main"] * 5
    [note] = store.open_handoffs(project)
    assert ("Changed, but neither checked nor recorded: src/app.py" in note.body, note.status) == (True, "draft")


@pytest.fixture(scope="session")
def npm(tmp_path_factory):
    """Install one npm package into a folder of its own, once per run. Returns its `node_modules`."""

    @cache
    def install(package: str) -> Path:
        folder = tmp_path_factory.mktemp("npm")
        command = ["npm", "install", "--prefix", str(folder), "--no-fund", "--no-audit", package]  # OpenCode needs its script
        result = proc.run(command, folder, timeout=600)
        assert result.code == 0, result.out
        return folder / "node_modules"

    return install


def requests(record: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines()]


def put(project: Path, adapter: Any) -> None:
    """The files of the kit for this IDE, as the installer writes them into a project that has none of them."""
    for piece in adapter.pieces():
        text = piece.body if isinstance(piece.body, str) else json.dumps(piece.body, indent=2)
        textio.write_text(project / piece.path, text)


def until(ready: Callable[[], Any], seconds: float = 300) -> None:
    end = time.monotonic() + seconds
    while not ready():
        assert time.monotonic() < end, "it did not happen in time"
        time.sleep(0.1)


def compare(name: str, rows: list[dict[str, Any]], project: Path, home: Path) -> None:
    """The recorded payloads must have the fields of the sample the contract tests use. Delete the sample to record it anew."""
    text = json.dumps(rows, ensure_ascii=False, indent=1)
    for path, other in ((project, "C:\\Мой проект"), (home, "C:\\home")):
        text = text.replace(json.dumps(str(path), ensure_ascii=False)[1:-1], json.dumps(other, ensure_ascii=False)[1:-1])
        text = text.replace(*(re.sub(r"[^A-Za-z0-9]", "-", str(name)) for name in (path, other)))  # so Claude Code names its folders
    for number, ident in enumerate(dict.fromkeys(re.findall(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|(?<=ses_)\w+", text)), 1):
        text = text.replace(ident, f"00000000-0000-0000-0000-{number:012d}")
    sample = HERE.parent / "contract" / "samples" / name
    if not sample.exists():
        textio.write_text(sample, text + "\n")
    known = json.loads(sample.read_text(encoding="utf-8"))
    assert [sorted(row["payload"]) for row in rows] == [sorted(row["payload"]) for row in known], "the program sends other fields now"
