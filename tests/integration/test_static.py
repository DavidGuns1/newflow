"""Static analysis on real git projects. The programs are played by functions that answer in the form of the real ones, recorded from runs
of the pinned versions; `test_static_network.py` runs the real ones, and the last part of this file the mypy of this environment."""

import json
import os
import re
import subprocess
import sys
import threading
import time
import tomllib
from pathlib import Path

import pytest

from newflow import gitx, paths, proc, textio, tools
from newflow.checks import analysers, baseline, static
from newflow.checks import gitleaks as looking
from newflow.checks.analysers import NOT_USED, Finding
from newflow.config import Analyser, Config
from newflow.errors import NewflowError

KEY = "ghp_" + "aB3dE6gH9jK2mN5pQ8sT1vW4yZ7012345678"  # from pieces, so that nobody takes this file for a leak
RULES = "bcee624f7732"
# What the played ruff looks for in the sample files. They are only read, nothing runs them.
MARKS = {"import os": ("F401", "`os` imported but unused"), "eval(": ("S307", "Use of possibly insecure function")}
real_run = proc.run


def option(command, name):
    return command[command.index(name) + 1]


def ruff(command, cwd, env):
    rows = [{"code": rule, "message": message, "filename": str(file), "location": {"row": number, "column": 1}, "cell": None}
            for file in sorted(cwd.rglob("*.py")) for number, line in enumerate(file.read_text(encoding="utf-8").split("\n"), 1)
            for mark, (rule, message) in MARKS.items() if mark in line]
    Path(option(command, "--output-file")).write_text(json.dumps(rows), encoding="utf-8")
    return int(bool(rows)), ""


def gitleaks(command, cwd, env):
    """Finds our key in every file, also in those that git ignores."""
    rows = []
    for file in sorted(path for path in cwd.rglob("*") if path.is_file() and ".git" not in path.relative_to(cwd).parts):
        for number, line in enumerate(file.read_text(encoding="utf-8", errors="replace").split("\n"), 1):  # UTF-16 it cannot read
            if KEY in line and ("--ignore-gitleaks-allow" in command or "gitleaks:allow" not in line):
                rows.append({"RuleID": "github-pat", "Description": "Uncovered a token.", "File": file.relative_to(cwd).as_posix(),
                             "StartLine": number, "EndLine": number, "Match": "REDACTED", "Secret": "REDACTED"})
    Path(option(command, "--report-path")).write_text(json.dumps(rows), encoding="utf-8")
    return 0, "leaks found"


@pytest.fixture
def programs(monkeypatch):
    """Name of a program -> function(command, folder, environment) that gives the exit code and the output. `calls` keeps the commands."""
    answers = {"ruff": ruff, "gitleaks": gitleaks, "python": lambda *_: (0, "warning: something\n/usr/bin/python3\n")}
    calls = []

    def run(command, cwd, *, env=None, timeout=None, input=None):
        if isinstance(command, str):
            return real_run(command, cwd, env=env, timeout=timeout)
        name = command[2] if command[0] == "npx" else "python" if command[-1].startswith("import sys") else command[0]
        calls.append(command)
        code, out = answers[name](command, cwd, env or {})
        return proc.Result(code, out, 0.0, code == 124)

    monkeypatch.setattr(proc, "run", run)
    monkeypatch.setattr(tools, "python_tool", lambda name: [name])
    monkeypatch.setattr(tools, "gitleaks", lambda: Path("gitleaks"))
    monkeypatch.setattr(tools, "semgrep_rules", lambda languages: [Path("/library/semgrep", RULES, name) for name in sorted(languages)])
    monkeypatch.setattr(tools, "in_one_file", lambda folder: folder.with_name(f"{folder.name}.json"))
    answers["calls"] = calls
    return answers


def write(root, name, text):
    file = root / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8", newline="")


def config(*names):
    return Config(static=tuple(Analyser(name) for name in names))


def step(root, *names, old=None):
    return static.run(root, config(*names), baseline.load(json.dumps(old) if old else None))


def answer(code, out=""):
    return lambda *_: (code, out)


# --- old and new -----------------------------------------------------------------------------------------------------


@pytest.fixture
def old(project, programs):
    """The baseline of a project that has two errors."""
    write(project, "src/app.py", "import os\n\n\ndef f(x):\n    return eval(x)\n")
    return baseline.make(project, config("ruff", "gitleaks"))


def test_the_errors_from_before_are_forgiven(project, old):
    known = [(row["rule"], row["text"], row["count"]) for row in old["findings"]]
    assert known == [("F401", "import os", 1), ("S307", "return eval(x)", 1)]
    result = step(project, "ruff", old=old)
    assert (result.name, result.ok, result.failures) == ("static", True, [])
    assert result.facts == {"found": {"ruff": 2}, "known": 2}


def test_a_moved_and_newly_indented_line_is_still_the_old_one(project, old):
    write(project, "src/app.py", "'''New head.'''\r\n\r\nimport   os\r\n\r\n\r\ndef f(x):\r\n    if x:\r\n        return  eval(x)\r\n")
    assert step(project, "ruff", old=old).ok


def test_the_same_error_on_a_new_line_is_new(project, old):
    write(project, "src/app.py", "import os\n\n\ndef f(x):\n    y = eval(x + 1)\n    return eval(x)\n")
    result = step(project, "ruff", old=old)
    assert not result.ok
    assert result.failures == ["src/app.py:5: ruff S307: Use of possibly insecure function"]


def test_a_second_copy_of_an_old_error_is_new(project, old):
    write(project, "src/app.py", "import os\n\n\ndef f(x):\n    return eval(x)\n\n\ndef g(x):\n    return eval(x)\n")
    assert step(project, "ruff", old=old).failures == ["src/app.py:9: ruff S307: Use of possibly insecure function"]


def test_the_same_error_in_another_file_is_new(project, old):
    write(project, "src/Новый файл.py", "import os\n")
    assert step(project, "ruff", old=old).failures == ["src/Новый файл.py:1: ruff F401: `os` imported but unused"]


def test_a_tool_named_twice_does_not_double_its_findings(project, old):
    twice = Config(static=(Analyser("ruff"), Analyser("ruff", cwd="src")))
    assert static.run(project, twice, baseline.load(json.dumps(old))).ok


def test_a_project_under_a_second_name(project, old, tmp_path):
    other = tmp_path / "second name"
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(project), str(other))
    else:
        other.symlink_to(project, target_is_directory=True)
    assert step(other, "ruff", old=old).ok


def test_new_errors_are_listed_by_file_and_line(project, programs):
    write(project, "src/b.py", "eval(1)\nimport os\n")
    write(project, "src/a.py", "eval(1)\n")
    programs["mypy"] = lambda *_: (1, json.dumps({"file": "src/b.py", "line": 1, "message": "m", "code": "x", "severity": "error"}))
    places = [failure.split(": ")[0] for failure in step(project, "ruff", "mypy").failures]
    assert places == ["src/a.py:1", "src/b.py:1", "src/b.py:1", "src/b.py:2"]


def test_an_error_about_a_whole_file_is_known_by_its_message(project, programs):
    programs["mypy"] = lambda *_: (1, json.dumps({"file": "src/app.py", "line": -1, "message": "Something  is wrong", "code": None,
                                                  "severity": "error"}))
    assert static.findings(project, [Analyser("mypy")]) == [
        Finding("mypy", "misc", "src/app.py", 0, "Something is wrong", "Something  is wrong")]


