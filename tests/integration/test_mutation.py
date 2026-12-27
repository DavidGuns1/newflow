"""Breaks of the changed lines in copies of a project: which of them the tests notice, and that the project itself is never touched."""

import hashlib
import os
import shutil
import sys
import threading
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_js_runners import packages, programs  # noqa: F401 - the first one is a fixture

from newflow import gitx, proc
from newflow.checks import copies, mutation, runners, trials
from newflow.checks.changes import Change
from newflow.checks.reach import Break, Group
from newflow.checks.report import Step
from newflow.checks.runners import Case, TestRun
from newflow.config import Limits, Suite
from newflow.errors import NewflowError

PRICE = """\
def price(total, member):
    if total > 100 and member:
        return total - 10
    return total
"""  # seven places: > 100 and, return - 10, return
TEST = "tests/test_app.py::"
SUITE = Suite("pytest", paths=("tests",), python=sys.executable)


def link(place, target):
    if proc.WINDOWS:
        import _winapi  # noqa: PLC0415
        _winapi.CreateJunction(str(target), str(place))
    else:
        place.symlink_to(target, target_is_directory=True)


@pytest.fixture(autouse=True)
def one_worker(monkeypatch):
    monkeypatch.setattr(trials, "WORKERS", 1)


@pytest.fixture
def two(monkeypatch):
    """Two copies may work at the same time."""
    monkeypatch.setattr(trials, "WORKERS", 2)
    monkeypatch.setattr(trials.os, "cpu_count", lambda: 8)


class Program:
    """Stands in for a test program. Its tests are functions that get what src/app.py of the copy defines."""

    def __init__(self, lines=None, **tests):
        self.tests = {f"{TEST}{name}": test for name, test in tests.items()}
        self.lines = {f"{TEST}{name}": found for name, found in (lines or {}).items()}  # test -> lines it executes; else all lines
        self.calls = []
        self.now = 0.0  # what the clock says
        self.costs = 1.0  # seconds of one run
        self.around = lambda call, run: run  # to let something else happen

    def __call__(self, suite, where, *, coverage, only=(), stop_first=False, timeout, env=None, wanted=None):
        text = (where / "src/app.py").read_text(encoding="utf-8")
        call = SimpleNamespace(suite=suite, where=where, text=text, coverage=coverage, only=list(only), stop_first=stop_first,
                               timeout=timeout, broken=text != self.original, thread=threading.get_ident())
        self.calls.append(call)
        run = self.around(call, self.run(call))
        self.now += run.seconds
        return run

    def run(self, call):
        names = {}
        try:
            exec(call.text, names)
        except SyntaxError as error:
            message = f"E   SyntaxError: {error}"
            return TestRun(False, [Case("tests/test_app.py", "failed", 0.0, message)], "", self.costs, broken=f"not loaded:\n{message}")
        cases = []
        for name, test in self.tests.items():
            if not call.only or name in call.only:
                try:
                    test(SimpleNamespace(**names))
                    cases.append(Case(name, "passed", 0.0, ""))
                except Exception as error:  # noqa: BLE001
                    cases.append(Case(name, "failed", 0.0, repr(error)))
        run = TestRun(all(case.status == "passed" for case in cases), cases, "", self.costs)
        if call.coverage:
            every = set(range(1, call.text.count("\n") + 1))
            by_test = {name: self.lines.get(name, every) for name in self.tests}
            run.executed, run.executable = {"src/app.py": set().union(*by_test.values())}, {"src/app.py": every}
            run.by_line = {"src/app.py": {line: {name for name, found in by_test.items() if line in found}
                                          for line in run.executed["src/app.py"]}}
        return run

    def tried(self):
        """The runs with a break."""
        return [call for call in self.calls if call.broken]


def the_edge(app):
    assert app.price(100, True) == 100


def a_member(app):
    assert app.price(101, True) == 91


def a_stranger(app):
    assert app.price(200, False) == 200


def anything(app):
    assert app.price(200, True) is not None


def the_smaller(app):
    assert app.price(1, 2) == 1


STRONG = {"the_edge": the_edge, "a_member": a_member, "a_stranger": a_stranger}
LINES = {"the_edge": {1, 2, 4}, "a_member": {1, 2, 3}, "a_stranger": {1, 2, 4}}  # of PRICE


@pytest.fixture
def check(project, monkeypatch):
    """Runs the step for src/app.py with this text, against a program or against real suites."""
    def start(program, text=PRICE, lines=None, suites=(SUITE,), limits=Limits(), seconds=600.0, seed=1):  # noqa: B008
        (project / "src" / "app.py").write_text(text, encoding="utf-8", newline="")
        if program:
            program.original = text
            monkeypatch.setattr(runners, "run", program)
            for module in (mutation, trials):
                monkeypatch.setattr(module, "monotonic", lambda: program.now)
        changed = Change("src/app.py", None, "M", "code", "python", frozenset(lines or range(1, text.count("\n") + 1)))
        before = contents(project)
        found = mutation.step(project, gitx.work_tree(project), [changed], suites, limits, seed=seed, seconds=seconds)
        assert contents(project) == before
        assert not program or not any(call.where.exists() for call in program.calls)
        assert Step.from_json(found.to_json()) == found
        return found
    return start


