# Install NEWFLOW

For the AI that was given this link. Do all steps yourself, in the folder of the owner's project, without asking. Talk to the owner in Russian. You need no copy of this repository. Did you clone it into the project to read it? Delete that clone before step 2.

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

Run `newflow install` and give it 10 minutes: it downloads programs and runs the tests of the project once. It has finished when it says `NEWFLOW 0.1.0 is installed in this project`. Cut off, exit code 1, `NOT FINISHED` or `missing:` in its report? Run it again; what is named twice has to be repaired first. It commits the project as it was, then its own files. It never changes global settings of an IDE; `newflow install --dry-run` only shows what would change. Keep every line that starts with `OWNER:`, of every run, for the end.

## 3. What is left

Below that line `newflow install` prints what is left: the first tests, a check, what to tell the owner. Do all of it; `newflow show install` prints it again.

## `newflow` is not found after the installation

`uv tool dir --bin` prints its folder. Put that folder on PATH as in step 1, or call the program by its full path. Hooks call `newflow` by its name: repeat the last line of step 1 and restart the IDE.

## Another IDE than Claude Code, Codex, Cursor, OpenCode

Find four answers in the documentation of your IDE: where do its rules live, where its hooks, where its subagents, can a hook send the AI back to work? Write them to `~/.newflow/adapters/<ide>.toml` in the format of [docs/adapters.md](https://raw.githubusercontent.com/DavidGuns1/newflow/v0.1.0/docs/adapters.md), then repeat step 2, and `newflow doctor` shows whether it has worked.
