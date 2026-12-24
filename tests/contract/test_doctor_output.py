"""What `newflow doctor` prints: people read the lines, the AI and scripts read the JSON and the exit code."""

import json

import pytest

from newflow import cli
from newflow.install import doctor
from newflow.install.doctor import Check

FINE = Check("git", "ok", "git 2.56")
LEFT = Check("unit", "warn", "no test in tests/unit", "write one")
BAD = Check("block", "fail", "нет блока", "newflow install")


@pytest.mark.parametrize(("found", "code"), [([FINE], 0), ([FINE, LEFT], 0), ([FINE, LEFT, BAD], 1)])
def test_one_line_each_and_a_code(monkeypatch, capsys, found, code):
    monkeypatch.setattr(doctor, "checks", lambda root: found)
    assert cli.main(["doctor"]) == code
    assert capsys.readouterr().out.splitlines() == [
        "ok   git         git 2.56", "warn unit        no test in tests/unit -> write one",
        "fail block       нет блока -> newflow install"][:len(found)]


def test_as_json(monkeypatch, capsys):
    monkeypatch.setattr(doctor, "checks", lambda root: [FINE, BAD])
    assert cli.main(["doctor", "--json"]) == 1
    assert json.loads(capsys.readouterr().out) == [
        {"name": "git", "state": "ok", "text": "git 2.56", "fix": ""},
        {"name": "block", "state": "fail", "text": "нет блока", "fix": "newflow install"}]