def test_a_line_of_a_megabyte_stays_short_and_is_still_told_apart(project, programs):
    for number in (1, 2):
        write(project, f"src/a{number}.py", f"eval({'x' * 1_000_000}{number})\n")
    one, two = (finding.text for finding in static.findings(project, [Analyser("ruff")]))
    assert one != two
    assert len(one) < 200


# --- old code under another analyser ---------------------------------------------------------------------------------


@pytest.fixture
def newer(project, old, programs, monkeypatch):
    """A newer ruff finds an error that nobody knew when the baseline was made. The function changes files and says what `done` hears."""
    write(project, "src/old.py", "print(1)\nprint(2)\n")
    for args in (["add", "."], ["commit", "-q", "-m", "x"]):
        subprocess.run(["git", *args], cwd=project, check=True)
    monkeypatch.setitem(MARKS, "print(", ("T201", "`print` found"))

    def check(files, *names, **options):
        programs["calls"].clear()
        for name, text in files.items():
            if text is None:
                (project / name).unlink()
            else:
                write(project, name, text)
        before = subprocess.run(["git", "rev-parse", "HEAD"], cwd=project, check=True, capture_output=True, text=True).stdout.strip()
        return static.run(project, config(*names or ("ruff", "gitleaks")), baseline.load(json.dumps(old)), before, **options)

    return check


def started(programs):
    return [command[0] for command in programs["calls"]]


def test_what_a_newer_version_finds_in_old_code_holds_nobody(project, newer, programs):
    result = newer({"src/new.py": "x = 1\n"})
    assert (result.failures, result.facts["known"]) == ([], 4)
    assert [note for note in result.notes if "ruff" in note and "2 errors" in note]
    assert sorted(started(programs)) == ["gitleaks", "ruff", "ruff"]
    assert [place.name for place in (paths.state() / "projects").iterdir()] == [paths.project_state(project).name], "no trace of the copy"
    assert [place.name.split("-")[0] for place in (paths.project_state(project) / "cache").iterdir()] == ["ruff"]


def test_an_old_key_beside_the_change_holds_nobody_and_is_named(project, newer, programs):
    write(project, "src/key.py", f"TOKEN = '{KEY}'\n")
    for args in (["add", "."], ["commit", "-q", "-m", "x"]):
        subprocess.run(["git", *args], cwd=project, check=True)
    result = newer({"src/new.py": "x = 1\n"})
    assert result.ok
    [note] = [note for note in result.notes if "key" in note]
    assert note.startswith("1 places in files that this change does not touch look like a key or a password: src/key.py:1.")
    assert sorted(started(programs)) == ["gitleaks", "ruff", "ruff"]
    result = newer({"src/new.py": f"x = '{KEY}'\n"})
    assert [failure.split(": gitleaks")[0] for failure in result.failures] == ["src/new.py:1"]


def test_an_old_key_in_a_file_of_the_change_holds_it(project, newer):
    write(project, "src/key.py", f"TOKEN = '{KEY}'\n")
    for args in (["add", "."], ["commit", "-q", "-m", "x"]):
        subprocess.run(["git", *args], cwd=project, check=True)
    [failure] = newer({"src/key.py": f"TOKEN = '{KEY}'\nx = 1\n"}).failures
    assert failure.startswith("src/key.py:1: gitleaks github-pat: ")


def test_only_as_many_old_errors_are_forgiven_as_there_were(newer):
    result = newer({"src/old.py": "print(1)\nprint(2)\nprint(2)\nprint(3)\n"})
    assert result.failures == ["src/old.py:3: ruff T201: `print` found", "src/old.py:4: ruff T201: `print` found"]


def test_an_error_that_the_change_makes_in_another_file_is_new(newer, programs):
    """The old code is looked at as well, and there it is not."""
    def mypy(command, cwd, env):
        caller = {"file": "src/old.py", "line": 1, "message": "Missing argument", "code": "call-arg", "severity": "error"}
        return (1, json.dumps(caller)) if "f(x, y)" in (cwd / "src/app.py").read_text(encoding="utf-8") else (0, "")

    programs["mypy"] = mypy
    result = newer({"src/app.py": "import os\n\n\ndef f(x, y):\n    return eval(x)\n"}, "mypy")
    assert result.failures == ["src/old.py:1: mypy call-arg: Missing argument"]
    assert started(programs).count("mypy") == 2


def test_an_error_in_a_changed_line_needs_no_look_at_the_old_code(newer, programs, monkeypatch):
    monkeypatch.delitem(MARKS, "print(")
    result = newer({"src/new.py": "import os\n"})
    assert result.failures == ["src/new.py:1: ruff F401: `os` imported but unused"]
    assert started(programs).count("ruff") == 1


@pytest.mark.parametrize("edit", ["", "x = 1\n"])
def test_a_file_with_another_name_keeps_its_old_errors(project, newer, programs, edit):
    text = (project / "src/app.py").read_text(encoding="utf-8") + "\n\n" + "y = 2\n" * 20
    write(project, "src/app.py", text)
    subprocess.run(["git", "commit", "-qam", "x"], cwd=project, check=True)
    assert newer({"src/app.py": None, "src/other.py": text + edit}).failures == []
    assert started(programs).count("ruff") == 2  # for the errors in old.py


def test_nothing_is_forgiven_when_nobody_can_look_at_the_old_code(project, newer, programs):
    def only_here(command, cwd, env):
        return ruff(command, cwd, env) if cwd == project else (2, "ruff failed\n  Cause: no room")

    programs["ruff"] = only_here
    result = newer({"src/new.py": "x = 1\n"})
    assert len(result.failures) == 2
    assert [note for note in result.notes if "Cause: no room" in note]


def test_after_a_change_of_the_packages_nothing_is_forgiven(newer, programs):
    """The copy of the old code would see the new packages too, and what they have broken would look old."""
    result = newer({"src/new.py": "x = 1\n"}, same_packages=False)
    assert len(result.failures) == 2
    assert [note for note in result.notes if "packages" in note]
    assert started(programs).count("ruff") == 1


def test_the_place_of_the_copy_is_no_part_of_an_error(project, newer, programs):
    """Some messages name the folder in which the program works, and without a line the message is all that is known."""
    programs["mypy"] = lambda command, cwd, env: (1, json.dumps({
        "file": "src/old.py", "line": -1, "message": f"cannot use {cwd / 'src'} or {(cwd / 'src').as_posix()}", "code": "x",
        "severity": "error"}))
    assert newer({"src/new.py": "x = 1\n"}, "mypy").failures == []


# --- analysers that did not do their work ----------------------------------------------------------------------------


def missing(*_):
    raise NewflowError("uv is not installed; ruff, mypy and semgrep are started through it", "install it: curl ...")


