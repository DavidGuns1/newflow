# NEWFLOW Build Plan

> **For agentic workers:** the coordinator dispatches one specialist per task through the `fix-loop` skill; each task is done test first (`superpowers:test-driven-development`). Checkboxes track the state.

**Goal:** a kit that one phrase installs into any AI IDE: rules, specialists on request, six mandatory kinds of tests, a project memory that teaches itself.

**Architecture:** one Python command, `newflow`, without runtime dependencies. IDE hooks call it, git hooks call it, the AI calls it. Everything it knows lies in files under git (`brain/`, `.newflow/`) or in a rebuildable state folder. Modules, signatures and data formats: [docs/architecture.md](../../architecture.md).

**Tech Stack:** Python 3.11+, SQLite FTS5, git; tests of the kit: pytest, coverage, ruff, mypy; third-party programs called from outside: gitleaks, semgrep, ruff, mypy, Graphify.

**Spec:** [2026-12-23-newflow-design.md](../specs/2026-12-23-newflow-design.md) (Russian). Measured algorithms: [2026-12-23-newflow-measurements](../specs/2026-12-23-newflow-measurements/README.md).

## Global Constraints

- Everything in `docs/architecture.md` sections 1 and 2 (no runtime dependencies, three operating systems, separate home for every test and probe, no swallowed errors).
- Always-on text in a project: at most 1500 tokens. Start answer 150, one lesson hint 300, 900 per chat, first-search map answer 500.
- Hook: median at most 0.2 s on a free machine, hints dropped after 2 s. `done` waits at most 100 s per call, a run lasts at most 15 minutes.
- Thresholds: unit 80% of changed lines, integration and E2E one changed line per changed file, mutation 60% killed, 50 mutants, one survivor allowed below five.
- Third-party content is pinned by version and digest. A new version is never enabled without the owner's confirmation.
- Global IDE settings are never changed. Foreign files are backed up before a change and restored by `uninstall`.
- Code, comments, commits, output for the AI: English. Text for the owner: Russian.
- Commit messages: `feat:`, `fix:`, `test:`, `docs:`, `chore:`; last line `Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>`.

## Briefs

One agent gets 2 to 4 items of one zone. Large tasks are cut by files: 1a (`paths`, `textio`, `config`, `mask`, `tokens`, `cli`), 1b (`proc`, `gitx`, `flow`, placeholders); 2a (Claude Code, Cursor, entry, handlers), 2b (Codex, OpenCode, custom, fake model server); 4a (installer, pieces, detection), 4b (doctor, texts); 8a (draft, done, finish), 8b (pause, start, lock); 10a (pytest, command, JUnit, LCOV), 10b (JavaScript runners); 12a (Python, SQL, comparison), 12b (JavaScript, after Task 9); 15a (policy, git lock, push), 15b (owner commands, CI). At most three writers at once. Review per stage.

An agent works in its own worktree, stages named paths only, commits there and never pushes. The coordinator merges, runs the whole suite, compares the owner's global files with the saved hashes.

## Review Focus

1. A project path or file name with spaces and Russian letters, and a Windows console that is not UTF-8: every command and hook works. (Tasks 1, 4, 8)
2. A project that already has its own `.claude/settings.json` hooks, husky, `CRLF` files: they keep working, and `uninstall` gives back the same bytes. (Tasks 4, 15)
3. A run that is killed in the middle, or a computer that is switched off: nothing half committed, the next start says what happened, the original `node_modules` is never deleted through a link. (Tasks 8, 13)
4. Tests that hang or leave a server running: the time limit kills the whole process tree. (Tasks 1, 10)
5. Two chats in one folder and parallel hook calls: no lost edits, no two runs at the same time, no `database is locked`. (Tasks 1, 8)

---

## Stage 1. Skeleton

### Task 1: Core

**Files:** create `src/newflow/{__main__,cli,paths,textio,config,proc,gitx,flow,mask,tokens}.py`, tests under `tests/unit` and `tests/integration`. The coordinator has already added `pyproject.toml`, `LICENSE`, empty packages, `errors.py`, `tools/sandbox.py` and `tests/conftest.py`.
Placeholders so that other tasks can be merged in any order, each a working function that does nothing: `brain/hints.py` (`on_edit`, `on_failure` return `""`), `turn/lock.py` (`on_stop` returns `Reply()`), `turn/start.py` (`summary` returns `""`), `checks/baseline.py` (`make(root, config) -> dict` returns `{"version": 1, "commit": head, "findings": [], "tests": []}`), `catalog/updates.py` (`check`, `start_line`), `guard/gitlock.py` (`install`, `remove`, `status`), `ides/__init__.py` with the dataclasses of architecture section 6.

