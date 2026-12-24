"""Where the rules come from, and where the word of the owner is kept."""

from dataclasses import replace
from functools import partial

import pytest

from newflow import config, gitx, paths, textio
from newflow.config import Config, Limits
from newflow.guard import policy
from newflow.guard.policy import Snapshot

RULES = Config(main="main")


@pytest.fixture
def git(project):
    return partial(gitx.git, project)


def rules(unit_lines):
    return Snapshot(config.dumps(replace(RULES, limits=Limits(unit_lines=unit_lines))), "{}\n", "on: push\n")


def test_the_owner_accepts_exactly_one_content(project):
    accepted = rules(50)
    assert not policy.approved(project, accepted)
    textio.write_json(paths.shared_state(project) / "approvals.json", {accepted.key: {"at": 1.0}})
    assert policy.approved(project, accepted)
    windows = Snapshot(*(text.replace("\n", "\r\n") for text in (accepted.settings, accepted.baseline, accepted.ci)))
    assert policy.approved(project, windows)
    assert not policy.approved(project, rules(49))
    assert not policy.approved(project, replace(accepted, ci=None))


def test_a_snapshot_reads_a_commit_or_what_counts(project, git):
    settings = config.dumps(RULES)
    git("switch", "-q", "-c", "work")
    textio.write_text(project / policy.protected_paths(project)[0], settings)
    git("add", ".")
    git("commit", "-q", "-m", "kit")
    assert policy.snapshot(project, "HEAD") == Snapshot(settings, None, None)
    assert policy.snapshot(project, "main") == Snapshot(None, None, None)
    textio.write_text(project / ".newflow/config.toml", config.dumps(replace(RULES, limits=Limits(unit_lines=1))))
    assert policy.snapshot(project) == Snapshot(settings, None, None)