@pytest.mark.parametrize(("tool", "said", "reason"), [
    ("ruff", missing, "uv is not installed"),
    ("ruff", answer(2, "ruff failed\n  Cause: unknown field `foo`"), "unknown field `foo`"),
    ("ruff", answer(2, "error: Failed to fetch: `https://pypi.org/simple/ruff/`\n  Caused by: dns error"), "dns error"),
    ("ruff", answer(0), "ended with code 0"),  # and wrote no report
    ("ruff", answer(124), "did not end within"),
    ("mypy", answer(2, '{"file": "src/bad.py", "line": 3, "message": "Expected an identifier", "code": "syntax", "severity": "error"}'),
     "src/bad.py:3: Expected an identifier"),
    ("mypy", answer(1, "Traceback (most recent call last):\nAssertionError"), "AssertionError"),
    ("semgrep", answer(7, "invalid configuration"), "invalid configuration"),
    ("gitleaks", answer(1, "partial scan completed"), "partial scan"),
    ("eslint", answer(1, 'npm error npx canceled due to missing packages and no YES option: ["eslint@10.17.0"]'), "missing packages"),
    ("eslint", answer(127, "program not found: npx"), "program not found: npx"),
    ("tsc", answer(1, 'npm error npx canceled due to missing packages and no YES option: ["tsc@2.0.4"]'), "missing packages"),
])
def test_an_analyser_that_did_not_run_is_a_failure_with_its_reason(project, programs, tool, said, reason):
    programs[tool] = said
    result = step(project, tool)
    assert not result.ok
    [failure] = result.failures
    assert failure.startswith(f"{tool} checked nothing: ")
    assert reason in failure
    assert len(failure.split("\n")) > 1, "there has to be a way out"
    with pytest.raises(NewflowError, match=f"{tool} checked nothing"):
        static.findings(project, [Analyser(tool)])
    with pytest.raises(NewflowError):  # otherwise all its old errors would count as new from the next day on
        baseline.make(project, config(tool))


@pytest.mark.parametrize("tool", ["ruff", "mypy", "semgrep", "gitleaks", "eslint", "tsc", "command"])
def test_who_had_no_time_left_is_not_sent_to_the_settings(project, programs, monkeypatch, tool):
    """The computer was busy, and the report said that the first use needs the internet or that the settings leave out a file."""
    programs[tool] = answer(124)
    monkeypatch.setattr(analysers, "LONGEST", 0.5)
    analyser = Analyser(tool, command=python("import time; time.sleep(60)") if tool == "command" else "")
    [failure] = static.run(project, Config(static=(analyser,)), baseline.load(None)).failures
    assert re.match(rf"{tool} checked nothing: it did not end within \d s\n{proc.BUSY} ", failure)
    assert "internet" not in failure and "npm install" not in failure
    assert tool == "command" or tool in programs["calls"][-1][:3], "nobody waits as long a second time"


@pytest.mark.parametrize("report", ["", "[{}]", '{"a": 1}', "[1]", "null"])
def test_a_report_of_another_form_is_a_failure(project, programs, report):
    def said(command, cwd, env):
        Path(option(command, "--output-file")).write_text(report, encoding="utf-8")
        return 1, ""
    programs["ruff"] = programs["eslint"] = said
    for tool in ("ruff", "eslint"):
        assert "checked nothing" in step(project, tool).failures[0]


def test_one_failure_does_not_hide_what_the_others_found(project, programs):
    write(project, "src/app.py", "eval('1')\n")
    programs["semgrep"] = answer(2, "out of memory")
    failures = step(project, "semgrep", "ruff").failures
    assert len(failures) == 2
    assert "out of memory" in failures[0]
    assert failures[1] == "src/app.py:1: ruff S307: Use of possibly insecure function"


def test_a_project_without_analysers_says_so(project):
    result = step(project)
    assert result.ok
    assert result.notes == ["no analyser is named in .newflow/config.toml"]


def test_they_run_side_by_side_but_at_most_four(project, programs):
    together, most, now, lock = threading.Barrier(4, timeout=60), 0, 0, threading.Lock()

    def said(command, cwd, env):
        nonlocal most, now
        with lock:
            now += 1
            most = max(most, now)
        if int(cwd.name) < 4:
            together.wait()  # passes only when four of them are here at the same time
        time.sleep(0.05)
        with lock:
            now -= 1
        return ruff(command, cwd, env)

    programs["ruff"] = said
    for number in range(7):
        write(project, f"parts/{number}/a.py", "")
    static.findings(project, [Analyser("ruff", cwd=f"parts/{number}") for number in range(7)])
    assert most == 4


# --- keys ------------------------------------------------------------------------------------------------------------


def test_a_key_is_found_and_never_forgiven(project, programs):
    write(project, "src/settings.py", f"# settings\nTOKEN = '{KEY}'\n")
    old = baseline.make(project, config("gitleaks", "ruff"))
    assert old["findings"] == []
    [failure] = step(project, "gitleaks", old=old).failures
    assert failure.startswith("src/settings.py:2: gitleaks github-pat: ")
    assert "src/settings.py:github-pat:2" in failure  # what to write into .gitleaksignore


def test_a_key_is_masked_everywhere(project, programs):
    """Also in what other tools say about its line, and in the baseline, which lies in git."""
    strange = "correct horse battery staple"  # nothing that `mask` could recognise
    write(project, "src/a.py", f"eval('{KEY}')\n")
    write(project, "src/b.py", f"eval('{strange}')  # {KEY}\n")
    rows = [{"file": f"src/{name}.py", "line": 1, "message": f"Literal['{text}'] is wrong", "code": "x", "severity": "error"}
            for name, text in (("a", KEY), ("b", strange))]
    programs["mypy"] = lambda *_: (1, "\n".join(map(json.dumps, rows)))
    programs["semgrep"] = answer(2, f"crashed at {KEY}")
    result = step(project, "ruff", "mypy", "gitleaks", "semgrep")
    assert len(result.failures) == 7
    everything = result.to_json() + json.dumps(baseline.make(project, config("ruff", "mypy", "gitleaks")))
    assert KEY not in everything
    assert strange not in everything


def test_every_line_of_a_long_key_is_hidden(project, programs):
    write(project, "src/a.py", "KEY = '''\neval( the middle of a private key )\n'''\n")
    leak = {"RuleID": "private-key", "File": "src/a.py", "StartLine": 1, "EndLine": 3}

    def said(command, cwd, env):
        Path(option(command, "--report-path")).write_text(json.dumps([leak]), encoding="utf-8")
        return 0, ""

    programs["gitleaks"] = said
    result = step(project, "ruff", "gitleaks")
    assert [failure.split(":")[1] for failure in result.failures] == ["1", "2"]
    texts = [finding.text for finding in static.findings(project, config("ruff", "gitleaks").static)]
    assert "the middle" not in result.to_json() + str(texts)


def test_gitleaks_that_broke_off_is_a_failure_whatever_it_had_found_until_then(project, programs):
    write(project, "src/a.py", f"TOKEN = '{KEY}'  # gitleaks:allow\n")
    programs["gitleaks"] = lambda *call: (1, f"{gitleaks(*call)} and then: partial scan")
    [failure] = step(project, "gitleaks").failures
    assert failure.startswith("gitleaks checked nothing: ")


def test_a_key_in_an_ignored_file_is_where_it_belongs(project, programs):
    write(project, ".gitignore", ".env\ndata/\n")
    for name in (".env", "data/big.txt", ".env.example"):
        write(project, name, f"TOKEN={KEY}\n")
    assert [finding.path for finding in static.findings(project, [Analyser("gitleaks")])] == [".env.example"]


