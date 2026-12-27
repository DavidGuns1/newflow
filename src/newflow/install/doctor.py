"""What works in this project and on this computer. It only looks: nothing is downloaded or repaired, and no program of the project runs."""

import json
import os
import platform
import posixpath
import re
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from fnmatch import fnmatch
from functools import cache, partial
from itertools import accumulate
from pathlib import Path, PurePosixPath, PureWindowsPath

from newflow import __version__, config, gitx, ides, mask, paths, proc, textio, tokens, tools
from newflow.brain import notes, store
from newflow.catalog import library, updates
from newflow.checks import runners
from newflow.checks.runners import node, vitest
from newflow.checks.runners.pytest import OWN_PYTHON, PACKAGES, install_command
from newflow.config import Config, Suite
from newflow.errors import NewflowError
from newflow.flow import Flow
from newflow.guard import gitlock
from newflow.hooks import asked
from newflow.install import block, machine, pieces

INSTALL = "newflow install"
DAY = 86_400
TEST = re.compile(r"(?:^|[._-])(?:test|spec)s?(?:[._-]|$)", re.IGNORECASE)  # in the name of a file
Answer = tuple[str, str, str]  # the last three fields of a check
Able = Callable[[Sequence[Suite]], list[Answer]]
LEVELS = ("unit", "integration", "contract", "e2e")
STATES = ("ok", "warn", "fail")  # the worst one last
HOOKS = ("start", "edit", "dirty", "search", "failure")  # the rows of the journal that nobody but a hook writes
NEEDED = {"vitest": (("vitest",), tuple(vitest.PROVIDERS.values())), "jest": (("jest",),),
          "playwright": (("@playwright/test", "playwright"),)}  # one of each group
INSTALLED = re.compile(r"^(pytest|coverage)-(\d[\d.]*)", re.MULTILINE)  # as Python calls the folders of its packages
ASK = ("import importlib.metadata as m; "
       "print(*[n + '-' + d.version for n in ('pytest', 'coverage') for d in m.distributions(name=n)], sep=chr(10))")
TRUST = ("Claude Code спрашивает «Trust this folder in Claude Code?», нажмите «Trust folder». В VS Code это отдельное окно, оно может "
         "прятаться за другими; пока ответа нет, чат стоит на «Starting Claude Code…».")


@dataclass(frozen=True)
class Check:
    name: str
    state: str  # ok | warn: something is left to do | fail: a part of the kit does not work
    text: str
    fix: str = ""


