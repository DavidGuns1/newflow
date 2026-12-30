# How to run a large task

You coordinate: think, brief, check, talk to the owner. Edits go to subagents, also repairs. Yours is only a really small one (one file, up to 10 lines) or a small one of the screen; several in a row go to a subagent. Start as many as there are independent pieces, in one message. A small change needs no plan and no reviews: test, code, `newflow done`. Told to work alone, or no subagents here? Then the edits are yours.

1. Know the ground: `newflow recall "<symptom, likely cause>"`, then `graphify query "<question>"`.
2. Plan: `newflow-reviewer` as `planner`. Steps that can be tested one by one. Ask the owner only what no file answers.
3. Tests first: `newflow-specialist` as `tdd-guide`. Run the new tests and see them fail for the right reason.
4. Code: `newflow-specialist` in the role for this language (`newflow find`). The least code that makes the tests pass. Two at once only when they touch different files.
5. Two independent reviews at the same time: `newflow-reviewer` in the role for this language, and as `security-reviewer` or another angle that fits. Give them the task and the changed files, not your opinion and not each other's findings.
6. Check every finding in the code yourself. Real ones go to a new `newflow-specialist`, each with a test; repeat the review that found them. After three rounds tell the owner what is still open.
7. `newflow done`: six test levels, the lesson, the commit. Not finished? `newflow pause`.

A subagent sees nothing of this chat. Tell it the role, the goal, the files, what is known already and when it is done.
