"""Small real projects run their own JavaScript tests here: which tests ran, which failed, which source lines they executed."""

import base64
import json
import os
import platform
import shutil
import socket
import sys
import tempfile
import textwrap
import time
from pathlib import Path

import pytest

from newflow import proc
from newflow.checks import runners
from newflow.checks.runners import v8
from newflow.config import Suite

SAMPLES = Path(__file__).parents[1] / "samples" / "js"
TOTAL, DISCOUNT, NEVER = {6, 7, 8, 9, 11}, {14, 15, 18, 19, 20}, {16, 24, 25}  # lines of the file `cart` in every sample
UNIT = {"Корзина::считает сумму": "passed", "Корзина::потом": "skipped", "Корзина::скидка::считает сумму": "passed",
        "one > two (a|b)": "passed"}
CART, SERVER = "tests/unit/cart.test.js", "tests/e2e/server.test.js"
NESTED, NAMED = f"{CART}::Корзина::скидка::считает сумму", f"{CART}::one > two (a|b)"
FORCED, TOOL = f"{SERVER}::the server is stopped by force right after its answer", f"{SERVER}::the tool runs in another folder"

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="Node.js is not installed")


def cached():
    """Whether npm has every package of the samples, so that it needs no network."""
    machine = platform.machine().lower()
    system = sys.platform, {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64"}.get(machine, machine), "glibc"
    content = Path(os.environ["npm_config_cache"], "_cacache", "content-v2", "sha512")  # noqa: SIM112
    for package in json.loads((SAMPLES / "package-lock.json").read_text(encoding="utf-8"))["packages"].values():
        needed = all(one in package.get(kind, [one]) for one, kind in zip(system, ("os", "cpu", "libc"), strict=True))
        if needed and "integrity" in package:
            name = base64.b64decode(package["integrity"].partition("-")[2]).hex()
            if not (content / name[:2] / name[2:4] / name[4:]).is_file():
                return False
    return True


programs = (lambda test: test) if cached() else pytest.mark.network


@pytest.fixture(scope="session")
def packages(request, tmp_path_factory):
    """The folder `node_modules` with vitest, jest and Playwright, installed once for all processes of this test run."""
    if not shutil.which("npm"):
        pytest.skip("npm is not installed")
    base = tmp_path_factory.getbasetemp()
    place = (base.parent if hasattr(request.config, "workerinput") else base) / "js-programs"
    ended = place / "ended"
    try:
        place.mkdir()
    except FileExistsError:  # another process does it
        until = time.monotonic() + 700
        while not ended.exists() and time.monotonic() < until:
            time.sleep(0.2)
    else:
        for name in ("package.json", "package-lock.json"):
            shutil.copy(SAMPLES / name, place)
        done = proc.run(["npm", "ci", "--ignore-scripts", "--prefer-offline", "--no-audit", "--no-fund"], place, timeout=600)
        (place / "part").write_text(f"{done.code}\n{done.out}", encoding="utf-8")
        (place / "part").replace(ended)
    assert ended.read_text(encoding="utf-8").startswith("0\n"), ended.read_text(encoding="utf-8")
    return place / "node_modules"


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "Мой проект"
    folder.mkdir()
    return folder


@pytest.fixture
def sample(root):
    return lambda name: Path(shutil.copytree(SAMPLES / name, root, dirs_exist_ok=True))


@pytest.fixture
def real(sample, packages):
    """Gives a copy of a sample with the installed programs."""
    def copy(name):
        root = sample(name)
        if proc.WINDOWS:
            import _winapi  # noqa: PLC0415
            _winapi.CreateJunction(str(packages), str(root / "node_modules"))
        else:
            (root / "node_modules").symlink_to(packages, target_is_directory=True)
        return root

    return copy


def write(root, files):
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(textwrap.dedent(text), encoding="utf-8")


def start(runner, where, *paths, coverage=False, only=(), stop_first=False, timeout=300, env=None, **settings):
    suite = Suite(runner, paths=paths, **settings)
    return runners.run(suite, where, coverage=coverage, only=only, stop_first=stop_first, timeout=timeout, env=env or {})


def statuses(run):
    return {case.id: case.status for case in run.cases}


def told(run):
    return {case.id: (case.status, case.message.partition("\n")[0]) for case in run.cases}


def sources(lines):
    return {name: found for name, found in lines.items() if name.startswith("src/")}


# --- the Node test runner --------------------------------------------------------------------------------------------


def test_node_tells_which_tests_ran_and_which_lines_they_executed(sample, tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "Темп 1"))  # its path goes into NODE_OPTIONS
    (tmp_path / "Темп 1").mkdir()
    run = start("node", sample("node"), "tests", coverage=True)

    assert (run.ok, run.broken) == (True, "")
    assert statuses(run) == {**{f"{CART}::{name}": status for name, status in UNIT.items()}, FORCED: "passed", TOOL: "passed"}
    assert sources(run.executed) == {"src/cart.js": TOTAL | DISCOUNT, "src/server.js": {4, 5, 9, 11, 12}, "src/tool.js": {1, 2, 6}}
    assert sources(run.executable) == {
        "src/cart.js": TOTAL | DISCOUNT | NEVER, "src/server.js": {4, 5, 6, 7, 9, 11, 12}, "src/tool.js": {1, 2, 3, 4, 6}}
    assert set(run.executable) == {"src/cart.js", "src/server.js", "src/tool.js", CART, SERVER}


