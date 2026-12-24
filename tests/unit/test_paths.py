"""Where things live, and how a file is named inside its project."""

import os
import sys
import unicodedata
from pathlib import Path

import pytest

from newflow import paths

windows_only = pytest.mark.skipif(os.name != "nt", reason="names of Windows")


def test_the_machine_side_lies_under_newflow_home(monkeypatch, tmp_path):
    monkeypatch.setenv("NEWFLOW_HOME", str(tmp_path / "мой дом"))
    assert paths.home() == tmp_path / "мой дом"
    assert paths.state() == tmp_path / "мой дом" / "state"
    assert paths.library("ecc") == tmp_path / "мой дом" / "library" / "ecc"
    assert paths.brain_home() == tmp_path / "мой дом" / "brain"


@pytest.mark.parametrize("value", [None, ""])
def test_without_newflow_home_it_is_a_folder_in_the_home_of_the_user(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("NEWFLOW_HOME")
    else:
        monkeypatch.setenv("NEWFLOW_HOME", value)
    assert paths.home() == Path.home() / ".newflow"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    root = tmp_path / "Мой проект"
    (root / "src").mkdir(parents=True)
    (root / "src" / "модуль один.py").write_text("", encoding="utf-8")
    return root


@pytest.mark.parametrize(("path", "expected"), [
    ("src/модуль один.py", "src/модуль один.py"),
    ("src/gone/later.py", "src/gone/later.py"),
    ("src/../README.md", "README.md"),
    (".", "."),
    ("..", None),
    ("../Мой проект 2/a.py", None),
    ("../other.py", None),
])
def test_rel_of_absolute_and_relative_paths(root, monkeypatch, path, expected):
    monkeypatch.chdir(root / "src")  # a relative path counts from the root, wherever the command was started
    assert paths.rel(root, path) == expected
    assert paths.rel(root, root / path) == expected
    assert paths.rel(root, str(root / path)) == expected


@windows_only
def test_rel_ignores_the_spelling_of_windows_paths(root):
    file = str(root / "src" / "модуль один.py")
    for spelling in (file.upper(), file.lower(), file.replace("\\", "/"), "\\\\?\\" + file):
        assert paths.rel(root, spelling) == "src/модуль один.py"
        assert paths.rel(Path("\\\\?\\" + str(root)), spelling) == "src/модуль один.py"


@windows_only
def test_rel_knows_the_long_form_of_a_network_folder(monkeypatch):
    monkeypatch.setattr(os.path, "realpath", str)  # no server is asked
    assert paths.rel(Path("\\\\server\\share\\app"), "\\\\?\\UNC\\server\\share\\app\\src\\a.py") == "src/a.py"


@windows_only
@pytest.mark.parametrize("root, pointer", [
    ("\\\\server\\share\\copy", "//Server/Share/app/.git/worktrees/copy"),
    ("\\\\server\\share\\copy", "\\\\?\\UNC\\server\\share\\app\\.git\\worktrees\\copy"),
    ("\\\\server\\share\\copy", "C:/app/.git/worktrees/copy"), ("\\\\server\\share\\copy", "../app/.git/worktrees/copy"),
    ("N:\\copy", "//server/share/app/.git/worktrees/copy"), ("N:\\copy", "N:/app/.git/worktrees/copy"),
    ("C:\\copy", "\\\\?\\C:\\app\\.git\\worktrees\\copy"), ("C:\\copy", "N:/app/.git/worktrees/copy")])
def test_common_dir_of_a_project_that_lies_on_the_network_itself(monkeypatch, root, pointer):
    """N: is the same share under a letter that the owner of the computer gave it. No server is asked."""
    git = Path(root) / pointer
    texts = {str(Path(root) / ".git"): f"gitdir: {pointer}\n", str(git / "commondir"): "../..\n"}
    monkeypatch.setattr(os.path, "realpath", lambda path: os.path.normpath(str(path).replace("N:", "\\\\server\\share")))
    monkeypatch.setattr(Path, "is_file", lambda path: str(path) in texts)
    monkeypatch.setattr(Path, "read_bytes", lambda path: texts[str(path)].encode())
    found = str(paths.common_dir(Path(root))).lower()
    assert found in ("\\\\server\\share\\app\\.git", "c:\\app\\.git")


@windows_only
def test_rel_of_a_project_on_the_network_under_both_of_its_names(monkeypatch):
    monkeypatch.setattr(os.path, "realpath", lambda path: str(path).replace("N:", "\\\\server\\share"))
    assert paths.rel(Path("N:\\app"), "\\\\server\\share\\app\\src\\a.py") == "src/a.py"
    assert paths.rel(Path("\\\\server\\share\\app"), "src/a.py") == "src/a.py"
    assert paths.rel(Path("\\\\server\\share\\app"), "\\\\server\\share\\other\\a.py") is None


@windows_only
def test_rel_of_another_drive_is_outside(root):
    assert paths.rel(root, "Q:\\src\\a.py") is None


def test_macos_spells_russian_letters_in_two_ways(monkeypatch, tmp_path):
    """Finder writes й as two characters, an editor or a model writes one; for macOS and for git it is the same file."""
    monkeypatch.setattr(sys, "platform", "darwin")
    typed = tmp_path / "Мой проект"
    from_finder = Path(unicodedata.normalize("NFD", str(typed)))
    assert str(from_finder) != str(typed)
    assert paths.key(from_finder) == paths.key(typed)
    assert paths.rel(from_finder, typed / "ёлка.py") == "ёлка.py"
    assert paths.rel(typed, from_finder / unicodedata.normalize("NFD", "ёлка.py")) == "ёлка.py"


def test_other_systems_keep_the_two_spellings_apart(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    assert paths.key(tmp_path / unicodedata.normalize("NFD", "й")) != paths.key(tmp_path / "й")
