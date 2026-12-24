"""Behaves like `gitleaks dir`: walks the folder, leaves out what the config allows, writes a report without the key itself."""

import json
import re
import sys
import tomllib
from pathlib import Path

args = dict(zip(sys.argv, sys.argv[1:], strict=False))
config = tomllib.loads(Path(args["--config"]).read_text(encoding="utf-8"))


def flat(table, above=""):
    """Names as gitleaks reads them: in any case, and a dot in a name divides it."""
    found = {f"{above}{name}".lower(): value for name, value in table.items()}
    for name, value in [*found.items()]:
        found |= flat(value, f"{name}.") if isinstance(value, dict) else {}
    return found


rules = config
while path := flat(rules).get("extend.path"):
    rules = tomllib.loads(Path(path).read_text(encoding="utf-8"))  # a damaged or missing one ends the program before the report
allowed = [re.compile(path) for part in config.get("allowlists", []) for path in part["paths"]] + [re.compile(r"(^|/)\.git(/|$)")]
found, read = [], []
for file in sorted(Path().rglob("*")):
    name = file.as_posix()
    if file.is_file() and not any(rule.search(name) for rule in allowed):
        try:
            content = file.read_bytes()
        except OSError:
            continue  # gitleaks says nothing about a file that it cannot open
        read.append(name)
        if b"KEY-" in content:
            found.append({"RuleID": "generic-api-key", "File": name, "Secret": "REDACTED", "StartLine": 1})
Path(args["--report-path"]).write_text(json.dumps(found, ensure_ascii=False), encoding="utf-8")
Path(__file__).with_name("read.json").write_text(json.dumps(read, ensure_ascii=False), encoding="utf-8")
sys.exit(int(bool(found) and args["--exit-code"] != "0"))