@pytest.mark.parametrize("end", ["server.kill('SIGKILL')", "server.kill()", "server.stdout.destroy(); server.unref()"],
                         ids=["by force", "politely", "never"])
def test_lines_of_a_server_however_it_is_stopped(sample, end):
    """Nothing comes after its answer: the run ends there."""
    root = sample("node")
    file = root / SERVER
    file.write_text(file.read_text(encoding="utf-8").replace("server.kill('SIGKILL')", end), encoding="utf-8")
    run = start("node", root, only=[FORCED], coverage=True)
    assert (run.ok, run.broken) == (True, "")
    assert sources(run.executed) == {"src/cart.js": TOTAL, "src/server.js": {4, 5, 9, 11, 12}}


@pytest.mark.parametrize(("only", "ran"), [
    ([NESTED], [NESTED]),
    ([f"{CART}::Корзина::скидка"], [NESTED]),
    ([NAMED, TOOL], [TOOL, NAMED]),
    ([SERVER], [FORCED, TOOL]),
    ([f"{CART}::нет такого"], []),
    (["tests/unit/gone.test.js::x"], []),
])
def test_node_runs_only_the_asked_tests(sample, only, ran):
    run = start("node", sample("node"), "tests", only=only)
    assert (run.ok, run.broken, statuses(run)) == (bool(ran), "", dict.fromkeys(ran, "passed"))


def test_failures_in_node_arrive_with_their_place_and_message(root):
    write(root, {
        "src/price.js": """\
            exports.price = (sum) => {
              if (sum < 0) throw new RangeError('нет такой цены')
            }
        """,
        "tests/bad.test.js": """\
            const assert = require('node:assert')
            const { beforeEach, describe, it, test } = require('node:test')
            const { price } = require('../src/price.js')
            test('ломается', () => { assert.equal(1, 2, 'не сошлось') })
            test('in the source', () => price(-1))
            test('around', async (t) => {
              await t.test('inner', () => { throw new Error('inside') })
              await t.test('fine', () => {})
            })
            describe('hook', () => {
              beforeEach(() => { throw new Error('no database') })
              it('never runs', () => {})
            })
            test('later', { todo: 'в январе' }, () => { throw new Error('x') })
        """,
        "tests/broken.test.js": "const = 1\n",
        "tests/exit.test.js": "require('node:test').test('leaves', () => process.exit(3))\n",
    })
    run = start("node", root, "tests")
    bad = "tests/bad.test.js"
    found = told(run)
    assert (run.ok, run.broken) == (False, "")
    assert found.pop("tests/exit.test.js")[0] == "failed"
    assert found.pop("tests/broken.test.js")[0] == "failed"
    assert found == {
        f"{bad}::ломается": ("failed", f"{bad}:4: AssertionError [ERR_ASSERTION]: не сошлось"),
        f"{bad}::in the source": ("failed", "src/price.js:2: RangeError: нет такой цены"),
        f"{bad}::around::inner": ("failed", f"{bad}:7: Error: inside"),
        f"{bad}::around::fine": ("passed", ""),
        f"{bad}::around": ("failed", "1 subtest failed"),
        f"{bad}::hook::never runs": ("failed", f"{bad}:11: Error: no database"),
        f"{bad}::later": ("skipped", "в январе"),
    }

    alone = start("node", root, "tests", only=["tests/broken.test.js"])
    assert (alone.ok, statuses(alone)) == (False, {"tests/broken.test.js": "failed"})
    assert alone.broken.startswith("tests/broken.test.js cannot be loaded:")
    assert "SyntaxError" in alone.broken


