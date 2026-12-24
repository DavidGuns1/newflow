"""What the push check, the installation and the checks of a change have in common when they look for keys. No gitleaks runs here."""

import os
from pathlib import Path

import pytest

from newflow import paths, textio
from newflow.checks import gitleaks


def test_the_list_of_false_alarms(tmp_path, monkeypatch):
    (tmp_path / ".gitleaksignore").write_text("# a.py:rule:1\n\n  b c.py:rule:2  \n", encoding="utf-8")
    assert gitleaks.allowed(tmp_path) == {"b c.py:rule:2"}
    # In a foreign repository a link may lead to a server, and Windows would introduce its user there
    monkeypatch.setattr(paths, "is_link", lambda path: path.name == ".gitleaksignore")
    monkeypatch.setattr(textio, "read_text", lambda path: pytest.fail("read through a link"))
    assert gitleaks.allowed(tmp_path) == set()


def test_a_folder_in_place_of_the_list_of_false_alarms(tmp_path):
    (tmp_path / ".gitleaksignore").mkdir()
    assert gitleaks.allowed(tmp_path) == set()


@pytest.mark.parametrize("name", [
    "x/" + "a" * 100 + "/" + "b" * 48, "/etc/passwd", "//server/share/x", r"\\server\share\x", r"C:\x", "C:x", "C:/x", "../../x",
    "a/../../../x", "/", "", ".", "..", "./.", "/" * 200, "a/" + "/" * 200, "a/.." * 50,
])
def test_a_copy_lies_in_its_own_folder(tmp_path, name):
    """The first name is cut at a slash, and what begins with one is a place of its own for the computer. Nothing is written here."""
    copy = gitleaks._copy(tmp_path / "0", name)
    assert tmp_path / "0" in Path(os.path.normpath(copy)).parents


def test_a_copy_keeps_what_the_rules_of_gitleaks_look_at(tmp_path):
    assert gitleaks._copy(tmp_path, "web/node_modules/a/picture.png") == tmp_path / "web/node_modules/a/picture.png"
    assert gitleaks._copy(tmp_path, "x" * 200 + "/node_modules/logo.png") == tmp_path / ("x" * 128) / "node_modules/logo.png"
