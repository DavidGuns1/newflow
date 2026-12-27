"""How many copies of the project are made for the deliberate breaks."""

from types import SimpleNamespace

import pytest

from newflow.checks import trials
from newflow.config import Limits


@pytest.mark.parametrize(("seconds", "cost", "helpers"), [
    (30.0, 0.1, 3),  # small project, long tests: as many as there may be
    (30.0, 30.0, 2),  # 300 s of work: 60 s for two more copies, then 100 s instead of 300
    (5.0, 30.0, 0),  # 50 s of work: a second copy costs more than it saves
    (0.5, 0.1, 0),  # 10 s of work
])
def test_a_copy_has_to_save_more_time_than_it_costs(monkeypatch, seconds, cost, helpers):
    monkeypatch.setattr(trials.os, "cpu_count", lambda: 8)
    all_of_them = trials.Trials([SimpleNamespace(path="a.py")] * 10, Limits(), 1e9)
    case = SimpleNamespace(id="t", seconds=seconds)
    all_of_them.groups = [SimpleNamespace(tests=lambda one: ["t"], run=SimpleNamespace(cases=[case], seconds=seconds))]
    assert all_of_them.helpers(cost) == helpers
