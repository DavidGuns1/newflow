"""Reports of vitest 5, jest 30 and Playwright 1.66, recorded from the samples next to them, and how these programs are started."""

import json
import os
import re
import shutil
from pathlib import Path

import pytest

from newflow import proc
from newflow.checks import runners
from newflow.checks.runners import COLOUR, Case, istanbul, jest, node, playwright
from newflow.config import Suite

SAMPLES = Path(__file__).parents[1] / "samples" / "js"
RAN = {6, 7, 8, 9, 11, 14, 15, 18, 19, 20}  # of the file `cart` of every sample, by a test that calls `total` and `discount`
NOT = {16, 24, 25}


@pytest.fixture
def recorded(tmp_path):
    """Gives a report as if the sample had been tested in `tmp_path`."""
    def write(name, folder):
        shutil.copytree(SAMPLES / folder, tmp_path, dirs_exist_ok=True)
        file = tmp_path / f"report-{name}"
        text = (SAMPLES / "recorded" / name).read_text(encoding="utf-8")
        file.write_text(text.replace("@ROOT@", json.dumps(tmp_path.as_posix())[1:-1]), encoding="utf-8")
        return file

    return write


def statuses(run):
    return {case.id: case.status for case in run.cases}


def told(cases):
    return {case.id: (case.status, COLOUR.sub("", case.message).partition("\n")[0]) for case in cases}


# --- results ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("name", "file", "line", "wrong", "wrong2"), [
    ("vitest", "tests/bad/bad.test.ts", 6, "AssertionError: expected +0 to be 1 // Object.is equality",
     "AssertionError: expected 2 to be 1 // Object.is equality"),
    ("jest", "tests/bad/bad.test.js", 5, "Error: expect(received).toBe(expected) // Object.is equality",
     "Error: expect(received).toBe(expected) // Object.is equality"),
])
def test_results_of_vitest_and_jest(tmp_path, recorded, name, file, line, wrong, wrong2):
    cases = jest.read(recorded(f"{name}.json", name), tmp_path, tmp_path)
    broken = next(case for case in cases if case.id == file.replace("bad.test", "broken.test"))
    cases.remove(broken)
    assert told(cases) == {
        f"{file}::Корзина::падает": ("failed", f"{file}:{line}: {wrong}"),
        f"{file}::Корзина::когда-нибудь": ("skipped", ""),
        f"{file}::Корзина::номер 1": ("passed", ""),
        f"{file}::Корзина::номер 2": ("failed", f"{file}:{line + 3}: {wrong2}"),
        f"{file}::throws": ("failed", f"src/cart.{file[-2:]}:16: RangeError: скидка больше цены"),
    }
    assert broken.status == "failed"
    assert broken.message


def test_results_of_playwright(tmp_path, recorded):
    cases, problems = playwright.read(recorded("playwright.json", "playwright"), tmp_path, tmp_path)
    assert problems == []
    assert told(cases) == {
        "e2e/bad.spec.js::падает": ("failed", "e2e/bad.spec.js:5: Error: expect(received).toBe(expected) // Object.is equality"),
        "e2e/bad.spec.js::only in one project":  # one id for all browsers, the worst result counts
            ("failed", "e2e/bad.spec.js:8: Error: expect(received).toBe(expected) // Object.is equality"),
        "e2e/shop.spec.js::Магазин::отвечает (сразу)": ("passed", ""),
        "e2e/shop.spec.js::Магазин::the tool": ("passed", ""),
        "e2e/shop.spec.js::Магазин::потом": ("skipped", ""),
        "e2e/shop.spec.js::Магазин::fails as expected": ("passed", ""),
    }


def test_a_playwright_file_that_cannot_be_loaded(tmp_path, recorded):
    cases, problems = playwright.read(recorded("playwright-broken.json", "playwright"), tmp_path, tmp_path)
    assert [(case.id, case.status) for case in cases if "::" not in case.id] == [("e2e/broken.spec.js", "failed")]
    assert "SyntaxError" in next(case.message for case in cases if case.id == "e2e/broken.spec.js")
    assert problems == []


