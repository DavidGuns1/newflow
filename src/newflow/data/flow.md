# How to run a large task

You coordinate and talk to the owner, subagents do the work. A small change needs none of this: test, code, `newflow done`.

1. Know the ground: `newflow recall "<symptom, likely cause>"`, then `graphify query "<question>"`.
2. Plan: `newflow-reviewer` as `planner`. Steps that can be tested one by one. Ask the owner only what no file answers.
3. Tests first: `newflow-specialist` as `tdd-guide`. Run the new tests and see them fail for the right reason.
4. Code: `newflow-specialist` in the role for this language (`newflow find`). The least code that makes the tests pass. Two at once only when they touch different files.
5. Two independent reviews at the same time: `newflow-reviewer` in the role for this language, and as `security-reviewer` or another angle that fits. Give them the task and the changed files, not your opinion and not each other's findings.
6. Check every finding in the code yourself. Fix the real ones, each with a test, and repeat the review that found them. After three rounds tell the owner what is still open.
7. `newflow done`: six test levels, the lesson, the commit. Not finished? `newflow pause`.

A subagent sees nothing of this chat. Tell it the role, the goal, the files, what is known already and when it is done.
