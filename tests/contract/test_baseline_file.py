"""The form of `.newflow/baseline.json`: the guard compares it, `gitx.base` reads the commit in it, and it lies in git for years."""

import json

from newflow.checks import baseline
from newflow.config import Config


def test_a_project_without_errors(project):
    from newflow import gitx

    assert baseline.make(project, Config()) == {"version": 1, "commit": gitx.head(project), "findings": [], "tests": [], "broken": []}


def test_the_file_of_the_first_version_stays_readable():
    text = """{
      "version": 1, "commit": "2f1c0e0d3a3f4c54a9b0c7a0f8f1c2d3e4f5a6b7",
      "findings": [{"tool": "ruff", "rule": "S307", "path": "src/Цена.py", "text": "eval(x)", "count": 2}],
      "tests": ["tests/unit/test_a.py::test_b"],
      "broken": ["e2e, playwright tests/e2e: the browser is not installed"]
    }"""
    old = baseline.load(text)
    assert old.known == {("ruff", "S307", "src/Цена.py", "eval(x)"): 2}
    assert old.failing == {"tests/unit/test_a.py::test_b"}
    assert json.loads(text).keys() == {"version", "commit", "findings", "tests", "broken"}