def test_a_playwright_server_that_does_not_start(tmp_path, recorded):
    cases, problems = playwright.read(recorded("playwright-no-server.json", "playwright"), tmp_path, tmp_path)
    assert cases == []
    assert "webServer" in "\n".join(problems)


@pytest.mark.parametrize(("text", "expected"), [
    ("Error: a\n\nb\n    at Object.<anonymous> (@/src/my (1).js:12:5)\n    at @/tests/a.js:1:1", "src/my (1).js:12: Error: a\n\nb"),
    ("Error: a\n    at node:internal/x:1:1\n    at f (@/node_modules/x/i.js:3:3)\n    at async @/tests/a.js:7:1", "tests/a.js:7: Error: a"),
    ("Error: a\n    at f (file://@/src/%D1%86%D0%B5%D0%BD%D0%B0.js:2:1)", "src/цена.js:2: Error: a"),
    ("Error: a\n    at f (//server/share/a.js:2:1)\n    at async Promise.all (index 0)", "Error: a"),
    ("expected at 5\nat the end", "expected at 5"),
    ("", ""),
])
def test_the_place_of_an_error(tmp_path, text, expected):
    root = tmp_path.as_posix()
    text = text.replace("file://@", Path(root).as_uri()).replace("@", root)
    assert node.message(text, tmp_path, tmp_path) == expected


# --- lines -----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("name", "file", "more"), [("vitest", "src/cart.ts", set()), ("jest", "src/cart.js", {28})])
def test_lines_of_a_coverage_in_the_format_of_istanbul(tmp_path, recorded, name, file, more):
    executed, executable = istanbul.read(recorded(f"{name}-coverage.json", name), tmp_path, tmp_path)
    assert (executed, executable) == ({file: RAN | more}, {file: RAN | NOT | more})


def test_lines_inside_of_long_statements(tmp_path):
    (tmp_path / "a.js").write_text("\n".join([
        "register(",  # 1: statement 0
        "  'name',",
        "  () => {",  # 3: function 0, never called
        "    // a comment",
        "    work()",  # 5: statement 1
        "  },",
        "  ok",  # 7: a branch with two arms
        "    ? 'yes'",
        "    : 'no',",
        ")",
        "function late(",  # 11: function 1, never called
        "  a = 1,",
        ") {}",
        "app.get('/a', () => {",  # 14: statement 2 ran, function 2 was never called
        "  work()",  # 15: statement 3
        "})",
    ]), encoding="utf-8")

    def span(first, last):
        return {"start": {"line": first, "column": 0}, "end": {"line": last, "column": None}}

    report = tmp_path / "coverage-final.json"
    report.write_text(json.dumps({str(tmp_path / "a.js"): {
        "statementMap": {"0": span(1, 10), "1": span(5, 5), "2": span(14, 16), "3": span(15, 15)},
        "s": {"0": 1, "1": 0, "2": 1, "3": 0},
        "fnMap": {"0": {"decl": span(3, 3), "loc": span(3, 6)}, "1": {"decl": span(11, 11), "loc": span(13, 13)},
                  "2": {"loc": span(14, 16)}},
        "f": {"0": 0, "1": 0, "2": 0},
        "branchMap": {"0": {"locations": [span(8, 8), span(9, 9), {"start": {}, "end": {}}]}}, "b": {"0": [1, 0, 0]},
    }, "//server/share/b.js": {"statementMap": {"0": span(1, 1)}, "s": {"0": 1}, "fnMap": {}, "f": {}, "branchMap": {}, "b": {}}}),
        encoding="utf-8")
    executed, executable = istanbul.read(report, tmp_path, tmp_path)
    assert executed == {"a.js": {1, 2, 7, 8}}
    assert executable == {"a.js": {1, 2, 5, 7, 8, 9, 11, 12, 14, 15}}