def write(folder, files):
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")


def contents(folder):
    """All tests share one folder with packages, and vitest writes its cache there when another test runs it at the same time."""
    found = {}
    for name, folders, files in os.walk(folder):
        if "node_modules" in folders:
            found["node_modules"] = sorted(entry.name for entry in Path(name, "node_modules").iterdir() if not entry.name.startswith(".vi"))
        folders[:] = [inner for inner in folders if inner not in (".git", "node_modules")]
        found |= {str(Path(name, file)): hashlib.sha256(Path(name, file).read_bytes()).hexdigest() for file in files}
    return found


def numbers(step):
    return step.facts["killed"], step.facts["checked"], step.facts["possible"]


# --- what is noticed -------------------------------------------------------------------------------------------------


def test_strong_tests_notice_every_break(check):
    program = Program(**STRONG)
    step = check(program)
    assert (step.name, step.ok, numbers(step), step.facts["survivors"], step.failures) == ("mutation", True, (7, 7, 7), [], [])
    assert not any(call.coverage or call.only for call in program.tried())  # each line needs all tests, so the suite runs as a whole


def test_weak_tests_get_the_places_that_nobody_looks_at(check):
    step = check(Program(anything=anything, a_stranger=a_stranger, lines={"anything": {1, 2, 3}, "a_stranger": {1, 2, 4}}))
    assert (step.ok, numbers(step)) == (False, (3, 7, 7))
    assert "3 of 7" in step.failures[0] and "60%" in step.failures[0]
    minus = {"path": "src/app.py", "line": 3, "old": "return total - 10", "new": "return total + 10", "tests": [f"{TEST}anything"]}
    assert minus in step.facts["survivors"]
    assert [one["line"] for one in step.facts["survivors"]] == [2, 2, 3, 3]
    [line] = [line for line in step.failures if "total + 10" in line]
    assert line == f"src/app.py:3: `return total - 10` -> `return total + 10` (run by {TEST}anything)"


def test_a_break_is_shown_in_its_line_without_secrets_and_not_endlessly(check):
    step = check(Program(anything=lambda app: None), f"def a():\n    b = [{'0 < 1, ' * 60}2 < 3, {'4 < 5, ' * 60}]\n    return b\n")
    assert all(len(one["old"]) < 250 and len(one["new"]) < 250 for one in step.facts["survivors"])
    assert all(one["old"] != one["new"] for one in step.facts["survivors"])
    text = "def a(b):\n    password = 'hunter2-hunter2'; c = b\\\n        and 'x'\n    return b\n"
    step = check(Program(anything=lambda app: None), text)
    assert any(one["old"].startswith("password = ") for one in step.facts["survivors"])
    assert "hunter2" not in step.to_json()


def test_the_text_names_ten_survivors_and_the_facts_all(check):
    step = check(Program(anything=lambda app: None), "".join(f"x{number} = a_{number} = {number}\n" for number in range(30)))
    assert numbers(step) == (0, 30, 30)
    assert (len(step.facts["survivors"]), len(step.failures)) == (30, 12)
    assert "20 more" in step.failures[-1]


def test_at_most_fifty_are_tried_and_chance_chooses(check):
    text = "".join(f"x{number} = {number}\n" for number in range(80))
    first, second = (check(Program(anything=lambda app: None), text, seed=seed).facts for seed in (1, 2))
    assert (first["checked"], first["possible"]) == (50, 80)
    assert first["survivors"] != second["survivors"]


def test_chance_chooses_among_all_files(project, monkeypatch):
    names = [f"src/m{number}.py" for number in range(4)]
    write(project, dict.fromkeys(names, "".join(f"x{number} = {number}\n" for number in range(20))))
    monkeypatch.setattr(runners, "run", lambda *args, **options: TestRun(True, [Case("t", "passed", 0.0, "")], "", 1.0))
    changed = [Change(name, None, "A", "code", "python", frozenset(range(1, 21))) for name in names]
    step = mutation.step(project, gitx.work_tree(project), changed, [Suite("command", command="x")], Limits(mutants=16), seed=1)
    assert {one["path"] for one in step.facts["survivors"]} == set(names)


@pytest.mark.parametrize(("killed", "checked", "chosen", "ok"), [
    (30, 50, 50, True), (29, 50, 50, False), (3, 5, 5, True), (2, 5, 5, False),
    (3, 4, 4, True), (2, 4, 4, False), (0, 1, 1, False), (1, 1, 1, True), (0, 2, 2, False), (1, 2, 2, True), (0, 1, 2, False),
    (3, 3, 50, False), (3, 4, 50, False), (5, 5, 50, True), (4, 4, 5, True), (0, 0, 5, False), (0, 0, 0, True),
])
def test_when_it_is_enough(killed, checked, chosen, ok):
    assert mutation.enough(killed, checked, chosen, Limits()) is ok
    assert mutation.enough(3, 4, 4, Limits(mutation_killed=90)) and not mutation.enough(4, 5, 5, Limits(mutation_killed=90))


