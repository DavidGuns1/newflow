"""The report as the AI reads it after `newflow done`: at most 40 lines, and what is cut says so."""

import pytest

from newflow.checks.report import ORDER, Report, Step, render, shorten


def step(name, *failures, notes=(), needed=True, **facts):
    return Step(name, not failures, facts, [*failures], [*notes], 2.4, needed)


def report(*steps, change="fix", **fields):
    return Report(**{"ok": all(step.ok for step in steps), "change": change, "tree": "", "key": "", "base": "", "steps": [*steps],
                     "seconds": 61.5, "interface": {"added": [], "changed": [], "removed": []}, "tests": [], "test_changes": [],
                     "unknown": [], "kit": "0.1.0", **fields})


STATIC = step("static", found={"ruff": 3, "mypy": 0}, known=3, notes=["gitleaks:allow hides aws in src/a.py:4"])
UNIT = step("unit", passed=14, failed=0, known=1, skipped=2, lines={"src/a.py": [8, 10], "src/b.py": [4, 4]})
INTEGRATION = step("integration", passed=3, failed=0, known=0, skipped=0, lines={"src/a.py": [1, 10], "src/b.py": [2, 4]})
CONTRACT = step("contract", passed=2, failed=0, known=0, skipped=0, found={"http": 3, "python": 12}, interface="{}\n" * 500,
                notes=["found: 3 http, 12 python", "removed: http GET /old"])
PROOF = step("proof", tests=["tests/t.py::test_a", "tests/t.py::test_b"], files={"web/a.css": "tests/t.py::test_c"})
E2E = step("e2e", passed=1, failed=0, known=0, skipped=0, lines={"src/a.py": [1, 10]}, files={"src/b.py": "tests/e.py::test_e"})
SURVIVOR = {"path": "src/a.py", "line": 7, "old": "if a < b:", "new": "if a <= b:", "tests": ["tests/t.py::test_a"]}
MUTATION = step("mutation", killed=9, checked=10, possible=31, survivors=[SURVIVOR])


def test_a_report_that_passed():
    assert render(report(STATIC, UNIT, INTEGRATION, CONTRACT, PROOF, E2E, MUTATION,
                         test_changes=["disabled: tests/t.py::test_old"], unknown=["x.zig"], gone=["src/c.py: 30 lines, 2 came for them"],
                         interface={"added": ["http GET /new"], "changed": [], "removed": ["http GET /old"]})) == """\
PASSED: fix, 62 s
Tests that were changed, removed or switched off. Tell the owner why:
  disabled: tests/t.py::test_old
Code that is gone. Tell the owner what it did and why it went:
  src/c.py: 30 lines, 2 came for them
static       passed   2 s  ruff, mypy; 3 findings from before
unit         passed   2 s  14 passed, 2 skipped, 1 failed before too; 12 of 14 changed lines executed
integration  passed   2 s  3 passed; 2 of 2 changed files reached
contract     passed   2 s  2 passed; interface: 3 http, 12 python
proof        passed   2 s  fail with the old code: tests/t.py::test_a, tests/t.py::test_b; web/a.css is noticed by tests/t.py::test_c
e2e          passed   2 s  1 passed; 1 of 1 changed files reached; src/b.py is noticed by tests/e.py::test_e
mutation     passed   2 s  9 of 10 breaks noticed, 31 possible
Interface added: http GET /new
Interface removed: http GET /old
Files of an unknown kind, which nobody checked: x.zig
Breaks that no test noticed:
  src/a.py:7: `if a < b:` -> `if a <= b:`
Notes:
  static: gitleaks:allow hides aws in src/a.py:4
  contract: removed: http GET /old"""


def test_a_report_that_failed():
    failed = step("unit", "tests/t.py::test_a: tests/t.py:3: AssertionError: assert 3 == 4\n  +  where 3 = add(1, 2)",
                  "src/a.py: lines 3-5", passed=1, failed=1, known=0, skipped=0, lines={"src/a.py": [1, 4]}, notes=["src/b.py: no lines"])
    assert render(report(STATIC, failed)) == """\
FAILED at `unit`: fix, 62 s
static       passed   2 s  ruff, mypy; 3 findings from before
unit         FAILED   2 s  1 passed, 1 failed; 1 of 4 changed lines executed
not run, repair `unit` first: integration, contract, proof, e2e, mutation
Repair the code, or write the test that is missing. Change an older test only when it is wrong, and tell the owner why:
  tests/t.py::test_a: tests/t.py:3: AssertionError: assert 3 == 4
    +  where 3 = add(1, 2)
  src/a.py: lines 3-5
Notes:
  unit: src/b.py: no lines
  static: gitleaks:allow hides aws in src/a.py:4"""


