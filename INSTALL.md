# Install NEWFLOW

For the AI that was given this link. Do all steps yourself, in the folder of the owner's project, without asking. Talk to the owner in Russian.

## 1. The program

git 2.34 or newer must be there. Missing? `winget install Git.Git` on Windows, `xcode-select --install` on macOS. PowerShell:

```powershell
uv --version   # fails? powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
$env:Path = "$HOME\.local\bin;$env:Path"
uv tool install --python 3.13 "git+https://github.com/DavidGuns1/newflow@v0.1.0"
uv tool update-shell   # PATH of new terminals and of the IDE
```

macOS, Linux, Git Bash:

```sh
uv --version   # fails? curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
uv tool install --python 3.13 "git+https://github.com/DavidGuns1/newflow@v0.1.0"
env -u PSModulePath PATH=/usr/bin:/bin "$(command -v uv)" tool update-shell   # the same; "already up-to-date" is fine
```

## 2. The project

Run `newflow install` and give it 10 minutes: it downloads programs and runs the tests of the project once. It has finished when its last line says `NEWFLOW 0.1.0 is installed in this project`. Cut off, exit code 1, `NOT FINISHED` or `missing:` in its report? Run it again; what is named twice has to be repaired first. It commits the project as it was, then its own files. It never changes global settings of an IDE; `newflow install --dry-run` only shows what would change. Keep every line that starts with `OWNER:`, of every run, for step 5.

## 3. Tests

No code yet? Do this step together with the first code; `newflow done` then adds its analysers and the folders of its tests to `.newflow/config.toml`. Otherwise that file lists the command and the folder of every level. Add missing test tools as development dependencies (Python: `pytest` and `coverage>=7.10.3`; JavaScript: vitest or what the project uses; web pages: Playwright), `newflow doctor` names those that are missing. Give every level without a test one simple test that passes:

- static: nothing to write, analysers run by themselves.
- unit: call one function and compare the result, no files, no network.
- integration: two real parts together, for example the code and a temporary database.
- contract: what others rely on, for example the fields of a response or the options of a command.
- e2e: start the program as a user does, go through one scenario, check what the user sees.
- mutation: nothing to write, the kit breaks changed lines and your tests must notice.

From now on git refuses `git commit` on the main branch. Save the tests with `newflow done --change feature --no-lesson "first tests"`.

An interface that a script cannot see, such as a queue, gets a line in `.newflow/contract/manual.toml`: `"queue order.paid" = { signature = "id, total", about = "Sent after the payment" }`.

## 4. Check

Run `newflow doctor`. Repair every `fail`, the line says how. Do what you can about a `warn`.

## 5. Tell the owner, in Russian

- The commands that start the tests of this project.
- Restart the IDE.
- Claude Code asks "Trust this folder in Claude Code?" before the first message: press "Trust folder". In VS Code this is a separate window that can hide behind others; until it is answered the chat hangs on "Starting Claude Code…", and without trust the kit stays silent.
- Codex: type `/hooks` and confirm the hooks, until then Codex skips them without a word.
- Every `OWNER:` line from step 2, every `warn` that is left, and which IDEs `newflow doctor` calls "never run live".

## `newflow` is not found after the installation

`uv tool dir --bin` prints its folder. Put that folder on PATH as in step 1, or call the program by its full path. Hooks call `newflow` by its name: repeat the last line of step 1 and restart the IDE.

## Another IDE than Claude Code, Codex, Cursor, OpenCode

Find four answers in the documentation of your IDE: where do its rules live, where its hooks, where its subagents, can a hook send the AI back to work? Write them to `~/.newflow/adapters/<ide>.toml` in the format of [docs/adapters.md](https://raw.githubusercontent.com/DavidGuns1/newflow/v0.1.0/docs/adapters.md), then repeat steps 2 and 4.