def test_the_owner_may_ask_for_more(check):
    program = {"anything": anything, "the_edge": the_edge}
    first, second = (check(Program(**program), limits=Limits(mutation_killed=share)) for share in (71, 72))
    assert numbers(first) == numbers(second) == (5, 7, 7)
    assert (first.ok, second.ok) == (True, False)
    assert numbers(check(Program(**program), limits=Limits(mutants=2)))[1:] == (2, 7)


# --- which tests run -------------------------------------------------------------------------------------------------


def test_only_the_tests_of_the_line_run_and_the_first_failure_ends_it(check):
    program = Program(lines=LINES, **STRONG)
    check(program, lines={3})
    assert {tuple(call.only) for call in program.tried()} == {(f"{TEST}a_member",)}
    assert all(call.stop_first and not call.coverage for call in program.tried())


def test_a_line_that_no_test_runs_needs_no_run_to_survive(check):
    program = Program(a_stranger=a_stranger, lines={"a_stranger": {1, 2, 4}})
    step = check(program, lines={3, 4})
    assert numbers(step) == (1, 4, 4)
    assert len(program.tried()) == 1
    assert [one["tests"] for one in step.facts["survivors"]] == [[], [], []]
    assert "(no unit, integration or contract test runs this line)" in step.failures[1]


def test_one_place_that_no_test_runs_is_allowed_when_there_are_few(check):
    text = "def price(total, member):\n    if member:\n        total += total\n    return total\n"
    step = check(Program(a_stranger=a_stranger, lines={"a_stranger": {1, 2, 4}}), text, lines={3, 4})
    assert (step.ok, numbers(step)) == (True, (1, 2, 2))
    step = check(Program(a_stranger=a_stranger, lines={"a_stranger": {1, 2, 4}}), text, lines={3})
    assert (step.ok, numbers(step)) == (False, (0, 1, 1)), "the only one is not the one that may be missed"


def test_a_small_function_whose_tests_compare_nothing(check):
    """It has one place for a break. Its tests of every level only called it, and the wrong answer went to the main branch."""
    text = "def price(total, member):\n    return min(total, member)\n"
    step = check(Program(calls_it=lambda app: app.price(1, 2)), text)
    assert (step.ok, numbers(step)) == (False, (0, 1, 1))
    assert "noticed 0 of 1 " in step.failures[0] and "src/app.py:2: `return min(total, member)`" in step.failures[1]
    step = check(Program(looks_at_it=the_smaller), text)
    assert (step.ok, numbers(step)) == (True, (1, 1, 1))


def test_a_line_that_coverage_does_not_know_gets_all_tests_of_its_file(check):
    program = Program(lines={**LINES, "elsewhere": set()}, **STRONG, elsewhere=lambda app: None)

    def without_line_3(call, run):
        if call.coverage:
            run.executed["src/app.py"].discard(3)
            run.executable["src/app.py"].discard(3)
            del run.by_line["src/app.py"][3]
        return run

    program.around = without_line_3
    assert numbers(check(program, lines={3})) == (3, 3, 3)
    assert {tuple(call.only) for call in program.tried()} == {tuple(sorted(f"{TEST}{name}" for name in STRONG))}


def test_a_program_without_line_data_runs_all_its_tests(check):
    program = Program(anything=anything)
    program.around = lambda call, run: TestRun(run.ok, run.cases, run.output, run.seconds)
    step = check(program, suites=[Suite("command", command="make test")])
    assert numbers(step) == (1, 7, 7)
    assert all(call.only == [] for call in program.tried())
    assert {one["tests"] for one in step.facts["survivors"]} == {None}
    assert "(which tests run this line is not known)" in step.failures[1]


def test_a_survivor_names_the_files_that_load_its_code():
    one = Break("src/a.js", "js", mutation.Mutant(1, "5", "6", "x = 5", 4))
    found = trials.Trials([one], Limits(), 0.0)
    found.groups.append(Group(Suite("vitest"), TestRun(True, [], "", 1.0), frozenset(), frozenset()))
    assert found.names(one) is None
    found.groups[0].loaders["src/a.js"] = ["tests/a.test.js"]
    assert found.names(one) == ["tests/a.test.js"]


def test_only_programs_that_can_load_the_language_are_started(project, monkeypatch):
    (project / "web.js").write_text("x = 5;\n", encoding="utf-8")
    program = Program(anything=lambda app: None)
    monkeypatch.setattr(runners, "run", program)
    changed = Change("web.js", None, "A", "code", "javascript", frozenset({1}))
    step = mutation.step(project, gitx.work_tree(project), [changed], [SUITE], Limits())
    assert not step.ok and "cannot be measured" in step.failures[0] and "web.js" in step.failures[0]
    assert not program.calls


