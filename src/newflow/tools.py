"""Third-party programs and texts in exactly the version that was checked. `data/pins.json` names them, `tools/pin.py` renews it.

Hooks need `quiet_env` in a hurry, so everything heavy is imported where it is used.
"""

import json
import os
import re
import shutil
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from newflow import paths, proc
from newflow.errors import NewflowError

PAUSE = 2.0  # seconds before the second attempt, twice as long before the third
SILENCE = 30.0  # seconds without a single byte
LONGEST = 600.0  # seconds for one attempt
BIGGEST = 200_000_000  # bytes of a download, and of what is unpacked from it
DAY = 86_400
MACHINES = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64", "armv7l": "armv7", "armv6l": "armv6",
            "i386": "x32", "i686": "x32", "x86": "x32"}
# Runs in the Python of semgrep: its own way to read a rule, and the name that the rule gets when semgrep is given the folder.
TOGETHER = """
import json, os, sys
from pathlib import Path
from semgrep.rule_lang import parse_yaml_preserve_spans
folder, rules = Path(sys.argv[1]), []
for file in sorted(folder.rglob("*.y*ml")):
    above = file.parent.relative_to(folder.parent).parts
    for rule in parse_yaml_preserve_spans(file.read_text(encoding="utf-8"), str(file)).unroll_dict()["rules"]:
        rules.append({**rule, "id": ".".join([*above, rule["id"]])})
with open(sys.argv[2], "x", encoding="utf-8") as out:
    json.dump({"rules": rules}, out)
    out.flush()
    os.fsync(out.fileno())
"""


@dataclass(frozen=True)
class Graphify:
    path: Path
    version: str
    has_lookup: bool  # knows `def` and `callers`, which answer in tens of tokens


def numbers(version: str) -> tuple[int, ...]:
    return tuple(int(number) for number in re.findall(r"\d+", version))


def install_kit(version: str, commit: str = "") -> str:
    """The command that brings this version of the kit to a computer that has another one."""
    return f'uv tool install --force --python 3.13 "git+https://github.com/DavidGuns1/newflow@{commit or f"v{version}"}"'


def install_graphify() -> list[str]:
    """What `uv` is told. The date pins what Graphify depends on."""
    pin = pins()["python"]
    return ["tool", "install", "--exclude-newer", pin["before"], f"graphifyy=={pin['graphifyy']}"]


def renew_graphify() -> str:
    return "uv " + " ".join(install_graphify()).replace("install", "install --force", 1)


def pins() -> dict[str, Any]:
    content: dict[str, Any] = json.loads((Path(__file__).parent / "data" / "pins.json").read_text(encoding="utf-8"))
    if sys.platform == "darwin" and os.uname().machine == "x86_64":  # newer versions of semgrep are made without a program for it
        content["python"] |= content["python on an Intel Mac"]
    return content


def gitleaks() -> Path:
    pin = pins()["gitleaks"]
    windows = sys.platform == "win32"
    program = paths.home() / "bin" / f"gitleaks-{pin['version']}{'.exe' if windows else ''}"
    if program.is_file():
        return program
    import hashlib
    import platform
    import tarfile
    import zipfile

    machine = platform.machine()
    system = f"{'windows' if windows else sys.platform}_{MACHINES.get(machine.lower())}."
    file = next((name for name in pin["sha256"] if name.startswith(system)), None)
    if file is None:
        raise NewflowError(f"gitleaks {pin['version']} is not made for {sys.platform} on {machine}")
    with fetch(f"{pin['url']}/gitleaks_{pin['version']}_{file}") as archive:
        found = hashlib.sha256(archive.read()).hexdigest()
        if found != pin["sha256"][file]:
            raise _unchecked(f"gitleaks {pin['version']}", found, pin["sha256"][file])
        archive.seek(0)
        if windows:
            with zipfile.ZipFile(archive) as box:
                content = box.read("gitleaks.exe")
        else:
            with tarfile.open(fileobj=archive) as box:
                member = box.extractfile("gitleaks")
                content = member.read() if member else b""
    with _draft(program.parent) as draft:
        with draft.open("xb") as out:
            out.write(content)
            out.flush()
            os.fsync(out.fileno())  # a power cut could otherwise leave a program full of zeros that nobody replaces
        draft.chmod(0o755)
        _settle(draft, program)
    return program


def python_tool(name: str) -> list[str]:
    """The command line of ruff, mypy or semgrep. What they depend on is pinned too: by the day of the check.

    A tool that is on this computer already runs without the network. By itself uv asks again after ten minutes, also for an exact
    version, and gives up when nobody answers.
    """
    import sysconfig

    pin = pins()["python"]
    start, tool = [uv(), "tool", "run"], ["--exclude-newer", pin["before"], "--from", f"{name}=={pin[name]}"]
    if name == "semgrep" and sys.platform == "win32" and sysconfig.get_platform() == "win-arm64":
        tool = ["--python", "cpython-3.13-windows-x86_64", *tool]  # it is not made for this processor, but Windows runs the usual one too
    here = proc.run([*start, "--offline", *tool, "python", "-c", ""], Path.home(), timeout=60).code == 0
    return [*start, *(["--offline"] if here else []), *tool, name]


