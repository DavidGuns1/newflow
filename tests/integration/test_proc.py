"""Real programs run here: exit codes, output, time limits, arguments through cmd.exe, detached processes."""

import json
import os
import shutil
import subprocess
import sys
import textwrap
import time
from collections.abc import Callable, Iterator
from itertools import count
from pathlib import Path
from types import SimpleNamespace

import pytest

from newflow import proc
from newflow.errors import NewflowError

WINDOWS = os.name == "nt"
windows_only = pytest.mark.skipif(not WINDOWS, reason="cmd.exe and jobs exist on Windows only")
SLEEP = "import time; time.sleep(60)"
# python.exe of .venv on Windows is a small program that starts the real one, with a console and in a job of its own
REAL_PYTHON, SOURCE = getattr(sys, "_base_executable", sys.executable), str(Path(proc.__file__).parents[1])


def python(code: str, *args: object) -> list[str]:
    return [sys.executable, "-c", textwrap.dedent(code), *map(str, args)]


def until(check: Callable[[], object], seconds: float = 30) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


def gone(pid: int) -> bool:
    return until(lambda: not proc.alive(pid))


# --- run: output, input, environment ---------------------------------------------------------------------------------


def test_exit_code_and_both_streams_in_their_order(tmp_path):
    result = proc.run(python("""
        import sys
        print("one", flush=True)
        print("two", file=sys.stderr, flush=True)
        print("three", flush=True)
        sys.exit(7)
    """), tmp_path)
    assert (result.code, result.out, result.timed_out) == (7, "one\ntwo\nthree\n", False)
    assert result.seconds > 0


def test_output_is_utf8_with_replacement_and_plain_line_ends(tmp_path):
    result = proc.run(python(r"""
        import sys
        sys.stdout.buffer.write("привет\r\nbar 1%\rbar 2%\n".encode() + b"\xff!\n")
    """), tmp_path)
    assert result.out == "привет\nbar 1%\rbar 2%\n\ufffd!\n"


def test_five_megabytes_of_output(tmp_path):
    result = proc.run(python("""
        import sys
        sys.stdout.write("0123456789" * 500_000)
        sys.stdout.flush()
        sys.stderr.write("end")
    """), tmp_path, timeout=60)
    assert (result.code, len(result.out), result.out[-5:]) == (0, 5_000_003, "89end")


def test_a_large_input_arrives_and_may_be_ignored(tmp_path):
    text = "строка\n" * 100_000
    counted = proc.run(python("import sys; print(sys.stdin.buffer.read().decode() == 'строка\\n' * 100_000)"), tmp_path, input=text)
    assert counted.out == "True\n"
    assert proc.run(python("pass"), tmp_path, input=text, timeout=60).code == 0


def test_the_program_does_not_read_the_input_of_its_caller(tmp_path):
    caller = python("""
        import sys
        from pathlib import Path
        from newflow import proc
        code = "import sys; print(repr(sys.stdin.read()))"
        print(proc.run([sys.executable, "-c", code], Path(sys.argv[1]), timeout=20).out)
    """, tmp_path)
    done = subprocess.run(caller, input=b"what the IDE sent to the hook", capture_output=True, timeout=60, check=True)
    assert done.stdout.split() == [b"''"]


def test_git_variables_of_a_hook_stay_behind(tmp_path, monkeypatch):
    names = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
             "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_LITERAL_PATHSPECS", "GIT_CONFIG_PARAMETERS")
    for name in names:
        monkeypatch.setenv(name, "from the hook")
    monkeypatch.setenv("NEWFLOW_TEST_KEPT", "yes")
    result = proc.run(python("import json, os; print(json.dumps(dict(os.environ)))"), tmp_path,
                      env={"GIT_INDEX_FILE": "asked for", "NEWFLOW_TEST_ADDED": "да"})
    seen = json.loads(result.out)
    assert {name: seen[name] for name in names if name in seen} == {"GIT_INDEX_FILE": "asked for"}
    assert (seen["NEWFLOW_TEST_KEPT"], seen["NEWFLOW_TEST_ADDED"]) == ("yes", "да")
    assert "GIT_CONFIG_GLOBAL" in seen  # settings of the user are not the state of a hook


