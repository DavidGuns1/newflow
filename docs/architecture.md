# NEWFLOW architecture

How the kit is built inside. What it must do, and why, is in the [design](superpowers/specs/2026-12-23-newflow-design.md) (Russian). When the two disagree, the design wins; fix this file.

## 1. Rules for all code

- Python 3.11 or newer, standard library only at run time. No runtime dependencies. Development tools: pytest, coverage, ruff, mypy.
- Windows, macOS and Linux are equal. No shell strings where a list of arguments works. Paths inside data files are repo-relative with `/`.
- Text files: UTF-8 without BOM, `\n`. A file that belongs to the owner keeps its own line endings and formatting.
- Everything the AI reads is English and short. Everything the owner reads (owner commands, `Home.md`, notes in the installer report marked "owner") is Russian.
- Nothing is swallowed. A hook never breaks the IDE, so it exits 0, but the error goes to `state/errors.log` and `doctor` shows it. Every other command fails loudly: `NewflowError(message, hint)`, exit code 1.
- Exit codes: 0 done, 1 refused or failed, 2 wrong usage, 3 still running.
- Prefer the shortest thing that works. No option nobody asked for, no class with one method, no comment that repeats the code.

## 2. Safety for tests and probes

Third-party tools write into the home folder behind your back (Graphify rewrites `~/.claude/skills/graphify` on any run, semgrep creates `~/.semgrep`). So every test and every manual probe runs with a separate home:

- `tests/conftest.py` moves the whole pytest process into a temporary home when it is imported; the fixture `sandbox` gives one test its own fresh home, `project` a small git project in it.
- By hand, `newflow` and every third-party tool (graphify, semgrep, gitleaks, uv tool, npm, codex, opencode) run only through `python tools/sandbox.py -- <command>`.
- Stop only processes you started, by pid. Never by name, never by parent.
- Never install the kit into its own repository checkout or into a real project.

## 3. Modules

```text
src/newflow/
  cli.py            command table, argument parsing, exit codes; commands are imported only when called. The table is complete from the start:
                    install doctor find show map start recall done pause uninstall update approve promote verify hook brain run-checks
  errors.py         NewflowError
  paths.py          where things live
  textio.py         atomic writes, marked blocks, TOML writer, backups
  config.py         project and machine settings
  proc.py           running programs, detached processes, killing a process tree
  gitx.py           git questions and commits
  flow.py           what happened in this working folder (SQLite)
  mask.py           secrets to ***
  tokens.py         token estimate
  tools.py          pinned third-party programs: gitleaks, semgrep and its rules, ruff, mypy, graphify
  commands/         one thin module per command
  ides/             one adapter per IDE: which files to install, how to read its hook input, how to answer
  hooks/            entry point and handlers of `newflow hook <ide>`
  install/          installer, uninstaller, detection of languages and tests, doctor
  brain/            notes, search, recorded errors, hints, health check, Obsidian views
  turn/             lesson draft, done, pause, what a commit must not take along, start, the lock at the end of an answer
  checks/           what changed, what it requires, the six levels, the report
  guard/            git lock, push check, owner confirmation, what weakens the rules, CI
  catalog/          library download, filter, index, find/show/map, updates
  data/             templates and texts
```

Dependencies point downwards only: `commands` → `install, turn, catalog, guard` → `checks, brain, ides` → core files. Core files do not import packages. One exception: `checks/engine.py` asks `guard/policy.py`, which needs core files only, whose rules count.

## 4. Where data lives

| Place | What | Rule |
|---|---|---|
| `~/.newflow` (`$NEWFLOW_HOME`) | `library/`, `brain/`, `adapters/`, `bin/`, `state/`, `config.toml` | machine side |
| `~/.newflow/state` | `errors.log`, `updates.json`, `catalog.db`, `brain/<key>.db`, `projects/<key>/` | may be deleted, is rebuilt |
| `state/projects/<key>/` | `flow.db`, `runs/<id>/`, `reports/<code key>.json`, `backups/<stamp>/`, `approvals.json` | `<key>` = first 12 hex of sha256 of the real, normalised working folder path (one project may be reached through a `subst` drive, a junction and a symlink: all give one key); reports and approvals use the key of the git common folder, so linked worktrees share them. The last 20 runs stay, and reports of the last 90 days |
| `<project>/.newflow/config.toml` | settings under git | protected, see section 9 |
| `<project>/.newflow/baseline.json` | errors and failing tests from before the installation | protected |
| `<project>/.newflow/axes.md` | questions of this project to every change, after the general ones (`data/axes.md`) | optional, from the team |
| `<project>/.newflow/asked.md` | what a chat hears besides the rules when it joins the kit at the owner's word | optional, from the team |
| `state/projects/<key>/asked/` | one empty file per chat that works with the kit in such a project; `counted.json`: that the main branch says so | rebuilt; a chat whose file is gone needs the words again |
| `<project>/.newflow/version` | the kit that wrote its files here last; an older program refuses `install`; the start of a chat says it when the two differ | written by `install` |
| `<project>/.newflow/contract/` | `interface.json` written by `done`, `manual.toml` kept by the AI | |
| `<project>/.newflow/local/` | `lesson.md`, the draft of the current lesson | ignored by git |
| `<project>/brain/` | notes | under git; with `brain_in_git = false` git ignores the whole folder, so `install` refuses that where code of the project lies in it |

