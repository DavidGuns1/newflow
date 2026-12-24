# Describe an IDE that NEWFLOW does not know

For the AI of that IDE. Claude Code, Codex, Cursor and OpenCode are built in. Any other IDE needs one file on this computer:
`~/.newflow/adapters/<name>.toml`, where `<name>` is small latin letters, digits and `-`. Open the documentation of your IDE, do not guess,
and find out: where the project rules live, where the hooks, where the subagents, and whether a hook can send the AI back to work.
Write the file, run `newflow install` in the project, then `newflow doctor`. A mistake is answered with the name of the wrong key.

```toml
title = "Acme Code"
manual_ru = "Acme Code: перезапустите программу и разрешите хуки проекта."  # what the owner does by hand, in Russian

[[files]]                        # what to put into the project
path = ".acme/hooks.json"
how = "json"                     # json: merged into the file; block: a marked part of the file; own: the whole file is ours
body = '''{"hooks": {
  "session_start": [{"command": "newflow hook acme", "timeout": 10}],
  "tool_end": [{"command": "newflow hook acme", "timeout": 10}],
  "turn_end": [{"command": "newflow hook acme", "timeout": 10}]}}'''
[[files]]
path = ".acme/rules.md"
how = "block"
start = "<!-- newflow start -->"
end = "<!-- newflow end -->"
body = "Read AGENTS.md in the root of the project and follow it."
[[files]]
path = ".acme/agents/newflow.md"
how = "own"
body = "Run `newflow show <role>` for the role you were given and follow what it prints."

[events]                         # our word = the name the IDE sends, or a list of names
start = "session_start"          # a chat begins
after = "tool_end"               # a tool has finished; `failed` is for an IDE with an event of its own for failures
stop = "turn_end"                # the AI has finished its answer
[fields]                         # where a value lies in the JSON of the event: a.b is inside a, a.0 is the first of a list
event = "event"                  # needed, like session and cwd
session = "session_id"
cwd = "cwd"
tool = "tool"
paths = "args.path"              # the edited file or a list of them
command = "args.command"
query = "args.pattern"
output = "result.text"
failed = "result.code"           # an exit code or an error text; empty, false and 0 mean success
again = "continued"              # true when this end follows a return of ours
[tools]                          # what the IDE calls its tools
edit = ["edit_file", "write_file"]
shell = "run"
search = "search"
[answers]                        # what the hook prints, by our word for the event; {text} is what NEWFLOW has to say
start = '{"context": "{text}"}'
after = '{"context": "{text}"}'
stop = '{"continue": true, "message": "{text}"}'  # must make the AI go on
```

`newflow hook <name>` reads one event as JSON from stdin, prints one answer or nothing, and always ends with code 0.
Leave out what your IDE does not have. No hooks: `title` and `[[files]]` are enough. Hooks that cannot send the AI back to work, or no field
like `again`: leave `stop` out of `[answers]`; the lock in git still stands. `seconds` in `[fields]` is how long a command ran.
