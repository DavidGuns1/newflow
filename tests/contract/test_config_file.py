"""The shape of `.newflow/config.toml`: the owner, the AI, the git lock and CI read it."""

import tomllib

from newflow.config import Analyser, Config, Suite, dumps


def test_the_file_shows_what_can_be_set_and_leaves_out_defaults_of_suites():
    head, _, body = dumps(Config(
        static=(Analyser("ruff"),),
        unit=(Suite("pytest", paths=("tests/unit",)), Suite("command", command="make test", cwd="tools")),
        ci_setup=("npm ci",),
    )).partition("\n\n")
    assert all(line.startswith("# ") for line in head.splitlines())
    assert "newflow approve" in head
    assert body == """\
main = ""
language = "ru"
share = true
brain_in_git = true

[limits]
unit_lines = 80
mutation_killed = 60
mutants = 50
minutes = 15

[[static]]
tool = "ruff"

[[unit]]
runner = "pytest"
paths = ["tests/unit"]

[[unit]]
runner = "command"
cwd = "tools"
command = "make test"

[ci]
setup = ["npm ci"]
"""


def test_empty_lists_are_not_written():
    assert list(tomllib.loads(dumps(Config()))) == ["main", "language", "share", "brain_in_git", "limits"]


def test_what_a_left_out_key_means():
    assert Suite("pytest") == Suite(
        runner="pytest", paths=(), exclude=(), cwd=".", python="", command="", junit="", lcov="", before=(), env=())
    assert Analyser("ruff") == Analyser(tool="ruff", cwd=".", paths=(), command="")
