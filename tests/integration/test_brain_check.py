"""`newflow brain check` finds what the owner, a merge or time has broken, and nothing in notes that are fine."""

import os
from pathlib import Path
from typing import Any

import pytest

from newflow import cli, config, paths, textio
from newflow.brain import check, store
from newflow.brain.notes import Note


@pytest.fixture
def kit(project: Path) -> Path:
    textio.write_text(project / config.FILE, config.dumps(config.Config()))
    return project


def save(root: Path, number: int, **fields: Any) -> str:
    """Saves L-20261224-000<number> and returns its name in the report."""
    note = Note(**{"id": f"L-20261224-{number:04}", "title": f"Title {number}", **fields})
    return store.save(root, note).relative_to(root).as_posix()


def test_notes_that_are_fine(kit):
    save(kit, 1, error="TypeError: x", files=["src/app.py"], scope="general", title="Same")
    save(kit, 2, error="TypeError: x", repeats="L-20261224-0001", title="Same")  # the bug came back: a double on purpose
    save(kit, 3, error="TypeError: x", repeats="L-20261224-0001", supersedes="L-20261224-0002", title="Same", body="[[L-20261224-0001]]")
    save(kit, 4, body="[[Title 4]] `[[ -f x ]]` [[l-20261224-0001-SAME#Fix|text]] [a](../../src/app.py) [b](https://x.y/z)\n"
                      "```\n[[not a link]]\n```\n![[Home]] [[src/app.py]] [e](L-20261224-0001-same.md) [[#here]] [c](#d)")
    for title in ("same", "same"):
        store.handoff(kit, did="", left=title, next="", facts={}, draft=False)
    textio.write_text(kit / "brain" / "Home.md", "# Home\n")
    (kit / "brain" / "lessons" / "L-20261224-0004-title-4.md").rename(kit / "brain" / "lessons" / "Title 4.md")
    assert check.run(kit / "brain") == []
    assert check.run(paths.brain_home()) == []


def test_every_kind_of_finding(kit):
    lost = save(kit, 1, files=["src/app.py", "src/gone.py", "Мой файл.ts"])
    links = save(kit, 2, repeats="L-20200101-0000", body="[[Nowhere|x]] and [y](old/plan.md)")
    first, second = save(kit, 3, title="Pay  button", error="Error: a"), save(kit, 4, title="pay button", error="error:  A")
    third = save(kit, 5, error="Error: a")
    copied = kit / "brain" / "lessons" / "copy.md"
    copied.write_bytes((kit / lost).read_bytes().replace(b"# Title 1", b"# Another").replace(b"files:", b"old:"))
    textio.write_text(kit / "brain" / "decisions" / "bad\u2028name.md", "no header")
    (kit / "brain" / "decisions" / "cp1251.md").write_bytes("---\nid: ё\n---\n".encode("cp1251"))
    save(kit, 6, scope="general")
    (kit / "brain" / "lessons" / "L-20261224-0006-title-6.md").unlink()
    found = check.run(kit / "brain")
    assert sorted(found) == sorted([
        "brain/decisions/bad name.md: cannot be read: not a note, it has no header between two lines ---",
        "brain/decisions/cp1251.md: cannot be read: is not in UTF-8",
        f"{lost}: files that no longer exist: src/gone.py, Мой файл.ts",
        f"{links}: dead link: repeats L-20200101-0000",
        f"{links}: dead link: Nowhere",
        f"{links}: dead link: old/plan.md",
        f"doubles with the same title: {first}, {second}",
        f"doubles with the same error: {first}, {second}, {third}",
        f"doubles with the same id: {lost}, brain/lessons/copy.md",
        "general copy L-20261224-0006: the note it was made from is not here, it was deleted or is on another branch",
    ])


def test_what_is_put_away_is_left_alone(kit):
    old = save(kit, 1, files=["src/gone.py"], body="[[Nowhere]]", scope="general")
    save(kit, 2, supersedes="L-20261224-0001")
    assert check.run(kit / "brain") == []
    (kit / "brain" / "lessons" / "L-20261224-0002-title-2.md").unlink()
    assert check.run(kit / "brain") == [f"{old}: dead link: superseded_by L-20261224-0002"]


def test_a_branch_without_notes_says_nothing_about_the_copies(kit):
    path = kit / save(kit, 1, scope="general")
    path.unlink()
    assert check.run(kit / "brain") == []


def test_names_from_a_foreign_repository_are_not_looked_up_outside(kit, monkeypatch):
    """Windows sends the login of the user to a server that is only named."""
    names = [r"\\server\share\x", "//server/share/y", "C:/Windows", "/etc/passwd", "../outside", r"src\..\..\outside", "nul\0", "x" * 5000]
    path = kit / save(kit, 1)
    textio.write_text(path, path.read_text(encoding="utf-8").replace("files: []", "files:\n" + "".join(f"  - '{name}'\n" for name in names)
                                                                     + "body: x").replace("# Title 1", "# Title 1\n[a](//server/share/z)"))
    looked = []
    real = os.path.lexists
    monkeypatch.setattr(os.path, "lexists", lambda name: looked.append(str(name)) or real(name))
    [link, files] = sorted(check.run(kit / "brain"), key=len)
    assert "dead link: //server/share/z" in link
    assert files.endswith(", ".join(names))
    assert looked
    assert not [name for name in looked if "server" in name or "outside" in name or "Windows" in name or "passwd" in name]


def test_the_command_reports_and_stores(kit, capsys, monkeypatch):
    save(kit, 1, files=["src/gone.py"])
    save(kit, 2, scope="general", body="[[Nowhere]]")
    monkeypatch.chdir(kit / "src")
    assert cli.main(["brain", "check"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines == [
        "brain/lessons/L-20261224-0001-title-1.md: files that no longer exist: src/gone.py",
        "brain/lessons/L-20261224-0002-title-2.md: dead link: Nowhere",
        "general: brain/lessons/L-20261224-0002-title-2.md: dead link: Nowhere",
    ]
    assert cli.main(["brain", "check", "--quiet"]) == 0
    assert capsys.readouterr().out == ""