@pytest.mark.parametrize("paths", [("tests/nowhere",), ("src",), ()])
def test_no_tests_in_node_is_not_ok_and_not_broken(root, paths):
    write(root, {"src/a.js": "", "tests/empty.test.js": "console.log('no test in here')\n"})
    run = start("node", root, *paths)
    assert (run.ok, run.cases, run.broken) == (False, [], "")


def test_node_stops_at_the_first_failure(root):
    write(root, {"a.test.js": """\
        const { test } = require('node:test')
        test('one', () => {})
        test('two', () => { throw new Error('x') })
        test('three', () => {})
    """})
    assert statuses(start("node", root, stop_first=True)) == {"a.test.js::one": "passed", "a.test.js::two": "failed"}


def test_a_hanging_test_in_node_is_stopped_and_named(root):
    write(root, {"tests/slow.test.js": """\
        const { spawn } = require('node:child_process')
        const { writeFileSync } = require('node:fs')
        const { describe, it, test } = require('node:test')
        test('quick', () => {})
        describe('Корзина', () => {
          it('зависает', async () => {
            const child = spawn(process.execPath, ['-e', 'setTimeout(() => {}, 600000)'])
            writeFileSync('child', String(child.pid))
            await new Promise((resolve) => setTimeout(resolve, 600000))
          })
        })
    """})
    for limit in (5, 20, 80):  # a busy machine may need longer than the first ones to reach the test
        run = start("node", root, coverage=True, timeout=limit)
        if (root / "child").exists():
            break
    quick, hangs = "tests/slow.test.js::quick", "tests/slow.test.js::Корзина::зависает"
    assert (run.ok, run.broken, statuses(run)) == (False, "", {quick: "passed", hangs: "failed"})
    assert run.cases[-1].message == f"it did not end within {limit} s"
    assert not proc.alive(int((root / "child").read_text()))


def test_a_process_that_does_not_end_after_its_tests(root):
    write(root, {"a.test.js": "require('node:test').test('fine', () => {})\nsetInterval(() => {}, 1000)\n"})
    for limit in (5, 20, 80):
        run = start("node", root, timeout=limit)
        if len(run.cases) > 1:
            break
    assert (run.ok, statuses(run)) == (False, {"a.test.js::fine": "passed", "a.test.js": "failed"})


def test_typescript_in_a_folder_of_its_own(root):
    if "strip" not in proc.run(["node", "-p", "process.features.typescript"], root).out:
        pytest.skip("this Node does not run TypeScript")
    write(root, {
        "web/package.json": '{"type": "module"}',
        "web/src/price.ts": """\
            export interface Item { price: number }

            export function price(item: Item): number {
              return item.price
            }
        """,
        "web/tests/[id].test.ts": """\
            import assert from 'node:assert'
            import test from 'node:test'
            import { price } from '../src/price.ts'
            test('id', () => assert.equal(price({ price: 2 }), 2))
        """,
        "web/tests/i.test.ts": "throw new Error('the name of the other file was taken for a pattern')\n",
        "web/tests/old/a.test.ts": "throw new Error('excluded')\n",
        "tests/a.test.ts": "throw new Error('not of this suite')\n",
    })
    run = start("node", root, "tests", cwd="web", exclude=("tests/old", "tests/i.test.ts"), coverage=True)
    assert (run.ok, run.broken, statuses(run)) == (True, "", {"web/tests/[id].test.ts::id": "passed"})
    assert run.executed == run.executable == {"web/src/price.ts": {3, 4}, "web/tests/[id].test.ts": {4}}


