"""How each analyser is called and how its answer is read. What of it is new, and what is shown, decides `static.py`.

The forms of the answers are those of the pinned versions; `tests/integration/test_static_network.py` runs the real programs.
"""

import hashlib
import json
import os
import posixpath
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path, PurePosixPath
from typing import Any

from newflow import gitx, paths, proc, textio, tools
from newflow.checks import gitleaks
from newflow.checks.runners import ended, tail
from newflow.checks.runners.pytest import interpreter
from newflow.config import FILE, Analyser, Suite
from newflow.errors import NewflowError
from newflow.mask import COLOUR

AT_ONCE = 4
LONGEST = 600.0  # seconds for one program
MANY = 100  # files of a change that are named one by one
TESTS = ("**/tests/**", "**/test/**", "test_*.py", "*_test.py", "conftest.py")
RULES = {  # ending of a file -> folder of semgrep rules
    ".py": "python", ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".ts": "typescript",
    ".tsx": "typescript", ".mts": "typescript", ".cts": "typescript", ".go": "go", ".java": "java", ".kt": "kotlin", ".kts": "kotlin",
    ".rb": "ruby", ".php": "php", ".cs": "csharp", ".rs": "rust", ".scala": "scala", ".c": "c", ".h": "c", ".sh": "bash", ".html": "html",
    ".tf": "terraform", ".sol": "solidity", ".clj": "clojure", ".ml": "ocaml", ".cls": "apex", ".yml": "yaml", ".yaml": "yaml",
    ".json": "json", "dockerfile": "dockerfile",
}
# The AI has to mend every finding in a new line. These rules fire wherever a thing is used at all, so they mark a place and no mistake:
# measured on 31 known projects. Bandit's: assert, urlopen, random, a process, a program by its name
RUFF_NOT_USED = "S101,S310,S311,S603,S607"
IN_DEFAULTS = [*(f"fastapi.{name}" for name in ("Body", "Cookie", "Depends", "File", "Form", "Header", "Path", "Query", "Security")),
               "typer.Argument", "typer.Option"]  # the usual way to write such a function, which bugbear takes for a mistake
