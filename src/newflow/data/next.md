# What is left to do after `newflow install`

For the AI: do all of it now, without asking. `newflow show install` prints it again.

## 1. Tests

No code yet? Do this step together with the first code; `newflow done` then adds its analysers and the folders of its tests to `.newflow/config.toml`. Otherwise that file lists the command and the folder of every level. Add missing test tools as development dependencies (Python: `pytest` and `coverage>=7.10.3`; JavaScript: `vitest` and `@vitest/coverage-v8`, or what the project uses; web pages: Playwright), `newflow doctor` names those that are missing. Give every level without a test one simple test that passes:

- static: nothing to write, analysers run by themselves.
- unit: call one function and compare the result, no files, no network.
- integration: two real parts together, for example the code and a temporary database.
- contract: what others rely on, for example the fields of a response or the options of a command.
- e2e: start the program as a user does, go through one scenario, check what the user sees.
- mutation: nothing to write, the kit breaks changed lines and your tests must notice.

From now on git refuses `git commit` on the main branch. Save the tests with `newflow done --change feature --no-lesson "first tests"`.

An interface that a script cannot see, such as a queue, gets a line in `.newflow/contract/manual.toml`: `"queue order.paid" = { signature = "id, total", about = "Sent after the payment" }`.

## 2. Check

Run `newflow doctor`. Repair every `fail`, the line says how. Do what you can about a `warn`.

## 3. Tell the owner, in Russian

- The commands that start the tests of this project.
- Restart the IDE.
- Claude Code asks "Trust this folder in Claude Code?" before the first message: press "Trust folder". In VS Code this is a separate window that can hide behind others; until it is answered the chat hangs on "Starting Claude Code…", and without trust the kit stays silent.
- Codex: type `/hooks` and confirm the hooks, until then Codex skips them without a word.
- Every `OWNER:` line of `newflow install`, every `warn` that is left, and which IDEs `newflow doctor` calls "never run live".