## 5. Core interfaces

```python
# errors.py
class NewflowError(Exception):            # .message, .hint
    def __init__(self, message: str, hint: str = "") -> None: ...

# paths.py
def home() -> Path
def state() -> Path
def library(name: str) -> Path            # home()/library/<name>
def brain_home() -> Path
def find_root(start: Path | None = None) -> Path      # walks up to the nearest .git (file or folder); no subprocess; else start
def common_dir(root: Path) -> Path        # git common folder, also for linked worktrees; no subprocess
def key(path: Path) -> str
def project_state(root: Path) -> Path     # by working folder
def shared_state(root: Path) -> Path      # by git common folder
def rel(root: Path, path: str | Path) -> str | None   # repo-relative with "/", None when outside

# textio.py
def read_text(path: Path) -> str | None               # the exact text, None when missing; waits while another process exchanges the file
def write_text(path: Path, text: str) -> bool         # atomic, creates folders, False when nothing changed
def write_json(path: Path, data: object) -> bool
def put_block(text: str, body: str, start: str, end: str) -> str    # replace or append, keeps the line endings of text
def drop_block(text: str, start: str, end: str) -> str              # exact inverse of the append
def dump_toml(data: Mapping[str, object]) -> str      # str, int, float, bool, list of str, tables, arrays of tables
def say(text: str) -> None                            # stderr, at once: what a long command is doing
def append_error(where: str, error: BaseException | str) -> None    # state/errors.log, one record per call
def recent_errors(days: float) -> list[str]           # the first line of every record, the oldest first

# proc.py
@dataclass(frozen=True)
class Result: code: int; out: str; seconds: float; timed_out: bool
def run(cmd: Sequence[str] | str, cwd: Path, *, env: Mapping[str, str] | None = None, timeout: float | None = None,
        input: str | None = None) -> Result
    # never raises for a failing program; missing program -> code 127 and a readable text; finds npx.cmd and friends;
    # stderr goes into out; on timeout kills the whole process tree; removes GIT_DIR, GIT_INDEX_FILE and similar from the environment
def why(done: Result, said: str) -> str    # the reason in a message: `said`, or that no time was left, with BUSY as the way out
def spawn(cmd: Sequence[str], cwd: Path, log: Path) -> int          # detached, survives the caller and its shell; returns the pid
def alive(pid: int, seen: float | None = None) -> bool     # seen: a moment when it was there, for a number goes to another program later
def kill_tree(*pids: int) -> None          # returns when they are gone, or after a minute: they do nothing any more then

# gitx.py
def git(root: Path, *args: str, input: str | None = None, env: Mapping[str, str] | None = None) -> str   # raises NewflowError
def try_git(root: Path, *args: str) -> str | None
def head(root: Path) -> str | None
def branch(root: Path) -> str | None      # None when detached
def main_branch(root: Path) -> str        # config value, else origin/HEAD, main, master, current branch
def work_tree(root: Path) -> str          # tree id of the working folder with untracked, without ignored files; own index file
def base(root: Path) -> str | None        # commit that counts as "old": see section 7
def before_installation(root: Path) -> str | None     # the last commit before the kit, "" when there was none, None: nobody knows it
def ruled(root: Path, path: str, commit: str = "") -> str | None     # text of a protected file as it counts: see section 9
def files(root: Path, tree: str) -> dict[str, str]            # path -> blob id
def sizes(root: Path, blobs: Iterable[str]) -> dict[str, int]     # blob id -> bytes
def read(root: Path, tree: str, path: str) -> bytes | None
def diff(root: Path, old: str, new: str) -> list[FileDiff]
def code_key(root: Path, tree: str) -> str                    # sha256 over (path, file mode, blob) of everything except the notes in brain/ and .newflow/contract/interface.json
def commit(root: Path, message: str, paths: Sequence[str]) -> str     # runs the project's own hooks; fallback identity when none is set;
                                                                      # what is staged of other paths stays staged
def unstaged(root: Path) -> set[str]                          # files with changes that nobody has staged, new files among them
def lone_repositories(root: Path, old: str, new: str) -> list[str]    # new repositories inside this one that .gitmodules does not name

@dataclass(frozen=True)
class FileDiff:
    path: str; old_path: str | None; status: str              # "A" "M" "D" "R"
    added: frozenset[int]                                     # line numbers in the new file
    removed: int                                              # number of removed lines
    binary: bool

# flow.py: one database per working folder, safe for parallel hooks (WAL, busy timeout)
@dataclass(frozen=True)
class Row: id: int; at: float; session: str; ide: str; kind: str; data: dict[str, Any]
class Flow:
    def __init__(self, root: Path) -> None
    def add(self, kind: str, *, session: str = "", ide: str = "", at: float | None = None, **data: Any) -> int
    def rows(self, kind: str | None = None, *, session: str | None = None, after: float = 0.0) -> list[Row]
    def last(self, kind: str, *, session: str | None = None) -> Row | None
    def settled_at(self) -> float         # moment covered by the newest `settled` row, else 0.0. No row is later than now: a clock may be set back
    def done_at(self) -> float            # the same for the newest `newflow done` alone: a pause in between ends no work
    def edits(self, session: str) -> dict[str, float]         # path -> time, only edits after settled_at()
    def close(self) -> None

# mask.py, tokens.py
def mask(text: str) -> str                # before the text is cut: half a key is not recognised any more
def prose(text: str) -> str               # also "the password is X": for what people and AIs write down, since that goes into git
def end(text: str, limit: int) -> str     # the masked end of an output, for a message
def estimate(text: str) -> int            # ASCII characters / 4 + other characters / 2, rounded up
def cut(text: str, limit: int) -> str     # whole lines, at most `limit` tokens
```