def uv() -> str:
    program = _program("uv")
    if program is None:
        way = ('powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"' if os.name == "nt"
               else "curl -LsSf https://astral.sh/uv/install.sh | sh")
        raise NewflowError("uv is not installed; ruff, mypy and semgrep are started through it", f"install it: {way}")
    return program


def semgrep_rules(languages: Iterable[str]) -> list[Path]:
    """Folders for `--config`. A language without rules has none.

    semgrep writes the path of the folder into the id of every rule, so only the part after the version is the same on all computers.
    """
    pin = pins()["semgrep-rules"]
    folder = bring(paths.library("semgrep") / pin["version"][:12], lambda draft: unpack(pin["url"], is_rule, draft), pin["digest"])
    wanted = set(languages)
    if "typescript" in wanted:  # most rules for both languages lie in the folder of the older one
        wanted.add("javascript")
    return sorted(path for path in folder.iterdir() if path.name in wanted)


def in_one_file(folder: Path) -> Path:
    """The same rules in one JSON file, made at the first use.

    semgrep checks every file of rules by a start of its core. For Python these are 248: 11 seconds on Linux and 30 on Windows, and one file
    takes 2 and 4.
    """
    place = folder.with_name(f"{folder.name}.json")
    if not place.exists():
        from newflow import textio

        with _draft(folder.parent) as draft:
            command = [*python_tool("semgrep")[:-1], "python", "-I", "-X", "utf8", "-c", TOGETHER, str(folder), str(draft)]
            done = proc.run(command, Path.home(), env=quiet_env(), timeout=LONGEST)
            if done.code:
                textio.append_error("semgrep", f"its rules for {folder.name} stay in many files, which is slow: {done.out[-2000:]}")
                return folder
            _settle(draft, place)
    return place


def is_rule(name: str) -> bool:
    return "security" in name.split("/")[1:-1] and name.endswith((".yaml", ".yml")) and not name.endswith((".test.yaml", ".test.yml"))


def quiet_env() -> dict[str, str]:
    """For semgrep and Graphify: no telemetry, no search for updates, and what they write lies in our folder instead of the home folder."""
    own = paths.state() / "semgrep"
    return {
        "SEMGREP_SEND_METRICS": "off", "SEMGREP_ENABLE_VERSION_CHECK": "0", "SEMGREP_SETTINGS_FILE": str(own / "settings.yml"),
        "SEMGREP_LOG_FILE": str(own / "semgrep.log"), "SEMGREP_VERSION_CACHE_PATH": str(own / "version"),
        "GRAPHIFY_NO_AUTO_REFRESH": "1", "GRAPHIFY_QUERY_LOG_DISABLE": "1", "GRAPHIFY_NO_TIPS": "1",
    }


def graphify() -> Graphify | None:
    """None when it is not installed."""
    named = os.environ.get("NEWFLOW_GRAPHIFY")
    program = _program(named or "graphify")
    if program is None:
        if named:
            raise NewflowError(f"NEWFLOW_GRAPHIFY names {named}, which is not a program")
        return None
    answer = proc.run([program, "--version"], Path.home(), env=quiet_env(), timeout=60)
    if answer.timed_out:
        raise NewflowError(f"{program} gave no answer within {answer.seconds:.0f} s", proc.BUSY)
    version = re.search(r"^graphify (\d+(?:\.\d+)+)", answer.out, re.MULTILINE)
    if answer.code or not version:
        from newflow import mask

        raise NewflowError(f"{program} does not work: {mask.end(answer.out, 500)}",
                           f"OWNER: Graphify не отвечает, а он общий для всех проектов. Поставить заново: {renew_graphify()}")
    return Graphify(Path(program), version[1], numbers(version[1]) >= (0, 9, 127))


def _program(name: str) -> str | None:
    """On PATH, else where uv puts programs: the shell that installed them does not know this folder yet."""
    home = paths.home()  # relative folders on PATH count from here and never from a foreign project
    return proc.find(name, home, os.environ) or proc.find(str(Path.home() / ".local" / "bin" / name), home, os.environ)


# Downloads. Nothing gets its final name before it is complete and checked.


@contextmanager
def fetch(url: str) -> Iterator[IO[bytes]]:
    """The content of the address as an open temporary file. A connection that breaks off is tried three times."""
    import http.client
    import tempfile
    import urllib.error

    with tempfile.TemporaryFile() as file:
        for attempt in (1, 2, 3):
            try:
                _download(url, file)
                break
            except (OSError, http.client.HTTPException, ValueError) as error:
                refused = isinstance(error, urllib.error.HTTPError) and error.code < 500 and error.code not in (408, 429)
                if refused or attempt == 3:
                    raise NewflowError(f"cannot download {url}: {str(error) or type(error).__name__}",
                                       "check the internet connection, then repeat") from error
                time.sleep(PAUSE * attempt)
        file.seek(0)
        yield file