**Interfaces:** produces architecture section 5, and `config.py`:

```python
@dataclass(frozen=True)
class Suite:
    runner: str                       # pytest | vitest | jest | node | playwright | command
    paths: tuple[str, ...] = (); exclude: tuple[str, ...] = (); cwd: str = "."
    python: str = ""                  # how to start Python, "" = find out
    command: str = ""; junit: str = ""; lcov: str = ""          # for runner "command"
    before: tuple[str, ...] = ()      # commands to run first, e.g. a build
    env: tuple[str, ...] = ()         # "NAME=value"
@dataclass(frozen=True)
class Analyser: tool: str; cwd: str = "."; paths: tuple[str, ...] = (); command: str = ""   # ruff mypy tsc eslint semgrep gitleaks command
@dataclass(frozen=True)
class Limits: unit_lines: int = 80; mutation_killed: int = 60; mutants: int = 50; minutes: int = 15
@dataclass(frozen=True)
class Config:
    main: str = ""; language: str = "ru"; share: bool = True; brain_in_git: bool = True
    limits: Limits = Limits(); static: tuple[Analyser, ...] = ()
    unit: tuple[Suite, ...] = (); integration: tuple[Suite, ...] = (); contract: tuple[Suite, ...] = (); e2e: tuple[Suite, ...] = ()
    ci_setup: tuple[str, ...] = ()
def load(root: Path) -> Config | None        # None: the kit is not installed here
def parse(text: str) -> Config               # NewflowError names the wrong key or type; unknown keys are errors
def dumps(config: Config) -> str             # parse(dumps(c)) == c
@dataclass(frozen=True)
class Machine: updates: str = "ask"          # ask | off
def machine() -> Machine
```

`cli.py`: `COMMANDS: dict[str, tuple[str, str]]` (name → module, one-line help); a command module has `add_arguments(parser)` and `run(args) -> int`. `newflow hook <ide>` is dispatched before argparse is imported. stdout and stderr are switched to UTF-8 with `errors="replace"`. `NEWFLOW_DEBUG=1` prints tracebacks.

- [ ] Tests, written first:
  - `paths`: `find_root` from a nested folder, from a linked worktree, outside git; `common_dir` equal for a repository and its linked worktree; no subprocess is started (`subprocess.Popen` patched to fail).
  - `textio`: `drop_block(put_block(t, body, s, e), s, e) == t` for texts with and without a final newline, empty, `\r\n`; second `put_block` with the same body changes nothing; `write_text` leaves the old file whole when the write fails; `tomllib.loads(dump_toml(d)) == d` with Russian text, quotes, backslashes, arrays of tables.
  - `proc`: exit code and mixed output; missing program gives 127; time limit kills a child of the child (a script that starts a sleeping grandchild; `alive(grandchild)` becomes false); `spawn` survives the parent (parent process exits, the file written later by the child appears); a `.cmd` program runs by its bare name on Windows.
  - `gitx`: Russian and spaced file names come back unquoted in `files`, `diff`; `work_tree` contains untracked files, not ignored ones, and leaves `git status` and the real index unchanged; `diff` line numbers for added, changed, deleted, renamed, binary files; `base` for: on main, on a branch, main moved ahead, an install commit on a branch; `code_key` equal after a change in `brain/` only; `commit` works without `user.name`.
  - `flow`: 8 processes add 50 rows each at the same time, 400 rows arrive; `edits` drops paths edited before `settled.until`; a database from a newer version of the kit gives a readable error.
  - `mask`: GitHub, AWS, OpenAI, Telegram bot, JWT, private key block, `password=...`, `postgres://user:pass@host`; ordinary text and hashes of commits stay.
  - `cli`: unknown command exits 2 and lists the commands; `NewflowError` prints message and hint, exits 1; Russian output works with `PYTHONIOENCODING=cp866`.
