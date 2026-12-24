"""The command as a process: other consoles, readers that leave early, foreign projects, start-up cost."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from newflow import paths

SRC = Path(__file__).parents[2] / "src"
FAKE = """
import sys, types
from newflow import cli
from newflow.errors import NewflowError
def run(args):
    {body}
fake = types.ModuleType("fake")
fake.run = fake.main = run
fake.add_arguments = lambda parser: None
sys.modules[cli.COMMANDS["{name}"][0]] = fake
sys.exit(cli.main({args}))
"""


def python(*args: str, cwd: Path | None = None, **env: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run([sys.executable, *args], cwd=cwd, env=os.environ | env, capture_output=True, check=False)


def fake(name: str, body: str, *args: str) -> str:
    return FAKE.format(name=name, body=body, args=[name, *args])


@pytest.mark.parametrize("encoding", ["cp866", "cp1251", "ascii", "utf-8"])
def test_russian_text_on_any_console(project, encoding):
    code = fake("doctor", "print('Готово: ёлка ✓ 🎉', args); raise NewflowError('нет файла «Мой проект»', 'создай его')")
    run = python("-c", code, cwd=project, PYTHONIOENCODING=encoding)
    assert run.returncode == 1
    assert run.stdout.decode().startswith("Готово: ёлка ✓ 🎉")
    assert run.stderr.decode().splitlines() == ["newflow: нет файла «Мой проект»", "hint: создай его"]


def test_text_no_encoding_can_express_is_replaced():
    run = python("-c", fake("doctor", r"print('half \ud83d emoji'); return 0"))
    assert run.returncode == 0
    assert run.stdout.decode().strip() == "half ? emoji"


@pytest.mark.parametrize("body", [
    "[print('line', number) for number in range(200_000)]; return 0",
    "import time; time.sleep(0.5); print('one line'); return 0",  # stays in the buffer until the end
    "raise BrokenPipeError",  # the name of the same thing on Linux and macOS
])
def test_a_reader_that_leaves_early_is_no_error(sandbox, body):
    """`newflow map | head -5`"""
    process = subprocess.Popen([sys.executable, "-c", fake("map", body)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert process.stdout is not None
    process.stdout.close()
    assert process.stderr is not None
    assert process.stderr.read() == b""
    assert process.wait() == 1
    assert not (paths.state() / "errors.log").exists()


def test_a_process_without_output_streams():
    run = python("-c", "import sys; sys.stdout = sys.stderr = None; from newflow import cli; sys.exit(cli.main(['nonsense']))")
    assert (run.returncode, run.stdout, run.stderr) == (2, b"", b"")


def test_files_of_the_project_do_not_replace_the_standard_library(project):
    """`python -m` puts the current folder first in sys.path. Only `python -P -m newflow` is safe from a project's own `newflow.py`."""
    for name in ("json", "argparse", "token", "random"):
        (project / f"{name}.py").write_text("raise SystemExit('code of the project was executed')", encoding="utf-8")
    run = python("-m", "newflow", "brain", "check", cwd=project)
    assert b"code of the project" not in run.stdout + run.stderr
    assert python("-m", "newflow", "--version", cwd=project).stdout.startswith(b"newflow ")


def loaded(code: str) -> set[str]:
    """Modules that `code` brings in, seen by an interpreter without site packages."""
    start = f"import sys; sys.path.insert(0, {str(SRC)!r}); before = set(sys.modules)\n"
    run = python("-I", "-S", "-c", start + code + "\nprint(*(set(sys.modules) - before))")
    assert run.returncode == 0, run.stderr.decode(errors="replace")
    return set(run.stdout.decode().split())


HEAVY = {"argparse", "tomllib", "json", "subprocess", "dataclasses", "traceback", "inspect", "typing", "hashlib", "sqlite3", "importlib"}


def test_the_core_modules_load_nothing_heavy():
    modules = loaded("import newflow.cli, newflow.paths")
    assert {"newflow.cli", "newflow.paths", "newflow.errors"} <= modules
    assert not modules & HEAVY


def test_a_hook_call_loads_no_argument_parser():
    modules = loaded("""
import types
from newflow import cli
entry = types.ModuleType("entry")
entry.main = lambda ide: 0
sys.modules["newflow.hooks.entry"] = entry
assert cli.main(["hook", "claude"]) == 0
""")
    assert not modules & (HEAVY - {"importlib"})


def test_a_project_without_the_kit_costs_no_toml(tmp_path):
    code = f"import pathlib; from newflow import config\nassert config.load(pathlib.Path({str(tmp_path)!r})) is None"
    assert "tomllib" not in loaded(code)