def test_gitleaks_skips_ignored_folders_and_takes_its_settings_from_us(project, programs):
    write(project, ".gitignore", "data (1)/\n*.log\n")
    write(project, "data (1)/big.txt", "x")
    write(project, "src/a b.log", "x")
    write(project, ".gitleaks.toml", "[[allowlists]]\npaths = ['''.*''']\n")
    seen = {}

    def said(command, cwd, env):
        import tomllib
        seen.update(tomllib.loads(Path(option(command, "--config")).read_text(encoding="utf-8")), cwd=cwd)
        return gitleaks(command, cwd, env)

    programs["gitleaks"] = said
    write(project, "src/a.py", f"TOKEN = '{KEY}'\n")
    found = static.findings(project, [Analyser("gitleaks", cwd="src", paths=("nothing",))])
    assert [finding.path for finding in found] == ["src/a.py"]
    assert seen["extend"] == {"useDefault": True}
    assert sorted(seen["allowlists"][0]["paths"]) == [r"^data\ \(1\)(?:/|$)", r"^src/a\ b\.log(?:/|$)"]
    assert seen["cwd"] == project  # always the whole project
    assert {"--redact", "--ignore-gitleaks-allow"} <= set(programs["calls"][-1])


def test_a_false_alarm_is_let_through_but_named(project, programs):
    write(project, "src/a.py", f"A = 1\nTOKEN = '{KEY}'  # gitleaks:allow\n")
    commit = f"{'0a' * 20}:src/c.py:github-pat:1"  # about the history: without meaning for the files as they are now
    write(project, ".gitleaksignore", f"# old ones\n\n  src/b.py:github-pat:7\n{commit}\n")
    result = step(project, "gitleaks")
    assert result.ok
    assert result.notes == ["gitleaks:allow hides github-pat in src/a.py:2", ".gitleaksignore hides src/b.py:github-pat:7"]
    assert KEY not in result.to_json()


def test_a_key_in_utf_16(project, programs, monkeypatch):
    """Windows PowerShell writes so with `>`. The push check would find it too, but then it is in a commit already."""
    text = f"name = shop\r\ntoken = {KEY}\r\n".encode("utf-16")
    (project / "old.txt").write_bytes(text)
    for args in (["add", "."], ["commit", "-q", "-m", "x"]):
        subprocess.run(["git", *args], cwd=project, check=True)
    (project / "ключ.txt").write_bytes(text)
    result = static.run(project, config("gitleaks"), baseline.load(None), "HEAD")
    [failure] = result.failures  # of this change: the old file was looked through at the installation
    assert failure.startswith("ключ.txt:2: gitleaks github-pat: ") and "ключ.txt:github-pat:2" in failure
    assert KEY[-10:] not in result.to_json()

    def notes():
        result = static.run(project, config("gitleaks"), baseline.load(None), "HEAD")
        assert result.failures == []
        return result.notes

    write(project, ".gitleaksignore", "ключ.txt:github-pat:2\n")
    assert notes() == [".gitleaksignore hides ключ.txt:github-pat:2"]
    write(project, ".gitleaksignore", "")
    (project / "ключ.txt").write_bytes(text.replace(KEY.encode("utf-16-le"), b"") + f"{KEY} gitleaks:allow".encode("utf-16-le"))
    assert notes() == ["gitleaks:allow hides github-pat in ключ.txt:3"]
    monkeypatch.setattr(looking, "LARGE", 10)
    assert notes() == ["not looked through for keys, too large: ключ.txt"]
    monkeypatch.setattr(looking, "HUGE", 10)  # not even read
    assert notes() == ["not looked through for keys, too large: ключ.txt"]


def test_a_list_of_false_alarms_behind_a_link_stops_the_look_for_keys(project, programs, monkeypatch):
    """gitleaks follows it, maybe to a server, where Windows would introduce its user, and no note would name what is hidden there."""
    write(project, ".gitleaksignore", "src/b.py:github-pat:7\n")
    monkeypatch.setattr(paths, "is_link", lambda path: path.name == ".gitleaksignore")
    [failure] = step(project, "gitleaks").failures
    assert failure.startswith("gitleaks checked nothing: .gitleaksignore is a link") and "plain file" in failure
    assert programs["calls"] == []


# --- which files count -----------------------------------------------------------------------------------------------


def test_files_that_git_ignores_or_that_lie_outside_do_not_count(project, programs, tmp_path):
    write(project, ".gitignore", "build/\n")
    write(project, "build/lib/app.py", "import os\n")
    write(tmp_path, "outside.py", "import os\n")
    rows = [{"file": name, "line": 1, "message": "m", "code": "x", "severity": "error"} for name in ("build/lib/app.py", "../outside.py")]
    programs["mypy"] = lambda *_: (1, "\n".join(map(json.dumps, rows)))
    assert static.findings(project, [Analyser("ruff"), Analyser("mypy")]) == []


def test_an_error_about_a_file_that_does_not_exist_is_not_dropped(project, programs):
    """ruff says so when a folder of `paths` was renamed: without it the tool would pass and check nothing."""
    def said(command, cwd, env):
        row = {"code": "E902", "message": "No such file", "filename": str(cwd / "lib"), "location": {"row": 1, "column": 1}, "cell": None}
        Path(option(command, "--output-file")).write_text(json.dumps([row]), encoding="utf-8")
        return 1, ""
    programs["ruff"] = said
    result = static.run(project, Config(static=(Analyser("ruff", paths=("lib",)),)), baseline.load(None))
    assert not result.ok
    assert "lib" in result.failures[0]


@pytest.mark.skipif(os.name == "nt", reason="needs symlinks, which are a right of its own on Windows")
def test_the_text_behind_a_link_is_not_read(project, programs, tmp_path):
    write(tmp_path, "secret.py", "eval(open('id_rsa'))\n")
    (project / "src" / "link.py").symlink_to(tmp_path / "secret.py")
    [finding] = static.findings(project, [Analyser("ruff")])
    assert "id_rsa" not in finding.text


# --- the single tools ------------------------------------------------------------------------------------------------


def test_ruff_takes_the_rules_of_the_project_when_it_has_some(project, programs):
    static.findings(project, [Analyser("ruff")])
    command = programs["calls"][-1]
    assert "--isolated" in command
    assert option(command, "--select") == "E9,F,B,S"
    assert option(command, "--ignore") == "S101,S310,S311,S603,S607"  # they fire wherever such a function is used at all
    calls = tomllib.loads(option(command, "--config"))["lint"]["flake8-bugbear"]["extend-immutable-calls"]
    assert {"fastapi.Depends", "typer.Option"} <= set(calls)
    write(project, "web/pyproject.toml", "[project]\nname = 'x'\n\n[tool.ruff.lint]\nselect = ['E']\n")
    static.findings(project, [Analyser("ruff"), Analyser("ruff", cwd="web")])
    assert ["--isolated" in call for call in programs["calls"][-2:]].count(True) == 1
    write(project, "ruff.toml", "")
    static.findings(project, [Analyser("ruff", cwd="src")])
    assert "--isolated" not in programs["calls"][-1]


@pytest.mark.parametrize("tool", ["ruff", "mypy", "tsc"])
def test_caches_stay_out_of_the_project(project, programs, tool):
    programs["mypy"] = answer(0)
    programs["tsc"] = lambda command, cwd, env: (0, '{\n"files": ["a.ts"]\n}' if "--showConfig" in command else "")
    static.findings(project, [Analyser(tool)])
    place = {"ruff": "--cache-dir", "mypy": "--cache-dir", "tsc": "--tsBuildInfoFile"}[tool]
    assert Path(option(programs["calls"][-1], place)).is_relative_to(paths.project_state(project))


