"""request.json and report.json: `done` writes one, the background process the other; the git lock and a later kit read them."""

import json

import pytest

from newflow.checks.report import Report, Request, Step
from newflow.errors import NewflowError

REQUEST = {
    "id": "20261224-1012-ab", "root": "C:/Мой проект", "base": "", "tree": "4b825dc642cb6eb9a060e54bf8d69288fbee4904", "change": "feature",
    "proof": {"src/app.py": "tests/test_app.py::test_add"}, "until": 1766500000.123456, "recall": True, "draft": "# Урок\n",
    "no_lesson": "", "message": "", "session": "s-1", "ide": "claude", "rules": "", "seed": 0,
    "strangers": [],
}
STEP = {
    "name": "unit", "ok": False, "facts": {"passed": 3, "lines": {"src/app.py": [80, None]}}, "failures": ["src/app.py:2 не выполнена"],
    "notes": ["one note"], "seconds": 1.5, "needed": True,
}
REPORT = {
    "ok": False, "change": "fix", "tree": "a" * 40, "key": "b" * 64, "base": "c" * 40,
    "steps": [{**STEP, "name": "static", "ok": True}, STEP], "seconds": 12.25,
    "interface": {"added": ["def add(a, b)"], "changed": [], "removed": []}, "tests": ["tests/test_app.py::test_add"],
    "test_changes": ["removed: test_old"], "unknown": ["x.zig"], "kit": "0.1.0", "owner_skip": "",
    "gone": ["src/old.py: the whole file, 12 lines"],
}


@pytest.mark.parametrize(("kind", "content"), [(Request, REQUEST), (Report, REPORT), (Step, STEP)])
def test_the_file_has_exactly_these_fields_and_comes_back_the_same(kind, content):
    thing = kind(**content)
    assert json.loads(thing.to_json()) == content
    assert kind.from_json(thing.to_json()) == thing


def test_steps_of_a_report_come_back_as_steps():
    assert Report.from_json(json.dumps(REPORT)).steps[1] == Step(**STEP)


def test_what_may_be_left_out():
    defaults = {"rules": "", "seed": 0, "strangers": [], "owner_skip": "", "needed": True}
    for kind, content in ((Request, REQUEST), (Report, REPORT), (Step, STEP)):
        assert kind(**{name: value for name, value in content.items() if name not in defaults}) == kind(**content)


def test_a_report_of_an_older_version_says_nothing_about_code_that_is_gone():
    assert Report(**{name: value for name, value in REPORT.items() if name != "gone"}).gone == []


def test_a_file_name_that_is_not_utf8_can_be_stored():
    request = Request(**{**REQUEST, "proof": {"caf\udce9.py": "test"}})
    assert Request.from_json(request.to_json().encode("utf-8").decode("utf-8")) == request


@pytest.mark.parametrize("text", ["", "{", "[]", "null", "5", "{}", '{"ok": true}', json.dumps({**REPORT, "from the future": 1}),
                                  json.dumps({**REPORT, "steps": [{"name": "unit"}]}), json.dumps({**REPORT, "steps": 5})])
def test_a_file_that_does_not_fit_is_an_error_with_words(text):
    with pytest.raises(NewflowError, match="report"):
        Report.from_json(text)
