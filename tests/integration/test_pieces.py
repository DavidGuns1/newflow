"""Changes in files of a foreign project, and the way back to the same bytes."""

import json
import os
import re
import shutil
import stat
from dataclasses import replace

import pytest

from newflow import paths, textio
from newflow.errors import NewflowError
from newflow.ides import Piece, claude, cursor
from newflow.install import pieces

SETTINGS = claude.ADAPTER.pieces()[0]
CURSOR = cursor.ADAPTER.pieces()[0]
BLOCK = Piece("AGENTS.md", "block", "Ask first.\nThen work.", "<!-- newflow:start -->", "<!-- newflow:end -->")
PLUGIN = Piece(".opencode/plugins/newflow.js", "own", "export default 1\n")
OWN_HOOK = {"matcher": "Bash", "hooks": [{"type": "command", "command": "мой-хук"}]}
OWNERS = {"permissions": {"allow": ["Bash(npm test)"], "deny": []}, "hooks": {"PostToolUse": [OWN_HOOK]}, "model": "opus"}


@pytest.fixture
def root(sandbox, tmp_path):
    folder = tmp_path / "Мой проект"
    folder.mkdir()
    return folder


def put(root, name, content):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode())
    return path


def everything(root):
    return {path.relative_to(root).as_posix(): path.read_bytes() if path.is_file() else None for path in root.rglob("*")}


def copies(root):
    return [path for path in (paths.project_state(root) / "backups").rglob("*") if path.is_file() and path.name != "installed.json"]


STYLES = {
    "two spaces": json.dumps(OWNERS, indent=2, ensure_ascii=False) + "\n",
    "four spaces, no final newline": json.dumps(OWNERS, indent=4, ensure_ascii=False),
    "tabs and CRLF": (json.dumps(OWNERS, indent="\t", ensure_ascii=False) + "\n").replace("\n", "\r\n"),
    "byte order mark": "\ufeff" + json.dumps(OWNERS, indent=2, ensure_ascii=False) + "\r\n",
    "one line": json.dumps(OWNERS, ensure_ascii=False, separators=(",", ":")),
    "short lists on one line": '{\n  "permissions": {"allow": ["Bash(npm test)"], "deny": []},\n  "model": "opus"\n}\n\n',
    "half an emoji": '{\n  "model": "\\ud83d"\n}\n',
    "nothing in it": "{}",
    "empty file": "",
}


@pytest.mark.parametrize("text", STYLES.values(), ids=STYLES)
def test_settings_of_the_owner_stay_and_come_back_byte_for_byte(root, text):
    path = put(root, SETTINGS.path, text)
    before = everything(root)
    owners = json.loads(text.removeprefix("\ufeff") or "{}")
    assert not pieces.present(root, SETTINGS)
    assert pieces.apply(root, SETTINGS)
    assert pieces.present(root, SETTINGS)
    written = path.read_bytes().decode()
    data = json.loads(written.removeprefix("\ufeff"))
    for event in ("SessionStart", "PostToolUse", "PostToolUseFailure", "Stop"):
        assert data["hooks"][event][-1:] == SETTINGS.body["hooks"][event]
    assert data["hooks"]["PostToolUse"][:-1] == owners.get("hooks", {}).get("PostToolUse", [])
    assert data["permissions"]["allow"][:1] == owners.get("permissions", {}).get("allow", ["Bash(newflow find *)"])
    assert data.get("model") == owners.get("model")
    assert written.startswith("\ufeff") == text.startswith("\ufeff")
    assert ("\r\n" in written, "\n" in written.replace("\r\n", "")) == ("\r\n" in text, "\r\n" not in text)
    assert not text or len(written) - len(written.rstrip()) == len(text) - len(text.rstrip())
    if "\n\t" in text:
        assert '\r\n\t"permissions"' in written
    assert pieces.remove(root, SETTINGS)
    assert everything(root) == before


def test_a_second_time_nothing_happens(root):
    put(root, SETTINGS.path, STYLES["two spaces"])
    for piece in (SETTINGS, CURSOR, BLOCK, PLUGIN):
        assert pieces.apply(root, piece)
    there, kept = everything(root), copies(root)
    assert not any(pieces.apply(root, piece) for piece in (SETTINGS, CURSOR, BLOCK, PLUGIN))
    assert (everything(root), copies(root)) == (there, kept)
    assert [path.read_bytes().decode() for path in kept] == [STYLES["two spaces"]]