NOT_USED = {  # semgrep rules. Those `_for_auditors` hold nobody either, but the report names their places in new lines
    "json.npm.security.package-dependencies-check",  # forbids `^1.2.3`: so `npm install` writes it, and its lock file names the version
    "yaml.github-actions.security.github-actions-mutable-action-tag",  # every `actions/checkout@v7`; actions of strangers have their own
    "dockerfile.security.missing-user", "dockerfile.security.missing-user-entrypoint",  # every plain Dockerfile
    "python.django.security.django-no-csrf-token",  # every form without Django too, and Django itself refuses such a form
    "javascript.lang.security.audit.detect-non-literal-fs-filename", "javascript.lang.security.audit.detect-non-literal-regexp",
    "javascript.lang.security.audit.path-traversal.path-join-resolve-traversal",
    # every session of Express, and a cookie without a domain is the stricter one
    *(f"javascript.express.security.audit.express-cookie-session-{name}" for name in ("default-name", "no-domain", "no-expires",
                                                                                      "no-path")),
}
TSC_ERROR = re.compile(r"^(?:(?P<path>\S.*?)\((?P<line>\d+),\d+\): )?error (?P<rule>TS\d+): (?P<message>.*)$", re.MULTILINE)
UNREADABLE = "unreadable"  # the rule of a finding about a file in which nothing was checked
FIRST_USE = "The first use needs the internet. Otherwise look at the settings of this tool in the project: they can leave out a file."
PACKAGES = "Install the packages of the project (`npm install`); typescript or eslint has to be one of them."
TRIES = 10  # how often mypy is started again without the files that stopped it
ANYTHING = "from typing import Any\n\n\ndef __getattr__(name: str) -> Any: ...\n"  # who imports such a module gets no errors because of it
EMPTY = re.compile(r"There are no \.py\[i\] files in directory '(.*)'")
IN_WORDS = re.compile(r"^(?P<file>.+?\.pyi?)(?::(?P<line>\d+))?: error: (?P<message>(?:INTERNAL ERROR|Cannot \w+ file).*)$", re.MULTILINE)
AS_SRC = re.compile("under different module names|This file shadows|No parent module")
NAMELESS = re.compile(f"Duplicate module|is not a valid Python package name|{AS_SRC.pattern}")
# mypy ends at the first file that stops it. This names all of them at once, in its words, and in the last line the types of Python itself.
# It asks mypy's own functions, because its parser reads another syntax than the Python it runs on.
STOPS = """
import json, os, sys
from mypy import build, errors, main, parse
def say(line, message):
    print(json.dumps({"file": source.path, "line": line, "message": message}))
sources, options = main.process_options(sys.argv[1:])
options.native_parser = True
names = set()
for source in sorted(sources, key=lambda source: (source.path or "").count(os.sep)):  # of two the one nearer to the root stays
    if not source.path:
        continue
    if source.module.split(".")[0] in build.CORE_BUILTIN_MODULES:
        say(0, f'This file shadows library module "{source.module}"')
        continue
    if source.module in names:
        say(0, f'Duplicate module named "{source.module}"')
        continue
    names.add(source.module)
    found = errors.Errors(options)
    try:
        tree = parse.parse(None, source.path, source.module, found, options, eager=True)
    except Exception as error:
        say(0, f"Cannot read file: {error}")
        continue
    for error in [error for errors_of_file in found.error_info_map.values() for error in errors_of_file if error.blocker][:1]:
        say(error.line, error.message)
    for node in tree.imports:
        up = getattr(node, "relative", 0) - os.path.basename(source.path).startswith("__init__.")
        if up > 0 and not node.id and source.module.count(".") < up:
            say(node.line, "No parent module -- cannot perform relative import")
            break
print(os.path.join(os.path.dirname(build.__file__), "typeshed", "stdlib"))
"""


Identity = tuple[str, str, str, str]


@dataclass(frozen=True)
class Finding:
    tool: str
    rule: str
    path: str  # in the project; "" for a command, which names no file
    line: int  # 0: the file as a whole
    text: str  # the line without extra spaces and without secrets; the message when there is no line; for UNREADABLE the id of the content
    message: str
    holds: bool = True  # False: somebody should look whether it is a mistake, most such places are none

    @property
    def identity(self) -> Identity:
        """By this it is the same finding tomorrow. The number of the line is not part of it: a line that moved is not new."""
        return self.tool, self.rule, self.path, self.text