def test_a_break_in_a_language_that_no_suite_can_load_survives_without_a_run(project, monkeypatch):
    write(project, {"src/app.py": PRICE, "web.js": "x = 5;\n"})
    program = Program(**STRONG)
    program.original = PRICE
    monkeypatch.setattr(runners, "run", program)
    changed = [Change("web.js", None, "A", "code", "javascript", frozenset({1})),
               Change("src/app.py", None, "M", "code", "python", frozenset({3}))]
    step = mutation.step(project, gitx.work_tree(project), changed, [SUITE], Limits())
    assert (step.ok, numbers(step)) == (True, (3, 4, 4))
    assert [(one["path"], one["tests"]) for one in step.facts["survivors"]] == [("web.js", [])]
    assert len(program.calls) == 1 + 3 + 1  # to learn, to try, to check


def test_tests_that_need_the_others_run_together_with_them(check):
    program = Program(lines=LINES, **STRONG)

    def needs_a_fixture_of_another_test(call, run):
        if call.only == [f"{TEST}a_member"]:
            return TestRun(False, [Case(f"{TEST}a_member", "failed", 0.0, "no such table")], "", 1.0)
        return run

    program.around = needs_a_fixture_of_another_test
    program.tests[f"{TEST}a_member"] = anything  # it sees one of the three breaks, alone it would seem to see all
    step = check(program, lines={3})
    assert numbers(step) == (1, 3, 3) and "noticed 1 of 3" in step.failures[0]
    assert all(call.only == [] for call in program.tried())


def test_a_break_that_gives_the_tests_other_names_is_tried_with_all_of_them(check):
    program = Program(lines=LINES, **STRONG)
    program.around = lambda call, run: TestRun(False, [], "", 1.0) if call.broken and call.only else run
    assert numbers(check(program, lines={3})) == (3, 3, 3)
    assert [call.only for call in program.tried()] == [[f"{TEST}a_member"], []] * 3


def test_the_normal_run_of_the_same_tests_gives_the_time_limit(check):
    program = Program(lines=LINES, **STRONG)
    program.costs = 60.0

    def quick(call, run):
        run.seconds = {(f"{TEST}a_member",): 4.0}.get(tuple(call.only), run.seconds)
        return run

    program.around = quick
    check(program, lines={3}, seconds=6000.0)
    assert {call.timeout for call in program.tried()} == {20.0}  # and not 300, an endless break would take so long
    assert [call.only for call in program.calls if not call.broken][:2] == [[], [f"{TEST}a_member"]]


# --- copies ----------------------------------------------------------------------------------------------------------


def test_enough_work_is_shared_by_copies_side_by_side(check, two):
    program, seen = Program(**STRONG), set()
    program.costs = 30.0
    meeting = {False: threading.Barrier(2), True: threading.Barrier(2)}

    def wait_for_the_other(call, run):
        if not call.coverage and (call.broken, call.thread) not in seen and len(seen) < 4:
            seen.add((call.broken, call.thread))
            meeting[call.broken].wait(60)
        return run

    program.around = wait_for_the_other
    step = check(program, seconds=6000.0)
    assert numbers(step) == (7, 7, 7)
    assert len({call.where for call in program.tried()}) == 2


def test_little_work_is_not_worth_another_copy(check, two, monkeypatch):
    program = Program(**STRONG)
    check(program)  # seven times a second
    assert len({call.where for call in program.calls}) == 1
    program = Program(**STRONG)
    program.costs = 60.0
    check(program, lines={4}, seconds=6000.0)  # one break
    assert len({call.where for call in program.calls}) == 1
    program = Program(**STRONG)
    program.costs = 60.0
    monkeypatch.setattr(trials.os, "cpu_count", lambda: 1)
    check(program, seconds=6000.0)
    assert len({call.where for call in program.calls}) == 1


def test_copies_that_disturb_each_other_are_used_one_after_another(check, two):
    program = Program(**STRONG)
    program.costs = 30.0
    in_use = TestRun(False, [Case(f"{TEST}a_member", "failed", 0.0, "the port is in use")], "", 1.0)
    program.around = lambda call, run: run if call.where == program.calls[0].where else in_use
    step = check(program, seconds=6000.0)
    assert (step.ok, numbers(step)) == (True, (7, 7, 7))
    assert {call.where for call in program.tried()} == {program.calls[0].where}
    assert any("side by side" in note and "the port is in use" in note for note in step.notes)


def test_what_a_copy_has_to_say_is_passed_on(check, monkeypatch):
    original = copies.copy

    @contextmanager
    def not_deleted(root, tree):
        with original(root, tree) as place:
            yield place
        place.notes.append("a copy was left behind")

    monkeypatch.setattr(copies, "copy", not_deleted)
    assert "a copy was left behind" in check(Program(**STRONG)).notes


# --- what is not counted ---------------------------------------------------------------------------------------------


