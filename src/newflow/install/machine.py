"""What belongs to this computer and not to the project: checked programs, the library, the code map with its git hooks."""

import os
import re
import shlex
import shutil
import sys
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from functools import partial
from pathlib import Path

from newflow import gitx, mask, paths, proc, textio, tools
from newflow.catalog import index, library
from newflow.config import Config
from newflow.errors import NewflowError
from newflow.install import pieces

LIBRARY = ("ponytail", "ecc")
HOOKS = ("post-commit", "post-checkout", "post-merge", "post-rewrite")
MAP = "graphify-out/graph.json"
DRAW = ("extract", ".", "--code-only")
LONGEST = 3600  # seconds that Graphify may draw
SYSTEM = "/usr/bin:/bin"
# What of Graphify came from us says so itself: the state of the kit lies under the path of the project, and a folder gets a new name
OUR_HOOK = b"# NEWFLOW has put this hook here, `newflow uninstall` takes it out\n"
OUR_FOLDER = "# NEWFLOW has the code map drawn here, `newflow uninstall` takes it out\n*\n"  # its .gitignore
GRAPHIFY = re.compile(rb"^# graphify-([a-z-]*)hook-start$.*?^# graphify-\1hook-end$\n?", re.DOTALL | re.MULTILINE)


def bring(settings: Config) -> dict[str, str]:
    """Everything that `newflow done` needs, so that it works without a network later. What did not come, with the reason."""
    used = {analyser.tool for analyser in settings.static}
    steps: dict[str, Callable[[], object]] = {"gitleaks": tools.gitleaks}
    steps |= {name: partial(library.ensure, name) for name in LIBRARY}
    steps |= {name: partial(_start, name) for name in ("ruff", "mypy", "semgrep") if name in used}
    if "semgrep" in used:
        steps["rules of semgrep"] = partial(tools.semgrep_rules, ())
    missing = {}
    for name, step in steps.items():
        textio.say(f"{name} ...")
        try:
            step()
        except NewflowError as error:
            missing[name] = reason(error)
    return missing


def _start(name: str) -> None:
    done = proc.run([*tools.python_tool(name), "--version"], Path.home(), env=tools.quiet_env(), timeout=600)
    if done.code:
        raise NewflowError(f"it does not start: {proc.why(done, mask.end(done.out, 300))}")


def read_library() -> list[str]:
    """The first look into all texts takes about 9 seconds on Windows. Here nobody waits for `newflow find`."""
    if library.active("ecc"):
        textio.say("reading the library ...")
        index.names()
    return []


def code_map(root: Path, code: bool) -> list[str]:
    """Graphify, its map of the project and the git hooks that renew it."""
    lines, found, pin = [], tools.graphify(), tools.pins()["python"]["graphifyy"]
    if found is None:
        textio.say("graphify ...")
        command = tools.install_graphify()
        done = proc.run([tools.uv(), *command], Path.home(), timeout=600)
        found = tools.graphify()
        if found is None:
            raise NewflowError(f"`uv {' '.join(command)}` failed: {proc.why(done, mask.end(done.out, 150))}")
        lines.append(f"installed on this computer: Graphify {found.version}")
    elif tools.numbers(found.version) < tools.numbers(pin):
        lines += [f"Graphify {found.version} is older than the checked {pin} and was left alone", ask_to_renew()]
    for name in (MAP, ".gitattributes"):  # Graphify writes there, also through a link that leads out of the project
        pieces.place(root, name)
    lines += _hooks(root, found.path)
    if code and not (root / MAP).exists():
        lines.append(_draw(root, found.path))
    return lines


def ask_to_renew() -> str:
    return f"OWNER: Graphify старше проверенного, он общий для всех проектов. Обновить: {tools.renew_graphify()}"


def _draw(root: Path, program: Path) -> str:
    last, folder, log = last_drawing(root), (root / MAP).parent, map_log(root)
    if last and last[0]:
        return "Graphify is still drawing the code map in the background"
    if not folder.exists():
        textio.write_text(folder / ".gitignore", OUR_FOLDER)
    log.unlink(missing_ok=True)
    with environment({**tools.quiet_env(), "PYTHONUTF8": "1"}):  # else Windows writes the names of files in its old code page
        pid = proc.spawn([str(program), *DRAW], root, log)
    textio.write_text(log.with_suffix(".pid"), str(pid))
    again = f". The last time it ended with: {last[1]}. When no map comes, read {log}" if last else ""
    return f"Graphify draws the code map in the background, a large project takes a minute{again}"


def map_log(root: Path) -> Path:
    return paths.project_state(root) / "graphify.log"


def last_drawing(root: Path) -> tuple[int, str] | None:
    """The process of Graphify that still draws the code map, else 0, and the end of what it said. None: nobody has started one here."""
    log = map_log(root)
    file = log.with_suffix(".pid")
    if not file.exists():
        return None
    pid, began = int(file.read_text(encoding="utf-8")), file.stat().st_mtime
    busy = time.time() - began < LONGEST and proc.alive(pid, began)
    said = mask.end(log.read_bytes().decode(errors="replace"), 4000) if log.exists() else ""
    return pid * busy, " / ".join([line.strip() for line in said.splitlines() if line.strip()][-3:])[-400:] or "it said nothing"