@dataclass(frozen=True)
class Job:
    """One analyser at work. `tree` is the folder in which it works, as git would commit it."""

    root: Path  # the project, whose git knows the files
    tree: str
    files: Mapping[str, str]
    analyser: Analyser
    folder: Path  # temporary, for settings and reports
    at: Path  # where the programs work: in the project, or in a copy of it with the files of another tree
    env: Mapping[str, str]  # what they need in a copy
    changed: Sequence[str] | None = None  # the files that this change has written, None: there is no change, everything is looked at
    notes: list[str] = field(default_factory=list)
    secret: set[tuple[str, int]] = field(default_factory=set)  # path and line of every key, of a false alarm too: they are not shown

    @property
    def cwd(self) -> Path:
        return self.at / self.analyser.cwd

    @property
    def targets(self) -> list[str]:
        return list(self.analyser.paths) or ["."]

    @cached_property
    def names(self) -> dict[str, str]:
        return {_fold(path): path for path in self.files}

    def cache(self) -> Path:
        """Outside of the project: a check changes nothing in it. A copy has another name every time, so its cache goes with it."""
        name = f"{self.analyser.tool}-{paths.key(self.cwd)}"
        folder = (paths.project_state(self.root) if self.at == self.root else self.folder) / "cache" / name
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def run(self, command: Sequence[str], env: Mapping[str, str] = {}) -> proc.Result:
        return _in_time(proc.run(command, self.cwd, env={**tools.quiet_env(), "PYTHONUTF8": "1", **self.env, **env}, timeout=LONGEST))

    def report(self, command: Sequence[str], option: str, hint: str, codes: Sequence[int] = (0, 1)) -> Any:
        """What the program writes into the file named by `option`. Code 1 means that there are findings, but not for gitleaks."""
        file = self.folder / "report.json"
        done = self.run([*command, option, str(file)])
        found = json.loads(file.read_text(encoding="utf-8")) if done.code in codes and file.is_file() else None
        if found is None or done.code and not found:
            raise _refused(done, hint)
        return found

    def place(self, name: str) -> str | None:
        """The file of the tree that a program names; None for one that git ignores or that lies elsewhere. No link is followed."""
        full = Path(os.path.normpath(self.cwd / name))
        for root in (self.at.absolute(), Path(os.path.realpath(self.at))):
            if full.is_relative_to(root):
                path = full.relative_to(root).as_posix()
                if known := path if path in self.files else self.names.get(_fold(path)):
                    return known
        if not os.path.lexists(full):
            raise NewflowError(f"it speaks of {name}, which does not exist", f"Correct the paths of {self.analyser.tool} in {FILE}.")
        return None

    def lines(self, path: str) -> list[str]:
        """As git has them: a link is the name of its target and not what lies there. Without NUL bytes also UTF-16 can be read,
        and its lines have the numbers that `gitleaks.behind_nul` gives them."""
        content = (gitx.read(self.root, self.tree, path) or b"").replace(b"\0", b"")
        return re.split(r"\r\n|\r|\n", content.decode("utf-8", "replace"))

    def configured(self, *names: str) -> bool:
        """The project has settings of its own for this tool, in the folder of the analyser or above it."""
        header = re.compile(rb"^[ \t]*\[[ \t]*(?:tool\.)?%b\b" % self.analyser.tool.encode(), re.MULTILINE)
        here = PurePosixPath(self.analyser.cwd)
        for folder in (here, *here.parents):
            shared = [gitx.read(self.root, self.tree, (folder / name).as_posix()) or b"" for name in ("pyproject.toml", "setup.cfg")]
            if any((folder / name).as_posix() in self.files for name in names) or any(map(header.search, shared)):
                return True
        return False


def _fold(path: str) -> str:
    return unicodedata.normalize("NFC", path).casefold()  # Windows and macOS do not tell names apart by case, macOS writes й in two ways


def _in_time(done: proc.Result) -> proc.Result:
    if done.timed_out:
        raise NewflowError("\n".join(filter(None, [f"it {ended(done, LONGEST)}", _end(done)])),
                           f"{proc.BUSY} If it is so every time, give this tool less to look at, in {FILE}.")
    return done


def _refused(done: proc.Result, hint: str, said: str = "") -> NewflowError:
    return NewflowError(f"it {ended(done, LONGEST)}:\n{said or _end(done)}", hint)


def _end(done: proc.Result) -> str:
    return tail(COLOUR.sub("", done.out))


# --- each of them: findings with the file as the program names it, and without text ----------------------------------


def _ruff(job: Job) -> Iterable[Finding]:
    rules = ["--isolated", "--select", "E9,F,B,S", "--ignore", RUFF_NOT_USED, "--per-file-ignores", ",".join(f"{name}:S" for name in TESTS),
             "--config", f"lint.flake8-bugbear.extend-immutable-calls = {IN_DEFAULTS}"]
    command = [*tools.python_tool("ruff"), "check", "--no-fix", "--output-format", "json", "--cache-dir", str(job.cache()),
               *(() if job.configured("ruff.toml", ".ruff.toml") else rules), *job.targets]
    for row in job.report(command, "--output-file", FIRST_USE):
        line = 0 if row["cell"] else row["location"]["row"]  # in a notebook it counts from the beginning of a cell
        yield Finding("ruff", row["code"], row["filename"], line, "", row["message"])