def test_after_an_edit_only_our_part_goes(root):
    """Also: an entry the owner had before us is not ours, though it is equal to one of ours."""
    shared = SETTINGS.body["permissions"]["allow"][0]
    path = put(root, SETTINGS.path, json.dumps({"permissions": {"allow": [shared]}}, indent=2) + "\n")
    pieces.apply(root, SETTINGS)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["hooks"]["Stop"].append(OWN_HOOK)
    data["model"] = "opus"
    put(root, SETTINGS.path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    assert pieces.remove(root, SETTINGS)
    left = {"permissions": {"allow": [shared]}, "hooks": {"Stop": [OWN_HOOK]}, "model": "opus"}
    assert path.read_text(encoding="utf-8") == json.dumps(left, indent=2, ensure_ascii=False) + "\n"


def test_an_edit_between_two_installs_is_not_lost(root):
    """The copy from before the first install must not come back over what the owner has written since."""
    path = put(root, "AGENTS.md", "# Rules\r\n")
    pieces.apply(root, BLOCK)
    path.write_bytes(path.read_bytes() + "Правило владельца\r\n".encode())
    assert pieces.apply(root, Piece(BLOCK.path, "block", "A new text.", BLOCK.start, BLOCK.end))
    assert pieces.remove(root, BLOCK)
    assert path.read_bytes().decode() == "# Rules\r\nПравило владельца\r\n"


@pytest.mark.parametrize("text", ["# Правила\r\n\r\nТекст\r\n", "без конца строки", "\n\n", "\ufeff# mark\r\n"])
def test_a_block_goes_without_a_trace(root, text):
    path = put(root, "AGENTS.md", text)
    assert pieces.apply(root, BLOCK)
    assert "Then work." in path.read_text(encoding="utf-8")
    assert pieces.remove(root, BLOCK)
    assert path.read_bytes() == text.encode()


def test_single_values_are_set_only_when_absent(root):
    path = put(root, CURSOR.path, '{"version": 7}')
    pieces.apply(root, CURSOR)
    assert json.loads(path.read_text(encoding="utf-8"))["version"] == 7
    assert pieces.present(root, CURSOR)


def test_our_files_and_folders_disappear_and_foreign_ones_stay(root):
    (root / ".codex").mkdir()  # empty, and the owner has made it
    put(root, ".opencode/plugins/чужой.js", "x")
    before = everything(root)
    ours = [PLUGIN, CURSOR, Piece(".codex/hooks.json", "json", {"a": [1]}), Piece(".codex/rules/newflow.rules", "own", "rule\n")]
    for piece in ours:
        pieces.apply(root, piece)
    for piece in ours:  # in the order of the installation, the harder one: the folder above empties last
        assert pieces.remove(root, piece)
    assert everything(root) == before
    assert not (paths.project_state(root) / "backups" / "installed.json").exists()


def test_a_foreign_file_with_the_name_of_ours_comes_back(root):
    path = put(root, PLUGIN.path, "// мой плагин\r\n")
    assert not pieces.present(root, PLUGIN)
    pieces.apply(root, PLUGIN)
    assert path.read_bytes() == PLUGIN.body.encode()
    pieces.remove(root, PLUGIN)
    assert path.read_bytes().decode() == "// мой плагин\r\n"


def test_work_in_our_own_file_is_kept_in_the_copies(root):
    pieces.apply(root, PLUGIN)
    put(root, PLUGIN.path, "// changed by the owner\n")
    assert pieces.remove(root, PLUGIN)
    assert everything(root) == {}
    assert [path.read_bytes() for path in copies(root)] == [b"// changed by the owner\n"]


def newer(piece):
    """As the next version of the kit writes it."""
    if piece.how != "json":
        return replace(piece, body=f"{piece.body}\nnewer\n")
    return replace(piece, body=json.loads(json.dumps(piece.body).replace('"timeout": 30', '"timeout": 99')))


def renew(root, piece):
    return pieces.apply(root, newer(piece), renew=True)


@pytest.mark.parametrize("remembered", [True, False])
@pytest.mark.parametrize("action", [renew, pieces.remove])
@pytest.mark.parametrize(("piece", "ours", "theirs"), [
    (BLOCK, "Then work.", "Then work.\nНе трогай цены."), (PLUGIN, "default 1", "default 2"),
    (SETTINGS, r'"timeout": \d+', '"timeout": 600')], ids=["block", "own", "json"])
def test_work_in_our_part_goes_into_the_copies_before_it_is_lost(root, piece, ours, theirs, action, remembered):
    pieces.apply(root, piece)
    text = re.sub(ours, theirs, (root / piece.path).read_text(encoding="utf-8"), count=1)
    path = put(root, piece.path, text)
    if not remembered:
        shutil.rmtree(paths.state())
    change = action(root, piece)
    assert change and change.copy.read_bytes().decode() == text
    assert not path.exists() or theirs not in path.read_text(encoding="utf-8")
    assert copies(root) == [change.copy]


@pytest.mark.parametrize("piece", [BLOCK, PLUGIN, SETTINGS], ids=lambda piece: piece.how)
def test_what_only_the_kit_has_written_gets_no_copy(root, piece):
    """An older version is no work of the owner. Neither are the line endings of git, nor what stands beside our part."""
    pieces.apply(root, piece)
    text = (root / piece.path).read_text(encoding="utf-8")
    if piece.how == "block":
        text = f"# Моё\n{text}Правило владельца\n"
    if piece.how == "json":
        text = json.dumps({**json.loads(text), "model": "opus"}, indent=2) + "\n"
    put(root, piece.path, text.replace("\n", "\r\n"))
    assert renew(root, piece)
    assert pieces.remove(root, newer(piece))
    assert copies(root) == []


def test_our_part_was_taken_out_by_hand(root):
    """Nothing is lost when it comes back."""
    pieces.apply(root, BLOCK)
    put(root, BLOCK.path, "# Моё\n")
    assert pieces.apply(root, BLOCK, renew=True)
    assert copies(root) == []


def test_git_may_change_the_line_endings_of_our_file(root):
    put(root, PLUGIN.path, PLUGIN.body.replace("\n", "\r\n"))
    assert pieces.present(root, PLUGIN)
    assert not pieces.apply(root, PLUGIN)


def test_on_another_computer_the_file_itself_is_enough(root):
    """A clone has no state folder, and somebody may delete it."""
    put(root, SETTINGS.path, STYLES["four spaces, no final newline"])
    put(root, "AGENTS.md", "# Rules\r\n")
    for piece in (SETTINGS, CURSOR, BLOCK, PLUGIN):
        pieces.apply(root, piece)
    shutil.rmtree(paths.state())
    assert all(pieces.present(root, piece) for piece in (SETTINGS, CURSOR, BLOCK, PLUGIN))
    assert all(pieces.remove(root, piece) for piece in (SETTINGS, CURSOR, BLOCK, PLUGIN))
    settings = STYLES["four spaces, no final newline"].encode()
    assert everything(root) == {".claude": None, SETTINGS.path: settings, "AGENTS.md": b"# Rules\r\n"}


def test_nothing_of_ours_means_nothing_happens(root):
    put(root, "AGENTS.md", "")
    put(root, SETTINGS.path, "{}")
    put(root, CURSOR.path, '{"version": 1, "hooks": {}}')
    before = everything(root)
    assert not any(pieces.remove(root, piece) for piece in (SETTINGS, CURSOR, BLOCK, PLUGIN))
    assert everything(root) == before


@pytest.mark.parametrize("text", ['{"hooks": ', "[1]", '{"hooks": []}', '{"hooks": {"Stop": "x"}}', "[" * 100_000, '{\n// c\n"a": 1}'])
def test_settings_we_cannot_add_to_are_refused_and_stay(root, text):
    put(root, SETTINGS.path, text)
    before = everything(root)
    for action in (pieces.apply, pieces.present):
        with pytest.raises(NewflowError, match=r"\.claude/settings\.json"):
            action(root, SETTINGS)
    assert everything(root) == before
    assert not paths.project_state(root).exists()


@pytest.mark.parametrize("moment", ["before", "after"])
def test_a_killed_install_does_not_forget_the_file_from_before(root, monkeypatch, moment):
    path = put(root, SETTINGS.path, STYLES["one line"])
    write = textio.write_text

    def killed(target, text):
        if target == path:
            if moment == "after":
                write(target, text)
            raise KeyboardInterrupt
        return write(target, text)

    monkeypatch.setattr(textio, "write_text", killed)
    with pytest.raises(KeyboardInterrupt):
        pieces.apply(root, SETTINGS)
    monkeypatch.setattr(textio, "write_text", write)
    assert bool(pieces.apply(root, SETTINGS)) == (moment == "before")
    assert pieces.remove(root, SETTINGS)
    assert path.read_bytes().decode() == STYLES["one line"]


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such modes, the folder of the user is closed to others there")
@pytest.mark.parametrize("first", [CURSOR, None], ids=["the record makes the folder", "the copy makes the folder"])
def test_other_users_cannot_read_the_copies_and_the_mode_comes_back(root, first):
    """Settings may hold keys. Git writes a file anew at a checkout and forgets that only the owner could read it."""
    path = put(root, SETTINGS.path, STYLES["two spaces"])
    path.chmod(0o600)
    if first:
        pieces.apply(root, first)
    pieces.apply(root, SETTINGS)
    assert stat.S_IMODE((paths.project_state(root) / "backups").stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    path.chmod(0o644)
    pieces.apply(root, Piece(SETTINGS.path, "json", {"added": "by a newer version"}))
    assert pieces.written(root) == {SETTINGS.path, *([CURSOR.path] if first else [])}
    pieces.remove(root, SETTINGS)
    assert path.read_bytes().decode() == STYLES["two spaces"]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_an_entry_of_another_version_of_the_kit_is_replaced(root):
    """Both would run. A group in which the owner has put a hook of their own stays."""
    older, shared = ({"hooks": [{"type": "command", "command": command} for command in commands], "matcher": "X"}
                     for commands in (["newflow hook claude"], ["newflow hook claude", "звук"]))
    ours = Piece(SETTINGS.path, "json", {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "newflow hook claude"}]}]}})
    path = put(root, SETTINGS.path, json.dumps({"hooks": {"Stop": [older, shared]}}))
    assert pieces.found(root, ours)
    assert pieces.apply(root, ours, renew=True)
    assert json.loads(path.read_text(encoding="utf-8")) == {"hooks": {"Stop": [shared, *ours.body["hooks"]["Stop"]]}}
    assert pieces.remove(root, ours)
    assert json.loads(path.read_text(encoding="utf-8")) == {"hooks": {"Stop": [shared]}}
    assert not pieces.found(root, ours)