- [ ] Implement, run `pytest`, `ruff check`, `mypy src`, commit.

### Task 2: IDE adapters and hooks

**Files:** `src/newflow/ides/{__init__,claude,codex,cursor,opencode,custom}.py`, `src/newflow/hooks/{entry,handlers}.py`, `src/newflow/data/opencode.js`, tests; `tests/live/` with a fake model server.
**Consumes:** Task 1. **Produces:** architecture section 6. Vendor docs are saved in the scratch folder `recon/docs` (`claude-hooks.md`, `codex-hooks.md`, `cursor-hooks.md`, `cursor-3p-hooks.md`, `opencode-*.md`).

- Claude Code: `.claude/settings.json`: `SessionStart`, `PostToolUse` (`Edit|Write|NotebookEdit|Bash|PowerShell|Grep|Glob`), `PostToolUseFailure` (`Bash|PowerShell`), `Stop`; shell form of the command, because Cursor reads the same file; `permissions.allow` for the AI commands of `newflow` and for `graphify query|def|callers`, never for owner commands. A payload with `cursor_version` is ignored.
- Codex: `.codex/hooks.json` and `.codex/rules/newflow.rules` (the AI commands may leave the sandbox: `done` writes to `.git` and to the home folder); edits arrive as `apply_patch`.
- Cursor: `.cursor/hooks.json` with `loop_limit` 3 or more; a return is `followup_message`.
- OpenCode: a plugin with both plugin formats, version 1 and 2; it only translates events into the JSON of `newflow hook opencode` and puts the answers back.
- Custom: `~/.newflow/adapters/<name>.toml` describes files to write, names of events, paths of fields and answer templates; the format is documented in `docs/adapters.md`.

- [ ] Tests first:
  - for each IDE the sample payloads of its documentation give the right `Event`, and the answer has exactly the documented shape;
  - `apply_patch` with add, update, move and delete gives all paths;
  - Cursor payload to `newflow hook claude`: no output, no rows;
  - a broken payload, an unknown event, a project without the kit: exit 0, no output, an error record only for the broken payload;
  - a file written by a shell command counts as an edit of this chat; a file changed by the owner between two commands, and files that arrive with `git pull`, do not;
  - the first search gets the map answer (a fake `graphify` on PATH that is fast, slow, broken): fast in the same call, slow in the next call, broken never;
  - 20 parallel hook calls lose nothing; the hook imports neither argparse nor urllib nor tomllib when it has nothing to say (`python -X importtime`).
- [ ] Implement, measure the hook, commit.

### Task 3: Library and tools

**Files:** `src/newflow/catalog/{library,filter}.py`, `src/newflow/tools.py`, `src/newflow/data/pins.json`, tests.
**Produces:** `library.ensure/active/activate/digest`, `filter.scan`, and

```python
# tools.py
def gitleaks() -> Path                         # home()/bin, pinned release for this system, SHA-256 checked, downloaded once
def python_tool(name: str) -> list[str]        # command line of a pinned tool through uv: ruff, mypy, semgrep
def semgrep_rules(languages: Iterable[str]) -> list[Path]     # rule packs cached in library("semgrep")
def quiet_env() -> dict[str, str]              # semgrep and graphify: no telemetry, no version check, no files in the home folder, GRAPHIFY_NO_AUTO_REFRESH=1
def graphify() -> Graphify | None              # .path, .version, .has_lookup (def/callers exist)
```

- Pins: ECC `v2.2.3`, Ponytail `v5.4.0`, Graphify `0.9.132`, gitleaks `8.30.1`, semgrep `1.190.0`, current ruff and mypy. ECC keeps only `agents`, `skills`, `commands`, `rules`, `LICENSE`; Ponytail `AGENTS.md`, `skills`, `LICENSE`.
- Filter rules: `FIRST` and `WIDER` hold back, `WEAK` only reports (`update_filter.py` in the measurements). With `before`, only new lines are looked at.

- [ ] Tests first: digest does not depend on archive order; a wrong digest or SHA-256 activates nothing and leaves no half folder; an archive member with `..` or an absolute path is refused; `scan` finds the 5 obvious and 8 of the 10 attacks of the second list and stays silent on `rm -rf` (weak); an interrupted download is repeated; marked `network`: the real pins download and match.
- [ ] Implement, commit.