def _hooks(root: Path, program: Path) -> list[str]:
    folder = root / gitx.git(root, "rev-parse", "--git-path", "hooks")
    there = [(folder / name).read_bytes() for name in HOOKS if (folder / name).is_file()]
    if any(b"graphify" in text for text in there):
        return []
    if there or paths.rel(paths.common_dir(root), folder) is None:  # Graphify would write a path of this computer into files under git
        return ["the project has git hooks of its own, so nothing renews the code map: "
                f"run `graphify {' '.join(DRAW)}` after larger changes"]
    _install_hooks(root, program)
    for hook in (folder / name for name in HOOKS):
        if hook.is_file():
            hook.write_bytes(hook.read_bytes().rstrip() + b"\n" + OUR_HOOK)
    return ["the git hooks of Graphify renew the code map after every commit"]


def _install_hooks(root: Path, program: Path) -> None:
    """Graphify also sets up git to merge a map that is under git, in .gitattributes and .git/config. Ours is not, so that goes again."""
    attributes = root / ".gitattributes"
    before = attributes.read_bytes() if attributes.exists() else None
    driver = gitx.try_git(root, "config", "--local", "--get-regexp", r"^merge\.graphify\.")
    done = proc.run([str(program), "hook", "install"], root, env=tools.quiet_env(), timeout=300)
    if before is None:
        attributes.unlink(missing_ok=True)
    elif not attributes.exists() or attributes.read_bytes() != before:
        attributes.write_bytes(before)
    if driver is None:
        gitx.try_git(root, "config", "--local", "--remove-section", "merge.graphify")
    if done.code:
        raise NewflowError(f"`graphify hook install` failed: {proc.why(done, mask.end(done.out, 300))}")


def forget(root: Path) -> list[str]:
    """For `uninstall`: the hooks and the map of Graphify go when our mark is in them. Lines for the owner about those that stay."""
    lines, left = [], []
    for hook in (paths.common_dir(root) / "hooks" / name for name in HOOKS):
        text = hook.read_bytes() if hook.is_file() else b""
        rest = GRAPHIFY.sub(b"", text).replace(OUR_HOOK, b"") if OUR_HOOK in text else text
        try:
            if rest != text and rest.strip() in (b"", b"#!/bin/sh"):
                hook.unlink()
            elif rest != text:  # somebody has added lines of their own
                hook.write_bytes(rest)
        except OSError:
            rest = text
        left += [hook.name] if b"graphify" in rest else []
    if left:
        lines.append(f"Git-хуки Graphify остались ({', '.join(left)}): их поставил не NEWFLOW, или файл занят другой программой. "
                     "Если они не нужны, уберите их командой: graphify hook uninstall")
    folder = (root / MAP).parent
    mark = folder / ".gitignore"
    if not paths.is_link(folder) and mark.is_file() and mark.read_bytes() == OUR_FOLDER.encode():
        if busy := (last_drawing(root) or (0, ""))[0]:
            proc.kill_tree(busy)  # it would put the folder there again
        shutil.rmtree(folder, ignore_errors=True)
        if folder.exists():
            lines.append(f"Папка {folder.name} осталась, её держит другая программа. Её можно удалить.")
    elif os.path.lexists(folder):
        lines.append(f"Папка {folder.name} с картой кода осталась: её создал не NEWFLOW. Не нужна — удалите её. Нужна — впишите строку "
                     f"{folder.name}/ в .gitignore, иначе git предложит её сохранить.")
    return lines


def on_path() -> list[str]:
    if proc.find("newflow", Path.home(), {"PATH": new_terminals()}):
        return []
    # On macOS and Linux uv changes nothing when the folder is on PATH of the shell it runs in, and INSTALL.md has put it there. And where
    # PowerShell is installed it takes every shell for that one, for which it can do nothing.
    command = "uv tool update-shell"
    if sys.platform != "win32":
        command = f"env -u PSModulePath PATH={SYSTEM} {shlex.quote(tools.uv())} tool update-shell"
    return [f"new terminals do not find `newflow`, and the hooks call it by its name: run `{command}`, then restart the IDE"]


def new_terminals() -> str:
    """PATH of a program that starts later. Ours may have been extended for this session only."""
    if sys.platform != "win32":  # a login shell reads what every kind of start reads. One that gives no answer finds nothing
        shell = os.environ.get("SHELL") or "/bin/sh"
        done = proc.run([shell, "-lc", "env"], Path.home(), env={"PATH": SYSTEM}, timeout=5)
        answers = re.findall(r"^PATH=.*$", done.out, re.MULTILINE)  # after whatever else the profile prints
        return str(answers[-1]).removeprefix("PATH=") if answers else ""
    import winreg
    found = []
    for place, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                       (winreg.HKEY_CURRENT_USER, "Environment")):
        with suppress(FileNotFoundError), winreg.OpenKey(place, key) as folder:
            found.append(os.path.expandvars(str(winreg.QueryValueEx(folder, "Path")[0])))
    return os.pathsep.join(found)


@contextmanager
def environment(values: Mapping[str, str]) -> Iterator[None]:
    """For programs that are started inside of the block."""
    before = {name: os.environ.get(name) for name in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for name, value in before.items():
            os.environ.pop(name, None)
            if value is not None:
                os.environ[name] = value


def reason(error: NewflowError | OSError) -> str:
    """Why something is missing, and what mends it."""
    hint = getattr(error, "hint", "")
    return short(f"{error} -> {hint}" if hint else str(error))


def short(text: str) -> str:
    """One line. A long one keeps its end: programs say the reason last."""
    line = " ".join(mask.mask(text).split())
    return line if len(line) <= 300 else f"...{line[-300:]}"
