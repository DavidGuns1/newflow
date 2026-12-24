"""`newflow install` and `newflow uninstall` as they are typed. What needs downloads is in tests/integration/test_installer.py."""

import argparse
import os
import subprocess
import sys

import pytest

from newflow import __version__
from newflow.commands import install


def newflow(root, *args, **more):
    env = {name: value for name, value in {**os.environ, **more}.items() if value is not None}
    done = subprocess.run([sys.executable, "-P", "-m", "newflow", *args], cwd=root, capture_output=True, env=env, check=False)
    return done.returncode, done.stdout.decode(), done.stderr.decode()


def test_a_dry_run_in_a_console_with_an_old_code_page(project):
    """The console of Windows, or LC_ALL=C: names in the report must not break it."""
    (project / "отчёт 1.txt").write_text("x", encoding="utf-8")
    before = {path: path.read_bytes() for path in project.rglob("*") if path.is_file()}
    code, out, err = newflow(project / "src", "install", "--dry-run", PYTHONIOENCODING="cp866", PYTHONUTF8=None, LC_ALL="C")
    assert (code, err) == (0, "")
    assert "отчёт 1.txt" in out and "AGENTS.md" in out
    assert {path: path.read_bytes() for path in project.rglob("*") if path.is_file()} == before


def test_a_line_is_out_before_the_next_step_begins(project):
    """The shell of an AI may end the command at any moment, and what was not flushed is gone."""
    code = ("import os; from newflow import cli; from newflow.install import installer; "
            "installer.install = lambda root, tell, **more: (tell('OWNER: ключ'), os._exit(7)); cli.main(['install'])")
    done = subprocess.run([sys.executable, "-P", "-c", code], cwd=project, capture_output=True, check=False)
    assert (done.returncode, done.stdout.decode().split()) == (7, ["OWNER:", "ключ"])


def test_a_reader_that_leaves_does_not_stop_the_installation(project):
    """`newflow install 2>&1 | head -3`: nobody would hear that the rest was never done."""
    code = """
import sys
from pathlib import Path
from newflow import cli, textio
from newflow.install import installer

def install(root, tell, **more):
    for _ in range(3):
        textio.say("a program ...")
        tell("a line")
    Path("finished").touch()
    return []

installer.install = install
sys.stdin.read()  # until nobody reads any more
cli.main(["install"])
"""
    with subprocess.Popen([sys.executable, "-P", "-c", code], cwd=project, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT) as started:
        started.stdout.close()
        started.stdin.close()
        started.wait(60)
    assert (project / "finished").exists()


def test_an_installation_without_the_network_says_so_and_ends_with_1(project):
    """The whole command: an AI that sees no failure tells the owner that the main branch is guarded."""
    code = ("import sys; from newflow import cli, tools; from newflow.errors import NewflowError\n"
            "def nothing(*args): raise NewflowError('no network')\n"
            "tools.fetch = tools.python_tool = nothing\n"
            "sys.exit(cli.main(['install']))")
    done = subprocess.run([sys.executable, "-P", "-c", code], cwd=project, capture_output=True, check=False)
    last = done.stdout.decode().splitlines()[-1]
    assert (done.returncode, last.startswith("NOT FINISHED: "), "no network" in last) == (1, True, True)
    assert (project / "AGENTS.md").exists()


@pytest.mark.parametrize(("line", "code"), [("NOT FINISHED: the files", 1), ("missing: ecc: no network", 1), ("commit 1234567890", 0)])
def test_the_exit_code_says_whether_something_is_missing(project, monkeypatch, line, code):
    monkeypatch.chdir(project)
    monkeypatch.setattr(install.installer, "install", lambda root, **more: ["first", line, "last"])
    assert install.run(argparse.Namespace(dry_run=False, private_brain=False)) == code


@pytest.mark.parametrize(("lines", "more"), [
    (["commit 1234567890", f"NEWFLOW {__version__} is installed in this project"], True),
    (["missing: ecc: no network", f"NEWFLOW {__version__} is in this project, but something is missing, see above"], False),
    (["NOT FINISHED: the files are in place"], False), (["dry run: nothing was changed"], False), ([], False)],
    ids=["finished", "something is missing", "not finished", "dry run", "nothing"])
def test_what_is_left_is_printed_below_the_last_line(project, monkeypatch, capsys, lines, more):
    """The page of the link reaches some AIs as a summary only. What the program prints they get word for word."""
    def said(root, tell, **options):
        for line in lines:
            tell(line)
        return lines

    monkeypatch.chdir(project)
    monkeypatch.setattr(install.installer, "install", said)
    install.run(argparse.Namespace(dry_run=False, private_brain=False))
    left = capsys.readouterr().out.splitlines()
    assert left == [*lines, *(["", *newflow(project, "show", "install")[1].splitlines()] if more else [])]


@pytest.mark.parametrize("args", [["uninstall"], ["uninstall", "--dry-run"]])
def test_nothing_to_take_out(project, args):
    code, out, err = newflow(project, *args)
    assert (code, out) == (1, "")
    assert "NEWFLOW не установлен в этой папке" in err


def test_a_refusal_says_what_to_do(project):
    (project / ".claude").mkdir()
    (project / ".claude" / "settings.json").write_text("{", encoding="utf-8")
    code, out, err = newflow(project, "install")
    assert (code, out) == (1, "")
    assert "settings.json is not valid JSON" in err and "hint: " in err
    assert not (project / ".newflow").exists()