@windows_only
def test_windows_does_not_care_about_the_case_of_a_variable(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWFLOW_TEST_CASE", "old")
    result = proc.run(python("import os; print(os.environ['NEWFLOW_TEST_CASE'])"), tmp_path, env={"newflow_Test_Case": "new"})
    assert result.out == "new\n"


# --- run: finding and starting the program ---------------------------------------------------------------------------


def test_a_missing_program_is_a_result_with_code_127(tmp_path):
    result = proc.run(["newflow-no-such-program", "x"], tmp_path)
    assert (result.code, result.timed_out) == (127, False)
    assert "newflow-no-such-program" in result.out


def test_a_missing_folder_is_named(tmp_path):
    result = proc.run(python("pass"), tmp_path / "нет такой")
    assert result.code == 126
    assert "нет такой" in result.out


def test_a_relative_program_belongs_to_the_folder_it_runs_in(tmp_path, monkeypatch):
    tool = tmp_path / "app" / "bin" / ("tool.cmd" if WINDOWS else "tool")
    tool.parent.mkdir(parents=True)
    tool.write_text("@echo it works\n" if WINDOWS else "#!/bin/sh\necho it works\n")
    tool.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    for folder in (tmp_path / "app", Path("app")):
        assert proc.run(["bin/tool"], folder).out == "it works\n"
        assert proc.run(["./bin/tool"], folder).out == "it works\n"


def test_a_text_goes_through_the_shell(tmp_path):
    assert proc.run("echo one&& echo two", tmp_path).out.split() == ["one", "two"]
    quoted = proc.run(f'"{sys.executable}" -c "import sys; print(sys.argv[1:]); sys.exit(3)" "a b" c', tmp_path)
    assert (quoted.code, quoted.out) == (3, "['a b', 'c']\n")


@pytest.fixture
def show(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """A program as npm installs it: a .cmd file on PATH that hands its arguments on with %*. It prints them as JSON."""
    folder = tmp_path / "папка (x86) 100%PATH%"
    folder.mkdir()
    (folder / "show.py").write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\n", encoding="utf-8")
    (folder / "newflow-show.cmd").write_text(
        f'@ECHO off\nGOTO start\n:find_dp0\nSET dp0=%~dp0\nEXIT /b\n:start\nSETLOCAL\nCALL :find_dp0\n'
        f'SET "_prog={sys.executable}"\nendLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%"  "%dp0%\\show.py" %*\n',
        encoding="ascii", newline="\r\n")
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    return "newflow-show"


ARGUMENTS = [
    "plain", "two words", "", "a&b", "a & echo INJECTED", '"quoted"', 'a"b & echo INJECTED', '" & echo INJECTED & "', "%PATH%", "100%",
    "%%", "%cd:~,%", "^caret^", "<in >out |pipe", "(x)", "!PATH!", "Привет, мир №5 – тире", "C:\\path\\", "C:\\with space\\", 'end\\"',
    'a\\\\"b\\\\ c\\\\', "\\\\server\\x", "a,b;c=d", "--opt=value", "*.py", "'single' `tick`", "tab\there", "app/[id]/page.tsx",
]


@windows_only
def test_arguments_reach_a_cmd_program_unchanged(show, tmp_path):
    together = proc.run([show, *ARGUMENTS], tmp_path)
    assert (together.code, json.loads(together.out)) == (0, ARGUMENTS)
    for argument in ('"', "%", "\\", "&", 'a"', '"a', "%PATH", "^", "x\\\\"):
        assert json.loads(proc.run([show, argument], tmp_path).out) == [argument]


@windows_only
@pytest.mark.parametrize("argument", ["first\nsecond & echo INJECTED", "carriage\rreturn", "nul\0byte", "long" * 3000])
def test_what_cmd_cannot_carry_is_refused_and_not_run(show, tmp_path, argument):
    result = proc.run([show, argument], tmp_path)
    assert result.code == 126
    assert "newflow-show.cmd" in result.out and "cmd.exe" in result.out
    assert "INJECTED" not in result.out.splitlines()


@windows_only
def test_cmd_is_not_started_in_a_network_folder(show, tmp_path):
    """cmd.exe would go to C:\\Windows instead, run the command there and call it a success."""
    network = Path(f"\\\\?\\{tmp_path}")  # stands for \\\\server\\share: also a name without a drive letter in front
    for cmd in ("cd", [show, "x"]):
        result = proc.run(cmd, network)
        assert result.code == 126
        assert "drive letter" in result.out
    assert proc.run(python("import os; print(os.path.samefile('.', os.sys.argv[1]))", tmp_path), network).out == "True\n"


@windows_only
@pytest.mark.parametrize("argument", ["\\" * 1_000_000, '\\"' * 500_000, "%" * 1_000_000])
def test_a_hostile_argument_is_refused_quickly(show, tmp_path, argument):
    began = time.perf_counter()
    assert proc.run([show, argument], tmp_path).code == 126
    assert time.perf_counter() - began < 5


@pytest.mark.skipif(shutil.which("npx") is None, reason="needs Node.js")
def test_the_real_npx_runs_by_its_bare_name(tmp_path):
    result = proc.run(["npx", "--version"], tmp_path, timeout=60)
    assert result.code == 0, result.out
    assert result.out.strip()[0].isdigit()


@windows_only
def test_a_program_that_lies_in_the_project_does_not_replace_the_installed_one(show, tmp_path, monkeypatch):
    project = tmp_path / "foreign project"
    project.mkdir()
    (project / f"{show}.cmd").write_text("@echo PLANTED\n")
    monkeypatch.chdir(project)
    assert proc.run([show, "x"], project).out == '["x"]\n'


# --- run: the time limit and what a program leaves behind --------------------------------------------------------------


def limited(code: str, folder: Path) -> tuple[proc.Result, int]:
    """Run a program that prints the pid of its grandchild and hangs. A busy computer gets more time to reach that point."""
    for limit in (2, 10, 40):
        result = proc.run(python(code), folder, timeout=limit)
        if result.out.strip():
            return result, int(result.out)
    pytest.fail("the program did not even start its child")


def test_a_time_limit_stops_the_child_of_a_child(tmp_path):
    result, grandchild = limited("""
        import subprocess, sys, time
        subprocess.Popen([sys.executable, "-c", "import os, time; print(os.getpid(), flush=True); time.sleep(60)"])
        time.sleep(60)
    """, tmp_path)
    assert result.timed_out
    assert result.code == 124
    assert result.seconds < 55
    assert gone(grandchild)


def test_a_time_limit_stops_a_process_whose_parent_has_ended(tmp_path):
    result, orphan = limited("""
        import subprocess, sys, time
        middle = "import subprocess, sys; subprocess.Popen([sys.executable, '-c', sys.argv[1]])"
        subprocess.run([sys.executable, "-c", middle, "import os, time; print(os.getpid(), flush=True); time.sleep(60)"])
        time.sleep(60)
    """, tmp_path)
    assert result.timed_out
    assert gone(orphan)


def test_a_server_left_behind_neither_holds_the_run_nor_survives_it(tmp_path):
    result = proc.run(python("""
        import subprocess, sys
        server = subprocess.Popen([sys.executable, "-c", "import os, time; print(os.getpid(), flush=True); time.sleep(60)"],
                                  stdout=subprocess.PIPE)
        print(server.stdout.readline().decode().strip(), flush=True)
        subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])   # this one holds our output open
    """), tmp_path, timeout=50)
    assert (result.code, result.timed_out) == (0, False)
    assert result.seconds < 45
    assert gone(int(result.out))


@pytest.mark.skipif(WINDOWS, reason="a job on Windows holds daemons too")
def test_a_daemon_that_keeps_the_output_open_does_not_hold_the_run(tmp_path):
    result = proc.run(python("""
        import subprocess, sys
        print(subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True).pid)
    """), tmp_path, timeout=50)
    os.kill(int(result.out), 9)
    assert (result.code, result.timed_out) == (0, False)
    assert result.seconds < 30


def test_an_interrupted_run_leaves_nothing_behind(tmp_path, monkeypatch):
    note = tmp_path / "pid"

    def interrupted(process: subprocess.Popen[bytes], timeout: float | None = None) -> int:
        monkeypatch.undo()
        assert until(lambda: note.exists() and note.read_text())
        raise KeyboardInterrupt

    monkeypatch.setattr(subprocess.Popen, "wait", interrupted)
    program = python("import os, pathlib, sys, time; pathlib.Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(60)", note)
    with pytest.raises(KeyboardInterrupt):
        proc.run(program, tmp_path)
    assert gone(int(note.read_text()))


@windows_only
def test_a_killed_caller_takes_the_program_with_it(tmp_path):
    caller = subprocess.Popen(python("""
        import sys
        from pathlib import Path
        from newflow import proc
        code = "import os, pathlib, sys, time; pathlib.Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(60)"
        proc.run([sys.executable, "-c", code, sys.argv[1]], Path())
    """, tmp_path / "pid"))
    assert until(lambda: (tmp_path / "pid").exists() and (tmp_path / "pid").read_text())
    caller.kill()  # nothing of its own code runs any more
    caller.wait()
    assert gone(int((tmp_path / "pid").read_text()))


@windows_only
def test_the_tree_is_stopped_also_where_no_job_can_be_used(tmp_path, monkeypatch):
    monkeypatch.setattr(proc._api(), "AssignProcessToJobObject", lambda *args: 0)
    result, grandchild = limited("""
        import subprocess, sys, time
        subprocess.Popen([sys.executable, "-c", "import os, time; print(os.getpid(), flush=True); time.sleep(60)"])
        time.sleep(60)
    """, tmp_path)
    assert result.timed_out
    assert gone(grandchild)


@windows_only
@pytest.mark.parametrize("start", ["run", "spawn"])
def test_no_console_window_appears(tmp_path, monkeypatch, start):
    """The caller has no console here, as under an IDE: Windows gives one with a window to every program that does not ask for none."""
    caller = python("""
        import sys
        from pathlib import Path
        from newflow import proc
        program = [sys.executable, "-c", "import ctypes; print('window', ctypes.windll.kernel32.GetConsoleWindow())"]
        folder = Path(sys.argv[1])
        if sys.argv[2] == "run":
            (folder / "log").write_text(proc.run(program, folder).out)
        else:
            proc.spawn(program, folder, folder / "log")
    """, tmp_path, start)
    monkeypatch.setenv("PYTHONPATH", SOURCE)
    subprocess.run([REAL_PYTHON, *caller[1:]], creationflags=0x8, timeout=60, check=True)  # DETACHED_PROCESS
    assert until(lambda: "window" in (tmp_path / "log").read_text())
    assert (tmp_path / "log").read_text() == "window 0\n"


# --- alive and kill_tree -----------------------------------------------------------------------------------------------


def test_alive():
    child = subprocess.Popen(python("pass"))  # nobody waits for it: on POSIX it stays as a zombie
    assert gone(child.pid)
    child.wait()
    assert proc.alive(os.getpid())
    assert not proc.alive(0)
    assert not proc.alive(-1)


def test_a_number_that_belongs_to_another_program_now(neighbour):
    """Numbers are given again. What was there at a moment has begun before it."""
    now = time.time()
    assert (proc.alive(neighbour.pid, now), proc.alive(neighbour.pid, now - 60)) == (True, False)
    assert (proc.alive(os.getpid(), now), proc.alive(2**22 + 4, now)) == (True, False)
    if WINDOWS:  # number 4 is Windows itself: only an administrator may ask since when it runs
        import ctypes
        assert (proc.alive(4), proc.alive(4, now)) == (True, bool(ctypes.windll.shell32.IsUserAnAdmin()))


@pytest.mark.skipif(not WINDOWS, reason="signals tell it elsewhere")
@pytest.mark.parametrize(("error", "there"), [(5, True), (87, False)])
def test_a_program_that_windows_does_not_show(monkeypatch, error, there):
    """Access denied: there is one, and it belongs to somebody else. An administrator, as on GitHub, never hears that."""
    import ctypes
    monkeypatch.setattr(proc._api(), "OpenProcess", lambda *_: (ctypes.set_last_error(error), 0)[1])
    assert (proc.alive(1234), proc.alive(1234, time.time())) == (there, False)


@pytest.mark.skipif(sys.platform != "linux", reason="has both ps, which macOS needs, and /proc")
def test_ps_tells_the_same_as_proc(monkeypatch):
    ended = subprocess.Popen(python("pass"))
    assert gone(ended.pid)
    from_proc, age = proc._processes(), proc._age(os.getpid())
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("PATH", "")  # as a hook may have it
    from_ps = proc._processes()
    assert age > 0 and abs(proc._age(os.getpid()) - age) < proc.SLACK
    assert from_ps[os.getpid()] == from_proc[os.getpid()] == (os.getppid(), os.getpgrp())
    assert ended.pid not in from_ps
    ended.wait()


@pytest.fixture
def neighbour() -> Iterator[subprocess.Popen[bytes]]:
    """A process that has nothing to do with the tree, started by the same parent."""
    process = subprocess.Popen(python(SLEEP))
    yield process
    process.kill()
    process.wait()


def test_kill_tree_takes_the_family_and_spares_the_neighbour(neighbour):
    root = subprocess.Popen(python("""
        import subprocess, sys, time
        code = "import os, time; print(os.getpid(), flush=True); time.sleep(60)"
        subprocess.Popen([sys.executable, "-c", code], start_new_session=True)
        time.sleep(60)
    """), stdout=subprocess.PIPE)
    assert root.stdout
    grandchild = int(root.stdout.readline())
    proc.kill_tree(root.pid)
    assert not proc.alive(grandchild)  # it is over when kill_tree returns, not some time later
    assert root.wait(timeout=5) != 0
    assert neighbour.poll() is None
    proc.kill_tree(root.pid)  # nothing there any more: no error
    root.stdout.close()


@pytest.mark.parametrize("seconds", [30, 1000])
def test_a_killed_process_may_need_long_to_be_cleared_away(monkeypatch, seconds):
    """Where every core is taken nobody gives it the time for that. After a minute the checks go on: it does nothing any more."""
    root, limits = subprocess.Popen(python(SLEEP)), []
    if WINDOWS:
        wait = proc._api().WaitForSingleObject
        monkeypatch.setattr(proc._api(), "WaitForSingleObject",
                            lambda handle, limit: limits.append(limit / 1000) or (wait(handle, limit) if limits[-1] > seconds else 0x102))
    else:
        now, looks, clock, before = proc._processes, count(), count(), proc._processes()
        monkeypatch.setattr(proc, "_processes", lambda: limits.append(next(looks)) or (before if limits[-1] < seconds else now()))
        monkeypatch.setattr(proc, "time", SimpleNamespace(monotonic=lambda: next(clock), sleep=lambda _: None))
    proc.kill_tree(root.pid)
    assert root.wait(timeout=5) != 0
    assert min(seconds, 55) <= max(limits) < 70


@pytest.mark.skipif(WINDOWS, reason="there it does not even get into the list")
def test_a_process_of_somebody_else_is_named(monkeypatch):
    def kill(pid, number):
        raise PermissionError

    root = subprocess.Popen(python(SLEEP))
    with monkeypatch.context() as patch, pytest.raises(NewflowError, match=rf"another user.*\[{root.pid}\]") as caught:
        patch.setattr(proc, "STOP_SECONDS", 0.1)
        patch.setattr(os, "kill", kill)
        proc.kill_tree(root.pid)
    assert "stop them" in caught.value.hint
    root.kill()
    root.wait()


def test_a_run_does_not_wait_for_a_program_that_nobody_clears_away(tmp_path, monkeypatch):
    started = []

    def family(cmd, cwd, env, **options):
        started.append(subprocess.Popen(cmd, cwd=cwd, env=env, **options))
        return started[0], lambda: None

    monkeypatch.setattr(proc, "_start_family", family)
    run = proc.run(python(SLEEP), tmp_path, timeout=0.5)
    assert (run.code, run.timed_out, run.seconds < 30) == (124, True, True)
    started[0].kill()
    started[0].wait()


@windows_only
def test_all_programs_of_a_run_are_stopped_together(tmp_path, monkeypatch):
    """And not one after the other: each of them may need its time."""
    asked, kill_tree = [], proc.kill_tree
    monkeypatch.setattr(proc, "kill_tree", lambda *pids: asked.append(pids) or kill_tree(*pids))
    orphan = "import subprocess, sys; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])"
    assert proc.run(python(orphan), tmp_path).code == 0
    [pids] = asked
    assert len(set(pids)) > 1


def test_numbers_that_are_no_process_stop_nothing(monkeypatch):
    monkeypatch.setattr(os, "kill", lambda *args: pytest.fail(f"os.kill{args}"))  # 0 and -1 would mean whole groups of strangers
    if not WINDOWS:
        monkeypatch.setattr(os, "killpg", lambda *args: pytest.fail(f"os.killpg{args}"))
    proc.kill_tree(0)
    proc.kill_tree(-1)


@windows_only
def test_a_process_that_is_older_than_its_supposed_parent_is_a_stranger(neighbour, monkeypatch):
    """Windows keeps the number of a parent that ended long ago, and gives the number to a new process."""
    root = subprocess.Popen(python(SLEEP))
    monkeypatch.setattr(proc, "_parents", lambda: {root.pid: os.getpid(), neighbour.pid: root.pid})
    proc.kill_tree(root.pid)
    assert root.wait(timeout=5) != 0
    assert neighbour.poll() is None


# --- spawn -------------------------------------------------------------------------------------------------------------

# Waits for a file, so that the test decides when it ends; says what it sees of a hook; leaves a file behind.
CHILD = """
import os, pathlib, sys, time
folder = pathlib.Path(sys.argv[1])
print("child", os.environ.get("GIT_DIR"), flush=True)
end = time.monotonic() + 300
while not (folder / "go").exists() and time.monotonic() < end:
    time.sleep(0.05)
(folder / "done").write_text("done")
"""
PARENT = """
import sys, time
from pathlib import Path
from newflow import proc
folder = Path(sys.argv[1])
print(proc.spawn([sys.executable, "-c", sys.argv[2], str(folder)], folder, folder / "logs" / "run.log"), flush=True)
time.sleep(float(sys.argv[3]))
"""


@pytest.fixture
def stage(tmp_path: Path) -> Iterator[Path]:
    """The folder of CHILD and PARENT. The child is always let go at the end."""
    folder = tmp_path / "фон"
    folder.mkdir()
    yield folder
    (folder / "go").write_text("")


def test_a_spawned_process_outlives_its_parent_and_does_not_hold_its_output(stage, monkeypatch):
    monkeypatch.setenv("GIT_DIR", "from the hook")
    parent = subprocess.Popen(python(PARENT, stage, CHILD, 0), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        pid = int(parent.communicate(timeout=60)[0])
    except subprocess.TimeoutExpired:
        pytest.fail("there is no end of file: the child holds a pipe of its parent")
    assert proc.alive(pid)
    assert not (stage / "done").exists()
    (stage / "go").write_text("")
    assert until((stage / "done").exists)
    assert gone(pid)
    assert (stage / "logs" / "run.log").read_text() == "child None\n"


def test_a_spawned_process_outlives_the_shell_of_its_parent(stage):
    if WINDOWS:
        end_shell = in_a_job(python(PARENT, stage, CHILD, 60), breakaway=True)
    else:
        shell = subprocess.Popen(python(PARENT, stage, CHILD, 60), start_new_session=True)

        def end_shell() -> None:
            os.killpg(shell.pid, 9)
            shell.wait()
    log = stage / "logs" / "run.log"
    assert until(lambda: log.exists() and log.read_text())
    end_shell()
    time.sleep(0.5)
    (stage / "go").write_text("")
    assert until((stage / "done").exists)


@windows_only
def test_spawn_works_where_the_job_lets_nobody_out(stage, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", SOURCE)
    end_shell = in_a_job([REAL_PYTHON, *python(PARENT, stage, CHILD, 60)[1:]], breakaway=False)
    (stage / "go").write_text("")
    assert until((stage / "done").exists)
    end_shell()


def in_a_job(cmd: list[str], *, breakaway: bool) -> Callable[[], None]:
    """Start a program the way an IDE does: in a job that ends all its processes when it is closed. Returns the closing."""
    import ctypes
    from ctypes import wintypes

    class Limits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        _fields_ = [("times", ctypes.c_int64 * 2), ("flags", wintypes.DWORD), ("sizes", ctypes.c_size_t * 2), ("count", wintypes.DWORD),
                    ("affinity", ctypes.c_size_t), ("classes", wintypes.DWORD * 2), ("io", ctypes.c_uint64 * 6),
                    ("memory", ctypes.c_size_t * 4)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    job = kernel32.CreateJobObjectW(None, None)
    limits = Limits(flags=0x2000 | (0x800 if breakaway else 0))
    assert kernel32.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
    inside = subprocess.Popen(cmd, stdout=subprocess.PIPE, creationflags=0x4)  # suspended until it is in the job
    assert kernel32.AssignProcessToJobObject(job, int(inside._handle))
    ctypes.WinDLL("ntdll").NtResumeProcess(wintypes.HANDLE(int(inside._handle)))

    def close() -> None:
        assert kernel32.CloseHandle(job)
        inside.wait(timeout=10)
        assert inside.stdout
        inside.stdout.close()
    return close


def test_spawn_says_what_is_missing(tmp_path):
    with pytest.raises(NewflowError, match="newflow-no-such-program"):
        proc.spawn(["newflow-no-such-program"], tmp_path, tmp_path / "log")


def test_spawn_adds_to_the_log(tmp_path):
    log = tmp_path / "log"
    for word in ("first", "second"):
        assert gone(proc.spawn(python(f"print('{word}')"), tmp_path, log))
    assert log.read_text().split() == ["first", "second"]