### Task 4: Installer, doctor, first texts

**Files:** `src/newflow/install/{installer,pieces,detect,doctor,block}.py`, `src/newflow/commands/{install,uninstall,doctor}.py`, `src/newflow/data/block.md`, `INSTALL.md`, `README.md`, tests.
**Consumes:** Tasks 1 to 3. **Produces:** `installer.install(root, *, dry_run, private_brain) -> list[str]`, `installer.uninstall(root, *, dry_run) -> list[str]`, `doctor.checks(root) -> list[Check]`, `detect.config(root) -> Config`.

- Order of `install` as in the design, section 4: git, keys to `.gitignore` (gitleaks), commit of what was there, pieces of all four IDEs, `AGENTS.md` block, `CLAUDE.md` import, `.newflow/`, `brain/`, baseline, commit of the kit, Graphify map and its git hooks, git lock last.
- `detect` writes suites for the folders `tests/unit`, `tests/integration`, `tests/contract`, `tests/e2e` even when they do not exist yet; an existing flat `tests/` becomes unit without those folders. Python: pytest, ruff, mypy; JS/TS: vitest or jest when present, tsc with a `tsconfig.json`, eslint with a config; semgrep and gitleaks always; web projects: Playwright.
- `INSTALL.md`: for the AI, at most 1200 tokens, exact commands for PowerShell and for a POSIX shell, the section for an unknown IDE, what to tell the owner (in Russian).

- [ ] Tests first:
  - empty folder; project with commits; project with uncommitted files; no git; each on a path `Мой проект`;
  - second `install`: no file changes, no commit; `--dry-run`: no change at all;
  - a clone on another machine: only machine parts and git hooks, no commit;
  - existing `.claude/settings.json` with own hooks, `AGENTS.md`, `CLAUDE.md` with `\r\n`, `.gitignore`: kept, and `uninstall` returns the same bytes for each; when the owner edited the file afterwards, only our part goes;
  - invalid JSON in `.claude/settings.json`: refused with the file name, nothing written;
  - a file with a key goes to `.gitignore` and is named in the report;
  - `doctor`: every check has a failing example (missing hook file, block over 1500 tokens, no tests of a level, hook errors, old Graphify).
- [ ] Implement, commit.

### Task 5: Stage 1 proof and publication

- [ ] `tests/e2e/test_install.py`: build the wheel, install it with uv into the sandbox, run `install`, `doctor`, a hook call for each IDE, `uninstall` through the real command.
- [ ] `.github/workflows/ci.yml`: ruff, mypy, all tests on Windows, macOS, Linux with Python 3.11 and 3.13.
- [ ] Look through every file for private data, create the public repository `newflow`, push, wait for green CI. Follow `INSTALL.md` literally in a clean sandbox.

## Stage 2. Learning center

### Task 6: Notes, storage, views

**Files:** `src/newflow/brain/{notes,store,views,check}.py`, `src/newflow/commands/brain.py`, tests. **Produces:** `notes.*`, `store.*` of architecture section 10, `views.write(root)`, `check.run(folder) -> list[str]`.

- File name `<id>-<slug of the title>.md`; ids `L-`, `D-`, `H-` + `YYYYMMDD-HHMM`, `-2` and so on when taken. Header as in the design, section 9, plus `aliases: [<ru>]`, `repeats`, `supersedes`, `superseded_by`. `mask` runs over every field before writing.
- General copy: no paths, no project name, no commit; `files` and `test` empty.
- `Lessons.base`: valid by the saved Bases syntax (`recon/docs/bases-syntax.md`): active, unfinished, outdated.

- [ ] Tests first: `parse(dump(n)) == n` for notes with colons, quotes, `#`, brackets and Russian text in every field; notes after an Obsidian edit (block lists, reordered keys, extra keys, `\r\n`) parse and extra keys survive a rewrite; two notes in one minute get different ids; a superseded note gets `status: outdated`; a token in the text is masked in the project note and in the general copy; the general copy has no path and no project name; `check` finds a dead link, a missing file, a double.
- [ ] Implement, commit.

### Task 7: Search, recorded errors, hints

**Files:** `src/newflow/brain/{search,errors,hints}.py`, `src/newflow/commands/recall.py`, tests. **Consumes:** Task 6.