Kinds of rows in `flow.db`:

| Kind | Data |
|---|---|
| `start` | `source` |
| `edit` | `path` |
| `dirty` | `files`: path to `[mtime_ns, size]`, the last seen state of changed files; `head` |
| `failure` | `command`, `errors` (masked lines, at most 2 KB), `files` |
| `search` | the first code search of the chat; `hint` true when the map answered |
| `recall` | `query`, `ids` |
| `shown` | `ids`, `tokens`, `why` (`file`, `error`) |
| `reminded` | the one-line reminder about `recall` |
| `returned` | one return at the end of an answer, `answer` number |
| `released` | the AI was let go after a return, `answer` number: the next stop belongs to another answer |
| `settled` | `by` (`done`, `pause`, `draft`), `until` (time up to which edits are covered), `ref` |
| `level_failed` | `level`; used for the "three in a row" rule |

## 6. IDE adapters and hooks

```python
# ides/__init__.py
NAMES = ("claude", "codex", "cursor", "opencode")
def get(name: str) -> Adapter             # built in, or ~/.newflow/adapters/<name>.toml

@dataclass(frozen=True)
class Event:
    ide: str; kind: str                   # start | prompt | before | after | failed | stop | ignore
    session: str; cwd: str
    tool: str = ""                        # edit | shell | code | search | other; code: a script that calls other tools
    paths: tuple[str, ...] = ()           # edited files
    command: str = ""; query: str = ""; output: str = ""
    first_stop: bool = True               # False when this stop follows our own return
    seconds: float | None = None          # how long the command ran, when the IDE says so
    source: str = ""                      # of a start: startup | resume | clear | compact
    prompt: str = ""                      # what the owner wrote
    agent: str = ""                       # the subagent that calls the tool, empty in the main chat
    limit: float | None = None            # seconds this call may take, None when it does not say so

@dataclass
class Reply: context: str = ""; block: str = ""

@dataclass(frozen=True)
class Piece:                              # one change in one project file
    path: str; how: str                   # own | block | json
    body: str | dict[str, Any]; start: str = ""; end: str = ""

class Adapter(Protocol):
    name: str; title: str
    manual_ru: str                        # what the owner does by hand, empty when nothing
    checked: str                          # date and version of the last live run, empty when never run live
    def pieces(self) -> list[Piece]
    def parse(self, payload: dict[str, Any]) -> Event
    def answer(self, event: Event, reply: Reply) -> str       # text for stdout, "" for silence
```

The hook command is always the constant string `newflow hook <ide>`, so an update never changes a trusted hook definition.

