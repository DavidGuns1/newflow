"""Files on a real disk: whole or untouched, also when another program reads them or the run is broken off."""

import itertools
import json
import os
import re
import stat
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from newflow import paths, textio
from newflow.errors import NewflowError

posix_only = pytest.mark.skipif(os.name == "nt", reason="rights of POSIX")
windows_only = pytest.mark.skipif(os.name != "nt", reason="only Windows refuses to replace an open file")


def start(code: str, *args: str) -> "subprocess.Popen[bytes]":
    return subprocess.Popen([sys.executable, "-c", code, *args])


@pytest.fixture
def file(tmp_path: Path) -> Path:
    return tmp_path / "Мой проект" / "новая папка" / "заметка один.md"


def test_text_arrives_byte_by_byte_in_a_new_folder(file):
    assert textio.write_text(file, "Привет\r\nмир\n✓") is True
    assert file.read_bytes() == "Привет\r\nмир\n✓".encode()


def test_the_same_text_is_not_written_again(file):
    textio.write_text(file, "one\n")
    os.utime(file, ns=(1, 1))
    assert textio.write_text(file, "one\n") is False
    assert file.stat().st_mtime_ns < 10**9
    assert textio.write_text(file, "one\r\n") is True
    assert file.read_bytes() == b"one\r\n"