def test_a_renewed_file_does_not_come_back_in_its_old_version(root):
    """On a second computer nobody remembers what the owner had, and an older file of the kit is not it."""
    put(root, PLUGIN.path, "older")
    pieces.apply(root, PLUGIN, renew=True)
    pieces.remove(root, PLUGIN)
    assert not (root / PLUGIN.path).exists()


def link(place, target):
    """A junction on Windows: everybody may create one there, a symlink needs a right."""
    place.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(place))
    else:
        place.symlink_to(target, target_is_directory=True)


@pytest.mark.parametrize("dangling", [False, True])
@pytest.mark.parametrize("name", [".claude", ".claude/settings.json"])
def test_a_link_out_of_the_project_is_refused(root, tmp_path, name, dangling):
    outside = tmp_path / "чужая папка"
    outside.mkdir()
    link(root / name, outside)
    if dangling:
        outside.rmdir()
    for action in (pieces.apply, pieces.remove, pieces.present):
        with pytest.raises(NewflowError, match="is a link"):
            action(root, SETTINGS)
    assert dangling or list(outside.iterdir()) == []


def test_a_file_in_place_of_a_folder_is_named(root):
    put(root, ".claude", "x")
    (root / "AGENTS.md").mkdir()
    for piece in (SETTINGS, BLOCK):
        with pytest.raises(NewflowError, match="needs a"):
            pieces.apply(root, piece)
