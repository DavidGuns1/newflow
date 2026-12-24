"""Any command as a test suite: the exit code decides, the reports it writes give the tests and the lines."""

import sys
import textwrap

import pytest

from newflow.checks import runners
from newflow.config import Suite
from newflow.errors import NewflowError

COMMAND = f'"{sys.executable}" check.py'
JUNIT = """<testsuite><testcase classname="shop.CartTest" name="adds" time="0.5"/>
<testcase classname="shop.CartTest" name="removes"><failure message="expected 1"/></testcase></testsuite>"""


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "Мой проект"
    folder.mkdir()
    return folder


def start(root, code, *, coverage=False, timeout=300, **settings):
    folder = root / settings.get("cwd", ".")
    folder.mkdir(exist_ok=True)
    (folder / "check.py").write_text(textwrap.dedent(code), encoding="utf-8")
    return runners.run(Suite("command", command=COMMAND, **settings), root, coverage=coverage, timeout=timeout)


def writes(name, text, code=0):
    return f"open({name!r}, 'w', encoding='utf-8').write({text!r})\nraise SystemExit({code})\n"


def test_without_reports_the_command_is_the_one_test(root):
    good = start(root, "print('fine')")
    assert (good.ok, good.broken, good.output) == (True, "", "fine\n")
    assert [(case.id, case.status) for case in good.cases] == [(COMMAND, "passed")]
    assert good.executed is good.executable is good.by_line is None

    bad = start(root, "print('one'); print('total is wrong'); raise SystemExit(3)", cwd="web")
    assert (bad.ok, bad.broken) == (False, "")
    assert [(case.id, case.status) for case in bad.cases] == [(f"web: {COMMAND}", "failed")]
    assert "total is wrong" in bad.cases[0].message


def test_junit_gives_the_tests_and_a_failure_there_beats_the_exit_code(root):
    run = start(root, writes("out.xml", JUNIT), junit="out.xml")
    assert [(case.id, case.status) for case in run.cases] == [("shop.CartTest::adds", "passed"), ("shop.CartTest::removes", "failed")]
    assert (run.ok, run.broken) == (False, "")

    fine = JUNIT.replace('<failure message="expected 1"/>', "")
    assert start(root, writes("out.xml", fine), junit="out.xml").ok
    strange = start(root, writes("out.xml", fine, code=2), junit="out.xml")
    assert not strange.ok
    assert "code 2" in strange.broken


def test_several_junit_files(root):
    one, two = (f'<testsuite><testcase classname="{name}" name="works"/></testsuite>' for name in ("A", "B"))
    run = start(root, f"open('a.xml', 'w').write({one!r}); open('b.xml', 'w').write({two!r})", junit="*.xml")
    assert [case.id for case in run.cases] == ["A::works", "B::works"]


@pytest.mark.parametrize("report", ["junit", "lcov"])
def test_a_report_of_an_earlier_run_does_not_count(root, report):
    (root / "out").write_text(JUNIT if report == "junit" else "SF:a.js\nDA:1,1\n", encoding="utf-8")
    run = start(root, "pass", coverage=True, **{report: "out"})
    assert not run.ok
    assert "did not write out" in run.broken


def test_a_command_that_fails_before_its_report_is_a_failed_test(root):
    run = start(root, "raise SystemExit('does not compile')", junit="out.xml")
    assert (run.ok, [(case.id, case.status) for case in run.cases]) == (False, [(COMMAND, "failed")])
    assert "does not compile" in run.cases[0].message


def test_a_junit_file_that_is_no_xml(root):
    run = start(root, writes("out.xml", "<testsuite>"), junit="out.xml")
    assert (run.ok, run.cases) == (False, [])
    assert "out.xml is not a JUnit report" in run.broken


def test_lcov_gives_the_lines(root):
    (root / "src").mkdir()
    lcov = "SF:src\\a.js\nDA:1,1\nDA:2,0\nend_of_record\nSF:/elsewhere/b.js\nDA:1,1\nend_of_record\n"
    run = start(root, writes("lcov.info", lcov), coverage=True, lcov="lcov.info")
    assert (run.ok, run.executed, run.executable, run.by_line) == (True, {"src/a.js": {1}}, {"src/a.js": {1, 2}}, None)


def test_time_limit(root):
    run = start(root, "import time; time.sleep(600)", timeout=2)
    assert (run.ok, [case.status for case in run.cases]) == (False, ["failed"])
    assert "2 s" in run.cases[0].message


def test_a_suite_without_a_command_and_an_unknown_runner(root):
    with pytest.raises(NewflowError, match="command"):
        runners.run(Suite("command"), root, coverage=False, timeout=1)
    with pytest.raises(NewflowError, match="unknown test runner: junit") as error:
        runners.run(Suite("junit"), root, coverage=False, timeout=1)
    assert "pytest" in error.value.hint
    with pytest.raises(NewflowError, match="'NAME'") as error:
        runners.run(Suite("command", command="x", env=("NAME",)), root, coverage=False, timeout=1)
    assert "NAME=value" in error.value.hint
