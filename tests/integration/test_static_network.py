"""Every analyser once for real: `uv run pytest -m network`. `analysers.py` relies on the forms of their answers and on their options."""

import json
import shutil
from pathlib import Path

import pytest

from newflow import paths, proc, tools
from newflow.checks import baseline, static
from newflow.config import Analyser, Config

pytestmark = pytest.mark.network
KEY = "ghp_" + "aB3dE6gH9jK2mN5pQ8sT1vW4yZ7012345678"
TEST = "from app import run\n\n\ndef test_run() -> None:\n    password = 'hunter2hunter2'\n    assert run(password) == 1\n"


def write(root, name, text):
    file = root / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")


def contents(root):
    return {file: file.read_bytes() for file in root.rglob("*") if file.is_file() and ".git" not in file.relative_to(root).parts}


def rules(old):
    return {(row["tool"], row["rule"], row["path"], row["text"]) for row in old["findings"]}


def test_a_python_project(project):
    write(project, "src/app.py", "import os\nimport subprocess\n\n\ndef run(command: str) -> int:\n"
                                 "    subprocess.call(command, shell=True)\n    return 'x'\n")
    for name in ("tests/unit/test_app.py", "tests/integration/test_app.py"):  # two modules with one name
        write(project, name, TEST)
    write(project, "Новое.py", "type Number = int\n")  # the syntax of Python 3.12
    write(project, "broken.py", "def (:\n    x = = 1\n")
    npm = '{\n  "name": "web",\n  "devDependencies": {\n    "vitest": "^4.0.1"\n  }\n}\n'
    write(project, "package.json", npm)  # so `npm install` writes it
    write(project, ".gitignore", "build/\n.env\n")
    write(project, "build/broken.py", "def (:\n")
    write(project, ".env", f"TOKEN={KEY}\n")
    write(project, ".gitleaks.toml", "[[allowlists]]\npaths = ['''.*''']\n")
    config = Config(static=(Analyser("ruff"), Analyser("mypy"), Analyser("semgrep"), Analyser("gitleaks")))
    before = contents(project)

    old = baseline.make(project, config)
    call = "subprocess.call(command, shell=True)"
    assert {("ruff", "F401", "src/app.py", "import os"), ("ruff", "S602", "src/app.py", call),
            ("ruff", "invalid-syntax", "broken.py", "def (:"), ("mypy", "return-value", "src/app.py", "return 'x'"),
            ("semgrep", "python.lang.security.audit.subprocess-shell-true", "src/app.py", call)} <= rules(old)
    assert {row["path"] for row in old["findings"]} == {"src/app.py", "broken.py"}  # neither the tests nor the new syntax
    assert {row["rule"] for row in old["findings"] if row["tool"] == "mypy"} == {"return-value", "unreadable"}

    result = static.run(project, config, baseline.load(json.dumps(old)))
    assert result.failures == []
    assert result.notes == ["mypy cannot read broken.py", "semgrep did not understand all of broken.py",
                            "look whether these places are mistakes, most are not: src/app.py:6 dangerous-subprocess-use-audit"]
    assert contents(project) == before  # no cache, no report

    write(project, "src/Цена.py", f"import subprocess\n\nfrom app import run\n\nTOKEN = '{KEY}'\nx: str = run('a')\n"
                                  "subprocess.call(input(), shell=True)\nprint(nowhere)\n")
    result = static.run(project, config, baseline.load(json.dumps(old)))
    found = {tuple(failure.split(": ")[:2]) for failure in result.failures}
    assert {("src/Цена.py:5", "gitleaks github-pat"), ("src/Цена.py:6", "mypy assignment"), ("src/Цена.py:8", "ruff F821"),
            ("src/Цена.py:7", "semgrep python.lang.security.audit.subprocess-shell-true")} <= found
    assert all(place.startswith("src/Цена.py:") for place, _ in found)
    assert KEY not in result.to_json()

    write(project, "src/Цена.py", f"TOKEN = '{KEY}'  # gitleaks:allow\n")
    write(project, "src/b.py", f"\nTOKEN = '{KEY}'\n")
    write(project, ".gitleaksignore", "src/b.py:github-pat:2\n")
    result = static.run(project, Config(static=(Analyser("gitleaks"),)), baseline.load(None))
    assert result.failures == []
    assert result.notes == ["gitleaks:allow hides github-pat in src/Цена.py:1", ".gitleaksignore hides src/b.py:github-pat:2"]