`hooks/entry.py` reads stdin, calls `parse`, then `handlers.handle(event) -> Reply`, prints `answer`. Order inside: facts are written to `flow.db` first, hints come second. The hints run in a thread with a deadline of 2 seconds; a late hint is dropped. No project config found means silence.

Every IDE cuts a hook off after 30 seconds, and a process that was cut off writes nothing. So a second thread writes into `errors.log` after 25 seconds that this hook is late, and repeats the last `dirty` row: the lock takes that as a sign that something may have changed. The OpenCode plugin has no Python around it and writes its own line, one for each kind of failure, and only where `~/.newflow` exists.

What the handlers do:

| Event | Action |
|---|---|
| start | remember changed files as they are now; repair missing git hooks; answer with `turn.start.summary(root, flow, session)`, at most 150 tokens: a result nobody heard, files another chat has not finished, open handoffs, new errors of the kit (once), branches of `pause --branch`, another version of the kit, waiting updates |
| before, shell or code, only in a subagent of the kit | refuse a call that may take longer than 4 minutes, see below |
| after, edit | row `edit`; lesson about this file (`brain.hints.on_edit`); reminder about `recall` once per chat; the questions to every change (`data/axes.md`, then `.newflow/axes.md`) once per chat, with the first edit of code |
| after or failed, code, only in a subagent of the kit | row `code` with `over`: the script has ended, and the next call counts alone |
| after or failed, shell | compare changed files with the last `dirty` row and count those written while the command ran as edits of this chat; failed command: `brain.hints.on_failure` |
| after, search (also `grep`, `rg`, `find` in a shell) | first one in the chat: answer of the code map, at most 500 tokens. The map needs 1 to 3 seconds, so the query runs as its own process; if it is late, the next hook call delivers it |
| stop | `turn.lock.on_stop(event)` |

**Subagents wait four minutes at most.** In Claude Code the memory of a subagent for what it has read lasts five minutes, that of the main chat an hour. A subagent that waits longer pays for everything again. So the two subagents of the kit bring a hook of their own (`catalog/subagents.py`): a call whose limit is above 240 seconds is refused, with the advice to leave it to the main chat; without a limit Claude Code ends it after two minutes by itself. A call in the background is free. For a script of calls (`REPL`) the limits of its calls count together until the hook hears of its end, and a script with a limit of its own above 240 seconds is refused as well. Claude Code runs the hooks of a subagent only in a folder that the owner trusts; elsewhere the same rule stands in the text of the subagent.

**Models of the subagents**, only for Claude Code: `newflow-specialist` Sonnet with medium effort, `newflow-reviewer` Opus with high effort. The other IDEs use the model of the chat.

**A project with two ways of working** (`asked = ["claude"]` in the settings, only for IDEs that report what the owner writes). `hooks/entry.py` asks `hooks/asked.py: heard(event, root, flow, called)` first. A chat begins there as if the kit was not installed; it only writes down which files it edits, and while a chat with the kit is at work (its file in `asked/` was touched within a day) also what its commands change, so that no other chat takes them for its own. The words «Новый FLOW» at the start of a message bring the kit in: the chat gets the block of `AGENTS.md`, the text of `.newflow/asked.md` and the summary of a start, and again when it was resumed or compacted. «Старый FLOW» sends the kit away. Before the words only a few others may stand, «Давай по новому FLOW»: «Сделай новый flow оплаты» is a task, and «Новый FLOW не нужен» or a question is a sentence about the kit. `AGENTS.md` and `CLAUDE.md` get nothing there and Claude's own notes stay as they were, because all of that would reach the other chats too. The other IDEs get no files either: they cannot wait for the words.

**Claude's own notes** (`autoMemoryEnabled: false`) are off in every other project: rules that an AI writes for itself come back in each chat, and nobody has agreed to them. `brain/` holds facts about faults; a rule comes from the owner (`newflow promote`).

Budget for lessons that come by themselves: 3 notes and 300 tokens at once, 900 tokens per chat, one note once per chat.

## 7. What counts as new

`gitx.base(root)`: the merge base of HEAD and the main branch; while a merge waits for its commit, that of the other side when it is newer. The commit stored in `baseline.json` (`"commit"`) counts as old too: when it is a descendant of the merge base and an ancestor of HEAD, it is the base. CI: for a pull request the merge base with the target branch, for a direct push the main branch before the push.

## 8. Checks

