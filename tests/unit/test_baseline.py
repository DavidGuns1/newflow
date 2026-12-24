"""What is forgiven: exactly the errors that were there before, each as often as it was there."""

import json

import pytest

from newflow.checks import baseline
from newflow.checks.analysers import Finding
from newflow.errors import NewflowError
from newflow.mask import mask

ENTRY = {"tool": "ruff", "rule": "F401", "path": "src/app.py", "text": "import os", "count": 1}


def finding(line=1, tool="ruff", rule="F401", path="src/app.py", text="import os"):
    return Finding(tool, rule, path, line, text, "`os` imported but unused")


def known(*entries, tests=()):
    return baseline.load(json.dumps({"version": 1, "commit": "", "findings": list(entries), "tests": list(tests)}))


def test_an_old_error_is_forgiven_wherever_its_line_stands_now():
    assert known(ENTRY).forgives([finding(1)]) == []
    assert known(ENTRY).forgives([finding(200)]) == []


@pytest.mark.parametrize("other", [{"tool": "mypy"}, {"rule": "F811"}, {"path": "src/b.py"}, {"text": "import os, sys"}])
def test_an_error_that_differs_in_anything_else_is_new(other):
    assert known(ENTRY).forgives([finding(**other)]) == [finding(**other)]


def test_a_second_copy_of_an_old_error_is_new():
    assert known(ENTRY).forgives([finding(1), finding(9)]) == [finding(9)]
    assert known({**ENTRY, "count": 2}).forgives([finding(1), finding(5), finding(9)]) == [finding(9)]


def test_asking_twice_gives_the_same_answer():
    old = known(ENTRY)
    assert old.forgives([finding(1)]) == old.forgives([finding(1)]) == []


@pytest.mark.parametrize("tool", ["gitleaks", "command"])
def test_keys_and_failing_commands_are_not_forgiven_even_when_somebody_wrote_them_down(tool):
    assert known({**ENTRY, "tool": tool}).forgives([finding(tool=tool)]) == [finding(tool=tool)]


def test_without_a_baseline_everything_is_new():
    nothing = baseline.load(None)
    assert nothing.forgives([finding()]) == [finding()]
    assert nothing.failing == frozenset()


def test_the_name_of_a_failing_test_may_hold_a_key():
    """pytest writes the values of a test into its id, and the file lies in git."""
    name = "tests/unit/test_a.py::test_login[ghp_" + "aB3dE6gH9jK2mN5pQ8sT1vW4yZ7012345678]"
    old = known(tests=[mask(name)])
    assert old.knows(name) and old.knows(mask(name)) and not old.knows("tests/unit/test_a.py::test_login[other]")


def test_failing_tests_are_known_by_their_ids():
    assert known(tests=["tests/unit/test_a.py::test_цена[1]", "tests/unit/test_b.py"]).failing == {
        "tests/unit/test_a.py::test_цена[1]", "tests/unit/test_b.py"}


@pytest.mark.parametrize("text", [
    "", "{", "[]", "null", '{"version": 1}', '{"version": 2, "findings": [], "tests": []}', '{"version": 1, "findings": {}, "tests": []}',
    '{"version": 1, "findings": [], "tests": "all"}', '{"version": 1, "findings": [], "tests": [1]}',
    *(json.dumps({"version": 1, "findings": [{**ENTRY, **wrong}], "tests": []})
      for wrong in ({"count": 0}, {"count": -1}, {"count": True}, {"count": "2"}, {"count": 1.5},
                    {"text": None}, {"path": ["a"]}, {"more": 1})),
    json.dumps({"version": 1, "findings": [{"tool": "ruff"}], "tests": []}),
])
def test_a_baseline_that_is_not_understood_forgives_nothing_silently(text):
    with pytest.raises(NewflowError, match=r"baseline\.json") as error:
        baseline.load(text)
    assert error.value.hint