def _mypy(job: Job) -> Iterable[Finding]:
    """mypy ends at the first file that it cannot read, or for which it has no name of its own, and has then looked at no other.
    Old projects have such files: what cannot be read is a finding, and the rest is checked without them."""
    python = interpreter(Suite("pytest", cwd=job.analyser.cwd), job.at)
    where = job.run([*python, "-c", "import sys; print(sys.executable)"], {"UV_FROZEN": "1"})  # uv would renew its lock file
    options = ["--output", "json", "--no-error-summary", "--cache-dir", str(job.cache()), "--ignore-missing-imports",
               "--explicit-package-bases", "--exclude-gitignore"]
    if where.code or not where.out.strip():
        job.notes.append(f"mypy did not see the packages of the project, its Python does not start: {tail(where.out, 1)}")
        options.append("--no-site-packages")  # those that lie next to mypy
    else:
        options += ["--python-executable", where.out.splitlines()[-1]]
    own = job.configured("mypy.ini", ".mypy.ini")
    if not own:
        options.append("--config-file=")  # and not the one in the home folder
    program = pinned = tools.python_tool("mypy")
    targets = list(job.analyser.paths) or ([] if own else ["."])
    search = ["src"] if (job.cwd / "src").is_dir() else []
    without: dict[str, tuple[int, str]] = {}  # full path of a file that stops mypy -> line and reason
    asked, tries = False, 0
    while True:
        arguments, env = [*options, *_leave_out(job, without), *targets], {"MYPYPATH": os.pathsep.join(search)}
        done = job.run([*program, *arguments], env)
        rows = _rows(done)
        if done.code == 0 or done.code == 1 and rows:
            break
        empty = EMPTY.search(done.out)
        if without and empty and empty[1] in map(os.path.normpath, targets):  # all that was in it is left out, and mypy looked at no other
            targets = [target for target in targets if os.path.normpath(target) != empty[1]]
            if targets:
                continue
            break
        if not targets and "Missing target module" in done.out:
            targets = ["."]
            continue
        if program is pinned and "Error importing plugin" in done.out:
            program = [*python, "-m", "mypy"]
            continue
        dashed = "is not a valid Python package name" in done.out
        stops = _dashed(job) if dashed else _named(rows, done.out)
        if not (asked or dashed or "src" in search and AS_SRC.search(done.out)):
            textio.write_text(job.folder / "stops.py", STOPS)
            asked, answer = True, job.run([*pinned[:-1], "python", "-I", "-X", "utf8", str(job.folder / "stops.py"), *arguments], env)
            stops = _rows(answer) or stops
            if "This file shadows" in done.out:  # mypy finds it in the working folder, whatever is left out
                search = answer.out.splitlines()[-1:] + search
        if "src" in search and any(AS_SRC.search(row["message"]) for row in stops):
            search, without, asked = [], {}, False  # the code calls itself `src.app` and not `app`: all names are others now
            continue
        new = {os.path.normpath(job.cwd / row["file"]): (max(int(row["line"] or 0), 0), row["message"]) for row in stops}
        new = {file: reason for file, reason in new.items() if file not in without and len(file.splitlines()) == 1}
        tries += 1
        if not new or tries > TRIES:
            raise _refused(done, FIRST_USE, "\n".join(f"{row['file']}:{row['line']}: {row['message']}" for row in rows))
        without.update(new)
        search += [os.path.relpath(Path(file).parent, job.cwd) for file in new if dashed]
    nameless = [file for file, (_, reason) in without.items() if NAMELESS.search(reason)]
    if unreadable := [file for file in without if file not in nameless]:
        job.notes.append(f"mypy cannot read {_some(job.place(file) or file for file in unreadable)}")
    if nameless:  # no error: `functions/new-fn/handler.py` is right as it is
        job.notes.append(f"mypy did not look at {_some(job.place(file) or file for file in nameless)}, it has no name for them as modules")
    for file in unreadable:
        yield Finding("mypy", UNREADABLE, file, without[file][0], "", without[file][1])
    for row in rows:
        if row["severity"] == "error" and os.path.normpath(job.cwd / row["file"]) not in without:
            yield Finding("mypy", row["code"] or "misc", row["file"], max(row["line"], 0), "", row["message"])