def hangs(call, run):
    return TestRun(False, [Case(f"{TEST}a_member", "failed", 0.0, "it did not end")], "", call.timeout) if "+ 10" in call.text else run


def test_a_break_that_never_ends_is_noticed(check):
    program = Program(**STRONG)
    program.costs, program.around = 3.0, hangs
    step = check(program)
    assert (step.ok, numbers(step)) == (True, (7, 7, 7))
    [at] = [number for number, call in enumerate(program.calls) if "+ 10" in call.text]
    assert program.calls[at].timeout == 15.0  # five times the normal run
    again = program.calls[at + 1]
    assert (again.where, again.broken, again.only) == (program.calls[at].where, False, program.calls[at].only)


def test_a_busy_computer_is_no_failed_test(check):
    program = Program(**STRONG)

    def busy(call, run):  # from the endless break on everything takes longer
        if "+ 10" in call.text:
            program.costs = 8.0
        return hangs(call, run)

    program.costs, program.around = 3.0, busy
    step = check(program)
    assert numbers(step) == (6, 6, 7)
    assert any(note.startswith("1 break could not be judged") and "too busy" in note for note in step.notes)


def test_what_was_unclear_gets_a_second_try_at_the_end(check):
    program = Program(**STRONG)

    def freezes(call, run):  # with the first break, and still in the run after it
        if len(program.calls) == 2:
            return TestRun(False, [], "", call.timeout, broken="nothing within 10 s")
        run.seconds = 9.0 if len(program.calls) == 3 else run.seconds
        return run

    program.around = freezes
    step = check(program, lines={3})
    assert (step.ok, numbers(step), step.notes) == (True, (3, 3, 3), [])
    texts = [call.text for call in program.tried()]
    assert len(texts) == 4 and texts[0] == texts[3]


def test_a_second_try_needs_time_too(check):
    program = Program(**STRONG)
    program.around = lambda call, run: run if call.coverage else TestRun(False, [], "", 30.0, broken="out of memory")
    step = check(program, lines={4}, seconds=60.0)
    assert (step.ok, numbers(step)) == (False, (0, 0, 1))
    assert len(program.tried()) == 1 and "1 of 1 breaks were not reached in the time and are not counted" in step.notes


def test_a_frozen_computer_is_not_taken_for_something_that_a_break_left_behind(check):
    program = Program(**STRONG)

    def freezes_at_the_end(call, run):
        late = not call.broken and any(one.broken for one in program.calls)
        return TestRun(False, [], "", call.timeout, broken="nothing within its time") if late and call.timeout < 25 else run

    program.around = freezes_at_the_end
    step = check(program)
    assert (step.ok, numbers(step)) == (True, (7, 7, 7)), step.failures
    program = Program(lines=LINES, **STRONG)
    program.costs = 60.0
    check(program, seconds=600.0)  # patience ends with the time of the step, but not before the limit
    assert all(call.timeout <= max(300.0, 540.0) for call in program.calls)
    assert program.calls[-1].timeout == 300.0


def test_a_program_that_breaks_off_was_stopped_by_the_break_only_when_it_works_without_it(check):
    crash = TestRun(False, [], "", 1.0, broken="pytest ended with code 4, although no test failed")
    program = Program(**STRONG)
    program.around = lambda call, run: crash if "+ 10" in call.text else run
    assert numbers(check(program)) == (7, 7, 7)

    program = Program(**STRONG)

    def no_memory(call, run):  # for this break and the run after it
        return crash if any("+ 10" in one.text for one in program.calls[-2:]) else run

    program.around = no_memory
    step = check(program)
    assert numbers(step) == (6, 6, 7)
    assert any(note.startswith("1 break could not be judged") and "pytest ended with code 4" in note for note in step.notes)


def test_a_report_that_cannot_be_read_is_judged_like_a_program_that_breaks_off(check):
    program = Program(**STRONG)

    def fails(call, run):
        if call.broken:
            raise NewflowError("report.xml is no XML")
        return run

    program.around = fails
    assert numbers(check(program)) == (7, 7, 7)
    program.around = lambda call, run: run if call.coverage else fails(SimpleNamespace(broken=True), run)
    step = check(program)
    assert (step.ok, numbers(step)) == (False, (0, 0, 7))
    assert "cannot be measured" in step.failures[0] and "7 of 7" in step.failures[0]
    assert any("report.xml is no XML" in note for note in step.notes)


def test_what_is_no_program_does_not_count_and_another_one_takes_its_place(check, monkeypatch):
    make = mutation.mutants.make
    monkeypatch.setattr(mutation.mutants, "make", lambda *args: [mutation.Mutant(1, "def", "fed", PRICE, 0), *make(*args)])
    monkeypatch.setattr(mutation.random.Random, "shuffle", lambda self, found: None)
    step = check(Program(**STRONG), limits=Limits(mutants=3))
    assert numbers(step) == (3, 3, 8)
    assert "1 break made no valid program and is not counted" in step.notes


