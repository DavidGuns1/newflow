"""The safety net itself: no test may see the real home folder."""

import os
import subprocess
import sys
from pathlib import Path

import conftest
import pytest

TOOL = Path(__file__).parents[2] / "tools" / "sandbox.py"


def wrapper(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True, check=False)


def test_the_test_process_has_left_the_real_home():
    assert Path.home() != conftest.REAL_HOME
    for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "NEWFLOW_HOME", "CLAUDE_CONFIG_DIR", "CODEX_HOME", "UV_TOOL_DIR"):
        assert conftest.SESSION_HOME in (Path(os.environ[name]), *Path(os.environ[name]).parents)


def test_no_login_reaches_a_test(monkeypatch, tmp_path):
    names = ("GH_TOKEN", "ANTHROPIC_API_KEY", "AWS_PROFILE", "SSH_AUTH_SOCK", "DATABASE_URL", "KUBECONFIG", "NETRC",
             "CLAUDECODE", "GIT_DIR", "NAME_NOBODY_THOUGHT_OF")
    for name in names:
        monkeypatch.setenv(name, "x")
    env = {name.upper() for name in conftest.separate_home.environment(tmp_path)}
    assert not env & {name.upper() for name in names}
    assert "PATH" in env


def test_wrapper_gives_the_command_another_home_and_its_exit_code(tmp_path):
    code = "import pathlib, sys; print(pathlib.Path.home()); sys.exit(5)"
    run = wrapper("--home", str(tmp_path / "h"), "--", sys.executable, "-c", code)
    assert run.returncode == 5
    assert Path(run.stdout.strip()) == (tmp_path / "h").resolve()


@pytest.mark.parametrize("name", ["home", "more/../home"])
def test_wrapper_refuses_the_real_home(tmp_path, monkeypatch, name):
    """Under each of its names: /var is a link on macOS, and Windows has short names."""
    for folder in ("home", "more"):
        (tmp_path / folder).mkdir()
    for variable in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(variable, str(tmp_path / name))
    run = wrapper("--home", str(tmp_path / "home"), "--", sys.executable, "-V")
    assert run.returncode == 2
    assert "real home" in run.stderr