def _rows(done: proc.Result) -> list[dict[str, Any]]:
    return [json.loads(line) for line in done.out.splitlines() if line.startswith('{"')]


def _named(rows: Iterable[dict[str, Any]], said: str) -> list[dict[str, Any]]:
    """The files that mypy gives as the reason for its end. What has a code of its own is an error in a file that it has read."""
    rows = [row for row in rows if row["file"].endswith((".py", ".pyi")) and row.get("severity") != "note"]
    return ([match.groupdict() for match in IN_WORDS.finditer(said)] or [row for row in rows if row.get("code") is None]
            or [row for row in rows if row["code"] == "syntax"][-1:])


def _dashed(job: Job) -> list[dict[str, Any]]:
    """Packages like `my-tool`. When mypy searches in such a folder it can name what lies there, all but the package itself."""
    found = []
    for path in job.files:
        folder, name = (job.at / path).parent, posixpath.basename(path)
        inside = name in ("__init__.py", "__init__.pyi") and folder != job.cwd and folder.is_relative_to(job.cwd)
        if inside and not folder.name.removesuffix("-stubs").isidentifier():
            found.append({"file": str(job.at / path), "line": 0, "message": f'"{folder.name}" is not a valid Python package name'})
    return found


def _leave_out(job: Job, files: Mapping[str, tuple[int, str]]) -> list[str]:
    """Whoever imports one of these files gets a stand-in, and mypy does not look for one that has no name.
    As a file, because there may be hundreds of them."""
    if not files:
        return []
    stand_in, arguments = job.folder / "anything.py", job.folder / "arguments"
    names = [re.escape(Path(file).relative_to(job.cwd).as_posix()) for file, (_, reason) in files.items()
             if NAMELESS.search(reason) and Path(file).is_relative_to(job.cwd)]
    words = [f"--exclude=^(?:{'|'.join(names)})$"] if names else []
    for file in files:
        words += ["--shadow-file", file, str(stand_in)]
    textio.write_text(stand_in, ANYTHING)
    textio.write_text(arguments, "\n".join(words))
    return [f"@{arguments}"]


def _some(names: Iterable[str]) -> str:
    names = list(names)
    return ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")