def test_a_failed_write_leaves_the_old_file_and_no_rubbish(file, monkeypatch):
    textio.write_text(file, "old")

    def full(fd: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises(NewflowError, match="заметка один.*No space left"):
        textio.write_text(file, "new")
    assert file.read_text(encoding="utf-8") == "old"
    assert [entry.name for entry in file.parent.iterdir()] == [file.name]


def test_a_draft_that_cannot_be_removed_does_not_hide_the_reason(file, monkeypatch):
    """An antivirus opens every new file, and Windows does not remove an open one."""
    held = []

    def full(fd: int) -> None:
        held.extend(draft.open("rb") for draft in file.parent.glob("*.newflow-tmp"))
        assert [draft.read() for draft in held] == [b"new"]  # all of it has left Python, or fsync is of no use
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises(NewflowError, match="No space left"):
        textio.write_text(file, "new")
    held[0].close()


def test_a_file_where_a_folder_should_be_is_no_crash(file):
    textio.write_text(file, "old")
    with pytest.raises(NewflowError, match="cannot write.*below a file"):
        textio.write_text(file / "below a file", "new")
    assert file.read_text(encoding="utf-8") == "old"


def test_text_that_is_no_utf8_is_refused_before_the_file_is_touched(file):
    textio.write_text(file, "old")
    with pytest.raises(UnicodeEncodeError):
        textio.write_text(file, "half an emoji \ud83d")
    assert file.read_text(encoding="utf-8") == "old"


def busy_computer(monkeypatch: pytest.MonkeyPatch) -> None:
    """Between two looks at the clock a minute passes: the others had the processor."""
    monkeypatch.setattr(time, "monotonic", itertools.count(step=60).__next__)


@windows_only
def test_a_file_that_stays_open_elsewhere_is_named_in_the_error(file, monkeypatch):
    textio.write_text(file, "old")
    monkeypatch.setattr(time, "sleep", lambda _: None)
    with file.open(encoding="utf-8") as held:
        with pytest.raises(NewflowError, match="заметка один") as caught:
            textio.write_text(file, "new")
        assert held.read() == "old"
    assert "open" in caught.value.hint
    assert [entry.name for entry in file.parent.iterdir()] == [file.name]


def test_a_file_that_is_open_for_a_moment_is_waited_for(file):
    textio.write_text(file, "old")
    opened = threading.Event()

    def read_slowly() -> None:
        with file.open(encoding="utf-8"):
            opened.set()
            time.sleep(0.3)

    reader = threading.Thread(target=read_slowly)
    reader.start()
    opened.wait()
    assert textio.write_text(file, "new") is True
    reader.join()
    assert file.read_text(encoding="utf-8") == "new"


@windows_only
def test_on_a_busy_computer_that_moment_lasts_for_minutes(file, monkeypatch):
    textio.write_text(file, "old")
    busy_computer(monkeypatch)
    held, naps = file.open(encoding="utf-8"), itertools.count(1)
    monkeypatch.setattr(time, "sleep", lambda _: held.close() if next(naps) == 6 else None)
    assert textio.write_text(file, "new") is True
    assert file.read_text(encoding="utf-8") == "new"


def test_a_folder_in_place_of_the_file_is_no_reason_to_wait(tmp_path, monkeypatch):
    """Windows calls it "permission denied", like a file that is busy for a moment."""
    monkeypatch.setattr(time, "sleep", lambda _: pytest.fail("waited for a folder"))
    with pytest.raises(IsADirectoryError):
        textio.read_text(tmp_path)
    with pytest.raises(NewflowError, match="cannot write"):
        textio.write_text(tmp_path, "x")


WRITER = """
import pathlib, sys
from newflow import textio
for number in range(20):
    textio.write_text(pathlib.Path(sys.argv[1]), sys.argv[2] * (50_000 + number))
"""


def test_parallel_writers_and_a_reader_never_meet_half_a_file(file):
    textio.write_text(file, "start")
    writers = [start(WRITER, str(file), letter) for letter in "aбв"]
    running = True
    while running:
        running = any(writer.poll() is None for writer in writers)  # the last look comes after the last writer
        text = textio.read_text(file)
        assert text == "start" or (len(set(text)) == 1 and len(text) >= 50_000)
    assert [writer.returncode for writer in writers] == [0, 0, 0]
    assert text != "start"
    assert [entry.name for entry in file.parent.iterdir()] == [file.name]


def test_read_text_is_the_counterpart_of_write_text(file):
    assert textio.read_text(file) is None
    assert textio.read_text(file / "below a file") is None
    text = "\ufeffone\r\ntwo\rthree\n"
    textio.write_text(file, text)
    assert textio.read_text(file) == text
    assert textio.read_text(file / "below a file") is None


def test_a_file_in_another_encoding_is_named(file):
    file.parent.mkdir(parents=True)
    file.write_bytes("Привет".encode("cp1251"))
    with pytest.raises(NewflowError, match="заметка один.*UTF-8"):
        textio.read_text(file)


def test_a_symlink_stays_a_symlink(tmp_path):
    """`CLAUDE.md` is often a symlink to `AGENTS.md`."""
    link, target = tmp_path / "CLAUDE.md", tmp_path / "docs" / "AGENTS.md"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("this account may not create symlinks")
    textio.write_text(link, "through the link")
    assert link.is_symlink()
    assert target.read_text(encoding="utf-8") == "through the link"


@posix_only
def test_rights_of_a_file_survive_and_a_new_file_gets_the_usual_ones(tmp_path):
    hook, plain = tmp_path / "pre-push", tmp_path / "plain"
    hook.write_text("#!/bin/sh\n", encoding="utf-8")
    hook.chmod(0o751)
    textio.write_text(hook, "#!/bin/sh\nexit 0\n")
    assert stat.S_IMODE(hook.stat().st_mode) == 0o751
    (tmp_path / "usual").touch()
    textio.write_text(plain, "x")
    assert plain.stat().st_mode == (tmp_path / "usual").stat().st_mode


def rights_on_the_way(folder: Path, action) -> "list[tuple[int, int]]":
    """Size and rights of the unfinished file, looked up before every line of the code."""
    seen: list[tuple[int, int]] = []

    def look(*_: object) -> object:
        states = [draft.stat() for draft in folder.glob("*.newflow-tmp")]
        seen.extend((state.st_size, stat.S_IMODE(state.st_mode)) for state in states)
        return look

    before = sys.gettrace()
    sys.settrace(look)
    try:
        action()
    finally:
        sys.settrace(before)
    return seen


@posix_only
@pytest.mark.parametrize("rights", [0o600, 0o640, 0o444])
def test_a_secret_is_at_no_moment_open_to_more_people(tmp_path, rights):
    """Whoever opens the new file while it is still open to all goes on reading after its rights are narrowed."""
    secret = tmp_path / ".env"
    secret.write_text("KEY=1\n", encoding="utf-8")
    secret.chmod(rights)
    seen = rights_on_the_way(tmp_path, lambda: textio.write_text(secret, "KEY=2\n"))
    assert seen
    assert {oct(mode) for _, mode in seen if mode & ~rights} == set()
    assert stat.S_IMODE(secret.stat().st_mode) == rights


@posix_only
@pytest.mark.parametrize("mask", [0o022, 0o002, 0o077, 0o000])
def test_a_new_file_is_private_until_it_is_complete(tmp_path, mask):
    before = os.umask(mask)
    try:
        (tmp_path / "usual").touch()
        seen = rights_on_the_way(tmp_path, lambda: textio.write_text(tmp_path / "new", "text"))
    finally:
        os.umask(before)
    assert next(oct(mode) for size, mode in seen if size) == oct(0o600)
    assert (tmp_path / "new").stat().st_mode == (tmp_path / "usual").stat().st_mode


@pytest.mark.skipif(sys.platform != "linux", reason="access lists of Linux")
def test_a_folder_with_its_own_rule_for_new_files_is_obeyed(tmp_path):
    """The umask knows nothing of the rule "nobody but the group": taking it for the usual rights would open the file to all."""
    nobody, rules = 0xFFFFFFFF, ((0x01, 7), (0x04, 7), (0x20, 0))  # owner, group, others
    try:
        os.setxattr(tmp_path, "system.posix_acl_default",
                    struct.pack("<I", 2) + b"".join(struct.pack("<HHI", who, may, nobody) for who, may in rules))
    except OSError:
        pytest.skip("this disk has no access lists")
    textio.write_text(tmp_path / "new", "text")
    assert stat.S_IMODE((tmp_path / "new").stat().st_mode) == 0o660


@windows_only
def test_a_read_only_file_is_no_reason_to_wait(file, monkeypatch):
    file.parent.mkdir(parents=True)
    file.write_text("old", encoding="utf-8")
    file.chmod(0o444)
    monkeypatch.setattr(time, "sleep", lambda seconds: pytest.fail("waits for a file that nobody will release"))
    with pytest.raises(NewflowError, match="read-only"):
        textio.write_text(file, "new")
    assert [entry.name for entry in file.parent.iterdir()] == [file.name]
    assert textio.write_text(file, "old") is False


def test_a_very_long_name_fits(tmp_path):
    """255 bytes are the limit on Linux, a Russian letter takes two."""
    assert textio.write_text(tmp_path / ("я" * 120 + ".md"), "x") is True


def test_json_is_readable_and_reads_back_the_same(file):
    data = {"имя": "Мой проект", "half an emoji": "\ud83d", "list": [1, None, {"a": "✓"}]}
    assert textio.write_json(file, data) is True
    assert json.loads(file.read_bytes()) == data
    assert '"имя": "Мой проект"' in file.read_text(encoding="utf-8")
    assert file.read_bytes().endswith(b"}\n")
    assert textio.write_json(file, data) is False


@pytest.fixture
def log(sandbox: Path) -> Path:
    return paths.state() / "errors.log"


def records(log: Path) -> list[str]:
    """What `doctor` may rely on: a record starts at a line without indent."""
    return re.split(r"\n(?=\S)", log.read_text(encoding="utf-8").rstrip("\n"))


def test_every_error_is_one_record_with_time_place_and_message(log, capsys):
    textio.append_error("hook claude", "нет поля\nсовсем")
    try:
        try:
            json.loads("{")
        except ValueError as error:
            raise NewflowError("broken payload", "send JSON") from error
    except NewflowError as error:
        textio.append_error("hook cursor", error)
    textio.append_error("start", KeyError("never raised"))
    textio.append_error("find", NewflowError("nothing found"))
    first, second, third, fourth = records(log)
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d hook claude: нет поля\n\s+совсем", first)
    head, *details = second.splitlines()
    assert head.endswith(" hook cursor: NewflowError: broken payload")
    assert details[0].strip() == "hint: send JSON"
    assert "JSONDecodeError" in second
    assert any("test_textio_files.py" in line for line in details)
    assert third.endswith("start: KeyError: 'never raised'")
    assert fourth.endswith("find: NewflowError: nothing found")
    assert capsys.readouterr() == ("", "")


def test_no_secret_reaches_the_log(log):
    textio.append_error("push", "fatal: https://me:hunter2@example.com refused")
    assert "refused" in records(log)[0]
    assert "hunter2" not in log.read_text(encoding="utf-8")


def test_the_log_drops_its_oldest_half(log):
    log.parent.mkdir(parents=True)
    old = "".join(f"2026-01-01 00:00:00 hook: number {number}\n    detail\n" for number in range(25_000))
    log.write_text(old, encoding="utf-8", newline="\n")
    assert log.stat().st_size > 1_000_000
    textio.append_error("hook", "the newest")
    assert 300_000 < log.stat().st_size < 700_000
    kept = records(log)
    assert all(re.match(r"\d{4}-\d\d-\d\d ", record) for record in kept)
    assert "number 24999" in kept[-2]
    assert kept[-1].endswith("the newest")


def test_a_record_that_comes_while_another_one_trims_the_log_is_kept(log, monkeypatch):
    """However long that takes: a record must not be lost because the computer is slow."""
    log.parent.mkdir(parents=True)
    log.write_text("2026-01-01 00:00:00 hook: old\n" * 40_000, encoding="utf-8")
    trimming, go_on, split = threading.Event(), threading.Event(), re.split

    def split_slowly(*args):
        if not trimming.is_set():
            trimming.set()
            go_on.wait(60)
        return split(*args)

    monkeypatch.setattr(re, "split", split_slowly)
    first, second = (threading.Thread(target=textio.append_error, args=("hook", f"the {name}")) for name in ("first", "second"))
    first.start()
    trimming.wait()
    busy_computer(monkeypatch)
    second.start()
    second.join(0.3)  # who gives up does it now
    go_on.set()
    first.join()
    second.join()
    assert [record.split(": ")[1] for record in records(log)[-3:]] == ["old", "the first", "the second"]


def test_one_huge_error_does_not_fill_the_log(log):
    for _ in range(3):
        textio.append_error("hook", "x" * 5_000_000)
    assert len(records(log)) == 3
    assert log.stat().st_size < 1_000_000


def test_a_log_that_cannot_be_written_breaks_nothing(log, capsys):
    paths.home().mkdir(parents=True, exist_ok=True)
    paths.state().write_text("a file where the folder should be", encoding="utf-8")
    textio.append_error("hook claude", "the real trouble \ud83d")
    assert "the real trouble" in capsys.readouterr().err


FAILING_HOOK = """
import sys
from newflow import textio
for number in range(25):
    textio.append_error(sys.argv[1], f"error {number} " + "x" * 200)
"""


def test_errors_of_parallel_hooks_are_all_kept(log):
    hooks = [start(FAILING_HOOK, f"hook-{number}") for number in range(4)]
    assert [hook.wait() for hook in hooks] == [0, 0, 0, 0]
    kept = records(log)
    assert len(kept) == 100
    assert all(re.fullmatch(r"\S+ \S+ hook-\d: error \d+ x{200}", record) for record in kept)
