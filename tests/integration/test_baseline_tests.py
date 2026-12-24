"""Failing tests from before the installation, found by the real pytest of a small project."""

import json
import subprocess
import sys

from newflow.checks import baseline
from newflow.config import Config, Limits, Suite
from newflow.mask import mask

KEY = "ghp_" + "aB3dE6gH9jK2mN5pQ8sT1vW4yZ7012345678"


def write(root, name, text):
    file = root / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")


def suite(*paths, **settings):
    return Suite("pytest", paths=paths, python=sys.executable, **settings)


def command(code, **settings):
    return Suite("command", command=subprocess.list2cmdline([sys.executable, "-c", code]), **settings)


def test_failing_tests_of_every_level_are_written_down(project):
    write(project, "tests/unit/test_a.py", "def test_good():\n    pass\n\n\ndef test_цена():\n    assert 1 == 2\n")
    write(project, "tests/unit/test_lost.py", "import nowhere\n")
    write(project, "tests/e2e/test_b.py", "import pytest\n\n\n@pytest.mark.parametrize('n', [1, 2])\ndef test_n(n):\n    assert n == 1\n")
    config = Config(unit=(suite("tests/unit"), Suite("jest", paths=("tests/unit",))), integration=(suite("tests/integration"),),
                    e2e=(suite("tests/e2e"),))
    old = baseline.make(project, config)
    assert old["tests"] == ["tests/e2e/test_b.py::test_n[2]", "tests/unit/test_a.py::test_цена", "tests/unit/test_lost.py"]
    assert old["broken"] == []  # and nothing about tests that do not exist yet: a whole folder, or those of the second language


def test_a_suite_that_does_not_start_is_written_down_and_stops_nothing(project):
    write(project, "tests/unit/test_a.py", "def test_bad():\n    assert False\n")
    write(project, "tests/contract/test_b.py", "")
    lost = Suite("pytest", paths=("tests/contract",), python=sys.executable, before=(f'"{sys.executable}" -c "raise SystemExit(3)"',))
    nowhere = Suite("command", command="x", cwd="nowhere")
    old = baseline.make(project, Config(unit=(suite("tests/unit"),), integration=(nowhere, Suite("command")), contract=(lost,)))
    assert old["tests"] == ["tests/unit/test_a.py::test_bad"]
    assert [line.split(":")[0] for line in old["broken"]] == ["integration, x", "integration, command", "contract, pytest tests/contract"]
    assert str(project) not in str(old)


def test_a_command_that_fails_as_a_whole_is_no_failing_test(project):
    """Its name in the list would forgive every test behind it, also those that are written next year."""
    old = baseline.make(project, Config(unit=(command(f"print('{KEY}'); raise SystemExit(1)"),)))
    assert old["tests"] == []
    [line] = old["broken"]
    assert "ended with code 1" in line
    assert "\n" not in line
    assert KEY not in line
    assert mask(line) == line


def test_the_time_for_all_suites_is_limited(project):
    slow = command("import time; time.sleep(600)")
    old = baseline.make(project, Config(limits=Limits(minutes=0), unit=(slow, slow)))
    assert len(old["broken"]) == 2


def test_what_was_written_down_can_be_read(project):
    values = f"@pytest.mark.parametrize('key', ['{KEY}'])"
    write(project, "tests/unit/test_a.py", f"import pytest\n\n\n{values}\ndef test_bad(key):\n    assert False\n")
    old = baseline.make(project, Config(unit=(suite("tests/unit"),)))
    assert KEY not in json.dumps(old)
    assert baseline.load(json.dumps(old)).knows(f"tests/unit/test_a.py::test_bad[{KEY}]")
