"""The workflow that the kit writes into a project on GitHub."""

import re
from pathlib import Path

import pytest

from newflow import __version__, tools
from newflow.guard import policy


def test_what_github_is_told():
    text = policy.ci_file("main")
    lines = [line.partition(" # ")[0].strip() for line in text.split("\n")]
    assert lines.count('branches: ["main"]') == 2  # of pull requests, and of pushes
    for line in ("pull_request:", "push:", "contents: read", "timeout-minutes: 60", "fetch-depth: 0", "persist-credentials: false",
                 f"- run: {tools.install_kit(__version__)}", "- run: newflow verify --ci"):
        assert line in lines, line
    assert not re.search(r"@[A-Z]+@|pull_request_target|secrets|\$\{\{|: write", text)


def test_foreign_actions_are_pinned_to_the_commits_that_this_repository_uses():
    uses = re.findall(r"uses: (.*)", policy.ci_file("main"))
    own = (Path(__file__).parents[2] / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert len(uses) == 3
    for action in uses:
        assert re.fullmatch(r"[\w-]+/[\w-]+@[0-9a-f]{40} # v[\d.]+", action)
        assert f"uses: {action}\n" in own


@pytest.mark.parametrize(("main", "written"), [
    ("trunk", '"trunk"'), ("ветка/1.0", '"ветка/1.0"'), ("yes", '"yes"'), ("c++", r'"c\\+\\+"'),
    ("a!'#b", '''"a\\\\!'#b"'''), ('a"b', r'"a\"b"'),
])
def test_the_name_of_the_main_branch_is_no_pattern_and_no_yaml(main, written):
    assert policy.ci_file(main).count(f"branches: [{written}]\n") == 2
