"""`newflow done` in a real shop, with nothing replaced: processes, git, pytest, copies with the old code and with breaks."""

import shutil
import sys
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from test_done_process import LESSON, begin, end, git, stop

from newflow import config, textio
from newflow.config import Config, Limits, Suite
from newflow.flow import Flow
from newflow.turn import draft

SAMPLE = Path(__file__).parents[1] / "samples" / "shop_py"
SETTINGS = Config(main="main", limits=Limits(mutants=4), **{
    level: (Suite("pytest", paths=(f"tests/{level}",), python=sys.executable),) for level in ("unit", "integration", "contract", "e2e")})
OLD, NEW = "    return sum(prices)\n", "    found = sum(prices)\n    if found > 100:\n        return found - 10\n    return found\n"
TEST = "\n\ndef test_ten_off_above_a_hundred():\n    assert total([100]) == 100\n    assert total([101]) == 91\n"


@pytest.fixture
def shop(project: Path) -> Iterator[Path]:
    """The code is changed, memory was asked, and the lesson is written. Its test is still missing."""
    shutil.copytree(SAMPLE, project, dirs_exist_ok=True)
    textio.write_text(project / config.FILE, config.dumps(SETTINGS))
    git(project, "add", ".")
    git(project, "commit", "-qm", "shop")
    cart = project / "src/shop/cart.py"
    textio.write_text(cart, cart.read_text(encoding="utf-8").replace(OLD, NEW))
    textio.write_text(project / draft.NAME, LESSON)
    with closing(Flow(project)) as flow:
        flow.add("recall", query="q", ids=[])
    yield project
    stop(project)


def answer(root: Path) -> tuple[int | None, str]:
    """What `newflow done` says in the end. On a busy computer the checks take longer than one call waits."""
    code, said = end(begin(root, wait="30"))
    for _ in range(30):
        if code != 3:
            break
        code, said = end(begin(root, "--wait", wait="30"))
    return code, said


def test_first_the_test_is_missing_and_then_all_is_committed(shop: Path) -> None:
    code, said = answer(shop)
    assert code == 1 and "FAILED at `unit`: fix" in said, said
    assert "changed lines, 80% are needed" in said and "src/shop/cart.py: lines " in said, said
    assert "not run, repair `unit` first: integration, contract, proof, e2e, mutation" in said, said
    check = shop / "tests/unit/check_cart.py"
    textio.write_text(check, check.read_text(encoding="utf-8") + TEST)
    code, said = answer(shop)
    assert code == 0 and "PASSED: fix" in said and "Done. Committed as" in said, said
    assert "fail with the old code: tests/unit/check_cart.py::test_ten_off_above_a_hundred" in said, said
    assert git(shop, "status", "--short") == ""
