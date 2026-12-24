"""Finding a command, passing its arguments on, and turning errors into text and exit codes."""

import sys
from types import ModuleType

import pytest

from newflow import __version__, cli, paths
from newflow.errors import NewflowError


@pytest.fixture
def command(monkeypatch, sandbox):
    """Put a function in place of a command of the kit."""
    def replace(name, run, add_arguments=lambda parser: None):
        module = ModuleType("fake")
        module.run, module.main, module.add_arguments = run, run, add_arguments
        monkeypatch.setitem(sys.modules, cli.COMMANDS[name][0], module)
    return replace


def failing(error):
    def run(args):
        raise error
    return run


def log() -> str:
    file = paths.state() / "errors.log"
    return file.read_text(encoding="utf-8") if file.exists() else ""


def test_a_command_gets_its_arguments_and_gives_the_exit_code(command):
    def add_arguments(parser):
        parser.add_argument("query")
        parser.add_argument("--limit", type=int, default=5)

    seen = []
    command("find", lambda args: seen.append(args) or 3, add_arguments)
    assert cli.main(["find", "почини вход", "--limit", "2"]) == 3
    assert vars(seen[0]) == {"query": "почини вход", "limit": 2}


def test_arguments_come_from_the_command_line_by_default(command, monkeypatch):
    command("doctor", lambda args: 0)
    monkeypatch.setattr(sys, "argv", ["newflow", "doctor"])
    assert cli.main() == 0


def test_wrong_arguments_end_with_2_and_the_usage_of_the_command(command, capsys):
    command("find", lambda args: 0, lambda parser: parser.add_argument("query"))
    with pytest.raises(SystemExit) as stop:
        cli.main(["find"])
    assert stop.value.code == 2
    assert "usage: newflow find" in capsys.readouterr().err


@pytest.mark.parametrize("args", [["fnid"], ["--wrong"], []])
def test_an_unknown_command_ends_with_2_and_lists_the_commands(args, capsys):
    assert cli.main(args) == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert all(word in err for word in args)
    assert all(f"  {name} " in err for name in cli.COMMANDS)


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_help_is_an_answer_and_not_an_error(flag, capsys):
    assert cli.main([flag]) == 0
    out, err = capsys.readouterr()
    assert all(f"  {name} " in out for name in cli.COMMANDS)
    assert err == ""


def test_version(capsys):
    assert cli.main(["--version"]) == 0
    assert capsys.readouterr().out == f"newflow {__version__}\n"


def test_foreign_text_cannot_steer_the_terminal(command, capsys):
    text = "name\x1b]0;title\x07 \x1b[2Kpass\rfail\r\n\tnext \u202egnp.exe\u2066 \x9b31m \x7f\x00ёлка"

    def run(args):
        print(text)
        raise NewflowError(text, text)

    command("doctor", run)
    cli.main(["doctor"])
    out, err = capsys.readouterr()
    assert out == "name]0;title [2Kpassfail\n\tnext gnp.exe 31m ёлка\n"
    assert err == "newflow: {0}hint: {0}".format(out.replace("[2K", "").replace("31m", ""))


def test_an_expected_error_shows_message_and_hint(command, capsys):
    command("done", failing(NewflowError("нет черновика урока", "run `newflow recall` first")))
    assert cli.main(["done"]) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert err == "newflow: нет черновика урока\nhint: run `newflow recall` first\n"
    assert log() == ""


def test_the_output_of_another_program_in_an_error_is_masked(command, capsys):
    key = "ghp_" + "a1B2" * 9
    command("done", failing(NewflowError(f"npm said: \x1b[31m{key}\x1b[0m\ndone\r{key}", "or " + "\0".join(key))))
    cli.main(["done"])
    assert capsys.readouterr().err == "newflow: npm said: ***\ndone***\nhint: or ***\n"


def test_an_error_without_a_hint_is_one_line(command, capsys):
    command("done", failing(NewflowError("nothing to check")))
    assert cli.main(["done"]) == 1
    assert capsys.readouterr().err == "newflow: nothing to check\n"


@pytest.mark.parametrize("error", [
    ZeroDivisionError("oops"),
    OSError(28, "No space left on device"),
    OSError(22, "Invalid argument", "what?.txt"),
], ids=str)
def test_an_unexpected_error_is_short_on_the_screen_and_whole_in_the_log(command, capsys, error):
    command("map", failing(error))
    assert cli.main(["map"]) == 1
    err = capsys.readouterr().err
    assert f"{type(error).__name__}: {error}" in err
    assert "errors.log" in err
    assert "Traceback" not in err
    assert f"newflow map: {type(error).__name__}: {error}" in log()
    assert "Traceback" in log()


@pytest.mark.parametrize("error", [NewflowError("expected"), ZeroDivisionError("oops")])
def test_debug_shows_the_traceback(command, capsys, monkeypatch, error):
    monkeypatch.setenv("NEWFLOW_DEBUG", "1")
    command("map", failing(error))
    assert cli.main(["map"]) == 1
    assert "Traceback" in capsys.readouterr().err
    command("hook", failing(error))
    assert cli.main(["hook", "claude"]) == 0
    assert "Traceback" in capsys.readouterr().err


def test_ctrl_c_is_no_crash(command, capsys):
    command("approve", failing(KeyboardInterrupt()))
    assert cli.main(["approve"]) == 1
    assert "Traceback" not in capsys.readouterr().err
    assert log() == ""


def test_a_command_that_is_not_built_yet(monkeypatch, sandbox, capsys):
    monkeypatch.setitem(cli.COMMANDS, "find", ("newflow.commands.not_there", ""))
    assert cli.main(["find"]) == 1
    assert capsys.readouterr().err == f"newflow: `find` is not part of version {__version__}\n"
    assert log() == ""


def test_a_command_with_a_broken_import_is_not_called_missing(monkeypatch, sandbox, tmp_path, capsys):
    (tmp_path / "broken_command.py").write_text("import nobody_has_this", encoding="utf-8")
    monkeypatch.syspath_prepend(tmp_path)
    monkeypatch.setitem(cli.COMMANDS, "find", ("broken_command", ""))
    assert cli.main(["find"]) == 1
    assert "nobody_has_this" in capsys.readouterr().err


def test_a_hook_gets_the_name_of_the_ide(command):
    command("hook", lambda ide: {"claude": 7}[ide])
    assert cli.main(["hook", "claude"]) == 7


def test_a_broken_hook_never_stops_the_ide(command, capsys):
    command("hook", failing(ZeroDivisionError("oops")))
    assert cli.main(["hook", "cursor"]) == 0
    assert capsys.readouterr() == ("", "")
    assert "hook cursor: ZeroDivisionError: oops" in log()


@pytest.mark.parametrize("args", [["hook"], ["hook", "claude", "codex"], ["hook", "--help"]])
def test_a_hook_call_without_one_ide_is_wrong_usage(command, capsys, args):
    command("hook", failing(AssertionError("called")))
    assert cli.main(args) == 2
    assert "newflow hook <ide>" in capsys.readouterr().err