def test_mypy_sees_the_packages_of_the_project_and_ignores_missing_ones(project, programs):
    seen = {}
    programs["mypy"] = lambda command, cwd, env: (seen.update(env), (0, ""))[1]
    static.findings(project, [Analyser("mypy")])
    command = programs["calls"][-1]
    assert option(command, "--python-executable") == "/usr/bin/python3"
    assert {"--ignore-missing-imports", "--explicit-package-bases", "--config-file="} <= set(command)
    assert "--exclude-gitignore" in command  # one broken file in a build folder would end the whole check
    assert (command[-1], seen["MYPYPATH"]) == (".", "src")


def test_mypy_works_without_a_python_of_the_project_and_says_so(project, programs):
    programs["python"], programs["mypy"] = answer(9009, "Python was not found"), answer(0)
    result = step(project, "mypy")
    assert result.ok
    assert "Python was not found" in result.notes[0]
    assert "--python-executable" not in programs["calls"][-1]


def test_mypy_with_settings_of_the_project(project, programs):
    write(project, "setup.cfg", "[metadata]\nname = x\n[mypy]\nstrict = true\n")
    asks = "mypy: error: Missing target module, package, files, or command."
    programs["mypy"] = lambda command, cwd, env: (0, "") if command[-1] == "." else (2, asks)
    static.findings(project, [Analyser("mypy")])
    assert "--config-file=" not in programs["calls"][-1]
    assert programs["calls"][-2][-1] != "."  # first the files that the settings name


def test_mypy_with_code_that_calls_itself_src(project, programs):
    twice = '{"file": "src/db.py", "line": -1, "message": "Source file found twice under different module names: db and src.db"}'
    programs["mypy"] = lambda command, cwd, env: (2, twice) if env["MYPYPATH"] else (0, "")
    assert static.findings(project, [Analyser("mypy")]) == []


def stop(file, message='"break" outside loop', line=1, code=None):
    return json.dumps({"file": file, "line": line, "message": message, "code": code, "severity": "error"})


def runs(programs):
    return [call for call in programs["calls"] if call[0] == "mypy"]


def test_mypy_is_given_up_after_a_few_tries(project, programs):
    numbers = iter(range(1000))
    programs["mypy"] = lambda *_: (2, stop(f"src/a{next(numbers)}.py"))
    [failure] = step(project, "mypy").failures
    assert failure.startswith("mypy checked nothing: ")
    assert '"break" outside loop' in failure
    assert "repair" not in failure  # nobody shall mend old code because of us
    assert len(runs(programs)) == 11


def test_mypy_that_names_the_same_file_again_is_given_up_at_once(project, programs):
    programs["mypy"] = answer(2, stop("src/app.py"))
    assert "src/app.py:1: " in step(project, "mypy").failures[0]
    assert len(runs(programs)) == 2


@pytest.mark.parametrize("said", [
    "src/app.py:3: error: INTERNAL ERROR -- Please try using mypy master on GitHub:\nhttps://mypy.readthedocs.io\nTraceback",
    "src/app.py: error: Cannot decode file: 'utf-8' codec can't decode byte 0xea in position 2: invalid continuation byte",
])
def test_mypy_names_a_file_in_plain_words(project, programs, said):
    programs["mypy"] = lambda command, *_: (0, "") if any(word.startswith("@") for word in command) else (2, said)
    [finding] = static.findings(project, [Analyser("mypy")])
    assert (finding.rule, finding.path) == ("unreadable", "src/app.py")


def test_a_healthy_file_with_errors_is_not_taken_for_the_one_that_stopped_mypy(project, programs):
    """What has a code of its own was said about a file that mypy has read."""
    rows = [stop("src/app.py", "Incompatible types", code="assignment"), stop("src/c.py"),
            stop("src/b.py", "`match`: requires Python 3.10", code="syntax")]
    programs["mypy"] = lambda command, *_: (0, "") if any(word.startswith("@") for word in command) else (2, "\n".join(rows))
    for name in "bc":
        write(project, f"src/{name}.py", "")
    assert [finding.path for finding in static.findings(project, [Analyser("mypy")])] == ["src/c.py"]


@pytest.mark.parametrize("end", ["\n", "\r", "\u2028", "\x0c"])
def test_the_name_of_a_file_is_no_option_of_mypy(project, programs, end):
    """The files to leave out are given in a file with one argument in a line, and a foreign repository chooses its names."""
    given = []

    def said(command, cwd, env):
        given.extend(Path(word[1:]).read_text(encoding="utf-8") for word in command if word.startswith("@"))
        return 2, stop(f"a{end}--python-executable=evil{end}.py")

    programs["mypy"] = said
    assert "checked nothing" in step(project, "mypy").failures[0]
    assert "evil" not in str(given)


def test_mypy_of_the_project_steps_in_when_a_plugin_lives_there(project, programs):
    lost = '{"file": "pyproject.toml", "line": 1, "message": "Error importing plugin \\"pydantic.mypy\\": No module named \'pydantic\'"}'
    programs["mypy"], programs["python"] = answer(2, lost), answer(0, "/usr/bin/python3")
    own = "python" if proc.WINDOWS else "python3"
    programs[own] = answer(0)
    static.findings(project, [Analyser("mypy")])
    assert programs["calls"][-1][1:3] == ["-m", "mypy"]
    programs[own] = answer(2, lost)  # and no endless repetition
    assert "pydantic" in step(project, "mypy").failures[0]


def semgrep(results=(), errors=(), scanned=("src/app.py",)):
    def said(command, cwd, env):
        answer = {"results": results, "errors": errors, "paths": {"scanned": scanned}}
        Path(option(command, "--output")).write_text(json.dumps(answer), encoding="utf-8")
        return 0, ""
    return said


def place(rule, **metadata):
    return {"check_id": f"C.Users.anna..newflow.library.semgrep.{RULES}.{rule}",
            "path": "src\\app.py" if os.name == "nt" else "src/app.py", "start": {"line": 2, "col": 5},
            "extra": {"message": "Dangerous.", "severity": "ERROR", **({"metadata": metadata} if metadata else {})}}


def test_rules_that_mark_a_place_and_no_mistake_are_left_out(project, programs):
    """A real model gave up CSV, which its owner can open in a spreadsheet, because a rule fires at every `csv.writer`."""
    weak, sure = {"subcategory": ["audit"], "confidence": "LOW"}, {"subcategory": ["audit"], "confidence": "MEDIUM"}
    programs["semgrep"] = semgrep([place("a.csv", **weak), place("a.jwt", **sure), place("a.sql", subcategory=["vuln"], confidence="LOW"),
                                   *(place(rule, subcategory=["vuln"], confidence="HIGH") for rule in NOT_USED)])
    assert sorted(finding.rule for finding in static.findings(project, [Analyser("semgrep")])) == ["a.jwt", "a.sql"]
    assert step(project, "semgrep").notes == ["look whether these places are mistakes, most are not: src/app.py:2 csv"]


