"""The table of the design, row by row, on small real shops: every step with its real programs, nothing is replaced."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from test_js_runners import packages, programs  # noqa: F401 - the first one is a fixture
from test_mutation import link

from newflow import config, gitx
from newflow.checks import engine
from newflow.checks.report import ORDER, Report, Request
from newflow.config import Analyser, Config, Limits, Suite

SAMPLES = Path(__file__).parents[1] / "samples"
LEVELS = ("unit", "integration", "contract", "e2e")
PYTHON = Config(main="main", limits=Limits(mutants=4), **{level: (Suite("pytest", paths=(f"tests/{level}",), python=sys.executable),)
                                                          for level in LEVELS},
                static=(Analyser("command", command=f'"{sys.executable}" -c "import ast; ast.parse(open(\'src/shop/cart.py\').read())"'),))
TYPESCRIPT = Config(main="main", limits=Limits(mutants=4), unit=(Suite("vitest", paths=("tests/unit",)),),
                    **{level: (Suite("node", paths=(f"tests/{level}",)),) for level in LEVELS[1:]})
CART, CHECK = "src/shop/cart.py", "tests/unit/check_cart.py"
TEN_OFF = """    found = sum(prices)
    if found > 100:
        return found - 10
    return found
"""
IN_A_LOOP = """    found = 0
    for price in prices:
        found += price
    return found
"""
SUM = "  return prices.reduce((sum, price) => sum + price, 0)\n"
TEN_OFF_TS = """  const found = prices.reduce((sum, price) => sum + price, 0)
  if (found > 100) {
    return found - 10
  }
  return found
"""
CHECK_TS = """
test('ten off above a hundred', () => {
  expect(total([100])).toBe(100)
  expect(total([101])).toBe(91)
})
"""


class Shop:
    def __init__(self, root, settings):
        self.root = root
        self.add(config.FILE, config.dumps(settings))
        for args in (["init", "-q", "-b", "main", "--template="], ["add", "-A"], ["commit", "-q", "-m", "shop"]):
            subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)

    def add(self, name, text):
        file = self.root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        with file.open("a", encoding="utf-8", newline="\n") as end:
            end.write(text)

    def edit(self, name, old, new):
        text = (self.root / name).read_text(encoding="utf-8")
        assert old in text
        (self.root / name).write_text(text.replace(old, new), encoding="utf-8", newline="\n")

    def check(self, change, **proof):
        """The report as steps by name, and the failures of the last one as one text."""
        tree = gitx.work_tree(self.root)
        report = engine.run_checks(Request(
            id="1", root=str(self.root), base=gitx.base(self.root) or "", tree=tree, change=change, proof=proof, until=0.0, recall=True,
            draft="", no_lesson="sample", message="", session="", ide="", seed=1), lambda name: None)
        assert gitx.work_tree(self.root) == tree, "the checks have changed the project"
        assert Report.from_json(report.to_json()) == report
        return report, {step.name: step for step in report.steps}, "\n".join(report.steps[-1].failures)


@pytest.fixture
def shop(sandbox, tmp_path):
    return Shop(shutil.copytree(SAMPLES / "shop_py", tmp_path / "Мой магазин"), PYTHON)


def test_a_feature_passes_all_six_kinds_of_tests(shop):
    shop.edit(CART, "    return sum(prices)\n", TEN_OFF)
    shop.add(CHECK, "\n\ndef test_ten_off_above_a_hundred():\n    assert total([100]) == 100\n    assert total([101]) == 91\n")
    report, steps, said = shop.check("feature")
    assert report.ok, said
    assert [*steps] == [*ORDER] and all(step.needed for step in report.steps)
    assert report.tests == [f"{CHECK}::test_ten_off_above_a_hundred"]
    assert [steps[level].facts["lines"] for level in ("unit", "integration", "e2e")] == [{CART: [4, 4]}, {CART: [3, 4]}, {CART: [3, 4]}]
    assert steps["contract"].facts["found"]["python"] >= 3 and not any(report.interface.values())
    assert steps["mutation"].facts["killed"] >= 3


def test_a_fix_that_no_test_notices(shop):
    shop.edit(CART, "sum(prices)", "sum(prices, 0)")
    _, steps, said = shop.check("fix")
    assert [*steps][-1] == "proof" and "No test fails when the old code comes back" in said


def test_a_refactoring_that_changes_nothing_for_others(shop):
    shop.edit(CART, "    return sum(prices)\n", IN_A_LOOP)
    report, steps, said = shop.check("refactor")
    assert report.ok and [*steps] == [*ORDER], said


def test_a_style_needs_a_test_that_notices_it(shop):
    shop.edit("web/style.css", "red", "blue")
    shop.edit("tests/unit/check_style.py", '"color" in', '"color: blue" in')
    report, steps, said = shop.check("feature")
    assert report.ok, said
    assert steps["proof"].facts["files"] == {"web/style.css": "tests/unit/check_style.py::test_links_have_a_color"}
    assert not steps["mutation"].needed
    assert report.test_changes == ["rewritten: tests/unit/check_style.py::test_links_have_a_color"]


def test_code_that_the_whole_program_never_uses(shop):
    """The command imports the file, which executes the line with `def`."""
    shop.add(CART, "\n\ndef half(price):\n    return price / 2\n")
    test = "\n\ndef test_half():\n    from shop.cart import half\n    assert half(3) == 1.5\n"
    shop.add(CHECK, test)
    shop.add("tests/integration/check_store.py", test)
    report, steps, said = shop.check("feature")
    assert [*steps][-1] == "e2e" and f"{CART}: no e2e test executes one of its changed lines 9-10" in said
    assert report.interface["added"] == ["python function shop.cart.half"]


@pytest.fixture
def shop_ts(sandbox, tmp_path, packages):  # noqa: F811
    shop = Shop(shutil.copytree(SAMPLES / "shop_ts", tmp_path / "Мой магазин"), TYPESCRIPT)
    link(shop.root / "node_modules", packages)
    return shop


@programs
def test_a_feature_in_typescript_passes_all_six_kinds_of_tests(shop_ts):
    """Its end-to-end test asks a server in another process, and stops it by force."""
    shop_ts.edit("src/cart.ts", SUM, TEN_OFF_TS)
    shop_ts.add("tests/unit/cart.test.ts", CHECK_TS)
    report, steps, said = shop_ts.check("feature")
    assert report.ok, said
    assert [*steps] == [*ORDER] and all(step.needed for step in report.steps)
    assert report.tests == ["tests/unit/cart.test.ts::ten off above a hundred"]
    assert all(steps[level].facts["lines"]["src/cart.ts"][0] >= 3 for level in ("unit", "integration", "e2e")), steps
    assert steps["mutation"].facts["killed"] >= 3


@programs
def test_a_file_for_the_browser_needs_a_test_that_notices_it(shop_ts):
    """No process of Node.js loads it, so nobody knows its lines."""
    shop_ts.edit("src/menu.ts", "'open'", "'shown'")
    _, steps, said = shop_ts.check("fix")
    assert [*steps] == ["static", "unit"] and "src/menu.ts" in said and "no unit test fails when this file alone is as before" in said