def _download(url: str, file: IO[bytes]) -> None:
    import urllib.request

    class Redirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
            _protected(newurl)
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    _protected(url)
    file.seek(0)
    file.truncate()
    end = time.monotonic() + LONGEST
    with urllib.request.build_opener(Redirect).open(url, timeout=SILENCE) as answer:
        while chunk := answer.read1(1 << 16):
            file.write(chunk)
            if file.tell() > BIGGEST:
                raise NewflowError(f"{url} is too big: more than {BIGGEST} bytes")
            if time.monotonic() > end:
                raise TimeoutError(f"not complete after {LONGEST:.0f} seconds")
        if answer.length:
            raise ConnectionError(f"the connection broke off, {answer.length} bytes are missing")


def _protected(url: str) -> None:
    from urllib.parse import urlsplit

    parts = urlsplit(url)
    if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost")):
        raise NewflowError(f"only https addresses are used, not {url}")


def unpack(url: str, wanted: Callable[[str], bool], to: Path) -> None:
    """Write the files of an archive of GitHub that are wanted by their name, which is without the folder around them all."""
    import gzip
    import tarfile
    import zlib

    size = 0
    try:
        with fetch(url) as archive, gzip.open(archive) as stream, tarfile.open(fileobj=stream, mode="r:") as box:
            for member in box:
                if re.search(r"[\\:\x00-\x1f]|^/|(?:^|/)\.\.(?:/|$)", member.name):
                    raise NewflowError(f"{url} was refused: the archive names a place outside of itself, {member.name!r}")
                name = member.name.partition("/")[2]
                if member.isdir() or not wanted(name):
                    continue
                content = box.extractfile(member) if member.isfile() else None
                if content is None:
                    raise NewflowError(f"{url} was refused: the archive has a link or a device among the files, {member.name!r}")
                size += member.size
                if size > BIGGEST:
                    raise NewflowError(f"{url} is too big: more than {BIGGEST} bytes when unpacked")
                put(to / name, content.read(), program=bool(member.mode & 0o100))
            while stream.read(1 << 20):  # up to the checksum at the end: a shortened archive looks like one with fewer files
                pass
    except (tarfile.TarError, EOFError, zlib.error, gzip.BadGzipFile) as error:
        raise NewflowError(f"{url} is not a whole .tar.gz archive: {error}") from error


def put(path: Path, content: bytes, *, program: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    if program:
        path.chmod(0o755)


def digest(folder: Path, without: str = "") -> str:
    """Of names and contents only, so it depends neither on the packing nor on times and rights."""
    import hashlib

    files = {path.relative_to(folder).as_posix(): path for path in folder.rglob("*") if path.is_file()}
    lines = sorted(f"{name} {hashlib.sha256(path.read_bytes()).hexdigest()}\n" for name, path in files.items() if name != without)
    return hashlib.sha256("".join(lines).encode()).hexdigest()


def bring(folder: Path, fill: Callable[[Path], None], expected: str, inspect: Callable[[Path], None] = lambda draft: None) -> Path:
    """`folder`, filled at the first call. It is there as a whole or not at all, also when several installs run side by side.

    `expected` is the digest of what `fill` writes, "" for content nobody has checked yet.
    """
    if folder.is_dir():
        return folder
    with _draft(paths.home() / "library") as draft:  # not deeper: Windows refuses paths over 259 characters
        draft.mkdir()
        fill(draft)
        found = digest(draft)
        if expected and found != expected:
            raise _unchecked(f"{folder.parent.name} {folder.name}", found, expected)
        inspect(draft)
        _settle(draft, folder)
    return folder


def _unchecked(what: str, found: str, expected: str) -> NewflowError:
    return NewflowError(f"{what}: this is not the checked content, its digest is {found} and not {expected}",
                        "nothing was installed. A local folder must be the unpacked release: git may change the line endings of a checkout")


@contextmanager
def _draft(folder: Path) -> Iterator[Path]:
    """A name for something unfinished. What a killed install left there is removed a day later."""
    draft = folder / f".{os.urandom(4).hex()}.newflow-tmp"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for remains in folder.glob(".*.newflow-tmp"):
            with suppress(FileNotFoundError):  # its owner has just finished
                if time.time() - remains.stat().st_mtime > DAY:
                    _remove(remains)
        yield draft
    except OSError as error:
        raise NewflowError(f"cannot write into {folder}: {error}", "check the free space and the rights, then repeat") from error
    finally:
        _remove(draft)


def _remove(path: Path) -> None:
    """A file or a folder. What another program still reads stays now and goes a day later."""
    shutil.rmtree(path, ignore_errors=True)
    with suppress(OSError):
        path.unlink()


def _settle(draft: Path, place: Path) -> None:
    """Give the draft its final name. An install that was faster has put the same checked content there."""
    place.parent.mkdir(parents=True, exist_ok=True)
    end = time.monotonic() + 10
    while not place.exists():
        try:
            draft.rename(place)
        except OSError:
            if not place.exists() and (os.name != "nt" or time.monotonic() > end):
                raise
            time.sleep(0.1)  # Windows: a virus scanner still reads one of the new files