def test_lines_without_code():
    text = ("a()\n\n// b\n/* c\nd */\n  /** e */\n})\nx = '/*'\ny\n'*/'\nz // f\n/* g */ h\nПривет()\n"
            "/* i */ /* j\nk */ /* l */ m()\n/*/ n\no */")
    assert istanbul.code_lines(text) == {1, 8, 9, 10, 11, 12, 13, 15}
    names = "import a from 'a'\nimport {\n  b,\n  c as d\n} from 'b'\nexport { a }\nexport * from 'c'\nexport class E extends F {\n  x = 1"
    assert istanbul.code_lines(names) == {9}
    others = "import('a')\nimport.meta.x\nimport {\n  b,\n  call()\nc\nexport const d = {\n  e,\n}\nconst A = class { x = 1 }\n"
    assert istanbul.code_lines(others) == {1, 2, 5, 6, 7, 8, 10}


# --- starting --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("lock", "command"), [
    ("package-lock.json", "npm install --save-dev"), ("pnpm-lock.yaml", "pnpm add --save-dev"), ("yarn.lock", "yarn add --dev"),
    ("bun.lock", "bun add --dev"), ("", "npm install --save-dev"),
])
def test_the_command_that_installs_a_missing_package(tmp_path, lock, command):
    (tmp_path / "web").mkdir()
    if lock:
        (tmp_path / lock).write_text("", encoding="utf-8")
    run = node.missing(["vitest", "@vitest/coverage-v8@5.1.2"], Suite("vitest"), tmp_path)
    assert (run.ok, run.cases) == (False, [])
    assert run.broken == (f"vitest and @vitest/coverage-v8 are not installed for this project. "
                          f"Run: {command} vitest @vitest/coverage-v8@5.1.2")

    (tmp_path / "web" / "yarn.lock").write_text("", encoding="utf-8")
    assert node.missing(["jest"], Suite("jest", cwd="web"), tmp_path).broken == (
        "jest is not installed for this project. Run in web: yarn add --dev jest")


@pytest.mark.parametrize("scripts", ["./bin/jest.js", {"jest": "./bin/jest.js"}])
def test_the_program_of_a_package(tmp_path, scripts):
    package = tmp_path / "node_modules" / "jest"
    package.mkdir(parents=True)
    (package / "package.json").write_text(json.dumps({"bin": scripts}), encoding="utf-8")
    web = tmp_path / "web"
    web.mkdir()
    assert node.installed("jest", tmp_path, web) == package
    assert node.program(package) == ["node", str(package / "bin" / "jest.js")]
    assert node.installed("jest", web, web) is None  # it lies outside of the project


@pytest.mark.parametrize(("runner", "coverage", "broken"), [
    ("jest", True, "jest is not installed for this project. Run: npm install --save-dev jest"),
    ("playwright", True, "@playwright/test is not installed for this project. Run: npm install --save-dev @playwright/test"),
    ("vitest", False, "vitest is not installed for this project. Run: npm install --save-dev vitest"),
    ("vitest", True, "vitest and @vitest/coverage-v8 are not installed for this project. "
                     "Run: npm install --save-dev vitest @vitest/coverage-v8"),
])
def test_a_missing_program(tmp_path, runner, coverage, broken):
    run = runners.run(Suite(runner), tmp_path, coverage=coverage, timeout=9)
    assert (run.ok, run.cases, run.broken) == (False, [], broken)


def test_vitest_without_its_coverage(tmp_path):
    package = tmp_path / "node_modules" / "vitest" / "package.json"
    package.parent.mkdir(parents=True)
    package.write_text('{"version": "5.1.2"}', encoding="utf-8")
    run = runners.run(Suite("vitest"), tmp_path, coverage=True, timeout=9)
    assert run.broken == "@vitest/coverage-v8 is not installed for this project. Run: npm install --save-dev @vitest/coverage-v8@5.1.2"


def test_commands_of_installed_packages_are_found(tmp_path):
    env = node.environment(tmp_path, tmp_path / "web", {"PATH": "mine"})
    places = [tmp_path / "web" / "node_modules" / ".bin", tmp_path / "node_modules" / ".bin"]
    assert env["PATH"].split(os.pathsep) == [*map(str, places), "mine"]


