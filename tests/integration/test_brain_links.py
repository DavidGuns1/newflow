"""A foreign repository may contain links. In the vault of a project nothing is read or written through one.

Windows has two kinds: symlinks, which need a right, and junctions, which everybody may create and `is_symlink` does not report.
"""

import os
import re
from collections.abc import Callable
from pathlib import Path

import pytest

from newflow import config, paths, textio
from newflow.brain import check, notes, store, views
from newflow.brain.notes import Note
from newflow.errors import NewflowError

ID = "L-20200101-0000"
Link = Callable[[Path, Path], Path]


only_windows = pytest.mark.skipif(os.name != "nt", reason="only Windows has junctions")


@pytest.fixture(params=["symlink", pytest.param("junction", marks=only_windows)])
def link(request: pytest.FixtureRequest) -> Link:
    def create(place: Path, target: Path) -> Path:
        place.parent.mkdir(parents=True, exist_ok=True)
        if request.param == "junction":
            import _winapi
            _winapi.CreateJunction(str(target), str(place))
        else:
            try:
                place.symlink_to(target, target_is_directory=target.is_dir())
            except OSError:
                pytest.skip("this user may not create symlinks")
        return place

    return create


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    """A folder of the owner. The file in it even looks like a note."""
    folder = tmp_path / "outside"
    textio.write_text(folder / f"{ID}.md", notes.dump(Note(id=ID, type="handoff", status="open", title="Secret")))
    return folder


def contents(folder: Path) -> dict[str, bytes]:
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


@pytest.mark.parametrize(("name", "stopped"), [
    ("brain", ["save", "find", "open_handoffs", "log", "views"]),
    ("brain/lessons", ["save", "find", "open_handoffs"]),
    ("brain/log.md", ["log"]),
    ("brain/Home.md", ["views"]),
    ("brain/views", ["views"]),
])
def test_a_link_stops_whatever_would_pass_through_it(project, outside, link, name, stopped):
    before = contents(outside)
    place = link(project / name, outside / f"{ID}.md" if name.endswith(".md") else outside)
    actions = {
        "save": lambda: store.save(project, Note(title="New")),
        "find": lambda: store.find(project, ID),
        "open_handoffs": lambda: store.open_handoffs(project),
        "log": lambda: store.log(project, "a line"),
        "views": lambda: views.write(project),
    }
    passed = []
    for action, call in actions.items():
        try:
            call()
            passed.append(action)
        except NewflowError as error:
            assert error.message.startswith(f"{place} is a link")
    assert contents(outside) == before
    assert passed == [action for action in actions if action not in stopped]
    [finding] = check.run(project / "brain")
    assert finding.replace("\\", "/").partition(" is a link")[0].rstrip(":").endswith(name)


@pytest.mark.parametrize("name", [f"{ID}.md", "more"])
def test_a_link_among_the_notes_is_left_out(project, outside, link, name):
    before = contents(outside)
    place = link(project / "brain" / "lessons" / name, outside / f"{ID}.md" if name.endswith(".md") else outside)
    assert store.note_files(project / "brain") == []
    assert store.find(project, ID) is None
    assert store.open_handoffs(project) == []
    with pytest.raises(NewflowError, match=re.escape(f"{place} is a link")):
        store.mark(Note(id=ID, path=place if name.endswith(".md") else place / f"{ID}.md"), helped=1)
    assert store.save(project, Note(id=ID)) != place
    assert check.run(project / "brain") == [f"brain/lessons/{name}: is a link, and links are not followed"]
    assert contents(outside) == before


def test_a_link_in_a_circle(project, link):
    path = store.save(project, Note())
    link(path.parent / "again", path.parent)
    assert store.note_files(project / "brain") == [path]


def test_a_line_of_the_log_does_not_become_a_command_in_a_git_hook(project, link):
    """The link stays inside the project, and the shell would run what stands between the backticks."""
    hook = project / ".git" / "hooks" / "pre-commit"
    textio.write_text(hook, "#!/bin/sh\n")
    link(project / "brain" / "log.md", hook)
    with pytest.raises(NewflowError, match="is a link"):
        store.log(project, "Fix `rm -rf build`")
    assert hook.read_bytes() == b"#!/bin/sh\n"