```python
# checks/changes.py
@dataclass(frozen=True)
class Change:
    path: str; old_path: str | None; status: str
    kind: str       # code | style | markup | settings | migration | test | types | deletion | moved | deps | asset | service | docs | comments | unknown
    language: str   # python | javascript | typescript | other | ""
    lines: frozenset[int]
    tests: tuple[str, ...] = ()               # "removed: path::name", "disabled: ...", "rewritten: ...", "added: ..."
def collect(root: Path, old: str, new: str, cfg: Config) -> list[Change]

# checks/plan.py
@dataclass(frozen=True)
class Plan:
    code: list[Change]            # need all six levels
    proof: list[Change]           # style, markup, settings, migration: each needs a test that notices it
    light: bool                   # only existing tests, static and contract
    nothing: bool                 # comments, docs
    test_changes: list[str]       # removed, disabled and rewritten tests, shown first in the report
    unknown: list[str]
def make(root: Path, changes: list[Change], change_type: str) -> Plan

# checks/runners/__init__.py
@dataclass(frozen=True)
class Case: id: str; status: str; seconds: float; message: str        # status: passed | failed | skipped
@dataclass
class TestRun:
    ok: bool; cases: list[Case]; output: str; seconds: float
    executed: dict[str, set[int]] | None = None       # repo path -> executed lines; None: this runner cannot tell
    executable: dict[str, set[int]] | None = None
    by_line: dict[str, dict[int, set[str]]] | None = None     # path -> line -> test ids (pytest only)
    broken: str = ""                                  # the runner itself did not start: readable reason
def run(suite: Suite, where: Path, *, coverage: bool, only: Sequence[str] = (), stop_first: bool = False,
        timeout: float, env: Mapping[str, str] = {}) -> TestRun
    # Python programs that a test starts are measured as well. Before a test stops one, and before the run ends, all of them are asked to
    # write down their last lines: a killed program gets no other moment for it
def has_tests(suite: Suite, where: Path) -> bool      # False: no file of its language under its paths yet, so nobody starts it

# checks/copies.py
@contextmanager
def copy(root: Path, tree: str, overlay: Mapping[str, bytes | None] = {}) -> Iterator[Copy]   # Copy: path, env
    # a temporary folder with the files of the tree; dependency folders are linked, other ignored files are copied;
    # links are removed one by one before the folder is deleted, so the originals never suffer

# checks/engine.py
def run_checks(request: Request, note: Callable[[str], None]) -> Report

# checks/report.py
@dataclass
class Step: name: str; ok: bool; facts: dict[str, Any]; failures: list[str]; notes: list[str]; seconds: float; needed: bool = True
@dataclass
class Report:
    ok: bool; change: str; tree: str; key: str; base: str; steps: list[Step]; seconds: float
    interface: dict[str, list[str]]       # added, changed, removed
    tests: list[str]                      # tests that failed on the old code
    test_changes: list[str]; unknown: list[str]; kit: str; owner_skip: str = ""
```

Order: `static`, `unit`, `integration`, `contract`, `proof`, `e2e`, `mutation`. The first step that fails ends the run, and it lists all its failures.

- `static`: findings of every analyser minus `baseline.json`. A finding is identified by tool, rule, path and the text of its line, so moved lines are not new. An analyser that did not run is a failure, never a pass. Rules that fire wherever a thing is used at all (`random`, `path.join`) mark a place and no mistake: they are left out, measured on known projects (`analysers.NOT_USED`). Those of semgrep that are meant for an audit and, as their authors say, seldom right (`csv.writer`) hold nobody (`Finding.holds`): a note names their places in the lines of the change. A program that had no time left gets the hint that the computer may be busy (`proc.BUSY`), for any other one would send the AI to code or settings that are right. An error in a line that the change did not touch may come from a newer analyser or library: then the same analysers look at the code before the change in a copy, and what they find there too is old. Not when the change brings other packages, for those may have caused it. A renamed file keeps its old errors. A key is never in the baseline: in a file of the change it holds, whoever wrote it. In the other files it holds nobody, for that work would not be the task of this chat, and a note names it every time. Comments and settings that keep an analyser silent hold nobody, but the report names them. semgrep starts its core for every file of rules, so it gets those of a language as one JSON file (`tools.in_one_file`). For a change it looks only at the files of the change, for its rules see one file at a time and thousands of others would cost minutes: all of them go in by `--include`, so `.semgrepignore` still counts, and a changed file of a language it knows that it left out is named. Above 100 files, or with names that it would take for patterns, it looks at everything. A rule that forbids what `npm install` writes is left out (`NOT_USED`).
- `unit`, `integration`, `e2e`: at least one test passed, none failed that did not fail before the installation, and the changed lines were executed as the design demands. A test id listed under two levels is a failure.
- `contract`: the interface of the old and the new tree is computed the same way and compared; tests of the level pass.
- `proof`: `fix` and `feature`: old sources, new tests, at least one test must fail that passes with the new sources. One from the baseline counts too: it was mended. `refactor`: all tests pass on the old sources too, and the interface is unchanged.
- Files without line data (browser code, other languages): the file alone is rolled back and at least one test of the level must fail; for a refactoring at least one of up to three broken versions must be caught.
- `mutation`: at most 50 random mutants on changed lines of code; fast tests only; killed / checked ≥ 60%; when there are fewer than five, one may survive, but not the only one: a small new function gives a single break, and tests that only call it notice none.

