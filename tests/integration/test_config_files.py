"""Settings on the disk: the project file and the file of this computer."""

import pytest

from newflow import paths
from newflow.config import Config, Limits, Machine, dumps, load, machine
from newflow.errors import NewflowError


@pytest.fixture
def file(project):
    (project / ".newflow").mkdir()
    return project / ".newflow" / "config.toml"


def test_no_file_means_not_installed(project, file):
    assert load(project) is None
    assert load(project / "gone") is None
    assert load(project / "src" / "app.py") is None


def test_a_file_saved_by_windows_notepad(project, file):
    config = Config(main="главная", limits=Limits(minutes=30))
    file.write_bytes(b"\xef\xbb\xbf" + dumps(config).replace("\n", "\r\n").encode())
    assert load(project) == config


def test_a_broken_file_is_an_error_and_not_a_missing_kit(project, file):
    file.write_text("[limits", encoding="utf-8")
    with pytest.raises(NewflowError, match=r"\.newflow/config\.toml"):
        load(project)
    file.write_bytes("language = 'русский'".encode("cp1251"))
    with pytest.raises(NewflowError, match="UTF-8"):
        load(project)


def test_settings_of_this_computer(sandbox):
    file = paths.home() / "config.toml"
    assert machine() == Machine(updates="ask")
    file.parent.mkdir(exist_ok=True)
    file.write_bytes(b'\xef\xbb\xbfupdates = "off"\r\n')
    assert machine() == Machine(updates="off")
    for text in ("", 'updates = "ask"'):
        file.write_text(text, encoding="utf-8")
        assert machine() == Machine(updates="ask")


@pytest.mark.parametrize(("text", "named"), [("updates = 'never'", "never"), ("update = 'off'", "update"), ("updates = false", "updates")])
def test_a_mistake_in_the_settings_of_this_computer_is_named(sandbox, text, named):
    file = paths.home() / "config.toml"
    file.parent.mkdir(exist_ok=True)
    file.write_text(text, encoding="utf-8")
    with pytest.raises(NewflowError) as caught:
        machine()
    assert str(file) in caught.value.message
    assert named in caught.value.message