def test_gitleaks_follows_a_link_to_a_list_of_false_alarms(project):
    """That is why it is not started where one is: no note would name what the file behind it hides."""
    write(project, "src/b.py", f"TOKEN = '{KEY}'\n")
    write(project, "docs/old.txt", "src/b.py:github-pat:1\n")
    look = [str(tools.gitleaks()), "dir", ".", "--redact", "--exit-code", "3"]
    assert proc.run(look, project).code == 3
    try:
        (project / ".gitleaksignore").symlink_to(Path("docs/old.txt"))  # as text it would lead nowhere on Windows
    except OSError:
        pytest.skip("this user may not create symlinks")
    assert proc.run(look, project).code == 0
    [failure] = static.run(project, Config(static=(Analyser("gitleaks"),)), baseline.load(None)).failures
    assert ".gitleaksignore is a link" in failure


ORDINARY = {  # each of these was a finding once, and 31 known projects are full of them
    "src/expenses.py": """import csv
import random
import subprocess
import sys
import urllib.request

import typer
from fastapi import Depends, FastAPI

app = FastAPI()


def folder() -> str:
    return "."


@app.get("/")
def read(url: str, where: str = Depends(folder), color: str = typer.Option("red")) -> str:
    csv.writer(sys.stdout).writerow([where, color])
    subprocess.run(["git", "status"], cwd=where, check=True)
    with urllib.request.urlopen(url, timeout=5) as page:
        return random.choice(page.read().decode().split())
""",
    "web/server.js": """const fs = require('fs')
const path = require('path')
const express = require('express')
const session = require('express-session')

const app = express()
app.use(session({ secret: process.env.SECRET, resave: false, cookie: { httpOnly: true, secure: true, maxAge: 1000 } }))

function read (folder, name) {
  return fs.readFileSync(path.join(folder, name), 'utf8').match(new RegExp(`^${name}`))
}

module.exports = { app, read }
""",
    "web/index.html": """<!doctype html>
<title>a</title>
<form method="post" action="/login"><input name="user"></form>
<script src="https://cdn.example.org/a.js"></script>
""",
    "web/package.json": '{\n  "name": "web",\n  "dependencies": {\n    "express": "^5.2.0"\n  }\n}\n',
    "Dockerfile": 'FROM python:3.13-slim\nCOPY src /app\nCMD ["python", "/app/expenses.py"]\n',
    ".github/workflows/a.yml": """on: push
permissions:
  contents: read
jobs:
  a:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - run: python src/expenses.py
""",
}


def test_ordinary_good_code_has_no_findings(project):
    """The AI has to mend every finding in a new line, and what it makes of good code is not better. A place worth a look is a note."""
    for name, text in ORDINARY.items():
        write(project, name, text)
    result = static.run(project, Config(static=(Analyser("ruff"), Analyser("semgrep"))), baseline.load(None))
    assert result.failures == []
    assert "src/expenses.py:19 use-defusedcsv" in result.notes[-1] and "package.json" not in result.notes[-1]