@pytest.mark.parametrize(("usual", "found"), [("", (0, 0, 7)), ("ok: a syntax error has a line number", (7, 7, 7))])
def test_words_that_the_tests_always_print_say_nothing_about_a_break(check, usual, found):
    program = Program(**STRONG)

    def compiled(call, run):
        said = f"{usual}\n" + "app.c:3: syntax error\n" * call.broken
        return TestRun(run.ok, [Case("make test", "failed" if call.broken else "passed", 1.0, said)], said, 1.0)

    program.around = compiled
    step = check(program, suites=[Suite("command", command="make test")])
    assert (step.ok, numbers(step)) == (True, found)
    if not usual:
        program.calls.clear()
        check(program, suites=[Suite("command", command="make test")], limits=Limits(mutants=2))
        assert len(program.tried()) == 4  # it does not look for replacements for ever


def test_a_test_that_fails_with_a_syntax_error_of_its_own_noticed_the_break(check):
    program = Program(**STRONG)
    said = TestRun(False, [Case(f"{TEST}a_member", "failed", 0.0, "SyntaxError in the generated text")], "", 1.0)
    program.around = lambda call, run: said if call.broken else run
    assert numbers(check(program)) == (7, 7, 7)


def test_when_the_time_is_over_the_rest_is_said_and_not_counted(check):
    program = Program(**STRONG)
    program.costs = 10.0
    step = check(program, seconds=61.0)  # breaks begin at 10, 20, 30, 40 and 50, the last one has only five seconds
    assert (step.ok, numbers(step)) == (True, (4, 4, 7))
    assert "3 of 7 breaks were not reached in the time and are not counted" in step.notes

    step = check(Program(anything=lambda app: None), text="".join(f"x{number} = {number}\n" for number in range(60)), seconds=0.0)
    assert (step.ok, numbers(step)) == (False, (0, 0, 60))
    assert "50 of 50" in step.failures[0] and any(note.startswith("50 of 50") for note in step.notes)


# --- can it be measured at all ---------------------------------------------------------------------------------------


def test_a_test_that_fails_without_a_break_proves_nothing(check):
    def old(app):
        raise ValueError("since last year")

    program = Program(old=old, anything=anything)
    step = check(program)
    assert numbers(step) == (1, 7, 7)
    assert any("test_app.py::old" in note for note in step.notes)
    assert step.failures[0].startswith("the tests noticed")  # and the check at the end does not mind the old one
    assert all(call.only == [f"{TEST}anything"] and not call.stop_first for call in program.tried())


def test_tests_that_do_not_run_in_a_copy_are_an_answer_too(check, monkeypatch):
    original = copies.copy

    @contextmanager
    def without_a_library(root, tree):
        with original(root, tree) as place:
            place.missing.append("no copy of data/: more than 20 MB")
            yield place

    monkeypatch.setattr(copies, "copy", without_a_library)
    program = Program(**STRONG)
    program.around = lambda call, run: TestRun(False, [], "", 1.0, broken="pytest is not installed")
    step = check(program)
    assert (step.ok, numbers(step)) == (False, (0, 0, 7))
    assert "cannot be measured" in step.failures[0]
    assert "pytest is not installed" in step.failures[1] and "data/" in step.failures[2]
    assert not program.tried()


@pytest.mark.parametrize(("status", "broken", "said"), [
    ("skipped", "", "no test passes"), ("failed", "", "no test passes"), ("passed", "a server still runs", "a server still runs"),
])
def test_a_suite_whose_run_proves_nothing_is_not_used(check, status, broken, said):
    program = Program(**STRONG)
    program.around = lambda call, run: TestRun(False, [Case(f"{TEST}a", status, 0.0, "")], "", 1.0, broken=broken)
    step = check(program)
    assert not step.ok and "cannot be measured" in step.failures[0] and said in step.failures[1]
    assert not program.tried()


def test_one_suite_that_does_not_run_in_a_copy_does_not_hide_the_others(check):
    program = Program(**STRONG)
    down = TestRun(False, [], "", 1.0, broken="no database")
    program.around = lambda call, run: down if call.suite.cwd == "other" else run
    step = check(program, suites=[Suite("pytest", cwd="other"), SUITE])
    assert (step.ok, numbers(step)) == (True, (7, 7, 7))
    assert any("no database" in note for note in step.notes)


def test_what_a_copy_is_without_is_said_when_a_test_fails_only_there(check, monkeypatch):
    original = copies.copy

    @contextmanager
    def without_data(root, tree):
        with original(root, tree) as place:
            place.missing.append("no copy of data/: more than 20 MB")
            yield place

    monkeypatch.setattr(copies, "copy", without_data)
    said = [check(Program(anything=anything, **more)).notes for more in ({"old": lambda app: app.nothing}, {})]
    assert ["no copy of data/: more than 20 MB" in notes for notes in said] == [True, False]