def test_lines_of_the_source_of_a_compiled_file(sample):
    run = start("node", sample("compiled"), "tests", coverage=True)
    assert (run.ok, run.broken) == (True, "")
    assert sources(run.executed) == {"src/price.ts": {6, 9, 11, 12, 13, 14, 22, 23, 26}}
    assert sources(run.executable) == {"src/price.ts": {6, 9, 11, 12, 13, 14, 17, 18, 22, 23, 24, 26}}


def test_what_else_is_in_a_raw_coverage(root, tmp_path):
    """Only files of the project count, with the text that ran. The innermost range says whether a place ran."""
    write(root, {"changed.js": "a()\n", "node_modules/x/index.js": "a()\n", "../outside.js": "a()\n"})
    (root / "a.js").write_bytes(b"one()\ntwo(\n)\nthree()\n")
    raw = tmp_path / "raw"
    (raw / "v8").mkdir(parents=True)

    def script(url, *ranges):
        places = [{"startOffset": first, "endOffset": last, "count": count} for first, last, count in ranges]
        return {"scriptId": "1", "url": url, "functions": [{"functionName": "", "isBlockCoverage": True, "ranges": places}]}

    names = ["node_modules/x/index.js", "../outside.js", "gone.js"]
    (raw / "v8" / "coverage-7-1-0.json").write_text(json.dumps({"result": [
        script((root / "a.js").as_uri(), (0, 21, 1), (6, 13, 0)), script((root / "changed.js").as_uri(), (0, 99, 1)),
        script("file://server/share/a.js", (0, 4, 1)), script("node:fs", (0, 4, 1)), script("evalmachine.<anonymous>", (0, 4, 1)),
        *(script((root / name).absolute().as_uri(), (0, 4, 1)) for name in names),
    ]}), encoding="utf-8")
    (raw / "v8" / "coverage-7-2-0.json").write_text('{"result": [{"url', encoding="utf-8")  # stopped while it wrote this
    run = runners.TestRun(True, [], "", 0.0)
    v8.add_lines(run, raw, root, {}, 60)
    assert (run.ok, run.broken, run.executed, run.executable) == (True, "", {"a.js": {1, 4}}, {"a.js": {1, 2, 4}})


# --- vitest, jest and Playwright -------------------------------------------------------------------------------------


ALL = pytest.mark.parametrize("runner", ["vitest", "jest", "playwright"])
FOLDER = {"vitest": "tests", "jest": "tests", "playwright": "e2e"}
ONE = {"vitest": "tests/unit/cart.test.ts::Корзина::скидка::считает сумму", "jest": NESTED,
       "playwright": "e2e/shop.spec.js::Магазин::the tool"}
BROKEN = {"vitest": "tests/bad/broken.test.ts", "jest": "tests/bad/broken.test.js", "playwright": "e2e/broken.spec.js"}


@pytest.fixture
def port():
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        return {"SHOP_PORT": str(free.getsockname()[1])}


@programs
@pytest.mark.parametrize(("runner", "end", "config", "more"), [
    ("vitest", "ts", ("vitest.config.js", "export default { test: { coverage: { thresholds: { lines: 100 } } } }\n"), set()),
    ("jest", "js", ("jest.config.js", "module.exports = { coverageThreshold: { global: { lines: 100 } } }\n"), {28}),
])
def test_lines_of_vitest_and_jest(real, runner, end, config, more):
    root = real(runner)
    write(root, dict([config]))  # a limit for all tests together, not for a part of them
    run = start(runner, root, "tests/unit", coverage=True)
    assert (run.ok, run.broken) == (True, "")
    assert statuses(run) == {f"tests/unit/cart.test.{end}::{name}": status for name, status in UNIT.items()}
    assert run.executed == {f"src/cart.{end}": TOTAL | DISCOUNT | more}
    assert run.executable == {f"src/cart.{end}": TOTAL | DISCOUNT | NEVER | more}


