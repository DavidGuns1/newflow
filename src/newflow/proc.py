"""Running programs, detached processes, stopping a whole process tree."""

import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import IO, Any

from newflow.errors import NewflowError

# What git tells its hooks about the repository and the command that called them. A program we start may work in another repository.
GIT_STATE = frozenset({
    "GIT_DIR", "GIT_WORK_TREE", "GIT_IMPLICIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_NAMESPACE",
    "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_QUARANTINE_PATH", "GIT_SHALLOW_FILE", "GIT_GRAFT_FILE",
    "GIT_REPLACE_REF_BASE", "GIT_NO_REPLACE_OBJECTS", "GIT_CONFIG", "GIT_CONFIG_PARAMETERS",
    "GIT_LITERAL_PATHSPECS", "GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS", "GIT_ICASE_PATHSPECS",
})
WINDOWS = sys.platform == "win32"
NO_WINDOW, SUSPENDED, BREAKAWAY = (0x08000000, 0x00000004, 0x01000000) if WINDOWS else (0, 0, 0)
BATCH = (".cmd", ".bat")
BATCH_LIMIT = 7500  # cmd.exe stops at 8191 characters, and the file adds its own paths to the line
STOP_SECONDS = 60  # for processes that were stopped to be cleared away
PS = "/bin/ps"  # with its place: a hook may have a PATH without the programs of the system
SLACK = 2.0  # seconds between two ways to ask when something was: `ps` tells no parts of one
# The hint for who had no time left: any other one would send somebody to code or settings that are right
BUSY = "The computer may be busy with other work: then repeat it later, nothing has to be changed for that."


@dataclass(frozen=True)
class Result:
    code: int  # of the program itself; 127: not found, 126: could not be started, 124: stopped by the time limit
    out: str
    seconds: float
    timed_out: bool


def why(done: Result, said: str) -> str:
    """The reason of a failure. What the program has `said` last is none when it had no time left."""
    return f"no answer within {done.seconds:.0f} s. {BUSY}" if done.timed_out else said


class StartError(NewflowError):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