def test_every_suite_gets_its_chance_to_notice_a_break(check):
    program = Program(lines=LINES, **STRONG)
    nothing = TestRun(True, [Case("tests/other.py::a", "passed", 0.0, "")], "", 1.0)
    program.around = lambda call, run: TestRun(**vars(nothing)) if call.suite.cwd == "other" else run
    assert numbers(check(program, suites=[Suite("command", cwd="other", command="x"), SUITE])) == (7, 7, 7)


def test_a_break_that_one_suite_cannot_judge_is_no_survivor(check):
    program = Program(anything=lambda app: None)
    broken = TestRun(False, [], "", 1.0, broken="out of memory")
    program.around = lambda call, run: broken if call.suite.cwd == "other" and not call.coverage else run
    step = check(program, suites=[Suite("command", cwd="other", command="x"), SUITE], lines={4})
    assert (step.ok, numbers(step)) == (False, (0, 0, 1))


def test_a_copy_whose_code_is_not_the_one_that_runs_is_named(check):
    program = Program(**STRONG, lines=dict.fromkeys(STRONG, set()))
    step = check(program)
    assert (step.ok, numbers(step)) == (False, (0, 0, 7))
    assert "cannot be measured" in step.failures[0] and "src/app.py" in step.failures[0] and "editable" in step.failures[0]
    assert not program.tried() and not step.notes


def test_what_a_break_leaves_behind_does_not_count_as_failed_tests(check):
    program = Program(anything=anything)

    def leaves(call, run):
        if call.broken:
            (call.where / "left.db").touch()
        if (call.where / "left.db").exists():
            return TestRun(False, [Case(f"{TEST}anything", "failed", 0.0, "table already exists")], "", 1.0)
        return run

    program.around = leaves
    step = check(program)
    assert not step.ok
    assert "cannot be measured" in step.failures[0] and "table already exists" in step.failures[0]


def test_nothing_is_written_through_a_link_in_the_copy(project, monkeypatch):
    original = copies.copy

    @contextmanager
    def linked(root, tree):
        with original(root, tree) as place:
            shutil.rmtree(place.path / "src")
            link(place.path / "src", project / "src")
            try:
                yield place
            finally:
                os.rmdir(place.path / "src") if proc.WINDOWS else (place.path / "src").unlink()  # noqa: PTH106

    monkeypatch.setattr(copies, "copy", linked)
    (project / "src" / "app.py").write_text(PRICE, encoding="utf-8")
    program = Program(**STRONG)
    program.original = PRICE
    monkeypatch.setattr(runners, "run", program)
    changed = Change("src/app.py", None, "M", "code", "python", frozenset({2, 3, 4}))
    with pytest.raises(NewflowError, match="src/app.py"):
        mutation.step(project, gitx.work_tree(project), [changed], [SUITE], Limits())
    assert not program.tried()
    assert (project / "src" / "app.py").read_text(encoding="utf-8") == PRICE


def test_an_error_in_the_middle_leaves_no_copy_and_no_change(check, two):
    program = Program(**STRONG)
    program.costs = 30.0

    def fails(call, run):
        if call.broken:
            raise RuntimeError("out of the blue")
        return run

    program.around = fails
    with pytest.raises(RuntimeError, match="out of the blue"):
        check(program, seconds=6000.0)
    assert 1 <= len(program.tried()) <= 2  # each thread may have been in the middle of one
    assert not any(call.where.exists() for call in program.calls)


# --- files -----------------------------------------------------------------------------------------------------------


def test_the_owner_may_switch_it_off(check):
    program = Program(**STRONG)
    step = check(program, limits=Limits(mutants=0))
    assert (step.ok, numbers(step), program.calls) == (True, (0, 0, 7), [])
    assert any("mutants = 0" in note for note in step.notes)


def test_nothing_to_break(check):
    program = Program(anything=anything)
    step = check(program, "def f(a):\n    b = a\n    print(b)\n")
    assert (step.ok, numbers(step)) == (True, (0, 0, 0))
    assert any("nothing to break" in note for note in step.notes)
    assert not program.calls


def test_files_without_breaks_are_named(project):
    write(project, {"a.lua": "x = 5\n", "comment.lua": "-- five\n"})
    (project / "b.py").write_bytes("x = 'я'\n".encode("cp1251"))
    changed = [Change("a.lua", None, "A", "code", "other", frozenset({1})), Change("b.py", None, "A", "code", "python", frozenset({1})),
               Change("comment.lua", None, "A", "comments", "other", frozenset())]
    step = mutation.step(project, gitx.work_tree(project), changed, [SUITE], Limits())
    assert step.ok
    assert any("a.lua" in note for note in step.notes) and any("b.py" in note and "UTF-8" in note for note in step.notes)
    assert not any("comment.lua" in note for note in step.notes)


