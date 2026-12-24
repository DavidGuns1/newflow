"""JUnit and LCOV files as many programs write them, and how the Python of a project is found."""

import os
import textwrap

import pytest

from newflow import proc
from newflow.checks.runners import junit, lcov
from newflow.checks.runners import pytest as python_tests
from newflow.config import Suite
from newflow.errors import NewflowError


def cases(tmp_path, text, cwd="."):
    file = tmp_path / "junit.xml"
    file.write_text(textwrap.dedent(text).strip(), encoding="utf-8")
    return junit.read(file, tmp_path, tmp_path / cwd)


@pytest.mark.parametrize(("attributes", "expected"), [
    (r'file="tests\unit\test_a.py" classname="tests.unit.test_a.TestCart" name="test_b[1]"', "tests/unit/test_a.py::TestCart::test_b[1]"),
    ('file="tests/test_a.py" classname="tests.test_a" name="test_b"', "tests/test_a.py::test_b"),
    ('file="./test/a.test.js" classname="Cart" name="adds"', "test/a.test.js::Cart::adds"),
    ('classname="shop.CartTest" name="adds"', "shop.CartTest::adds"),
    ('name="Скидка"', "Скидка"),
    ('file="tests/test_a.py"', "tests/test_a.py"),
    ('file="." name="odd"', ".::odd"),
    ("", "test without a name"),
])
def test_ids(tmp_path, attributes, expected):
    assert [case.id for case in cases(tmp_path, f"<testsuites><testsuite><testcase {attributes}/></testsuite></testsuites>")] == [expected]


def test_id_of_a_suite_in_a_subfolder_and_a_file_named_by_the_suite(tmp_path):
    absolute = tmp_path / "web" / "b.js"
    found = cases(tmp_path, f"""
        <?xml version="1.0" encoding="UTF-8"?>
        <testsuites xmlns="urn:any">
          <testsuite file="test/a.js"><testcase name="one"/></testsuite>
          <testsuite><testsuite file="{absolute}"><testcase name="two"/></testsuite></testsuite>
          <testcase name="three"/>
        </testsuites>
    """, cwd="web")
    assert [case.id for case in found] == ["web/test/a.js::one", "web/b.js::two", "three"]


def test_status_message_and_time(tmp_path):
    found = cases(tmp_path, """
        <testsuite>
          <testcase name="good" time="1,234.5"/>
          <testcase name="bad" time="0.25"><failure message="expected 1">long text</failure></testcase>
          <testcase name="error"><error>
            Traceback
          </error></testcase>
          <testcase name="skipped" time="soon"><skipped message="not today"/></testcase>
          <testcase name="twice"/>
          <testcase name="twice" time="1"><error message="teardown"/></testcase>
          <testcase name="flaky"><flakyFailure message="once"/></testcase>
        </testsuite>
    """)
    assert [(case.id, case.status, case.seconds, case.message) for case in found] == [
        ("good", "passed", 1234.5, ""), ("bad", "failed", 0.25, "expected 1"), ("error", "failed", 0.0, "Traceback"),
        ("skipped", "skipped", 0.0, "not today"), ("twice", "failed", 1.0, "teardown"), ("flaky", "passed", 0.0, ""),
    ]


@pytest.mark.parametrize("text", ["", "<testsuite><testcase", "not XML"])
def test_a_junit_file_that_is_no_xml(tmp_path, text):
    with pytest.raises(NewflowError, match="junit.xml"):
        cases(tmp_path, text)