def test_the_project_and_the_general_vault_may_be_links(project, outside, link, tmp_path):
    """The owner has made these: a short way to the project, a vault that is kept in the cloud."""
    textio.write_text(project / config.FILE, config.dumps(config.Config()))
    root = link(tmp_path / "short", project)
    link(paths.brain_home(), outside)
    path = store.save(root, Note(title="Shared", scope="general"))
    store.mark(notes.load(paths.brain_home() / "lessons" / path.name), helped=1)
    assert notes.load(outside / "lessons" / path.name).helped == 1
    store.log(root, "a line")
    assert len(views.write(root)) == 2
    assert check.run(root / "brain") == check.run(paths.brain_home()) == []


def test_a_file_behind_a_link_is_not_looked_up(project, outside, link, monkeypatch):
    r"""The link may lead to \\server\share, and Windows sends the login of the user to every server that it asks for a file."""
    link(project / "shared", outside)
    path = store.save(project, Note(body=f"[a](shared/{ID}.md) [b](../../shared/gone.md) [c](shared) [d](nowhere/x.md)"))
    textio.write_text(path, path.read_text(encoding="utf-8").replace("files: []", "files: [shared/deep/x.py, shared, src/app.py]"))
    looked = []

    def record(owner, call):
        real = getattr(owner, call)
        monkeypatch.setattr(owner, call, lambda name: looked.append(Path(name)) or real(name))

    record(os.path, "lexists")
    record(Path, "readlink")
    name = path.relative_to(project).as_posix()
    assert check.run(project / "brain") == [
        f"{name}: behind a link, not looked up: shared/deep/x.py, shared/{ID}.md, ../../shared/gone.md",
        f"{name}: dead link: nowhere/x.md",
    ]
    assert project / "shared" in looked
    assert not [place for place in looked if project / "shared" in place.parents]


@pytest.mark.parametrize("file", ["src/Z:/x", "./Z:/x", "src/C:/Windows"])
def test_a_drive_in_the_middle_of_a_name_leads_nowhere(project, file, monkeypatch):
    """Joining `C:/project` and `Z:` gives `Z:` on Windows, and that may be a drive of the network."""
    textio.write_text(project / "brain" / "lessons" / f"{ID}.md", notes.dump(Note(id=ID, type="fix", title="Drive", files=[file])))
    looked = []
    monkeypatch.setattr(check.os.path, "lexists", lambda path: looked.append(str(path)) or False)
    assert any("no longer exist" in line for line in check.run(project / "brain"))
    assert not [path for path in looked if not path.startswith(str(project))]


@pytest.mark.parametrize("id", ["../../../x", "L-20200101-0000/../../x", "x", "L-20200101-0000\n"])
def test_a_note_cannot_choose_a_path_as_its_id(project, id):
    before = contents(project.parent)
    with pytest.raises(NewflowError, match="id"):
        store.save(project, Note(id=id, title="New"))
    assert contents(project.parent) == before


def test_the_general_copy_does_not_look_behind_links(project, outside, link):
    textio.write_text(project / ".newflow" / "config.toml", config.dumps(config.Config()))
    textio.write_text(outside / "pyproject.toml", 'name = "privatename"\n')
    link(project / "linked", outside)
    if os.name != "nt":
        link(project / "pyproject.toml", outside / "pyproject.toml")
    store.save(project, Note(type="fix", scope="general", title="The linked/thing of privatename", ru="Ссылка"))
    copy = notes.load(store.note_files(paths.brain_home())[0])
    assert "linked/thing" not in copy.title  # a link in the root counts as a folder of the project without being followed
    assert "privatename" in copy.title


@pytest.mark.parametrize("name", [".newflow", config.FILE])
def test_settings_are_not_read_through_a_link(project, outside, link, name):
    """The draft, the contract and the list of old errors lie beside them and would be written outside of the project."""
    textio.write_text(outside / "config.toml", "")
    link(project / name, outside / "config.toml" if name == config.FILE else outside)
    with pytest.raises(NewflowError, match="is a link"):
        config.load(project)