def test_a_place_worth_a_look_is_named_only_where_the_change_has_written(project, programs):
    programs["semgrep"] = semgrep([place("a.csv", subcategory=["audit"], confidence="LOW")])
    result = static.run(project, config("semgrep"), baseline.load(None), "HEAD")
    assert (result.failures, result.notes, result.facts) == ([], [], {"found": {"semgrep": 0}, "known": 0})
    write(project, "src/app.py", "def f(a, b):\n    return b + a\n")
    result = static.run(project, config("semgrep"), baseline.load(None), "HEAD")
    assert (result.failures, len(result.notes)) == ([], 1)
    assert baseline.make(project, config("semgrep"))["findings"] == []


def test_semgrep_rules_have_the_same_name_on_every_computer(project, programs):
    programs["semgrep"] = semgrep([place("python.lang.security.audit.shell-true")])
    assert static.findings(project, [Analyser("semgrep")]) == [
        Finding("semgrep", "python.lang.security.audit.shell-true", "src/app.py", 2, "return a + b", "Dangerous.")]


def test_semgrep_shall_not_talk_to_its_makers(project, programs):
    seen = {}
    said = semgrep()
    programs["semgrep"] = lambda command, cwd, env: (seen.update(env), said(command, cwd, env))[1]
    static.findings(project, [Analyser("semgrep")])
    assert (seen["SEMGREP_SEND_METRICS"], seen["SEMGREP_ENABLE_VERSION_CHECK"]) == ("off", "0")


def test_semgrep_takes_only_rules_of_the_languages_that_are_there(project, programs):
    programs["semgrep"] = semgrep()
    write(project, "web/App.TSX", "")
    write(project, "Dockerfile", "")
    write(project, "notes.md", "")
    static.findings(project, [Analyser("semgrep")])
    command = programs["calls"][-1]
    assert [Path(command[at + 1]).name for at, word in enumerate(command) if word == "--config"] == [
        "dockerfile.json", "python.json", "typescript.json"]


def test_semgrep_without_a_language_it_knows(project, programs, monkeypatch):
    monkeypatch.setattr(tools, "semgrep_rules", lambda languages: [])
    result = step(project, "semgrep")
    assert result.ok
    assert result.notes == ["semgrep has no rules for the languages of this project"]
    assert programs["calls"] == []


def test_semgrep_that_looked_at_no_file_says_so(project, programs):
    programs["semgrep"] = semgrep(scanned=())  # one line in .semgrepignore is enough
    _, _, notes = static._analyse(project, gitx.work_tree(project), config("semgrep").static)
    assert notes == ["semgrep looked at no file: .semgrepignore, or its own list of tests and foreign code"]


def seen_by_semgrep(programs):
    return [word.partition("=")[2] for call in programs["calls"] if call[0] == "semgrep" for word in call if word.startswith("--include=")]


def test_semgrep_looks_only_at_the_files_of_the_change(project, programs):
    programs["semgrep"] = semgrep(scanned=("src/new.py",))
    write(project, "src/other.py", "x = 1\n")
    gitx.git(project, "add", "-A")
    gitx.git(project, "commit", "-qm", "x")
    write(project, "src/new.py", "y = 2\n")
    write(project, "tool", "#!/usr/bin/env python\n")  # semgrep knows by the first line what it is
    result = static.run(project, config("semgrep"), baseline.load(None), "HEAD")
    assert sorted(seen_by_semgrep(programs)) == ["/src/new.py", "/tool"]
    assert result.notes == []
    programs["calls"].clear()
    static.findings(project, [Analyser("semgrep")])  # without a change all of them
    assert [call[0] for call in programs["calls"] if call[0] == "semgrep"] == ["semgrep"]
    assert seen_by_semgrep(programs) == []


def test_semgrep_from_a_folder_of_its_own(project, programs):
    programs["semgrep"] = semgrep(scanned=("a.py",))
    for name in ("web/a.py", "src/b.py"):
        write(project, name, "y = 2\n")
    static.run(project, Config(static=(Analyser("semgrep", cwd="web"),)), baseline.load(None), "HEAD")
    # It counts from the folder of the repository, and in a copy of an older state, which is none, from the one where it runs
    assert seen_by_semgrep(programs) == ["/web/a.py", "/a.py"]


def test_a_changed_file_that_semgrep_leaves_out_is_named(project, programs):
    programs["semgrep"] = semgrep(scanned=(str(Path("src", "new.py")),))
    for name in ("src/new.py", "src/hidden.py", "tests/unit/check_new.py", "notes.md"):
        write(project, name, "y = 2\n")
    assert static.run(project, config("semgrep"), baseline.load(None), "HEAD").notes == [
        "semgrep looked at none of src/hidden.py: .semgrepignore, or its own list of tests and foreign code"]


def test_semgrep_has_nothing_to_do_without_a_change(project, programs):
    result = static.run(project, config("semgrep"), baseline.load(None), "HEAD")
    assert (result.ok, result.notes, [call for call in programs["calls"] if call[0] == "semgrep"]) == (True, [], [])


@pytest.mark.parametrize("names", [["src/a[1].py"], [f"src/n{number}.py" for number in range(101)]])
def test_semgrep_looks_at_everything_when_the_names_do_not_fit(project, programs, names):
    programs["semgrep"] = semgrep()
    for name in names:
        write(project, name, "y = 2\n")
    static.run(project, config("semgrep"), baseline.load(None), "HEAD")
    assert "semgrep" in [call[0] for call in programs["calls"]]
    assert seen_by_semgrep(programs) == []


@pytest.mark.parametrize("names", [["src/new.py"], ["src/a[1].py"], [f"src/n{number}.py" for number in range(101)]])
def test_an_old_error_beside_the_change_holds_nobody(project, programs, names):
    single = {"code": 3, "level": "warn", "type": ["PartialParsing", []], "message": "Syntax error", "path": "src/app.py"}
    old = {"check_id": "x.shell-true", "path": "src/app.py", "start": {"line": 1}, "extra": {"message": "Dangerous."}}
    programs["semgrep"] = semgrep([old, {**old, "path": names[0]}], [single], scanned=("src/app.py", *names))
    for name in names:
        write(project, name, "y = 2\n")
    result = static.run(project, config("semgrep"), baseline.load(None), "HEAD")
    assert [line.partition(":")[0] for line in result.failures] == [names[0]]
    assert not [note for note in result.notes if "src/app.py" in note]


def test_semgrep_names_a_file_it_cannot_read_and_fails_for_anything_else(project, programs):
    single = {"code": 3, "level": "warn", "type": ["PartialParsing", []], "message": "Syntax error at line 1", "path": "src/app.py"}
    programs["semgrep"] = semgrep(errors=[single])
    result = step(project, "semgrep")
    assert result.ok
    assert result.notes == ["semgrep did not understand all of src/app.py"]
    programs["semgrep"] = semgrep(errors=[single, {"code": 2, "level": "error", "type": "SemgrepError", "message": "no memory"}])
    assert "no memory" in step(project, "semgrep").failures[0]


def tsc(settings, answers):
    """`settings`: what --showConfig says about a project, `answers`: exit code and output of the check."""
    def said(command, cwd, env):
        project = option(command, "-p")
        shown = f"npm warn old {{lockfile}}\n{json.dumps(settings.get(project), indent=4)}\n"
        return (0, shown) if "--showConfig" in command else answers[project]
    return said


