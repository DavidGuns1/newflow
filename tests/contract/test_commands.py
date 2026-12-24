"""The command table: rules, permissions of the IDEs, git hooks and the installer rely on these names."""

from newflow import cli


def test_the_table_is_complete_and_in_order():
    assert list(cli.COMMANDS) == [
        "install", "doctor", "find", "show", "map", "start", "recall", "done", "pause",
        "uninstall", "update", "approve", "promote",
        "verify", "brain", "hook", "run-checks",
    ]


def test_commands_of_the_owner_are_marked():
    """An IDE may be allowed to run the commands of the AI without asking, never these."""
    assert list(cli.OWNER) == ["uninstall", "update", "approve", "promote"]
    assert list(cli.SERVICE) == ["verify", "brain", "hook", "run-checks"]


def test_every_command_has_a_module_and_one_line_of_english():
    for name, (module, line) in cli.COMMANDS.items():
        assert module == ("newflow.hooks.entry" if name == "hook" else "newflow.commands." + name.replace("-", "_"))
        assert line.isascii()
        assert 10 < len(line) < 80
        assert "\n" not in line