Which analysers and suites there are: the installer writes down what `install/detect.py` finds. A project may be empty then, or get a second language or a lock file later, and `static` would pass without its analysers. So `newflow done` first compares what `detect` finds now with what it finds in the last commit before the kit, and adds what is new to the end of `config.toml`: not what the file names already, and not what stood there in an earlier commit and is gone, for then the owner allowed that.

A change that needs no test, for example of texts and notes only, gets no report. Before it is committed gitleaks still looks through its files (`static.keys`).

### What a commit takes along

`newflow done` and `newflow pause --branch` commit whatever differs from the last commit. `turn/going.py` says before the checks begin what must not go along and what must not stay behind. Every refusal names the ways out, the harmless one first.

- Files that hold passwords by their name (`gitleaks.env_files`: `.env`, `prod.env`, `.env.local`, but not `.env.example`), when they are new or changed. gitleaks knows the keys of services, not what people make up for their database. The same names are refused at the installation, by `approve --once`, by `git push` and in CI. Two lines in `.gitleaksignore` let them through: `<path>:env-file:1` when the owner says that nothing in the file is secret, and `<commit>:<path>:env-file:1` for one old commit whose passwords have been replaced.
- A repository inside this one that `.gitmodules` does not name (`gitx.lone_repositories`): every clone would get an empty folder.
- Somebody else's work (`going.strangers`): a file that lay in the folder in the same state when this chat began (or at the first hook that came through, when a busy computer cut off the one at the start), that no hook has seen a chat write since the last `done`, and that is not staged. The same holds for an older file that this look does not name, unless git had its content then: git ignored it, and the rule has gone since or the branch is another one. (On Windows a file that somebody moves here keeps its age and is asked about as well.) `git add <file>` says that it belongs to the change. What macOS and Windows leave in a folder (`.DS_Store`, `Thumbs.db`, `desktop.ini`) stands in `.gitignore` since the installation. A file that the hooks have seen, but nobody has seen being written, holds nobody: it goes along, and the result names it for the owner.
- A module that git ignores because of a rule for its folder, such as `lib/` (`going.hidden`), when the code imports it since this change: the tests pass here, and every clone would be broken. The way out is a line such as `!/lib/`, and the refusal names the `.gitignore` in which git listens to it; but when more than code would come along with the folder, for example a table with clients, it is `git add -f <file>`. About a module that is older than the chat `done` asks after that line as well whose it is, for it goes into git for the first time. A rule for the file itself, a line `/<path>` in `.gitignore`, and generated or compiled code are meant so.

What this does not see: without the facts of the hooks nobody can say whose a file is, so nothing is held then (a bare terminal, an IDE that does not trust the folder yet). A file that comes back with `git stash pop` counts as written by the chat. `approve --once` and `pause --branch` do not start gitleaks, for the word of the owner and the way out must not depend on a program that has to be downloaded: `git push` and CI find the keys.

The text of a report has at most 40 lines of 240 characters. The first line of a failure may take 1000 when the failures are few: the way out stands at its end.

### Running in the background

```python
# checks/report.py
@dataclass(frozen=True)
class Request:                            # runs/<id>/request.json, written by `done`
    id: str; root: str; base: str         # base: commit id, "" in a repository without commits
    tree: str                             # work_tree() at the moment of `done`
    change: str                           # fix | feature | refactor
    proof: dict[str, str]                 # file -> test named by the AI, may be empty
    until: float                          # edits up to this moment are covered
    recall: bool                          # memory was asked since the last `done`
    draft: str                            # text of the lesson draft, "" with no_lesson
    no_lesson: str                        # reason, "" with a draft
    message: str                          # commit subject, "" = from the note
    session: str; ide: str
    rules: str = ""                       # commit to take settings and baseline from, "" = main branch (set by `verify --ci`)
    seed: int = 0                         # for the choice of mutants
    strangers: list[str] = []             # files in it that no chat has written, as far as the hooks know; the result names them
```

