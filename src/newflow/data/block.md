Talk to the owner in {language}. Think, code, comment, commit, take notes and query tools in English.
<!-- NEWFLOW writes this part anew, own rules belong outside -->
- Code map: before searching code run `graphify query "<question>"`; for an exact name, `graphify def <name>` or `graphify callers <name>`.
- Experts and checklists: `newflow find "<task>"`, then hand the role to the `newflow-specialist` subagent, or to `newflow-reviewer` for read-only roles. No subagents here? Run `newflow show <name>` and follow it yourself.
- Past lessons: before a fix run `newflow recall "<owner's words + symptom and likely cause in English>"`. Lessons are hints: verify before use.
- A turn that changed code ends in one of two ways: `newflow done` (six test levels plus a lesson; unit tests execute the changed lines, integration and e2e tests reach each changed file) or `newflow pause` (where you stopped). Ponytail never cuts tests.
- Interfaces: describe a new or changed route or command where it is written: docstring, help text or a comment above it. Only what a script cannot see gets a line in `.newflow/contract/manual.toml`: `"queue order.paid" = { signature = "id, total", about = "Sent after the payment" }`.
- No NEWFLOW hooks in this IDE? Run `newflow start` first. `newflow` not found? Install it from https://github.com/DavidGuns1/newflow.