- Algorithms and weights exactly as measured (`hard_vault.py`, `blind_recall.py`, `error_signature.py`): one FTS query per word, BM25 summed, times the number of words found; Russian stems of 7 letters; errors: 70% of the words within a window of twice their number, last 300 lines, an error of more than 3 notes needs a file match, anchor index of the rarest words.
- Order: project notes first; a note of another project below them until it has helped; `helped` lifts; missing files lower and add "check: its files are gone"; outdated notes never come.

- [ ] Tests first: the measured set gives at least 85% top 3 with the small model's queries at 1,000 notes with siblings, and errors 9 of 10 with 0 of 30 false; a changed, added, deleted note file is seen by the next `search`; a broken index file is rebuilt; `on_edit`: more than 3 lessons give one line with the count; the same note never comes twice in a chat; the sum of a chat stops at 900 tokens; `recall` without matches says so in one line; marked `perf`: at 10,000 notes a search under 100 ms, an error lookup under 1 s.
- [ ] Implement, commit.

### Task 8: End of a turn

**Files:** `src/newflow/turn/{draft,done,pause,start,lock,finish}.py`, `src/newflow/commands/{done,pause,start,run_checks}.py`, tests. **Consumes:** Tasks 1, 6, 7; `checks.engine.run_checks` (Task 14, until then a function that returns an empty passing report).

- `recall` and `done` create `.newflow/local/lesson.md` when it is missing. Header: `change` (fix, feature, refactor), `note` (lesson, decision), `scope`, `ru`, `keywords`, `error` (failures of this chat are listed in a comment), `helped` (shown notes are listed), `repeats`, `supersedes`, `proof`. Flags of `done` win over the header.
- `done` checks everything at once and names every problem: no `recall` since the last `done` (only for executable code), missing or wrong fields, more than 120 words, no Russian in `ru` and `keywords`, detached HEAD, unfinished merge conflict, nothing to check.
- Background run, result, commit: architecture section 8. `done --wait` returns 3 while it runs.
- `pause --did --left --next [--branch NAME]`; the lock saves a draft after 3 returns in one answer; three failures of one level in a row save a draft and end the attempts.
- `lock.on_stop`: files edited by this chat after `settled_at`, still different from the base, and of a kind that needs checks.

- [ ] Tests first:
  - chat without edits: silence; edit and stop: returned; three returns, then a draft and release; next answer counts again; `done` and `pause` release; an edit undone by hand releases; docs only: silence;
  - `done` commits exactly the checked files and the notes; a file changed during the run gives `stale` and no commit; a project commit hook that rewrites a file is explained;
  - killed background process: `done --wait` says so and a new `done` works; two `done` at once share one run;
  - `pause --branch wip/x`: folder back to the last commit, `start` names the branch, switching back restores every byte;
  - result nobody waited for is shown by `start` once.
- [ ] Implement, commit.

## Stage 3. Tests

### Task 9: What changed and what it requires

**Files:** `src/newflow/checks/{lexer,changes,plan}.py`, tests. **Produces:** `collect`, `make`, and `lexer.tokens(text: str, language: str) -> list[Token]` (`kind`: name, number, string, template, regex, op, comment, space, newline; `text`, `start`, `line`).

- Comment-only: equal token streams without comments and spaces (Python: `ast` equal, docstrings count as comments). Types only: `.d.ts`; Python `ast` without annotations equal; TS: tokens equal after removing `type`/`interface` declarations and annotations, in doubt `code`. Dependencies only: manifest equal without its dependency tables, and lock files.
- Tool settings (`pyproject.toml` apart from dependencies, `tsconfig*.json`, `*.config.{js,ts,mjs,cjs}`, `Dockerfile`, CI files, `.editorconfig`) are `service`; settings read by the program are `settings`; `.sql` and migration folders are `migration`.

- [ ] Tests first: one example per kind and per language; a comment inside a string is code; `//` in a URL string, regex after `return`, nested template literals, JSX text with an apostrophe; a test file by folder and by name for Python, JS, Go, Java; removed, skipped (`skip`, `xit`, `@pytest.mark.skip`, `.only`) and rewritten tests are listed; requirement table of the design row by row.
- [ ] Implement, commit.