`newflow done` writes `runs/<id>/request.json` and starts `newflow run-checks <folder>` with `proc.spawn`. That process owns the result: it writes `status.json` (`phase`: `running`, `passed`, `failed`, `stale`, `crashed`; `step`; `pid`; `seen`) and `report.json`; when everything passed and the checked files did not change, it saves the lesson, commits and adds the `settled` row. It gives a sign of life every five seconds, but it counts as lost only when it is gone: a busy computer may leave it without time for minutes. `done` and `done --wait` only wait (up to 100 seconds, less where an IDE cuts commands earlier), print and mark the result as seen. Before they wait they say on stderr that the checks are running and how to get the result, because an IDE may show nothing more.

## 9. Guard

What the guard is for: haste, forgetfulness and shortcuts of an AI or a person in this project, and hostile content of a foreign repository (file names, links, file contents, notes), which must never run code, reach files outside the project or leak a secret. It is not a wall against somebody who rewrites `.git` or the kit itself on purpose: CI repeats every check in a fresh clone and shows the difference.

- Whose settings count: `gitx.ruled` gives the text of `config.toml` or `baseline.json` from the main branch; before the kit has reached the main branch, from the commit that first added the file; never committed, from the working folder. So one edited line in the working folder cannot make new code count as old. `gitx.main_branch`, `gitx.base`, the engine and the git lock read the rules only this way.
- `guard/policy.py: weakened(old: Snapshot, new: Snapshot) -> list[str]`. A snapshot is the text of `config.toml`, `baseline.json` and the CI template. Weaker means: a lower limit, a removed or changed test suite or analyser, a new baseline entry, a changed CI template, `git_lock` switched off, an IDE added to `asked`. Adding a suite or a command that has to run before one (`before`), raising a limit and dropping a baseline entry are free.
- `guard/gitlock.py`: hook `reference-transaction` (state `prepared`, only the main branch; the shell part filters so that other updates cost nothing). Refuses when none of these holds: the commit is already on the main branch of a server (a pushed work branch does not count); it is an ancestor of the old value, or was on the main branch before; the difference needs no tests; there is a passing or owner-skipped report for `code_key` of the new tree. Weakened rules need an approval of exactly this content.
- `git_lock = false` in the settings: no lock in the git hooks and no CI file (those of Graphify stay, they stop nobody), for a project whose main branch other tools move all the time. `newflow done` checks the same as ever, but nothing stops a commit beside it. Like `asked` it counts only when the main branch says so (`gitlock.is_wanted`), and `newflow doctor` names it.
- `guard/push.py`: `pre-push` runs gitleaks over the outgoing commits on every branch, looks for files that hold passwords by their name, and asks the lock when a push goes straight into the main branch of a server.
- `checks/gitleaks.py`: what the installation, `static` and the push check share. gitleaks cannot read files with zero bytes, such as UTF-16 of Windows PowerShell, so it gets copies without these bytes; larger ones than 5 MB are named instead. The project's `.gitleaks.toml` counts only at the installation. Where `.gitleaksignore` is a link, gitleaks is not started: it would follow the link, and no note would name what is hidden there.
- Existing hooks are kept: the original file moves to `<name>.before-newflow` and is called first. A hook that the team keeps in git is never changed: `gitlock.status` names the line that the team adds to it. The folder comes from `git rev-parse --git-path hooks`; a global `core.hooksPath` is never written to.
- `guard/owner.py: confirm(lines: Sequence[str]) -> None`: raises when the process runs inside an AI shell (known environment variables) or without a terminal; otherwise shows the lines and a random code to type.
- `guard/ci.py`: `newflow verify --ci` recomputes everything from the main branch rules and the commit trailers.

Commit trailers written by `done`: `Newflow-Change: fix`, `Newflow-Lesson: L-20261223-1412` or `Newflow-No-Lesson: <why>`, one `Newflow-Proof: <file>=<test>` per named test. The body of `--message` stays above them, its last lines such as `Co-Authored-By:` stand in the same paragraph. What the AI itself begins with `Newflow-` is left out, because GitHub believes these lines.

## 10. Brain

