"""One project has several names: a nested folder, a linked worktree, a junction or a symlink, a mapped drive."""

import io
import os
import re
import subprocess
from pathlib import Path

import pytest

from newflow import paths
from newflow.errors import NewflowError


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def link(place: Path, target: Path) -> Path:
    """A second name for a folder: a junction on Windows, where symlinks need extra rights, a symlink elsewhere."""
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(place), str(target)], check=True, capture_output=True)
    else:
        place.symlink_to(target, target_is_directory=True)
    return place


@pytest.fixture
def worktree(project: Path) -> Path:
    place = project.parent / "вторая копия"
    git(project, "worktree", "add", "-q", "--detach", str(place))
    return place


def test_find_root_walks_up_from_a_nested_folder(project, monkeypatch):
    assert paths.find_root(project / "src") == project
    assert paths.find_root(project) == project
    monkeypatch.chdir(project / "src")
    assert paths.find_root() == project


def test_find_root_of_a_deleted_folder_and_of_a_file(project):
    assert paths.find_root(project / "src" / "gone" / "deeper") == project
    assert paths.find_root(project / "src" / "app.py") == project


def test_find_root_in_a_linked_worktree_is_the_worktree(worktree):
    assert paths.find_root(worktree / "src") == worktree


def test_find_root_outside_git_is_the_start(tmp_path):
    folder = tmp_path / "просто папка"
    folder.mkdir()
    assert paths.find_root(folder) == folder


def test_find_root_keeps_the_name_the_caller_uses(project, tmp_path):
    """cmd.exe cannot work in the network path behind a mapped drive, so the real name is no replacement."""
    other = link(tmp_path / "другое имя", project)
    assert str(paths.find_root(other / "src")) == str(other)


def test_find_root_through_a_link_into_the_middle_of_a_project(project, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    git(elsewhere, "init", "-q")
    assert paths.find_root(link(elsewhere / "src", project / "src")) == Path(os.path.realpath(project))


def test_common_dir_is_shared_by_linked_worktrees(project, worktree):
    assert paths.common_dir(project) == Path(os.path.realpath(project / ".git"))
    assert paths.common_dir(worktree) == paths.common_dir(project)


def test_common_dir_through_another_name_of_the_project(project, tmp_path):
    assert paths.common_dir(link(tmp_path / "link", project)) == paths.common_dir(project)


def test_common_dir_follows_relative_pointers(project, tmp_path):
    """Written by `git worktree add --relative-paths` and in every submodule."""
    private = project / ".git" / "worktrees" / "rel"
    private.mkdir(parents=True)
    (private / "commondir").write_bytes(b"../..\n")
    copy = tmp_path / "rel"
    copy.mkdir()
    (copy / ".git").write_bytes("gitdir: ../Мой проект/.git/worktrees/rel\r\n".encode())
    assert paths.common_dir(copy) == paths.common_dir(project)


def test_common_dir_of_a_repository_with_its_data_elsewhere(tmp_path):
    root = tmp_path / "код"
    git(tmp_path, "init", "-q", "--separate-git-dir", str(tmp_path / "данные git"), str(root))
    assert (root / ".git").is_file()
    assert paths.common_dir(root) == Path(os.path.realpath(tmp_path / "данные git"))


def test_common_dir_before_git_init_is_where_git_will_put_it(tmp_path):
    before = paths.common_dir(tmp_path)
    git(tmp_path, "init", "-q")
    assert paths.common_dir(tmp_path) == before == Path(os.path.realpath(tmp_path / ".git"))


def test_common_dir_names_a_broken_pointer(tmp_path):
    (tmp_path / ".git").write_text("nonsense", encoding="utf-8")
    with pytest.raises(NewflowError, match=re.escape(str(tmp_path / ".git"))):
        paths.common_dir(tmp_path)


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> "list[str]":
    """The network places Windows is asked about. The question alone sends the login of the user to that server."""
    places: list[str] = []

    def watch(owner: object, name: str) -> None:
        original = getattr(owner, name)

        def ask(path, *args, **kwargs):
            if str(path).replace("/", "\\").startswith("\\\\"):
                places.append(str(path))
                raise FileNotFoundError(path)
            return original(path, *args, **kwargs)

        monkeypatch.setattr(owner, name, ask)

    for owner, name in ((os, "stat"), (os, "lstat"), (os.path, "realpath"), (os.path, "isfile"), (os.path, "exists"), (io, "open")):
        watch(owner, name)
    return places


windows_only = pytest.mark.skipif(os.name != "nt", reason="names of Windows")
elsewhere = pytest.mark.parametrize("place", [
    "\\\\127.0.0.1\\newflow-nope$\\x", "//127.0.0.1/newflow-nope$/x", "/\\127.0.0.1\\newflow-nope$/x", "\\\\127.0.0.1@9\\DavWWWRoot\\x",
    "\\\\?\\UNC\\127.0.0.1\\newflow-nope$\\x", "\\\\.\\UNC\\127.0.0.1\\newflow-nope$\\x",
    "\\\\?\\GLOBALROOT\\Device\\Mup\\127.0.0.1\\newflow-nope$\\x"])


@windows_only
@elsewhere
@pytest.mark.parametrize("file, text", [(".git", "gitdir: {}"), (".git/commondir", "{}")])
def test_a_pointer_to_another_computer_is_refused_unasked(tmp_path, asked, file, text, place):
    pointer = tmp_path / file
    pointer.parent.mkdir(exist_ok=True)
    pointer.write_text(text.format(place) + "\n", encoding="utf-8")
    with pytest.raises(NewflowError, match=re.escape(f"{pointer} leads to a network folder")):
        paths.common_dir(tmp_path)
    assert asked == []


@windows_only
@elsewhere
def test_a_file_on_another_computer_is_outside_unasked(tmp_path, asked, place):
    assert paths.rel(tmp_path, place) is None
    assert asked == []


def test_key_is_one_for_all_names_of_a_folder(project, tmp_path):
    key = paths.key(project)
    assert re.fullmatch("[0-9a-f]{12}", key)
    assert paths.key(link(tmp_path / "link", project)) == key
    assert paths.key(project / "src" / "..") == key
    assert paths.key(project / "src") != key


@windows_only
def test_key_ignores_the_spelling_of_windows_paths(project):
    for spelling in (str(project).upper(), str(project).replace("\\", "/"), "\\\\?\\" + str(project)):
        assert paths.key(Path(spelling)) == paths.key(project)


def test_rel_when_root_and_path_are_named_differently(project, tmp_path):
    other = link(tmp_path / "другое имя", project)
    assert paths.rel(project, other / "src" / "app.py") == "src/app.py"
    assert paths.rel(other, project / "src" / "new file.py") == "src/new file.py"


def test_state_of_a_worktree_is_its_own_but_reports_are_shared(project, worktree):
    projects = paths.state() / "projects"
    assert paths.project_state(project) == projects / paths.key(project)
    assert paths.project_state(worktree) != paths.project_state(project)
    assert paths.shared_state(worktree) == paths.shared_state(project)
    assert paths.shared_state(project).parent == projects


def test_no_program_is_started(project, worktree, monkeypatch):
    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("a program was started")

    monkeypatch.setattr(subprocess, "Popen", refuse)
    for root in (project, worktree):
        assert paths.find_root(root / "src") == root
        assert paths.shared_state(root) == paths.shared_state(project)
        assert paths.rel(root, root / "src" / "app.py") == "src/app.py"