### Task 10: Runners

**Files:** `src/newflow/checks/runners/{__init__,pytest,vitest,jest,node,playwright,command,junit,lcov,istanbul,v8}.py`, `src/newflow/data/v8lines.mjs`, tests with tiny sample projects in `tests/samples/`.

- pytest: `coverage run` with our own rcfile (`patch = subprocess`, `dynamic_context = test_function`, `relative_files`), JUnit XML; interpreter: config, else `uv run python` with `uv.lock`, `poetry run python` with `poetry.lock`, `.venv`, `python`.
- vitest, jest: JSON coverage in Istanbul format; node: `--test` with JUnit and LCOV reporters; Playwright: JSON reporter, and for node processes `NODE_V8_COVERAGE` turned into source lines by `v8lines.mjs` (source maps through `node:module`).
- command: exit code, optional JUnit and LCOV files, `executed = None` without LCOV.

- [ ] Tests first, for each runner against its sample project: all pass; one fails (id and message arrive); none found (`cases == []`, not ok); syntax error (`broken` set); executed lines of one known function are exactly the expected set; hanging test is killed and named; Russian test name and path.
- [ ] Implement, commit.

### Task 11: Static analysis and baseline

**Files:** `src/newflow/checks/{static,baseline}.py`, tests. **Produces:** `static.run(root, config, base) -> Step`, `static.findings(root, analysers) -> list[Finding]`, `baseline.make(root, config) -> dict`, `baseline.load(text) -> Baseline`.

- Analysers run in parallel. gitleaks looks at the working files; its findings are never forgiven by the baseline.
- [ ] Tests first: an old error is not reported, the same error on a new line is; an old error whose line moved is not; a second copy of an old error is; analyser missing, crashed or without network gives a failed step with the reason; a test key in a file is found and masked in the report; failing tests before the installation land in the baseline.
- [ ] Implement, commit.

### Task 12: Contract

**Files:** `src/newflow/checks/contract/{__init__,python,javascript,sql}.py`, tests. **Produces:** `snapshot(read: Callable[[str], bytes | None], paths: Iterable[str]) -> dict[str, Entry]` (`Entry`: `kind`, `signature`, `about`, `where`), `compare(old, new) -> Diff` (`added`, `changed`, `removed`, `undescribed`), `step(...) -> Step`.

- Python: public functions, classes, methods with parameters; argparse, click, typer; FastAPI, Flask, Django routes; SQLAlchemy and Django models. JS/TS: exports with parameters; commander, yargs; Express, Next.js (`pages/api`, `app/**/route`), NestJS. SQL: `create table`, `alter table`; Prisma schema.
- A new or changed route or command needs a description: docstring, comment above it, or a line in `.newflow/contract/manual.toml`. A changed entry needs a test of the contract level that names it or runs its lines.

- [ ] Tests first: one sample per framework with the exact entries; a changed default value, a renamed parameter, a removed route; private names are ignored; a file that does not parse is named in the step; an unknown framework is visible in the report as "found: nothing" and `manual.toml` counts.
- [ ] Implement, commit.

### Task 13: Copies, proof, mutation

**Files:** `src/newflow/checks/{copies,proof,mutants,mutation}.py`, tests. **Consumes:** Tasks 9, 10.
**Produces:** `copies.copy`, `proof.step(...) -> Step`, `mutants.make(text, language, lines, seed) -> list[Mutant]` (`line`, `old`, `new`, `text`), `mutation.step(...) -> Step`.

- Own mutator instead of Stryker and universalmutator: comparisons, `and`/`or`, `not`, arithmetic, numbers, booleans, strings, `return`, removed call. Python positions come from `ast`, other languages from the lexer. A mutant that does not parse is not counted.
- Before the first mutant the unchanged copy must pass; a copy whose sources are not the ones being executed is reported as such (editable installs, workspaces). Python mutants run only the tests that execute the line; workers: 4, or 1 when the unchanged copies fail side by side.

- [ ] Tests first: after `copy` the original dependency folder has the same files, also when the body raises, also on Windows with junctions; overlay with `None` removes a file; weak tests give survivors with line and change, strong tests kill at least 60%; fewer than five mutants, one survivor: pass; a hanging mutant counts as killed after its time limit; `fix` without a failing old test fails with a clear text; refactoring with changed behaviour fails; style file: the named test, or any test that fails when the file is rolled back.
- [ ] Implement, commit.