```python
# brain/notes.py
@dataclass
class Note:
    id: str; type: str; status: str; scope: str; date: str; tool: str; ru: str; keywords: list[str]; error: str
    files: list[str]; test: str; helped: int; repeats: str; supersedes: str
    title: str; symptom: str; cause: str; fix: str; failed: str; body: str; path: Path | None; general: bool = False
    superseded_by: str; branch: str; source: str; extra: dict[str, str]       # extra: keys of the owner and of Obsidian plugins, kept as they are
def parse(text: str, path: Path | None = None) -> Note        # tolerant: the owner edits notes in Obsidian
def dump(note: Note) -> str

# brain/search.py
@dataclass(frozen=True)
class Hit: note: Note; score: float; why: str; gone: bool     # why: query | file | error; gone: its files do not exist any more
class Vault:
    def __init__(self, folder: Path, *, general: bool = False, without: str = "") -> None     # without: key of the project whose copies to skip
    def sync(self) -> None                                    # index follows the files by mtime and size; every question does it itself
    def search(self, query: str, limit: int = 3) -> list[Hit]
    def by_file(self, path: str) -> list[Note]
    def by_error(self, output: str, files: Sequence[str] = ()) -> list[Hit]
def vaults(root: Path) -> list[Vault]                         # the one of the project and the general one
def recall(root: Path, query: str, limit: int = 3) -> list[Hit]       # one measure for both, a general note weighs 0.7 and stands below the own ones

# brain/hints.py
def on_edit(root: Path, flow: Flow, session: str, path: str) -> str
def on_failure(root: Path, flow: Flow, session: str, output: str, files: Sequence[str]) -> str
def render(hits: Sequence[Hit], limit: int = 300) -> str

# brain/store.py
def save(root: Path, note: Note) -> Path                      # gives the id, masks secrets, updates supersedes, general copy
def log(root: Path, line: str) -> None
def handoff(root: Path, *, did: str, left: str, next: str, facts: Mapping[str, str], draft: bool) -> Path
def open_handoffs(root: Path) -> list[Note]
def close_handoffs(root: Path, ref: str) -> None
```

`newflow brain check` runs in the background from the start hook when the last run is older than 7 days; `doctor` shows what it found. `doctor` also counts how often `recall` was asked and how often a shown lesson was marked as helpful.

`newflow promote <id>` (owner only) adds one line to `.newflow/rules.md`; the installer puts these lines into the `AGENTS.md` block, and the command shows what the line costs in tokens per chat.

The search of the notes is the measured one. The error lookup and the search of the catalog are better than those of the design; what they are now and how the finished kit did on questions that nobody had seen is in the [measurements](superpowers/specs/2026-12-23-newflow-measurements/README.md).

## 11. Catalog

```python
# catalog/library.py
def ensure(name: str) -> Path             # active version; first call downloads the pinned one, checks its digest, scans it
def active(name: str) -> str | None
def activate(name: str, version: str) -> None
def digest(folder: Path) -> str           # sha256 over sorted "path sha256" lines, independent of archive packing
def switch(versions: Mapping[str, str]) -> None      # one step, which `back` takes back; library/history.json remembers it
def old_texts(name: str) -> dict[str, Path]          # entries held back in the version in use -> the version whose text stands in for them
# catalog/filter.py
def scan(folder: Path, before: Path | None = None) -> list[Finding]   # Finding: path, line, rule, text, weak
# catalog/index.py
@dataclass(frozen=True)
class Entry: kind: str; name: str; description: str; path: Path; source: str; read_only: bool; held: str
def find(query: str, limit: int = 5, kind: str | None = None) -> list[Entry]
def get(name: str, kind: str | None = None) -> list[Entry]
def names() -> dict[str, list[str]]
# catalog/updates.py
def check() -> None                       # background, once a day: what is new for 3 days is downloaded and scanned, not enabled
def versions() -> dict[str, str]          # newer than ours and ready for the owner's decision
def waiting() -> str                      # the same as a line, for `doctor`
def start_line() -> str                   # the same for the AI to pass on, at most once a day
def notable(name: str) -> dict[str, dict[str, Any]]            # releases that still wait, or whose tag was moved
```

New releases are asked for with `git ls-remote --tags`: the API of GitHub answers 60 questions an hour for the whole computer, and other programs use them up. The three days count from the moment this computer has seen the commit behind a tag, not from the date of the release, so a tag that is moved later waits anew. Downloads and the command that renews the kit name the commit, never the tag.

`NEWFLOW_SOURCE_ECC` and `NEWFLOW_SOURCE_PONYTAIL` name a local folder to take instead of the download; the digest check stays. `NEWFLOW_GRAPHIFY` names the Graphify program.

## 12. Tests of the kit

`tests/unit`, `tests/integration`, `tests/contract`, `tests/e2e`, plus `tests/live` (needs real IDE programs, never part of the normal run). Markers outside the default run: `network` (downloads), `perf` (time limits, which mean nothing on a busy machine). Threshold tests that need the ECC texts take them from `NEWFLOW_SOURCE_ECC` and are skipped with a clear reason without it; CI provides it.
