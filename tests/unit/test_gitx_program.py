"""Which program counts as git."""

import os
from pathlib import Path

import pytest

from newflow import gitx
from newflow.errors import NewflowError

windows_only = pytest.mark.skipif(os.name != "nt", reason="only Windows starts a .cmd file through cmd.exe")


def folder_with(place: Path, *names: str) -> str:
    place.mkdir()
    for name in names:
        (place / name).write_bytes(b"")
        (place / name).chmod(0o755)
    return str(place)


@windows_only
@pytest.mark.parametrize("real", ["git.exe", "git.com"])
def test_a_wrapper_that_cmd_would_read_is_passed_over(tmp_path, real):
    """A file name such as `a&del.py` in the arguments would be a command for cmd.exe."""
    wrapper = folder_with(tmp_path / "first", "git.cmd", "git.bat")
    program = folder_with(tmp_path / "second", real)
    assert gitx._program(os.pathsep.join([wrapper, program])) == str(tmp_path / "second" / real)


@windows_only
def test_only_a_wrapper_is_as_good_as_no_git(tmp_path):
    with pytest.raises(NewflowError, match="git was not found"):
        gitx._program(folder_with(tmp_path / "first", "git.cmd", "git.bat"))


@pytest.mark.skipif(os.name == "nt", reason="Windows starts programs by their ending")
def test_elsewhere_a_script_is_a_program_like_any_other(tmp_path):
    assert gitx._program(folder_with(tmp_path / "bin", "git")) == str(tmp_path / "bin" / "git")


def test_the_error_stands_before_the_warnings():
    error = gitx._refusal(["add", "."], b"", "warning: old spelling\nerror: 'inner/' does not have a commit\nfatal: adding files failed\n")
    assert error.message.split("\n") == [
        "git add . failed:", "error: 'inner/' does not have a commit", "fatal: adding files failed", "warning: old spelling"]
