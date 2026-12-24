"""The table of the design: what a change requires. One row for each kind."""

from pathlib import Path

import pytest

from newflow.checks.changes import Change
from newflow.checks.plan import Plan, make
from newflow.errors import NewflowError


def change(kind, path="a", language="", tests=()):
    return Change(path, None, "M", kind, language, frozenset({1}), tests)


@pytest.mark.parametrize("change_type", ["fix", "feature", "refactor"])
@pytest.mark.parametrize(("kind", "needs"), [
    ("code", "code"),
    ("style", "proof"), ("markup", "proof"), ("settings", "proof"), ("migration", "proof"),
    ("test", "light"),
    ("types", "light"), ("deletion", "light"), ("moved", "light"), ("deps", "light"), ("asset", "light"), ("service", "light"),
    ("unknown", "light"),
    ("comments", "nothing"), ("docs", "nothing"),
])
def test_what_a_kind_requires(kind, needs, change_type):
    one = change(kind)
    assert make(Path(), [one], change_type) == Plan(
        code=[one] if needs == "code" else [], proof=[one] if needs == "proof" else [], light=needs == "light", nothing=needs == "nothing",
        test_changes=[], unknown=["a"] if kind == "unknown" else [])


def test_the_strictest_kind_decides():
    code, style, docs, new = change("code"), change("style"), change("docs"), change("a kind that nobody knows")
    plan = make(Path(), [docs, style, change("types"), code], "fix")
    assert (plan.code, plan.proof, plan.light, plan.nothing) == ([code], [style], False, False)
    assert (make(Path(), [docs, change("types")], "fix").light, make(Path(), [docs, new], "fix").code) == (True, [new])


def test_nothing_changed():
    assert make(Path(), [], "fix") == Plan([], [], light=False, nothing=True, test_changes=[], unknown=[])


def test_what_the_report_shows_first():
    changes = [change("test", "b", tests=("removed: b::test_b",)), change("code", "c"), change("test", "d", tests=("disabled: d::test_d",)),
               change("unknown", "e"), change("asset", "vendor/f.js", "javascript"), change("asset", "g.png")]
    plan = make(Path(), changes, "feature")
    assert plan.test_changes == ["removed: b::test_b", "disabled: d::test_d"]
    assert plan.unknown == ["e", "vendor/f.js"]


def test_a_type_of_change_that_nobody_knows():
    with pytest.raises(NewflowError, match="chore"):
        make(Path(), [], "chore")