def environment(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment for a program: ours without the state of a git hook, plus `extra`."""
    env = {name: value for name, value in os.environ.items() if name not in GIT_STATE}
    for name, value in (extra or {}).items():
        env[name.upper() if WINDOWS else name] = value
    return env


def run(cmd: Sequence[str] | str, cwd: Path, *, env: Mapping[str, str] | None = None, timeout: float | None = None,
        input: str | None = None) -> Result:
    """Run a program; a text instead of a list goes through the shell. `env` is added to the environment.

    The end of the program is the end of the run: what it left running, for example a test server, is stopped.
    """
    began = time.monotonic()
    with tempfile.TemporaryFile() as given:  # not a pipe: the program may never read it
        given.write((input or "").encode("utf-8", "surrogateescape"))
        given.seek(0)
        try:
            process, end = _start_family(cmd, cwd, environment(env), stdin=subprocess.DEVNULL if input is None else given,
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0)
        except StartError as error:
            return Result(error.code, f"{error.message}\n", time.monotonic() - began, False)
    chunks: list[bytes] = []
    reader = threading.Thread(target=_drain, args=(process.stdout, chunks), daemon=True)
    timed_out = False
    try:
        reader.start()
        process.wait(timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
    finally:
        end()
        with suppress(subprocess.TimeoutExpired):  # it does nothing any more, but may not be cleared away yet
            process.wait(1)
    reader.join(2)  # on POSIX a daemon with a session of its own may still hold the pipe; what it says does not matter
    out = b"".join(chunks).decode("utf-8", "replace").replace("\r\n", "\n")
    return Result(124 if timed_out else process.returncode, out, time.monotonic() - began, timed_out)


def spawn(cmd: Sequence[str], cwd: Path, log: Path) -> int:
    """Start a program that goes on when we, our shell and its window are gone. Its output is added to `log`."""
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("ab") as out:
        options: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": out, "stderr": subprocess.STDOUT, "start_new_session": True}
        try:
            process = _start(cmd, cwd, environment(), NO_WINDOW | BREAKAWAY, **options)
        except StartError:  # the job around us may let nobody out
            process = _start(cmd, cwd, environment(), **options)
    _spawned.append(process)
    return process.pid


_spawned: list[subprocess.Popen[bytes]] = []  # Python warns when it drops the object of a running process


def _drain(stream: IO[bytes], chunks: list[bytes]) -> None:
    with stream:
        while chunk := stream.read(65536):
            chunks.append(chunk)


def _start(cmd: Sequence[str] | str, cwd: Path, env: Mapping[str, str], flags: int = NO_WINDOW, **options: Any) -> subprocess.Popen[bytes]:
    if isinstance(cmd, str):
        name = cmd
        if WINDOWS and "\n" in cmd.strip():
            raise StartError(126, f"cmd.exe would run only the first line of this command: {cmd}")
        args: Sequence[str] | str = f'"{_cmd_exe()}" /d /s /c "{cmd}"' if WINDOWS else ["/bin/sh", "-c", cmd]
    else:
        name = cmd[0]
        program = find(name, cwd, env)
        if program is None:
            raise StartError(127, f"program not found: {name}")
        args = _batch_line(program, cmd[1:]) if WINDOWS and program.lower().endswith(BATCH) else [program, *cmd[1:]]
    if WINDOWS and isinstance(args, str) and str(cwd.absolute()).startswith("\\\\"):  # cmd.exe would go to C:\Windows and work there
        raise StartError(126, f"cmd.exe cannot run {name} in {cwd}: give the network folder a drive letter")
    try:
        return subprocess.Popen(args, cwd=cwd, env=env, creationflags=flags, **options)
    except (OSError, ValueError) as error:
        raise StartError(126, f"cannot start {name} in {cwd}: {error}") from error


def find(name: str, cwd: Path, env: Mapping[str, str]) -> str | None:
    """Like `shutil.which`, which on Windows looks into the current folder first: that is a foreign project."""
    folders = [""] if Path(name).name != name else [folder for folder in env.get("PATH", os.defpath).split(os.pathsep) if folder]
    known = (".com", ".exe", *BATCH)
    endings = known if WINDOWS and not name.lower().endswith(known) else ("",)
    for folder in folders:
        for ending in endings:
            path = cwd.absolute() / folder / f"{name}{ending}"  # the program itself starts in `cwd` and would look from there
            if os.access(path, os.X_OK) and path.is_file():
                return str(path)
    return None


def _cmd_exe() -> str:
    return str(Path(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32", "cmd.exe"))


def _batch_line(program: str, args: Sequence[str]) -> str:
    """The command line that carries `args` through cmd.exe unchanged.

    cmd.exe reads the line twice: here, and again where the file hands `%*` on. A quote is doubled and not escaped with a backslash: both
    readings then see balanced quotes with everything special inside them, and the program at the end sees one quote. `%cd:~,%` is an empty
    piece of a variable that always exists; it uses up the `%` that would otherwise open the name of a variable.
    """
    if any(char in arg for arg in args for char in "\r\n\0"):
        raise StartError(126, f"cmd.exe cannot give an argument with a line break to {program}")
    words = [f'"{program}"']
    for arg in args:
        if re.fullmatch(r"[\w#$*+\-./:?@\\%]+", arg) and not arg.endswith("\\"):
            words.append(arg)  # without quotes, because some files compare %1 with a word
        else:  # backslashes before a quote are doubled, also those before the closing one
            parts = [part + "\\" * (len(part) - len(part.rstrip("\\"))) for part in arg.split('"')]
            words.append('"' + '""'.join(parts) + '"')
    line = f'"{_cmd_exe()}" /d /e:on /v:off /s /c "{" ".join(words)}"'.replace("%", "%%cd:~,%")
    if len(line) > BATCH_LIMIT:
        raise StartError(126, f"the arguments are longer than cmd.exe can give to {program}: {len(line)} characters")
    return line


if sys.platform == "win32":

    @cache
    def _api() -> Any:
        """The functions of Windows with their types. Loaded late: ctypes costs more time than many a hook call has."""
        import ctypes
        from ctypes import wintypes as w

        pointer = ctypes.c_void_p
        api = ctypes.WinDLL("kernel32", use_last_error=True)
        for name, result, arguments in (
            ("OpenProcess", w.HANDLE, [w.DWORD, w.BOOL, w.DWORD]),
            ("CloseHandle", w.BOOL, [w.HANDLE]),
            ("WaitForSingleObject", w.DWORD, [w.HANDLE, w.DWORD]),
            ("TerminateProcess", w.BOOL, [w.HANDLE, w.UINT]),
            ("GetProcessTimes", w.BOOL, [w.HANDLE, pointer, pointer, pointer, pointer]),
            ("CreateToolhelp32Snapshot", w.HANDLE, [w.DWORD, w.DWORD]),
            ("Process32FirstW", w.BOOL, [w.HANDLE, pointer]),
            ("Process32NextW", w.BOOL, [w.HANDLE, pointer]),
            ("CreateJobObjectW", w.HANDLE, [pointer, w.LPCWSTR]),
            ("SetInformationJobObject", w.BOOL, [w.HANDLE, ctypes.c_int, pointer, w.DWORD]),
            ("QueryInformationJobObject", w.BOOL, [w.HANDLE, ctypes.c_int, pointer, w.DWORD, pointer]),
            ("AssignProcessToJobObject", w.BOOL, [w.HANDLE, w.HANDLE]),
        ):
            function = getattr(api, name)
            function.restype, function.argtypes = result, arguments
        return api

    def alive(pid: int, seen: float | None = None) -> bool:
        """`seen`: a moment when it was there. A program that has begun later only got its number, for numbers are given again."""
        import ctypes

        api = _api()
        handle = api.OpenProcess(0x00101000, False, pid)  # SYNCHRONIZE, QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5 and seen is None  # access denied: there is one, it belongs to somebody else
        try:
            began = _started(handle) / 10_000_000 - 11_644_473_600  # Windows counts from the year 1601
            return bool(api.WaitForSingleObject(handle, 0)) and (seen is None or began <= seen + SLACK)
        finally:
            api.CloseHandle(handle)

    def kill_tree(*pids: int) -> None:
        """Stop these processes and everything they started, and nobody else."""
        import ctypes

        api = _api()
        family: dict[int, tuple[int, int]] = {}  # pid -> handle, start. Windows gives a pid to nobody else while a handle is open
        strangers: set[int] = set()
        found = dict.fromkeys(pids, 0)  # pid -> start of its parent
        while found:
            for member, since in found.items():
                handle = api.OpenProcess(0x00101801, False, member)  # SYNCHRONIZE, QUERY_LIMITED_INFORMATION, SUSPEND_RESUME, TERMINATE
                started = _started(handle)
                if handle and started >= since:
                    # Nobody ends before all are known: with a parent the trace to its children would be lost.
                    ctypes.WinDLL("ntdll").NtSuspendProcess(ctypes.c_void_p(handle))
                    family[member] = handle, started
                else:  # it has just ended; or Windows remembers the parent by a number that had another owner then
                    strangers.add(member)
                    api.CloseHandle(handle)
            found = {child: family[parent][1] for child, parent in _parents().items()
                     if parent in family and child not in family and child not in strangers}
        for handle, _ in family.values():
            api.TerminateProcess(handle, 1)
        end = time.monotonic() + STOP_SECONDS
        for handle, _ in family.values():
            # Not one instruction of its own runs any more. To be cleared away it needs time of the processor, and where every core is taken
            # that may last longer than anybody can wait: then we go on.
            api.WaitForSingleObject(handle, max(0, int((end - time.monotonic()) * 1000)))
            api.CloseHandle(handle)

    def _started(handle: int) -> int:
        import ctypes

        times = (ctypes.c_uint64 * 4)()
        _api().GetProcessTimes(handle, *(ctypes.byref(times, offset) for offset in (0, 8, 16, 24)))
        return times[0]

    def _parents() -> dict[int, int]:
        import ctypes
        from ctypes import wintypes as w

        class Entry(ctypes.Structure):  # PROCESSENTRY32W
            _fields_ = [("size", w.DWORD), ("usage", w.DWORD), ("pid", w.DWORD), ("heap", ctypes.c_size_t), ("module", w.DWORD),
                        ("threads", w.DWORD), ("parent", w.DWORD), ("priority", w.LONG), ("flags", w.DWORD), ("name", w.WCHAR * 260)]

        api, entry, parents = _api(), Entry(size=ctypes.sizeof(Entry)), {}
        snapshot = api.CreateToolhelp32Snapshot(2, 0)
        more = api.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            parents[entry.pid] = entry.parent
            more = api.Process32NextW(snapshot, ctypes.byref(entry))
        api.CloseHandle(snapshot)
        if not parents:
            raise ctypes.WinError(ctypes.get_last_error())
        return parents

    def _start_family(cmd: Sequence[str] | str, cwd: Path, env: Mapping[str, str],
                      **options: Any) -> tuple[subprocess.Popen[bytes], Callable[[], None]]:
        """Start a program in a job: whatever it starts belongs to the job too, also when the process in between has ended."""
        import ctypes
        from ctypes import wintypes as w

        class Limits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
            _fields_ = [("times", ctypes.c_int64 * 2), ("flags", w.DWORD), ("sizes", ctypes.c_size_t * 2), ("count", w.DWORD),
                        ("affinity", ctypes.c_size_t), ("classes", w.DWORD * 2), ("io", ctypes.c_uint64 * 6),
                        ("memory", ctypes.c_size_t * 4)]

        class Members(ctypes.Structure):  # JOBOBJECT_BASIC_PROCESS_ID_LIST
            _fields_ = [("assigned", w.DWORD), ("count", w.DWORD), ("pids", ctypes.c_size_t * 1024)]

        api = _api()
        job = api.CreateJobObjectW(None, None)
        limits = Limits(flags=0x2000)  # KILL_ON_JOB_CLOSE: also when we are killed ourselves
        if not api.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            process = _start(cmd, cwd, env, NO_WINDOW | SUSPENDED, **options)  # it must not start anything before it is in the job
        except StartError:
            api.CloseHandle(job)
            raise
        handle = int(process._handle)  # type: ignore[attr-defined]
        api.AssignProcessToJobObject(job, handle)  # refused where the job around us limits the use of windows: `kill_tree` is left then
        if ctypes.WinDLL("ntdll").NtResumeProcess(w.HANDLE(handle)):
            process.kill()
            raise StartError(126, f"Windows does not let this program go on: {cmd}")

        def end() -> None:
            members = Members()
            api.QueryInformationJobObject(job, 3, ctypes.byref(members), ctypes.sizeof(members), None)
            kill_tree(process.pid, *members.pids[:members.count])
            api.CloseHandle(job)

        return process, end

else:

    def alive(pid: int, seen: float | None = None) -> bool:
        return pid in _processes() and (seen is None or time.time() - _age(pid) <= seen + SLACK)

    def _age(pid: int) -> float:
        """Seconds since the start of a process, 0 when it has just ended."""
        if sys.platform == "linux":
            try:
                fields = Path(f"/proc/{pid}/stat").read_text(errors="replace").rpartition(")")[2].split()
            except OSError:
                return 0.0
            return time.clock_gettime(time.CLOCK_BOOTTIME) - int(fields[19]) / os.sysconf("SC_CLK_TCK")
        told = subprocess.run([PS, "-o", "etime=", "-p", str(pid)], capture_output=True, text=True, check=False).stdout
        parts = zip(reversed(re.findall(r"\d+", told)), (1, 60, 3600, 86_400), strict=False)  # [[days-]hours:]minutes:seconds
        return float(sum(int(number) * seconds for number, seconds in parts))

    def kill_tree(*pids: int) -> None:
        """Stop these processes and everything they started, and nobody else. Not found: a daemon that left its parent and its group."""
        family = {pid for pid in pids if pid > 0}  # also the numbers of their groups, where their orphans are
        stopped: set[int] = set()
        while family:
            found = {member for member, (parent, group) in _processes().items() if family & {member, parent, group}} - stopped
            if not found:
                break
            _signal(found, signal.SIGSTOP)  # a stopped process starts no new ones while we look for the rest
            family |= found
            stopped |= found
        foreign = _signal(stopped, signal.SIGKILL)
        end = time.monotonic() + STOP_SECONDS
        while left := stopped & _processes().keys():
            if time.monotonic() > end:
                if foreign & left:
                    raise NewflowError(f"processes of another user that go on: {sorted(foreign & left)}", "stop them, then repeat")
                break  # not one instruction of theirs runs any more, only a hanging disk keeps them
            time.sleep(0.01)

    def _signal(pids: set[int], number: int) -> set[int]:
        """The answer: those that are not ours, the system refuses."""
        foreign = set()
        for pid in pids:
            try:
                os.kill(pid, number)
            except ProcessLookupError:  # it has ended
                continue
            except PermissionError:
                foreign.add(pid)
        return foreign

    def _processes() -> dict[int, tuple[int, int]]:
        """pid -> parent and group of everything that runs. A process that has ended but was not collected yet does not."""
        if sys.platform == "linux":
            rows = []
            for folder in Path("/proc").iterdir():
                if folder.name.isdecimal():
                    with suppress(OSError):  # it has just ended
                        rows.append(f"{folder.name} {(folder / 'stat').read_text(errors='replace').rpartition(')')[2]}")
        else:
            listing = subprocess.run([PS, "-A", "-o", "pid=,stat=,ppid=,pgid="], capture_output=True, text=True, check=True)
            rows = listing.stdout.splitlines()
        fields = [row.split()[:4] for row in rows]
        return {int(pid): (int(parent), int(group)) for pid, state, parent, group in fields if state[0] not in "ZX"}

    def _start_family(cmd: Sequence[str] | str, cwd: Path, env: Mapping[str, str],
                      **options: Any) -> tuple[subprocess.Popen[bytes], Callable[[], None]]:
        process = _start(cmd, cwd, env, start_new_session=True, **options)
        return process, lambda: kill_tree(process.pid)