def test_lcov(tmp_path):
    (tmp_path / "web").mkdir()
    file = tmp_path / "lcov.info"
    file.write_text(textwrap.dedent(rf"""
        TN:
        SF:src\a.js
        FN:1,(anonymous_0)
        DA:1,1
        DA:2,0
        DA:3,0,checksum
        DA:broken
        LF:3
        end_of_record
        SF:{tmp_path / "web" / "src" / "a.js"}
        DA:2,4
        SF:../shared/b.js
        DA:7,0
        end_of_record
        SF:{tmp_path.parent / "elsewhere.js"}
        DA:1,1
        end_of_record
        SF:\\server\share\c.js
        DA:1,1
    """), encoding="utf-8")
    executed, executable = lcov.read(file, tmp_path, tmp_path / "web")
    assert executed == {"web/src/a.js": {1, 2}, "shared/b.js": set()}
    assert executable == {"web/src/a.js": {1, 2, 3}, "shared/b.js": {7}}


# --- the Python of a project -----------------------------------------------------------------------------------------


PROGRAM = "Scripts/python.exe" if proc.WINDOWS else "bin/python"


def touch(file, executable=False):
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("", encoding="utf-8")
    if executable:
        file.chmod(0o755)
    return file


@pytest.mark.parametrize(("files", "command", "install"), [
    (["uv.lock", f".venv/{PROGRAM}"], ["uv", "run", "python"], "uv add --dev"),
    (["poetry.lock", f".venv/{PROGRAM}"], ["poetry", "run", "python"], "poetry add --group dev"),
    ([f"backend/venv/{PROGRAM}", "uv.lock"], [f"backend/venv/{PROGRAM}"], f"uv pip install --python backend/venv/{PROGRAM}"),
    ([f".venv/{PROGRAM}"], [f".venv/{PROGRAM}"], f"uv pip install --python .venv/{PROGRAM}"),
])
def test_python_of_the_nearest_environment(tmp_path, files, command, install):
    (tmp_path / "backend").mkdir()
    for name in files:
        touch(tmp_path / name)
    found = python_tests.interpreter(Suite("pytest", cwd="backend"), tmp_path)
    assert [part.replace(os.sep, "/").removeprefix(f"{tmp_path.as_posix()}/") for part in found] == command
    assert python_tests.install_command(found, tmp_path) == f'{install} pytest "coverage>=7.10.3"'


def test_python_named_in_the_settings(tmp_path):
    program = touch(tmp_path / "my env" / PROGRAM, executable=True)
    assert python_tests.interpreter(Suite("pytest", python=str(program)), tmp_path) == [str(program)]
    assert python_tests.interpreter(Suite("pytest", python="uv run --group test python"), tmp_path) == [
        "uv", "run", "--group", "test", "python"]
    assert python_tests.install_command([str(program)], tmp_path) == (
        f'uv pip install --python "my env/{PROGRAM}" pytest "coverage>=7.10.3"')
    assert python_tests.install_command(["py", "-3.12"], tmp_path) == 'py -3.12 -m pip install pytest "coverage>=7.10.3"'


def test_the_python_of_the_computer_stays_as_it_is(tmp_path):
    """It serves every project, and on Linux and macOS it refuses packages. Only the settings can ask for exactly this one."""
    own = 'uv venv, then uv pip install pytest "coverage>=7.10.3" and the packages of this project'
    for name in ("python", "python3"):
        assert python_tests.install_command([name], tmp_path) == own
        assert python_tests.install_command([name], tmp_path, named=True) == f'uv pip install --python {name} pytest "coverage>=7.10.3"'


def test_more_tests_than_a_command_line_can_carry(tmp_path):
    suite = Suite("pytest", cwd="web", paths=("tests",))
    names = [touch(tmp_path / "web" / "tests" / f"test_{'x' * 40}_{number}.py").name for number in range(200)]
    few, all_of_them = ([f"web/tests/{name}::test_a" for name in part] for part in (names[:2], names))
    assert python_tests._files(suite, tmp_path / "web", few) == sorted(f"tests/{name}" for name in names[:2])
    assert python_tests._files(suite, tmp_path / "web", all_of_them) == ["tests"]


def test_python_of_the_computer_when_the_project_has_none(tmp_path):
    assert python_tests.interpreter(Suite("pytest"), tmp_path)[0] in ("python", "python3")