def _semgrep(job: Job) -> Iterable[Finding]:
    endings = set(map(_ending, job.files))
    rules = [tools.in_one_file(folder) for folder in tools.semgrep_rules({RULES[ending] for ending in endings if ending in RULES})]
    if not rules:
        job.notes.append("semgrep has no rules for the languages of this project")
        return
    only = _of_the_change(job)
    if only == []:
        return
    command = [*tools.python_tool("semgrep"), "scan", "--json", "--quiet", "--jobs", str(AT_ONCE)]
    # Not as targets: then it would forget .semgrepignore. The path begins where the repository does, in a copy without one in our folder
    for path in only or ():
        command += dict.fromkeys(f"--include=/{name}" for name in (posixpath.normpath(posixpath.join(job.analyser.cwd, path)), path))
    answer = job.report([*command, *(word for rule in rules for word in ("--config", str(rule))), *job.targets], "--output", FIRST_USE)
    seen = {posixpath.normpath(path.replace(os.sep, "/")) for path in answer["paths"]["scanned"]}
    # It always leaves tests out, so to name them would say nothing
    unseen = [path for path in only or () if path not in seen and _ending(path) in RULES
              and {"test", "tests"}.isdisjoint(path.split("/"))]
    if unseen or only is None and not seen:
        job.notes.append(f"semgrep looked at {f'none of {_some(unseen)}' if unseen else 'no file'}: .semgrepignore, or its own list of "
                         "tests and foreign code")

    def ours(name: str) -> bool:
        """An old error beside the change is not news, also when semgrep has looked at more than the change."""
        return job.changed is None or job.place(name) in job.changed

    for error in answer["errors"]:
        if "path" not in error:
            raise NewflowError(error["message"], FIRST_USE)
        if ours(error["path"]):
            job.notes.append(f"semgrep did not understand all of {error['path'].replace(os.sep, '/')}")
    for row in filter(lambda row: ours(row["path"]), answer["results"]):
        rule = row["check_id"].rpartition(f".{rules[0].parent.name}.")[2]  # before it stands where the rules lie on this computer
        if rule not in NOT_USED:
            sure = not _for_auditors(row["extra"].get("metadata", {}))
            yield Finding("semgrep", rule, row["path"], row["start"]["line"], "", row["extra"]["message"], sure)


def _ending(path: str) -> str:
    return posixpath.splitext(path.lower())[1] or posixpath.basename(path.lower())


def _of_the_change(job: Job) -> list[str] | None:
    """The files to look at, from the folder of the analyser. None: all of them.

    The rules of semgrep look at one file at a time, so it finds nothing new in the others, and in a project with thousands of files it
    needs many minutes for them. Which of these files are code is for semgrep to say: it also knows a script without an ending.
    """
    if job.changed is None:
        return None
    names = [posixpath.relpath(path, job.analyser.cwd) for path in job.changed]
    names = [name for name in names if not name.startswith("../")]
    return None if len(names) > MANY or any(re.search(r"[*?\[\]{}!\\]", name) for name in names) else names  # it takes them for patterns


def _for_auditors(rule: Mapping[str, Any]) -> bool:
    """Its authors say so, and that it is wrong more often than not: `csv.writer` is such a finding. A model gave up CSV because of it."""
    return rule.get("confidence") == "LOW" and "audit" in rule.get("subcategory", ())


def _tsc(job: Job) -> Iterable[Finding]:
    """A project that only refers to others, as every template of Vite does, would pass without a look at one file: so they are followed."""
    waiting, seen, tsc = job.targets, set(), ["npx", "--no-install", "tsc"]
    while waiting:
        project = posixpath.normpath(waiting.pop())
        place = posixpath.normpath(posixpath.join(job.analyser.cwd, project))
        if project in seen or place.startswith(("..", "/")) or re.search(r"[\\:]", place):  # another folder, drive or computer
            continue
        seen.add(project)
        shown = job.run([*tsc, "--showConfig", "-p", project])
        start = re.search(r"^\{", shown.out, re.MULTILINE)
        if shown.code or not start:
            raise _refused(shown, PACKAGES)
        settings = json.JSONDecoder().raw_decode(shown.out, start.start())[0]
        folder = project if (job.cwd / project).is_dir() else posixpath.dirname(project)
        waiting += [posixpath.join(folder, other["path"]) for other in settings.get("references", [])]
        if not settings.get("files"):
            continue
        memory = job.cache() / f"{hashlib.sha256(project.encode()).hexdigest()[:12]}.tsbuildinfo"
        done = job.run([*tsc, "--noEmit", "--pretty", "false", "--incremental", "--tsBuildInfoFile", str(memory), "-p", project])
        errors = list(TSC_ERROR.finditer(done.out))
        if done.code and not errors or any(not error["path"] or error["path"].endswith(".json") for error in errors):
            raise _refused(done, PACKAGES)
        if errors and all(re.fullmatch(r"TS[18]\d{3}", error["rule"]) for error in errors):  # 1: syntax, 8: types in a .js file
            unread = dict.fromkeys(job.place(error["path"]) or error["path"] for error in errors)
            job.notes.append(f"tsc looks at no types until {_some(unread)} can be read")
        for error in errors:
            yield Finding("tsc", error["rule"], error["path"], int(error["line"]), "", error["message"])