FILES = ["tests/unit/a.test.js", "tests/unit/old/b.test.js", "tests/unit-db/c.test.js", "tests/one (1).test.js", "tests/one 1.test.js",
         "lib/tests/unit/d.test.js", "tests/unit/x.slow.test.js"]


@pytest.mark.parametrize(("paths", "exclude", "only", "found"), [
    (("tests/unit",), (), (), [0, 1, 6]),
    (("tests/unit/",), ("tests/unit/old", "tests/unit/*.slow.test.js"), (), [0]),
    (("tests/unit", "tests/one (1).test.js"), (), (), [0, 1, 3, 6]),
    ((), ("tests",), (), [5]),
    ((), (), (), [0, 1, 2, 3, 4, 5, 6]),
    (("tests",), (), ("web/tests/unit/a.test.js::A::b", "web/tests/one 1.test.js"), [0, 4]),
])
def test_which_files_a_program_gets(paths, exclude, only, found):
    suite = Suite("jest", cwd="web", paths=paths, exclude=exclude)
    one = re.compile(node.file_pattern(suite, only, node.escape("C:/my (own) project/web")))
    two = re.compile(node.file_pattern(suite, only, r"[\\/]web", r"[\\/]"))
    assert [number for number, file in enumerate(FILES) if one.search(f"C:/my (own) project/web/{file}")] == found
    assert [number for number, file in enumerate(FILES) if two.search(f"C:\\my\\web\\{file}".replace("/", "\\"))] == found


@pytest.mark.parametrize(("only", "found"), [
    (["a.js::Cart::adds (a|b)"], ["Cart adds (a|b)", "Cart > adds (a|b)", "Cart adds (a|b) @slow"]),
    (["a.js::Cart"], ["Cart adds (a|b)", "Cart > adds (a|b)", "Cart adds (a|b) @slow", "Cart adds more"]),
    (["a.js::Cart::adds", "a.js"], None),
    ([], None),
])
def test_which_names_a_program_gets(only, found):
    pattern = node.title_pattern(only, "^")
    names = ["Cart adds (a|b)", "Cart > adds (a|b)", "Cart adds (a|b) @slow", "Cart adds more", "Cartoon adds (a|b)", "My Cart adds (a|b)"]
    assert (pattern and [name for name in names if re.search(pattern, name)]) == (found or "")


# --- what the run proves ---------------------------------------------------------------------------------------------


def ends(tmp_path, cases, *notes, code=0, timed_out=False, only=(), stop_first=False, **settings):
    log = tmp_path / "log"
    log.write_text("".join(f"{json.dumps(note)}\n" for note in notes) + '{"start": ["half', encoding="utf-8")
    done = proc.Result(124 if timed_out else code, "last words\n", 1.0, timed_out)
    cases = [Case(name, status, 0.0, "") for name, status in cases.items()]
    return node.summary("jest", Suite("jest", **settings), tmp_path, only, stop_first, cases, log, done, 9.0)


def test_a_run_that_is_stopped_names_what_was_running(tmp_path):
    a, b = str(tmp_path / "a.js"), str(tmp_path / "b.js")
    run = ends(tmp_path, {"a.js::quick": "passed"}, {"start": [a]}, {"start": [a, "quick"]}, {"end": [a, "quick"]}, {"start": [a, "Cart"]},
               {"start": [a, "Cart", "hangs"]}, {"start": [b]}, {"end": [b]}, timed_out=True)
    assert (run.ok, run.broken) == (False, "")
    assert [(case.id, case.status, case.message) for case in run.cases] == [
        ("a.js::quick", "passed", ""), ("a.js::Cart::hangs", "failed", "it did not end within 9 s")]

    after = ends(tmp_path, {"a.js::quick": "passed"}, {"start": [a]}, {"end": [a]}, timed_out=True)
    assert "their process did not end within 9 s" in after.broken
    assert "last words" in ends(tmp_path, {}, timed_out=True).broken

    twice = ends(tmp_path, {"a.js::x": "passed"}, {"start": [a, "x"]}, timed_out=True)  # two tests of one name
    assert statuses(twice) == {"a.js::x": "failed"}
    assert len(twice.cases) == 1