@programs
def test_lines_of_playwright(real, port):
    """Its server is stopped by force at the end, on every system."""
    run = start("playwright", real("playwright"), "e2e/shop.spec.js", coverage=True, env=port)
    assert (run.ok, run.broken) == (True, "")
    shop = "e2e/shop.spec.js::Магазин"
    assert statuses(run) == {f"{shop}::отвечает (сразу)": "passed", f"{shop}::the tool": "passed", f"{shop}::потом": "skipped",
                             f"{shop}::fails as expected": "passed"}
    assert sources(run.executed) == {"src/cart.js": TOTAL, "src/server.js": {4, 5, 9, 11, 12}, "src/tool.js": {1, 2, 6}}
    assert sources(run.executable) == {
        "src/cart.js": TOTAL | DISCOUNT | NEVER, "src/server.js": {4, 5, 6, 7, 9, 11, 12}, "src/tool.js": {1, 2, 3, 4, 6}}


@programs
@ALL
def test_programs_run_only_the_asked_test(real, port, runner):
    run = start(runner, real(runner), FOLDER[runner], only=[ONE[runner]], stop_first=True, env=port)
    assert (run.ok, run.broken, statuses(run)) == (True, "", {ONE[runner]: "passed"})


@programs
@ALL
def test_failures_in_programs(real, port, runner):
    root = real(runner)
    bad, file = BROKEN[runner].replace("broken", "bad"), BROKEN[runner].replace("broken", "snapshot")
    if runner != "playwright":
        head = "import { expect, test } from 'vitest'\n" if runner == "vitest" else ""
        write(root, {file: f"{head}test('new', () => expect(1).toMatchSnapshot())\n"})
    before = {path for folder in root.iterdir() if folder.name != "node_modules" for path in (folder, *folder.rglob("*"))}
    run = start(runner, root, FOLDER[runner], coverage=True, env=port)

    assert (run.ok, run.broken) == (False, "")
    found = {name: status for name, status in statuses(run).items() if name.partition("::")[0] in (bad, BROKEN[runner], file)}
    if runner == "playwright":
        assert found == {f"{bad}::падает": "failed", f"{bad}::only in one project": "failed"}
    else:
        assert found == {
            f"{bad}::Корзина::падает": "failed", f"{bad}::Корзина::когда-нибудь": "skipped", f"{bad}::Корзина::номер 1": "passed",
            f"{bad}::Корзина::номер 2": "failed", f"{bad}::throws": "failed", BROKEN[runner]: "failed", f"{file}::new": "failed"}
    assert any(message.startswith(f"{bad}:") for _, message in told(run).values())
    after = {path for folder in root.iterdir() if folder.name != "node_modules" for path in (folder, *folder.rglob("*"))}
    assert after == before  # no reports, no new snapshots in the project


@programs
@ALL
def test_programs_that_tested_nothing(real, port, runner):
    root = real(runner)
    none = start(runner, root, "tests/nowhere", coverage=True, env=port)
    assert (none.ok, none.cases, none.broken) == (False, [], "")

    write(root, {BROKEN[runner]: "const = 1\n"})
    run = start(runner, root, FOLDER[runner], only=[BROKEN[runner]], env=port)
    assert (run.ok, statuses(run)) == (False, {BROKEN[runner]: "failed"})
    assert run.broken.startswith(f"{BROKEN[runner]} cannot be loaded:")


@programs
@pytest.mark.parametrize(("runner", "file", "text", "name"), [
    # these two hear nothing from a process that never rests, only that it began with the file
    ("vitest", "tests/hang.test.js", "import { test } from 'vitest'\ntest('зависает', () => { while (true); })\n", ""),
    ("jest", "tests/hang.test.js", "test('зависает', () => { while (true); })\n", ""),
    ("playwright", "e2e/hang.spec.js", """\
        import { test } from '@playwright/test'
        test('зависает', async () => {
          test.setTimeout(0)
          await new Promise((resolve) => setTimeout(resolve, 600000))
        })
    """, "::зависает"),
])
def test_a_hanging_test_in_programs_is_stopped_and_named(real, port, runner, file, text, name):
    root = real(runner)
    write(root, {file: text})
    for limit in (15, 60, 240):  # a busy machine may need longer than the first ones to reach the test
        run = start(runner, root, FOLDER[runner], only=[file], coverage=True, timeout=limit, env=port)
        if run.cases:
            break
    assert (run.ok, run.broken, statuses(run)) == (False, "", {f"{file}{name}": "failed"})
    assert run.cases[0].message == f"it did not end within {limit} s"