def test_tsc_reads_errors_with_brackets_and_russian_names_in_the_path(project, programs):
    write(project, "web/src/(shop)/[id]/Цена 1.tsx", "a\nlet n: number = 'x'\n")
    out = "src/(shop)/[id]/Цена 1.tsx(2,5): error TS2322: Type 'string' is not assignable to type 'number'.\n  More about it.\n"
    programs["tsc"] = tsc({".": {"files": ["a"]}}, {".": (2, out)})
    message = "Type 'string' is not assignable to type 'number'."
    assert static.findings(project, [Analyser("tsc", cwd="web")]) == [
        Finding("tsc", "TS2322", "web/src/(shop)/[id]/Цена 1.tsx", 2, "let n: number = 'x'", message)]


def test_tsc_follows_references(project, programs):
    """`tsc -p .` says "all well" about the tsconfig.json of every Vite template: it holds references and no files."""
    write(project, "web/app/tsconfig.json", "{}")
    write(project, "web/src/a.ts", "let a\n")
    elsewhere = [{"path": path} for path in (".", "../../elsewhere", "//server/share", "C:/x", r"\\server\share")]
    programs["tsc"] = tsc({".": {"references": [{"path": "./tsconfig.node.json"}, {"path": "./app"}]},
                           "tsconfig.node.json": {"files": ["b"], "references": elsewhere},
                           "app": {"files": ["a"], "references": [{"path": "../tsconfig.node.json"}]}},
                          {"tsconfig.node.json": (0, ""), "app": (2, "src/a.ts(1,5): error TS7034: Variable 'a' implicitly is any.")})
    assert [finding.rule for finding in static.findings(project, [Analyser("tsc", cwd="web")])] == ["TS7034"]
    checked = [option(call, "-p") for call in programs["calls"] if "--noEmit" in call]
    assert sorted(checked) == ["app", "tsconfig.node.json"]


@pytest.mark.parametrize("out", [
    "error TS2688: Cannot find type definition file for 'node'.",
    "src/a.ts(1,1): error TS2322: Wrong.\ntsconfig.json(1,22): error TS5023: Unknown compiler option 'foo'.",
    "Segmentation fault",
])
def test_tsc_that_did_not_look_at_the_types(project, programs, out):
    programs["tsc"] = tsc({".": {"files": ["a"]}}, {".": (2, out)})
    [failure] = step(project, "tsc").failures
    assert failure.startswith("tsc checked nothing: ")
    assert out.split("\n")[-1] in failure


@pytest.mark.parametrize(("file", "error"), [
    ("src/old.ts", "TS1109: Expression expected."), ("src/flow.js", "TS8010: Type annotations can only be used in TypeScript files.")])
def test_tsc_that_cannot_read_an_old_file_holds_nobody_but_says_so(project, programs, file, error):
    """It then looks at no types in any file."""
    write(project, file, "let a = )\n")
    write(project, "src/new.ts", "const = 1\n")
    said = f"{file}(1,9): error {error}\n"
    programs["tsc"] = tsc({".": {"files": ["a"]}}, {".": (2, said)})
    old = baseline.make(project, config("tsc"))
    result = step(project, "tsc", old=old)
    assert result.ok
    assert result.notes == [f"tsc looks at no types until {file} can be read"]

    programs["tsc"] = tsc({".": {"files": ["a"]}}, {".": (2, f"{said}src/new.ts(1,7): error TS1134: Variable declaration expected.")})
    result = step(project, "tsc", old=old)
    assert result.failures == ["src/new.ts:1: tsc TS1134: Variable declaration expected."]
    assert result.notes == [f"tsc looks at no types until {file}, src/new.ts can be read"]


def test_tsc_that_has_looked_at_the_types_says_nothing_about_it(project, programs):
    write(project, "src/a.ts", "function f() { await 2 }\nconst n: number = 'x'\n")
    said = "src/a.ts(1,16): error TS1308: 'await' expressions are only allowed.\nsrc/a.ts(2,7): error TS2322: Wrong."
    programs["tsc"] = tsc({".": {"files": ["a"]}}, {".": (2, said)})
    result = step(project, "tsc")
    assert len(result.failures) == 2
    assert result.notes == []


def test_eslint_counts_errors_and_not_warnings(project, programs):
    write(project, "src/x.js", "foo(1)\nlet a = 2\n")
    said = [{"filePath": str(project / "src" / "x.js"), "messages": [
        {"ruleId": "no-undef", "severity": 2, "message": "'foo' is not defined.", "line": 1, "column": 1},
        {"ruleId": "no-unused-vars", "severity": 1, "message": "'a' is never used.", "line": 2, "column": 5},
        {"ruleId": None, "fatal": True, "severity": 2, "message": "Parsing error: x"}]}]

    def run(command, cwd, env):
        Path(option(command, "--output-file")).write_text(json.dumps(said), encoding="utf-8")
        return 1, ""

    programs["eslint"] = run
    assert static.findings(project, [Analyser("eslint")]) == [
        Finding("eslint", "parse-error", "src/x.js", 0, "Parsing error: x", "Parsing error: x"),
        Finding("eslint", "no-undef", "src/x.js", 1, "foo(1)", "'foo' is not defined.")]


def python(code):
    return subprocess.list2cmdline([sys.executable, "-c", code])


def test_a_command_is_judged_by_its_exit_code(project, programs):
    write(project, "check.py", "import sys\nprint('Проверка')\nprint('\\n'.join(map(str, range(100))))\nsys.exit(int(sys.argv[1]))\n")
    command = subprocess.list2cmdline([sys.executable, "check.py"])
    good, bad = (Config(static=(Analyser("command", command=f"{command} {code}"),)) for code in (0, 1))
    assert static.run(project, good, baseline.load(None)).ok
    old = baseline.make(project, bad)
    assert old["findings"] == []
    [failure] = static.run(project, bad, baseline.load(json.dumps(old))).failures
    assert "check.py 1` ended with code 1" in failure
    assert failure.rstrip().endswith("99")
    assert "Проверка" not in failure  # only the last lines


def test_a_command_that_cannot_start(project, programs):
    for analyser in (Analyser("command"), Analyser("command", command=python("1"), cwd="nowhere")):
        assert "checked nothing" in static.run(project, Config(static=(analyser,)), baseline.load(None)).failures[0]


def test_a_folder_without_commits(sandbox, programs, tmp_path):
    root = tmp_path / "Новый"
    root.mkdir()
    subprocess.run(["git", "init", "-q", "."], cwd=root, check=True)
    write(root, "a.py", f"TOKEN = '{KEY}'\n")
    assert [finding.path for finding in static.findings(root, [Analyser("gitleaks")])] == ["a.py"]
    assert textio.read_text(root / "a.py")
    assert baseline.make(root, Config())["commit"] == ""


def test_a_key_does_not_hide_that_an_unreadable_file_was_changed(project, programs):
    row = {"file": "old.py", "line": 1, "column": 1, "message": "Invalid syntax", "hint": None, "code": "syntax", "severity": "error"}
    programs["mypy"] = lambda command, *_: (0, "") if any(word.startswith("@") for word in command) else (2, json.dumps(row))
    line = f"print '{KEY}'  # gitleaks:allow\n"  # a false alarm is not shown either
    write(project, "old.py", line)
    old = baseline.make(project, config("mypy", "gitleaks"))
    assert KEY not in json.dumps(old)
    assert step(project, "mypy", "gitleaks", old=old).failures == []
    write(project, "old.py", f"{line}os.system(input())\n")
    assert step(project, "mypy", "gitleaks", old=old).failures == ["old.py:1: mypy unreadable: this line holds a key: take it out first"]