def test_an_end_with_an_error_needs_a_failed_test(tmp_path):
    fine = {"a.js::x": "passed", "b.js::y": "skipped"}
    assert ends(tmp_path, fine).ok
    assert "ended with code 1, although no test failed:\nlast words" in ends(tmp_path, fine, code=1).broken
    assert not ends(tmp_path, {}).ok
    assert not ends(tmp_path, {}).broken


def test_tests_that_nobody_asked_for_do_not_count(tmp_path):
    found = {"a.js::Cart::x": "passed", "a.js::Cart::x more": "failed", "a.js::Cart": "failed", "lib/a.js::Cart::x": "failed"}
    run = ends(tmp_path, found, code=1, only=["a.js::Cart::x"])
    assert [case.id for case in run.cases] == ["a.js::Cart::x", "a.js::Cart"]  # the group itself failed around the test
    run = ends(tmp_path, {"tests/a.js::x": "passed", "lib/tests/a.js::x": "failed", "tests/old/a.js::x": "failed"}, code=1,
               paths=("tests",), exclude=("tests/old",))
    assert (run.ok, run.broken, [case.id for case in run.cases]) == (True, "", ["tests/a.js::x"])


def test_what_nobody_asked_for_may_have_kept_the_others_from_running(tmp_path):
    ran, more = {"a.js::x": "passed", "a.js::y": "skipped"}, str(tmp_path / "a.js")
    run = ends(tmp_path, ran, {"start": [more, "x more"]}, timed_out=True, only=["a.js::x", "a.js::y"])
    assert (run.ok, run.broken) == (False, "a.js::x more did not end within 9 s, the asked tests may not have run")
    run = ends(tmp_path, {**ran, "a.js::x more": "failed"}, code=1, only=["a.js::x", "a.js::y"], stop_first=True)
    assert (run.ok, run.broken) == (False, "a.js::x more failed first and ended the run, the asked tests may not have run")
    run = ends(tmp_path, {**ran, "a.js::x more": "failed"}, code=1, stop_first=True)
    assert (run.ok, run.broken) == (False, "")


def test_files_that_cannot_be_loaded(tmp_path):
    run = ends(tmp_path, {"a.js": "failed", "b.js::y": "passed"}, code=1)
    assert (run.ok, run.broken) == (False, "")
    assert "a.js cannot be loaded" in ends(tmp_path, {"a.js": "failed"}, code=1).broken
    asked = ends(tmp_path, {"a.js": "failed", "b.js::y": "passed"}, code=1, only=["a.js::x"])
    assert ([case.id for case in asked.cases], "a.js cannot be loaded" in asked.broken) == (["a.js"], True)
    helper = ends(tmp_path, {"src/helper.js": "failed"}, code=1, paths=("tests",))
    assert (helper.cases, "src/helper.js cannot be loaded" in helper.broken) == ([], True)


def test_lines_that_were_asked_for_and_not_written(tmp_path, recorded):
    shutil.copy(recorded("jest.json", "jest"), tmp_path / "report")
    good = ["tests/bad/bad.test.js::Корзина::номер 1"]
    done = proc.Result(1, "no space left\n", 1.0, False)
    for only, reason in ((good, "jest did not write which lines it executed:\nno space left"), ((), "")):
        run = jest.finish("jest", Suite("jest"), tmp_path, only, False, tmp_path, done, 9.0, coverage=True)
        assert (run.ok, run.broken, run.executed) == (False, reason, None)


def test_a_playwright_error_outside_of_the_tests():
    test, file = Case("e2e/a.spec.js::x", "passed", 0.0, ""), Case("e2e/b.spec.js", "failed", 0.0, "SyntaxError")
    run = runners.TestRun(True, [test], "", 0.0)
    playwright.outside(run, [test, Case("teardown.js", "failed", 0.0, "teardown.js:1: Error: a")], ["Error: b"])
    assert (run.ok, run.broken) == (False, "Error: b\nteardown.js:1: Error: a")
    run = runners.TestRun(False, [test, file], "", 0.0)
    playwright.outside(run, [test, file], [])  # it is among the results
    assert run.broken == ""