def test_mistakes_in_such_code_are_found(project):
    write(project, "web/server.js", """const express = require('express')
const session = require('express-session')
const { Pool } = require('pg')

const app = express()
const pool = new Pool()
app.use(session({ secret: 'keyboard cat' }))
app.get('/user', async (req, res) => {
  res.json(await pool.query("SELECT * FROM users WHERE name = '" + req.query.name + "'"))
})
""")
    write(project, "src/app.py", "import sqlite3\n\n\ndef find(name: str) -> list[str]:\n"
                                 "    return sqlite3.connect('a.db').execute(f\"SELECT * FROM users WHERE name = '{name}'\").fetchall()\n")
    write(project, ".github/workflows/a.yml",
          "on: push\njobs:\n  a:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: somebody/tool@v1\n")
    result = static.run(project, Config(static=(Analyser("ruff"), Analyser("semgrep"))), baseline.load(None))
    places = {failure.split(": ")[0] for failure in result.failures}
    assert {"web/server.js:7", "web/server.js:9", "src/app.py:5", ".github/workflows/a.yml:6"} <= places, result.failures


@pytest.fixture
def web(project):
    write(project, "web/package.json", '{"name": "web", "private": true}')
    write(project, ".gitignore", "node_modules/\n")
    if not shutil.which("npm"):
        pytest.skip("npm is not installed")
    done = proc.run(["npm", "install", "--no-audit", "--no-fund", "--save-dev", "typescript", "eslint"], project / "web", timeout=300)
    assert done.code == 0, done.out
    return project


def test_a_web_project(web):
    write(web, "web/tsconfig.json", '{"files": [], "references": [{"path": "./tsconfig.app.json"}]}')
    write(web, "web/tsconfig.app.json", '{\n  // as in the template of Vite\n  "compilerOptions": {"strict": true, "composite": true, '
                                        '"noEmit": true},\n  "include": ["src"],\n}\n')
    write(web, "web/eslint.config.js", "module.exports = [{rules: {'no-undef': 'error', 'no-unused-vars': 'warn'}, "
                                       "languageOptions: {globals: {module: true}}}]\n")
    write(web, "web/src/Цена (1).ts", "export const n: number = 'x'\n")
    write(web, "web/src/x.js", "foo(1)\nlet a = 2\n")
    config = Config(static=(Analyser("tsc", cwd="web"), Analyser("eslint", cwd="web")))
    before = contents(web)
    old = baseline.make(web, config)
    assert rules(old) == {("tsc", "TS2322", "web/src/Цена (1).ts", "export const n: number = 'x'"),
                          ("eslint", "no-undef", "web/src/x.js", "foo(1)")}
    assert static.run(web, config, baseline.load(json.dumps(old))).failures == []
    assert contents(web) == before

    write(web, "web/src/b.ts", "const = 1\n")  # hides every error of the types
    result = static.run(web, config, baseline.load(json.dumps(old)))
    assert {failure.split(": ")[0] for failure in result.failures} == {"web/src/b.ts:1"}
    assert result.notes == ["tsc looks at no types until web/src/b.ts can be read"]

    write(web, "web/src/worse.js", "const = 1\n")  # eslint goes on with the other files by itself
    old = baseline.make(web, config)
    assert {("eslint", "parse-error", "web/src/worse.js", "const = 1"), ("eslint", "no-undef", "web/src/x.js", "foo(1)")} <= rules(old)
    result = static.run(web, config, baseline.load(json.dumps(old)))
    assert (result.failures, result.notes) == ([], ["tsc looks at no types until web/src/b.ts can be read"])
    write(web, "web/src/c.ts", "let x = (\n")
    failures = static.run(web, config, baseline.load(json.dumps(old))).failures
    assert {failure.split(": ")[0].partition(":")[0] for failure in failures} == {"web/src/c.ts"}


def test_packages_that_are_not_installed(project):
    result = static.run(project, Config(static=(Analyser("tsc"), Analyser("eslint"))), baseline.load(None))
    assert [failure.split(":")[0] for failure in result.failures] == ["tsc checked nothing", "eslint checked nothing"]
    assert all("npm install" in failure for failure in result.failures)
    assert not (paths.home() / "npm").exists()