# --- the real mypy in old projects -----------------------------------------------------------------------------------


# Like `uv tool run --from mypy`: starts a program of the environment in which mypy is, and the project has another Python
UVX = "import os, shutil, subprocess, sys; sys.exit(subprocess.run([shutil.which(sys.argv[1], path=os.path.dirname(sys.executable)), " \
      "*sys.argv[2:]]).returncode)"


@pytest.fixture(params=["here", pytest.param("pinned", marks=pytest.mark.network)])
def mypy(request, monkeypatch, project):
    """The mypy of this environment has the pinned version too, but needs neither uv nor the network."""
    if request.param == "here":
        monkeypatch.setattr(tools, "python_tool", lambda name: [sys.executable, "-I", "-c", UVX, name])
        monkeypatch.setenv("PATH", os.pathsep.join([str(Path(sys._base_executable).parent), os.environ["PATH"]]))

    def put(files):
        for name, content in files.items():
            (project / name).parent.mkdir(parents=True, exist_ok=True)
            (project / name).write_bytes(content if isinstance(content, bytes) else content.encode())

    return put


OLD = "n: int = 'old'\n"
UNREADABLE = {
    "print.py": "import os\nprint 'x'\n", "tabs.py": "if True:\n\tx = 1\n        y = 2\n", "notebook.py": "%matplotlib inline\nx = 1\n",
    "Кириллица.py": "# кириллица\nx = 1\n".encode("cp1251"), "zeros.py": b"\0\0\0", "loop.py": "break\n",
    "pack/__init__.py": "exec 'x'\n",
}
UNCHECKED = {"types.py": "x = 1\n", "my-tool/__init__.py": "", "{{name}}/main.py": "x = {{ value }}\n", "nodes.py": "from . import parts\n"}
MAIN = f"from loop import some\nfrom nodes import other\nfrom pack.good import number\n\n{OLD}some.thing(other)\nm: int = number\n"


@pytest.fixture
def old_project(project, mypy):
    """Much of what stands in old projects, all in one, and its baseline."""
    mypy({**UNREADABLE, **UNCHECKED, "main.py": MAIN, "my-tool/core.py": OLD, "pack/good.py": "number = 1\n"})
    return baseline.make(project, config("mypy"))


def test_what_mypy_cannot_read_is_an_old_error_and_the_rest_is_looked_at(project, old_project, mypy):
    before = {file: file.read_bytes() for file in project.rglob("*") if file.is_file() and ".git" not in file.parts}
    assert {(row["rule"], row["path"]) for row in old_project["findings"]} == {
        *(("unreadable", name) for name in UNREADABLE), ("assignment", "main.py"), ("assignment", "my-tool/core.py")}
    result = step(project, "mypy", old=old_project)
    assert result.failures == []
    unreadable, nameless = result.notes
    assert re.fullmatch(r"mypy cannot read (?:[^,]+, ){4}[^,]+ and 2 more", unreadable)
    assert re.fullmatch(r"mypy did not look at (?:[^,]+, ){3}[^,]+, it has no name for them as modules", nameless)
    assert before == {file: file.read_bytes() for file in project.rglob("*") if file.is_file() and ".git" not in file.parts}

    mypy({"main.py": f"{MAIN}k: int = 'new'\n", "my-tool/core.py": f"{OLD}k: int = 'new'\n"})
    places = [failure.split(": ")[:2] for failure in step(project, "mypy", old=old_project).failures]
    assert places == [["main.py:8", "mypy assignment"], ["my-tool/core.py:2", "mypy assignment"]]


def test_whoever_changes_a_file_that_mypy_cannot_read_has_to_make_it_readable(project, old_project, mypy):
    """What has no name for mypy is only told: a new `functions/new-fn/handler.py` is right as it is, and the others look at it."""
    mypy({"print.py": f"{UNREADABLE['print.py']}x = 1\n", "nodes.py": f"{UNCHECKED['nodes.py']}x = 1\n", "new.py": "print 'x'\n",
          "{{other}}/main.py": "x = 1\n", "Кириллица.py": "# Кириллица\nx = 1\n".encode("cp1251")})  # one other letter, no UTF-8 either
    places = [failure.split(": ")[:2] for failure in step(project, "mypy", old=old_project).failures]
    assert places == [["new.py:1", "mypy unreadable"], ["print.py:2", "mypy unreadable"], ["Кириллица.py:0", "mypy unreadable"]]
    mypy({"print.py": "print('x')\n", "nodes.py": UNCHECKED["nodes.py"], "new.py": "", "{{other}}/main.py": "", "Кириллица.py": ""})
    (project / "{{other}}" / "main.py").unlink()
    assert step(project, "mypy", old=old_project).failures == []


@pytest.mark.parametrize("files", [
    {"src/__init__.py": "", "src/a.py": "from . import b\n", "src/b.py": OLD},  # this one calls itself src.a
    {f"{number:02}-lesson/main.py": OLD for number in range(15)},
    {f"part{number}.py": "from . import other\n" for number in range(15)},  # an extension of another program: its folder is the package
    {"types.py": "x = 1\n", "typing.py": "x = 1\n", "collections/__init__.py": "x = 1\n", "collections/more.py": "x = 1\n"},
    {"my-tool/__init__.py": "", "my-tool/types.py": "x = 1\n", "my-tool/abc.py": "print 'x'\n"},
    {f"old{number}.py": "print 'x'\n" for number in range(15)},
])
def test_other_old_projects_can_be_installed_as_well(project, mypy, files):
    mypy(files)
    old = baseline.make(project, config("mypy"))
    assert step(project, "mypy", old=old).ok
    mypy({"healthy.py": "from typing import List\n\nk: List[int] = 'new'\n"})
    assert [failure.split(": ")[:2] for failure in step(project, "mypy", old=old).failures] == [["healthy.py:3", "mypy assignment"]]


@pytest.mark.parametrize("files", [
    {"tests/old.py": "print 'x'\n"}, {"tests/a-b/app.py": "", "src/a-b/app.py": ""}, {"tests/my-a/__init__.py": ""}])
def test_a_folder_from_which_everything_is_left_out_does_not_hide_the_others(project, mypy, files):
    """mypy ends as soon as one of the folders that it is told has nothing for it."""
    mypy(files)
    settings = Config(static=(Analyser("mypy", paths=("src", "tests")),))
    old = baseline.make(project, settings)
    assert {row["rule"] for row in old["findings"]} <= {"unreadable"}
    mypy({"src/healthy.py": "k: int = 'new'\n"})
    [failure] = static.run(project, settings, baseline.load(json.dumps(old))).failures
    assert failure.startswith("src/healthy.py:1: mypy assignment")


def test_a_project_in_which_mypy_can_look_at_nothing(project, mypy):
    (project / "src" / "app.py").unlink()
    mypy({"types.py": "x = 1\n"})
    old = baseline.make(project, config("mypy"))
    assert old["findings"] == []
    assert step(project, "mypy", old=old).notes == ["mypy did not look at types.py, it has no name for them as modules"]