def checks(root: Path) -> list[Check]:
    computer = (("program", _program), ("git", partial(_git, root)), ("library", _library), ("updates", _updates), ("errors", _errors))
    found = [_guarded(name, look) for name, look in computer]
    settings = None
    try:
        settings, why, fix = config.load(root), "NEWFLOW is not installed in this folder", INSTALL
    except NewflowError as error:
        why, fix = error.message, error.hint
    if settings is None:
        return [*found, _guarded("project", lambda: ("fail", why, fix))]

    listed = cache(lambda: gitx.git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard").split("\0"))
    able = partial(_able, root, listed, cache(partial(_ready, root)))  # one question for all levels: Python starts for it
    own = sorted(file.stem for file in (paths.home() / "adapters").glob("*.toml"))
    project: list[tuple[str, Callable[[], Answer]]] = [
        ("block", partial(_block, root, settings)),
        *((name, partial(_ide, root, name)) for name in (*ides.NAMES, *own)),
        ("git lock", partial(_lock, root)),
        ("code map", partial(_map, root)),
        ("static", partial(_static, root, settings)),
        *((level, partial(_level, root, level, getattr(settings, level), listed, able)) for level in LEVELS),
        ("mutation", partial(_mutation, able, (*settings.unit, *settings.integration, *settings.contract))),
        ("ci", partial(_ci, root)),
        ("notes", partial(_notes, root)),
        ("memory", partial(_memory, root)),
    ]
    return [*found, *(_guarded(name, look) for name, look in project)]


def _guarded(name: str, look: Callable[[], Answer]) -> Check:
    """A check that breaks must not hide the others: it shows up exactly when something is wrong."""
    try:
        state, text, fix = look()
    except NewflowError as error:
        state, text, fix = "fail", error.message, error.hint
    except Exception as error:
        textio.append_error("doctor", error)
        state, text, fix = "fail", f"{type(error).__name__}: {error}", f"a fault of the kit, see {paths.state() / 'errors.log'}"
    return Check(name, state, _short(text, 600), _short(fix, 600))


def _short(text: str, limit: int) -> str:
    line = " ".join(text.split())
    return line if len(line) <= limit else f"{line[:limit]}..."


def _some(items: Sequence[str]) -> str:
    more = f" and {len(items) - 3} more" if len(items) > 3 else ""
    return "; ".join(_short(item, 160) for item in items[:3]) + more


# --- this computer


def _program() -> Answer:
    text = f"newflow {__version__}, Python {platform.python_version()}"
    if lost := machine.on_path():
        why, _, fix = lost[0].partition(": ")
        return "warn", f"{text}; {why}", fix
    return "ok", text, ""


def _git(root: Path) -> Answer:
    answer = gitx.git(root, "version")
    version = tools.numbers(answer)[:2]
    if version < tools.numbers(gitx.OLDEST):
        return "fail", f"{answer} is too old, {gitx.OLDEST} is needed", "update git"
    if version < (2, 41):
        return "warn", f"{answer}: before 2.41 a line in .gitattributes can hide changed code from the checks", "update git"
    return "ok", answer, ""


def _library() -> Answer:
    known = {name: library.active(name) for name in tools.pins()["libraries"]}
    if missing := [name for name, version in known.items() if version is None]:
        return "fail", f"not on this computer: {', '.join(missing)}", INSTALL
    text = ", ".join(f"{name} {version}" for name, version in known.items())
    held = dict.fromkeys(f"{finding.entry} ({finding.rule})" for name in known for finding in library.findings(name) if not finding.weak)
    if held:
        return "warn", f"{text}; held back: {_some(list(held))}", "the owner decides in a terminal: newflow update --accept <name>"
    return "ok", f"{text}, nothing held back", ""


def _updates() -> Answer:
    if waiting := updates.waiting():
        return "warn", waiting, "the owner decides in a terminal: newflow update"
    if silence := updates.silence():
        return "warn", silence, "check the network; the owner can ask again in a terminal: newflow update"
    return "ok", "switched off" if config.machine().updates == "off" else "nothing is waiting", ""


def _errors() -> Answer:
    recent = textio.recent_errors(7)
    if not recent:
        return "ok", "none in the last 7 days", ""
    return "warn", f"{len(recent)} in the last 7 days, the last one: {_short(recent[-1], 300)}", f"read {paths.state() / 'errors.log'}"


# --- this project


def _block(root: Path, settings: Config) -> Answer:
    if asked.counting(root):
        size = tokens.estimate(block.render(root, settings))
        return "ok", f"{size} tokens, only in a chat that the owner begins with «Новый FLOW»", ""
    parts = block.pieces(root, settings)
    lost = [piece.path for piece in parts if not pieces.present(root, piece)]
    if "AGENTS.md" in lost:
        return "fail", "the block in AGENTS.md is missing or was changed", INSTALL
    if lost:
        return "fail", "CLAUDE.md does not import AGENTS.md, so Claude Code does not know the rules", INSTALL
    size = tokens.estimate(str(parts[0].body))
    if size > block.LIMIT:
        return "fail", f"{size} tokens in every chat, the limit is {block.LIMIT}", f"shorten {block.RULES}, then {INSTALL}"
    return "ok", f"{size} tokens in every chat, the limit is {block.LIMIT}", ""


def _ide(root: Path, name: str) -> Answer:
    adapter, waiting = ides.get(name), asked.counting(root)
    if waiting and name not in waiting:
        return "ok", f"not wanted here: it cannot wait for the words of the owner, see `asked` in {config.FILE}", ""
    if missing := [piece.path for piece in ides.pieces(adapter, waiting) if not pieces.present(root, piece)]:
        return "fail", f"missing or changed: {', '.join(missing)}", INSTALL
    live = f"run live: {adapter.checked}" if adapter.checked else "never run live by the makers of the kit"
    flow = Flow(root)
    try:
        calls = [row.at for kind in HOOKS for row in flow.rows(kind) if row.ide == name]
    finally:
        flow.close()
    if not calls:
        told = f"{TRUST} {adapter.manual_ru}" if name == "claude" else adapter.manual_ru
        fix = f"OWNER: {told}" if told else f"open the project in {adapter.title} and write a message"
        return "warn", f"files in place, but no hook was ever seen here; {live}", fix
    return "ok", f"files in place, last hook {time.strftime('%Y-%m-%d %H:%M', time.localtime(max(calls)))}; {live}", ""


def _lock(root: Path) -> Answer:
    if not gitlock.is_wanted(root):
        return "ok", f"not wanted here: git_lock = false in {config.FILE}", ""
    if trouble := gitlock.status(root):
        return "fail", trouble, INSTALL
    return "ok", "the main branch is guarded", ""


def _map(root: Path) -> Answer:
    program, pin = tools.graphify(), tools.pins()["python"]["graphifyy"]
    if program is None:
        return "fail", "Graphify is not installed", INSTALL
    if tools.numbers(program.version) < tools.numbers(pin):
        lost = "" if program.has_lookup else ", it does not know `graphify def` and `graphify callers`"
        return "warn", f"Graphify {program.version} is older than the checked {pin}{lost}", machine.ask_to_renew()
    if not _here(root, machine.MAP):
        busy, said = machine.last_drawing(root) or (0, "")
        if busy:
            return "warn", "Graphify is drawing the code map at this moment", "repeat `newflow doctor` in a minute"
        if said:
            fix = f"repair that, then {INSTALL}. More in {machine.map_log(root)}"
            return "warn", f"there is no code map, although Graphify has ended: {said}", fix
        return "warn", "there is no code map yet", f"it comes a minute after a commit of code; if not, {INSTALL}"
    return "ok", f"built, Graphify {program.version}", ""


def _here(root: Path, name: str) -> bool:
    """Never outside or through a link: the names may be a stranger's, and Windows logs in to any server that one leads to."""
    parts = PureWindowsPath(name).parts
    if any(part == ".." or ":" in part or part.startswith("\\") for part in parts):
        return False
    folders = accumulate(parts[:-1], Path.joinpath, initial=root)
    return not any(folder != root and paths.is_link(folder) for folder in folders) and os.path.lexists(root.joinpath(*parts))


def _static(root: Path, settings: Config) -> Answer:
    if not settings.static:
        return "warn", "no analyser is configured", f"add [[static]] to {config.FILE}"
    ending = ".cmd" if os.name == "nt" else ""
    missing = [f"{analyser.tool} in {analyser.cwd}" for analyser in settings.static
               if analyser.tool in ("tsc", "eslint") and not _installed(root, analyser.cwd, f".bin/{analyser.tool}{ending}")]
    if missing:
        return "fail", f"not installed in the project: {', '.join(missing)}", "install the packages of the project, for example npm install"
    names = dict.fromkeys(analyser.tool for analyser in settings.static)
    pins = tools.pins()
    absent = [name for name in names if name in pins["python"] and "--offline" not in tools.python_tool(name)]
    if not list((paths.home() / "bin").glob(f"gitleaks-{pins['gitleaks']['version']}*")):  # also looks at every push
        absent.append("gitleaks")
    if "semgrep" in names and not (paths.library("semgrep") / pins["semgrep-rules"]["version"][:12]).is_dir():
        absent.append("rules of semgrep")
    if absent:
        return "fail", f"not on this computer yet: {', '.join(absent)}", f"{INSTALL}, with the network"
    return "ok", ", ".join(names), ""


def _level(root: Path, level: str, suites: Sequence[Suite], listed: Callable[[], list[str]], able: Able) -> Answer:
    if not suites:
        return "warn", "no tests are configured", (f"`newflow done` adds [[{level}]] to {config.FILE} together with the first code in "
                                                   "Python or JavaScript; for another language add it yourself")
    answers = able(suites)
    if not answers:
        places = ", ".join(posixpath.join(suite.cwd, path).removeprefix("./") for suite in suites for path in suite.paths or (".",))
        return "warn", f"no test in {places}", "write a simple one there, `newflow show install` says what it looks like"
    worst = max(answers, key=lambda answer: STATES.index(answer[0]))
    if worst[0] != "ok":
        return worst
    if any(suite.runner == "command" and not suite.paths for suite in suites):
        return "ok", "a command of the project knows its tests", ""
    return "ok", f"test files: {len({file for suite in suites for file in _tests(root, suite, listed())})}", ""


def _able(root: Path, listed: Callable[[], list[str]], ready: Callable[[Suite], Answer], suites: Sequence[Suite]) -> list[Answer]:
    """Whether the tests can run, for every suite that has some."""
    used = [suite for suite in suites if suite.runner == "command" and not suite.paths or any(_tests(root, suite, listed()))]
    return [ready(replace(suite, cwd=posixpath.normpath(suite.cwd), paths=(), exclude=())) for suite in used]


def _tests(root: Path, suite: Suite, files: Iterable[str]) -> Iterator[str]:
    """Chosen from the list of git, so a path in the settings of a stranger leads nowhere else."""
    places = [posixpath.normpath(posixpath.join(suite.cwd, path)) for path in suite.paths or (".",)]
    kind = runners.READS.get(suite.runner)
    for file in files:
        inside = any(place in (".", file) or file.startswith(f"{place}/") for place in places)
        if not inside or kind and not (kind.search(file) and TEST.search(posixpath.basename(file))):
            continue
        name = PurePosixPath(posixpath.relpath(file, suite.cwd))
        if not any(fnmatch(str(part), pattern) for part in (name, *name.parents) for pattern in suite.exclude) and _here(root, file):
            yield file


def _ready(root: Path, suite: Suite) -> Answer:
    """Is there what a run needs? Files tell. An AI may call `doctor` without a question to the owner, also in the project of a stranger:
    so nothing starts that the project brings or names."""
    if suite.cwd != "." and (not _here(root, suite.cwd) or paths.is_link(root / suite.cwd)):
        return "fail", f"{suite.cwd} is no folder of this project", f"correct cwd in {config.FILE}"
    if suite.runner == "pytest":
        return _python(root, suite)
    if missing := [names[0] for names in NEEDED.get(suite.runner, ()) if not any(_installed(root, suite.cwd, name) for name in names)]:
        place, tool = next(((place, tool) for place in _up(suite.cwd) for lock, tool in node.MANAGERS.items()
                            if _here(root, f"{place}/{lock}")), (suite.cwd, node.NPM))
        return "fail", f"not installed for this project: {', '.join(missing)}", _in(place, f"{tool} {' '.join(missing)}")
    simple = re.fullmatch(r"(?!(?:call|exec|time) )([\w.+-]+)(?: [^&|;<>()]*)?", suite.command)  # else only a shell can tell
    program = "node" if suite.runner != "command" else simple[1] if simple else ""
    if program and proc.find(program, Path.home(), os.environ) is None:
        return "fail", f"the program {program} is not on this computer", f"install it, or correct the command in {config.FILE}"
    return "ok", "", ""


def _python(root: Path, suite: Suite) -> Answer:
    """What is installed for the Python that `runners.pytest.interpreter` finds."""
    inner = "Scripts/python.exe" if os.name == "nt" else "bin/python"
    kinds = {"uv.lock": "uv", "poetry.lock": "poetry", f".venv/{inner}": "", f"venv/{inner}": ""}
    found, tool = next(((f"{place}/{name}", tool) for place in _up(suite.cwd) for name, tool in kinds.items()
                        if _here(root, f"{place}/{name}")), ("", ""))
    if suite.python:
        found, tool = posixpath.normpath(posixpath.join(suite.cwd, suite.python.replace("\\", "/"))), ""
    place = posixpath.dirname(found)
    folder = f"{place}/.venv" if tool else posixpath.dirname(place)
    own = _here(root, f"{folder}/pyvenv.cfg") and textio.read_text(pieces.place(root, posixpath.normpath(f"{folder}/pyvenv.cfg"))) or ""
    if suite.python and not own or re.search(r"include-system-site-packages\s*=\s*true", own):
        return "warn", "nobody has looked whether pytest and coverage are there, this Python is an unusual one", \
            f"look yourself: {suite.python or found} -m coverage run -m pytest --version"
    if not found:
        name = "python3" if os.name != "nt" and proc.find("python3", Path.home(), os.environ) else "python"
        done = proc.run([name, "-c", ASK], Path.home(), timeout=20)  # not in the project: its files could take the place of Python's own
        if done.timed_out:
            return "warn", f"{name} gave no answer within {done.seconds:.0f} s", proc.BUSY
        if done.code:
            return "fail", f"{name} does not start: {mask.end(done.out, 200)}", _in(suite.cwd, OWN_PYTHON)
        names, python = done.out, [name]
    else:
        libraries = [f"{folder}/Lib"] if os.name == "nt" else [f"{folder}/lib/{name}" for name in _names(root, f"{folder}/lib")]
        names = "\n".join(name for library in libraries for name in _names(root, f"{library}/site-packages"))
        python = [tool] if tool else [str(root / found)]
    if tool:  # uv brings by itself what its lock file names
        locked = textio.read_text(pieces.place(root, posixpath.normpath(found))) or ""
        names += "\n" + re.sub(r'^name = "(.+)"\r?\nversion = "', r"\1-", locked, flags=re.MULTILINE)
    versions = dict(INSTALLED.findall(names))
    if "pytest" in versions and tools.numbers(versions.get("coverage", "")) >= tools.numbers(PACKAGES):
        return "ok", "", ""
    return "fail", "pytest or coverage is not installed for this project, or it is too old", \
        _in(place if tool else ".", install_command(python, root))


def _up(cwd: str) -> list[str]:
    """This folder of the project and those around it."""
    return [str(place) for place in (PurePosixPath(cwd), *PurePosixPath(cwd).parents)]


def _in(place: str, command: str) -> str:
    return command if posixpath.normpath(place) == "." else f"in {posixpath.normpath(place)}: {command}"


def _installed(root: Path, cwd: str, name: str) -> bool:
    return any(_here(root, f"{place}/node_modules/{name}") for place in _up(cwd))


def _names(root: Path, folder: str) -> list[str]:
    place = root / folder
    return [entry.name for entry in place.iterdir()] if _here(root, folder) and not paths.is_link(place) and place.is_dir() else []


def _mutation(able: Able, suites: Sequence[Suite]) -> Answer:
    answers = able(suites)
    if not answers:
        return "warn", "no unit, integration or contract test could notice a broken line", "write the tests of these levels"
    state, why, fix = min(answers, key=lambda answer: STATES.index(answer[0]))
    return state, why or "the kit breaks changed lines itself, fast tests have to notice", fix


def _ci(root: Path) -> Answer:
    if not gitlock.is_wanted(root):
        return "ok", f"not wanted here: git_lock = false in {config.FILE}", ""
    if "github.com" not in (gitx.try_git(root, "remote", "-v") or ""):
        return "ok", "not needed, the project has no remote on GitHub", ""
    folder = root / ".github" / "workflows"
    files = folder.glob("*.y*ml") if _here(root, ".github/workflows") and not paths.is_link(folder) else ()
    if any("newflow verify" in (textio.read_text(file) or "") for file in files if not paths.is_link(file)):
        return "ok", "GitHub repeats the checks", ""
    return "warn", "no workflow on GitHub runs `newflow verify --ci`", INSTALL


def _notes(root: Path) -> Answer:
    count = len(store.note_files(root / "brain"))
    stored = json.loads(textio.read_text(paths.project_state(root) / "brain-check.json") or "{}")
    if findings := stored.get("findings"):
        return "warn", _some(findings), "newflow brain check shows all"
    if count and time.time() - stored.get("at", 0) > 14 * DAY:
        return "warn", f"notes: {count}, not looked through for two weeks", "newflow brain check"
    return "ok", f"notes: {count}, nothing wrong", ""


def _memory(root: Path) -> Answer:
    flow = Flow(root)
    try:
        asked, came = flow.rows("recall"), flow.rows("shown")
    finally:
        flow.close()
    ids = {id for row in (*asked, *came) for id in row.data.get("ids", [])}
    files = [file for vault in (root / "brain", paths.brain_home()) for file in store.note_files(vault)] if ids else []
    helped = sum(notes.load(file).helped > 0 for file in files if (found := notes.ID.match(file.name)) and found[0] in ids)
    text = f"in 30 days: recall asked {len(asked)}, lessons shown {len(ids)}, of them helpful {helped}"
    if len(ids) >= 10 and not helped:
        return "warn", text, "name the lessons that helped at `newflow done`, replace wrong ones through `supersedes`"
    return "ok", text, ""