### Task 14: Engine and report

**Files:** `src/newflow/checks/{engine,report}.py`, tests. **Consumes:** Tasks 9 to 13. **Produces:** `run_checks`, `report.render(report) -> str` (for the AI, at most 40 lines), JSON.

- [ ] Tests first: the order and the stop at the first failure with all its failures listed; requirement table end to end on sample projects in Python and TypeScript; one test under two levels; zero tests; a baseline test that fails holds nobody; 15 minutes over gives a clear result; settings come from the main branch, strengthening changes count at once.
- [ ] Implement, commit.

### Task 15: Guard, owner commands, CI

**Files:** `src/newflow/guard/{policy,gitlock,push,owner,ci}.py`, `src/newflow/commands/{verify,approve,promote}.py`, `src/newflow/data/ci.yml`, tests. **Produces:** architecture section 9.

- [ ] Tests first:
  - refused on main: commit, `--no-verify` commit, fast-forward merge, merge commit without a report; allowed: work branch, `git pull`, merge after a report, docs only, `reset` back, amended message, first commit;
  - husky and own hooks still run; `uninstall` restores them; the shell part starts no Python for other branches;
  - a lower limit, a removed suite, a new baseline entry, a changed CI file: refused until `approve`; added suite: accepted;
  - `approve`, `promote`, `update`, `uninstall` inside an AI shell or without a terminal: refused; with a wrong code: refused;
  - `approve --once` lets exactly this content pass and writes the reason to `brain/log.md`;
  - a key in an outgoing commit stops `git push` on any branch;
  - `verify --ci`: green for an honest pull request, red for a forged report, for weakened rules, for an owner skip.
- [ ] Implement, commit.

## Stage 4. Catalog

### Task 16: Find, show, map, the two subagents

**Files:** `src/newflow/catalog/index.py`, `src/newflow/commands/{find,show,map}.py`, `src/newflow/data/{specialist,reviewer,flow}.md`, subagent pieces in the four adapters, tests. **Consumes:** Tasks 2, 3.

- Weights as measured (`catalog_search.py`). `read_only`: no writing tool in the role. ECC memory skills answer "use NEWFLOW memory". Ponytail skills and `library/own` are in the same index.
- [ ] Tests first: the two measured query sets: top 5 at least 90%; exact name works for all entries; a name in two kinds asks for `--kind`; an ECC file that refers to another by name is found by that name; a held entry is not shown and `doctor` says why; subagent files are valid for each IDE; `flow` at most 400 tokens.
- [ ] Implement, commit.

### Task 17: Updates that ask

**Files:** `src/newflow/catalog/updates.py`, `src/newflow/commands/update.py`, tests. **Consumes:** Tasks 3, 15, 16.

- [ ] Tests first (fake release list): younger than 3 days: nothing; older: downloaded, scanned, not enabled, one line at start at most once a day; `update` with the right code enables, keeps the old version, renews the `AGENTS.md` block; a suspicious entry stays at its old text; `--accept`; `--rollback`; no network: silence and a line in `doctor`; `updates = "off"`: no request at all.
- [ ] Implement, commit.

## Stage 5. Proof

### Task 18: Real IDE programs

- [ ] Claude Code, Codex and OpenCode run against the fake model of Task 2 in the sandbox: hooks fire, a hint arrives in the next request, an edit without `done` is returned, `done` releases, at most three returns.
- [ ] Claude Code with the real model (`--setting-sources project`) on a sample project: the full circle from the phrase to a committed lesson.
- [ ] VS Code with its own data and extension folders: the same circle in the window, with screenshots.

### Task 19: Acceptance

- [ ] New blind sets (40 catalog queries, 60 memory questions with a small model, 40 failures) and the table of the design, section 12, with real numbers.
- [ ] Dead ends on a sample project: pause and another task, red old tests, empty project, style refactoring, changed tests, merge with foreign changes.
- [ ] `promote`, the weekly `brain check` and the usefulness counter in `doctor` work on the sample project.
- [ ] The kit passes its own `newflow done` in a clone.
- [ ] README, design and architecture agree with what was built; deviations are listed for the owner.