def test_scripts_without_an_ending_and_files_of_windows_are_broken_too(project, monkeypatch):
    (project / "tool").write_bytes(b"#!/usr/bin/env python3\nx = 5\n")
    (project / "win.py").write_bytes(b"\xef\xbb\xbfx = 5\r\na = b\r\n")
    seen = []

    def look(suite, where, **options):
        seen.append({name: (where / name).read_bytes() for name in ("tool", "win.py")})
        return TestRun(True, [Case("t", "passed", 0.0, "")], "", 1.0)

    monkeypatch.setattr(runners, "run", look)
    changed = [Change("tool", None, "A", "code", "python", frozenset({2})), Change("win.py", None, "A", "code", "python", frozenset({1})),
               Change("gone.py", None, "D", "code", "python", frozenset())]
    step = mutation.step(project, gitx.work_tree(project), changed, [Suite("command", command="x")], Limits())
    assert numbers(step) == (0, 2, 2)
    assert {one["tool"] for one in seen} == {b"#!/usr/bin/env python3\nx = 5\n", b"#!/usr/bin/env python3\nx = 6\n"}
    assert {one["win.py"] for one in seen} == {b"\xef\xbb\xbfx = 5\r\na = b\r\n", b"\xef\xbb\xbfx = 6\r\na = b\r\n"}


# --- real programs ---------------------------------------------------------------------------------------------------


WEAK = "from app import price\n\ndef test_price():\n    assert price(200, True) is not None\n"
EXACT = """
def test_member():
    assert price(101, True) == 91

def test_others():
    assert price(100, True) == 100
    assert price(200, False) == 200
"""


def test_tests_of_pytest_that_look_closely_and_others(project, check):
    write(project, {"tests/test_app.py": WEAK})
    step = check(None)
    assert not step.ok and step.facts["killed"] <= 2 and step.facts["possible"] == 7
    minus = next(one for one in step.facts["survivors"] if one["new"] == "return total + 10")  # as long as before, within the same second
    assert minus["tests"] == ["tests/test_app.py::test_price"]
    assert next(one for one in step.facts["survivors"] if one["line"] == 4)["tests"] == []

    write(project, {"tests/test_app.py": WEAK + EXACT})
    assert (lambda step: (step.ok, numbers(step)))(check(None)) == (True, (7, 7, 7))


def test_an_endless_loop_in_pytest_is_noticed(project, check):
    write(project, {"tests/test_app.py": "from app import count\n\ndef test_count():\n    assert count(3) == 3\n"})
    step = check(None, "def count(n):\n    found = 0\n    while n > 0:\n        n -= 1\n        found += 1\n    return found\n", lines={4})
    assert (step.ok, numbers(step)) == (True, (2, 2, 2))  # one of them counts up for ever


def test_tests_of_pytest_that_load_the_original_prove_nothing(project, check):
    write(project, {"tests/test_app.py": WEAK + EXACT})
    suite = Suite("pytest", paths=("tests",), python=sys.executable, env=(f"PYTHONPATH={project / 'src'}",))
    step = check(None, suites=[suite])
    assert (step.ok, numbers(step)) == (False, (0, 0, 7))
    assert "cannot be measured" in step.failures[0] and "src/app.py" in step.failures[0]


@programs
@pytest.mark.parametrize("runner", ["vitest", "jest"])
def test_only_the_files_that_load_the_code_run_for_javascript(project, packages, monkeypatch, runner):  # noqa: F811
    code = "function price(total) {\n  if (total > 100) {\n    return total - 10;\n  }\n  return total;\n}\n"
    test = "test('price', () => { expect(price(101)).toBe(91); expect(price(100)).toBe(100) })\n"
    settings, given, head, load = (
        ('{"type": "module"}', "export { price }\n", "import { expect, test } from 'vitest'\n", "import { price } from '../src/price.js'\n")
        if runner == "vitest" else ("{}", "module.exports = { price }\n", "", "const { price } = require('../src/price.js')\n"))
    write(project, {"package.json": settings, ".gitignore": "node_modules\n", "src/price.js": code + given,
                    "tests/price.test.js": head + load + test, "tests/other.test.js": head + "test('a', () => {})\n"})
    link(project / "node_modules", packages)
    calls, commands, before = [], [], contents(project)

    def watched(suite, where, *, run=runners.run, **options):
        calls.append((options["coverage"], tuple(options["only"])))
        return run(suite, where, **options)

    def started(command, *args, run=proc.run, **options):
        commands.append(command)
        return run(command, *args, **options)

    monkeypatch.setattr(runners, "run", watched)
    monkeypatch.setattr(proc, "run", started)
    changed = Change("src/price.js", None, "M", "code", "javascript", frozenset({2, 3, 5}))
    step = mutation.step(project, gitx.work_tree(project), [changed], [Suite(runner, paths=("tests",))], Limits(mutants=4), seed=1)
    assert (step.ok, step.facts["killed"], step.facts["checked"]) == (True, 4, 4), step
    assert calls[0] == (True, ()) and calls[-1] == (False, ("tests/price.test.js::price",))
    assert calls[1:-1] == [(False, ("tests/price.test.js",))] * 5  # once without a break
    assert len([command for command in commands if "related" in command or "--findRelatedTests" in command]) == 1
    assert contents(project) == before