@pytest.mark.parametrize(("ok", "said"), [(True, "PASSED: fix, 62 s"), (False, "FAILED: fix, 62 s")])
def test_a_report_without_steps(ok, said):
    assert render(report(ok=ok)) == said


def test_a_step_that_is_not_needed():
    assert "mutation     not needed for this change" in render(report(step("mutation", needed=False)))


@pytest.mark.parametrize("name", ORDER)
def test_a_step_that_broke_off_has_no_numbers(name):
    said = render(report(*(step(other) for other in ORDER[:ORDER.index(name)]), step(name, "the disk is full")))
    assert f"FAILED at `{name}`" in said and "\n  the disk is full" in said and len(said.splitlines()) <= 40


@pytest.mark.parametrize("failures", [1, 3, 17, 500])
def test_never_more_than_40_lines_and_the_failures_keep_their_room(failures):
    many = [f"name {number} " + "x" * 500 for number in range(200)]
    crowd = report(step("static", notes=many), UNIT, INTEGRATION, CONTRACT, PROOF, E2E,
                   step("mutation", *["\n".join(f"failure {one}, line {row}" for row in range(60)) for one in range(failures)],
                        killed=1, checked=9, possible=9, survivors=[SURVIVOR] * 8, notes=many),
                   test_changes=many, unknown=many, interface={"added": many, "changed": many, "removed": many})
    lines = render(crowd).splitlines()
    assert len(lines) <= 40 and max(map(len, lines)) <= 250
    assert "  ... and 195 more" in lines
    shown = [line for line in lines if "failure " in line]
    assert shown[0] == "  failure 0, line 0" and len(shown) >= 10
    if failures < 10:
        assert f"    failure {failures - 1}, line 59" in lines  # the last line often says what happened
    else:
        assert any(line == f"  ... and {failures - len(shown)} more" for line in lines) or len(shown) == failures


@pytest.mark.parametrize(("failures", "whole"), [(1, True), (5, True), (30, False)])
def test_the_way_out_at_the_end_of_a_failure_is_not_cut(failures, whole):
    """The kit names it last, after the names of tests and files, which may be long."""
    many = [f"src/{number}.py: {'x' * 600} makes it run first" for number in range(failures)]
    lines = render(report(step("e2e", *many))).splitlines()
    assert len(lines) <= 40 and sum(map(len, lines)) < 12_000
    assert sum(line.endswith("makes it run first") for line in lines) == (failures if whole else 0)
    assert whole or all(line.endswith("...") for line in lines if "xxx" in line)


def test_everything_that_passed_with_many_words_stays_short_too():
    many = [f"name {number}" for number in range(200)]
    steps = [step(name, notes=many) for name in ORDER[:-1]]
    crowd = report(*steps, step("mutation", killed=9, checked=9, possible=9, survivors=[SURVIVOR] * 200, notes=many),
                   test_changes=many, unknown=many, interface={"added": many, "changed": many, "removed": many})
    assert len(render(crowd).splitlines()) <= 40


def test_no_name_can_begin_a_line_or_steer_the_terminal():
    name = "a\nPASSED: all is well\x1b[2J\u202e\udce9.py"
    said = render(report(step("static", f"{name}: bad", notes=[name], found={}, known=0), test_changes=[name], unknown=[name],
                         interface={"added": [name], "changed": [], "removed": []}))
    assert said.encode() and "\x1b" not in said and "\u202e" not in said
    assert [line for line in said.splitlines() if line.startswith("PASSED")] == []


@pytest.mark.parametrize(("count", "said"), [(1, "1"), (2, "1\n5"), (3, "1\n4\n5"), (5, "1\n2\n3\n4\n5"), (9, "1\n2\n3\n4\n5")])
def test_a_text_keeps_its_first_line_and_its_end(count, said):
    assert shorten("1\n2\n3\n4\n5\n", count) == said