def _eslint(job: Job) -> Iterable[Finding]:
    for file in job.report(["npx", "--no-install", "eslint", "--format", "json", *job.targets], "--output-file", PACKAGES):
        for row in file["messages"]:
            if row["severity"] == 2:
                yield Finding("eslint", row["ruleId"] or "parse-error", file["filePath"], row.get("line") or 0, "", row["message"])


def _gitleaks(job: Job) -> Iterable[Finding]:
    """All files, and of those that it cannot read the changed ones: the others were looked through when they came."""
    ignored = gitx.git(job.root, "ls-files", "-o", "-i", "--exclude-standard", "--directory", "-z").split("\0")
    skipped = [f"^{re.escape(path.rstrip('/'))}(?:/|$)" for path in ignored if path and path.isprintable()]
    file = job.folder / "settings.toml"  # the ignored files only to save time: `place` leaves them out as well
    textio.write_text(file, textio.dump_toml({**gitleaks.ALL, **({"allowlists": [{"paths": skipped}]} if skipped else {})}))
    command = [gitleaks.program(job.root), "dir", ".", "--config", str(file), "--ignore-gitleaks-allow", "--redact", "--no-banner",
               "--exit-code", "0", "--report-format", "json"]
    leaks = job.report(command, "--report-path", FIRST_USE, codes=(0,))
    large: list[str] = []
    changed = gitleaks.contents(job.root, {job.files[path]: ("", path) for path in job.changed or ()}, large)
    leaks += gitleaks.behind_nul(job.root, changed, large, options=["--ignore-gitleaks-allow"])
    if large:
        job.notes.append(f"not looked through for keys, too large: {_some(large)}")
    for leak in leaks:
        path, rule, line = job.place(leak["File"]), leak["RuleID"], leak["StartLine"]
        if path is None:
            continue
        job.secret.update((path, number) for number in range(line, leak["EndLine"] + 1))
        found = Finding("gitleaks", rule, path, line, "", "a key or a password. Take it out, and have it replaced where it was issued. "
                        f"A false alarm: write gitleaks:allow into that line, or {path}:{rule}:{line} into .gitleaksignore")
        if any("gitleaks:allow" in text for text in job.lines(path)[line - 1:leak["EndLine"]]):
            job.notes.append(f"gitleaks:allow hides {rule} in {path}:{line}")
        else:
            yield found
    for entry in sorted(gitleaks.allowed(job.root)):
        if not re.match("[0-9a-f]{40}:", entry):  # with a commit it is about the history and means nothing here
            job.notes.append(f".gitleaksignore hides {entry}")


def _command(job: Job) -> Iterable[Finding]:
    command = job.analyser.command
    if not command:
        raise NewflowError('tool = "command" without a command', 'Add command = "...".')
    done = _in_time(proc.run(command, job.cwd, env={"PYTHONIOENCODING": "utf-8"}, timeout=LONGEST))
    if done.code in (124, 126, 127):  # too slow, not to be started, not there
        raise _refused(done, f"Correct the command in {FILE}, or install what it needs.")
    if done.code:
        yield Finding("command", command, "", 0, "", f"`{command}` {ended(done, LONGEST)}:\n{_end(done)}")


ANALYSERS: dict[str, Callable[[Job], Iterable[Finding]]] = {
    "ruff": _ruff, "mypy": _mypy, "semgrep": _semgrep, "tsc": _tsc, "eslint": _eslint, "gitleaks": _gitleaks, "command": _command,
}
