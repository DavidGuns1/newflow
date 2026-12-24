"""Pinned programs: exactly the checked version, once per computer, and a clear word when something is missing."""

import hashlib
import io
import os
import platform
import re
import sys
import sysconfig
import tarfile
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from newflow import paths, proc, tools
from newflow.errors import NewflowError

PROGRAM = b"\x7fELF or MZ, the program itself"
SYSTEMS = [
    ("win32", "AMD64", "windows_x64.zip"), ("win32", "ARM64", "windows_arm64.zip"),
    ("darwin", "arm64", "darwin_arm64.tar.gz"), ("darwin", "x86_64", "darwin_x64.tar.gz"),
    ("linux", "x86_64", "linux_x64.tar.gz"), ("linux", "aarch64", "linux_arm64.tar.gz"),
]


def release(name):
    """A release archive of gitleaks: a zip for Windows, a tarball for the others."""
    out = io.BytesIO()
    if name.endswith(".zip"):
        with zipfile.ZipFile(out, "w") as box:
            box.writestr("README.md", "gitleaks")
            box.writestr("gitleaks.exe", PROGRAM)
    else:
        with tarfile.open(fileobj=out, mode="w:gz") as box:
            for file, data in (("README.md", b"gitleaks"), ("gitleaks", PROGRAM)):
                member = tarfile.TarInfo(file)
                member.size = len(data)
                box.addfile(member, io.BytesIO(data))
    return out.getvalue()


@pytest.fixture
def fetched(sandbox, monkeypatch):
    """Addresses that were asked for. The answers are release archives of gitleaks."""
    archives = {name: release(name) for _, _, name in SYSTEMS}
    sums = {name: hashlib.sha256(content).hexdigest() for name, content in archives.items()}
    pin = {"version": "8.30.1", "url": "https://example.com/v8.30.1", "sha256": sums}
    asked = []

    def fetch(url):
        asked.append(url)
        return io.BytesIO(archives[url.rpartition("gitleaks_8.30.1_")[2]])

    monkeypatch.setattr(tools, "pins", lambda: {"gitleaks": pin})
    monkeypatch.setattr(tools, "fetch", fetch)
    return asked


@pytest.mark.parametrize(("system", "machine", "file"), SYSTEMS)
def test_gitleaks_for_this_system_is_downloaded_once(fetched, monkeypatch, system, machine, file):
    monkeypatch.setattr(sys, "platform", system)
    monkeypatch.setattr(platform, "machine", lambda: machine)
    program = tools.gitleaks()
    assert program == paths.home() / "bin" / ("gitleaks-8.30.1.exe" if system == "win32" else "gitleaks-8.30.1")
    assert program.read_bytes() == PROGRAM
    assert os.access(program, os.X_OK)
    assert tools.gitleaks() == program
    assert fetched == [f"https://example.com/v8.30.1/gitleaks_8.30.1_{file}"]
    assert [path.name for path in program.parent.iterdir()] == [program.name]


def test_a_changed_gitleaks_is_not_unpacked(fetched, monkeypatch):
    for name in (pin := tools.pins()["gitleaks"])["sha256"]:
        pin["sha256"][name] = "0" * 64
    with pytest.raises(NewflowError, match=r"gitleaks 8\.30\.1.*not the checked"):
        tools.gitleaks()
    assert [path for path in paths.home().rglob("*") if path.is_file()] == []


def test_a_place_that_cannot_be_written_is_named(fetched):
    paths.home().mkdir(exist_ok=True)
    (paths.home() / "bin").write_text("a file is in the way", encoding="utf-8")
    with pytest.raises(NewflowError, match=r"cannot write.*bin"):
        tools.gitleaks()


def test_a_system_without_gitleaks_is_named(fetched, monkeypatch):
    monkeypatch.setattr(platform, "machine", lambda: "riscv64")
    with pytest.raises(NewflowError, match="riscv64"):
        tools.gitleaks()
    assert fetched == []


def program(folder, name, answer="", code=0):
    """A small program that prints one text."""
    folder.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        (folder / f"{name}.cmd").write_text(f"@echo {answer}\n@exit /b {code}\n", encoding="utf-8")
        return folder / f"{name}.cmd"
    (folder / name).write_text(f"#!/bin/sh\necho '{answer}'\nexit {code}\n", encoding="utf-8")
    (folder / name).chmod(0o755)
    return folder / name


@pytest.fixture
def only(sandbox, tmp_path, monkeypatch):
    """The only folder on PATH."""
    monkeypatch.delenv("NEWFLOW_GRAPHIFY", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "programs"))
    return tmp_path / "programs"


@pytest.mark.parametrize("name", ["ruff", "mypy", "semgrep"])
def test_a_python_tool_runs_through_uv_in_its_pinned_version(only, monkeypatch, name):
    uv = program(only, "uv", "not in the cache", 1)
    monkeypatch.setattr(sysconfig, "get_platform", lambda: "a usual one")
    pins = tools.pins()["python"]
    command = tools.python_tool(name)
    assert Path(command[0]) == uv
    assert command[1:] == ["tool", "run", "--exclude-newer", pins["before"], "--from", f"{name}=={pins[name]}", name]


@pytest.mark.parametrize(("machine", "place"), [("x86_64", "python on an Intel Mac"), ("arm64", "python")])
def test_an_intel_mac_gets_the_last_semgrep_that_is_made_for_it(monkeypatch, machine, place):
    monkeypatch.setattr(sys, "platform", "win32")
    pins = tools.pins()
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(os, "uname", lambda: SimpleNamespace(machine=machine), raising=False)
    assert tools.pins()["python"] == {**pins["python"], "semgrep": pins[place]["semgrep"]}


@pytest.mark.parametrize(("name", "processor", "python"), [("semgrep", "win-arm64", ["--python", "cpython-3.13-windows-x86_64"]),
                                                           ("semgrep", "win-amd64", []), ("ruff", "win-arm64", [])])
def test_semgrep_on_windows_with_an_arm_processor_is_the_usual_one(only, monkeypatch, name, processor, python):
    program(only, "uv")
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sysconfig, "get_platform", lambda: processor)
    pins = tools.pins()["python"]
    expected = ["tool", "run", "--offline", *python, "--exclude-newer", pins["before"], "--from", f"{name}=={pins[name]}", name]
    assert tools.python_tool(name)[1:] == expected


def test_a_tool_that_is_on_this_computer_needs_no_network(only):
    """uv asks the network again after ten minutes, also for an exact version, and gives up without it."""
    program(only, "uv")
    pins = tools.pins()["python"]
    expected = ["tool", "run", "--offline", "--exclude-newer", pins["before"], "--from", f"ruff=={pins['ruff']}", "ruff"]
    assert tools.python_tool("ruff")[1:] == expected


def test_uv_is_found_where_its_installer_puts_it(only):
    """The shell that ran the installer does not know the new folder yet."""
    uv = program(Path.home() / ".local" / "bin", "uv")
    assert Path(tools.python_tool("ruff")[0]) == uv


def test_without_uv_the_official_way_to_get_it_is_named(only, tmp_path, monkeypatch):
    program(tmp_path / "project", "uv")  # a foreign project must not become our uv
    monkeypatch.chdir(tmp_path / "project")
    monkeypatch.setenv("PATH", os.pathsep.join([str(only), "."]))
    with pytest.raises(NewflowError, match="uv") as caught:
        tools.python_tool("ruff")
    assert "https://astral.sh/uv/install." + ("ps1" if os.name == "nt" else "sh") in caught.value.hint


RULES = {
    "python/lang/security/audit/shell.yaml": b"rules: [a]\n",
    "javascript/express/security/injection.yml": b"rules: [b]\n",
    "typescript/angular/security/html.yaml": b"rules: [c]\n",
    "go/lang/security/x.yaml": b"rules: [d]\n",
}
NO_RULES = {
    "python/lang/security/audit/shell.py": b"os.system(x)\n", "python/lang/best-practice/b.yaml": b"a: b\n", "template.yaml": b"a: b\n",
    "yaml/argo/security/x.test.yaml": b"kind: Pod\n", "ruby/security/x.test.yml": b"a: b\n", "security/x.yaml": b"rules: []\n",
}


@pytest.fixture
def rules(sandbox, monkeypatch):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as box:
        for name, data in {**RULES, **NO_RULES}.items():
            member = tarfile.TarInfo(f"semgrep-rules-bcee624/{name}")
            member.size = len(data)
            box.addfile(member, io.BytesIO(data))
    lines = "".join(sorted(f"{name} {hashlib.sha256(data).hexdigest()}\n" for name, data in RULES.items()))
    digest = hashlib.sha256(lines.encode()).hexdigest()
    pin = {"version": "bcee624f7732fd29d7fea9a3256a4aa9d3a9bbe3", "url": "https://example.com/x", "digest": digest}
    asked = []
    monkeypatch.setattr(tools, "pins", lambda: {"semgrep-rules": pin})
    monkeypatch.setattr(tools, "fetch", lambda url: asked.append(url) or io.BytesIO(out.getvalue()))
    return pin, asked


def test_rules_of_the_languages_in_use(rules):
    folder = paths.library("semgrep") / "bcee624f7732"
    assert tools.semgrep_rules(["python"]) == [folder / "python"]
    assert tools.semgrep_rules(["go", "python", "python", "other", "", "..", "security"]) == [folder / "go", folder / "python"]
    assert tools.semgrep_rules([]) == []
    assert {path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file()} == set(RULES)
    assert len(rules[1]) == 1


def test_many_rules_for_javascript_are_meant_for_typescript_too(rules):
    assert [path.name for path in tools.semgrep_rules(["typescript"])] == ["javascript", "typescript"]


@pytest.fixture
def semgrep(rules, monkeypatch):
    """The rules for Python, and the commands that were run with what semgrep did."""
    [folder] = tools.semgrep_rules(["python"])
    commands, answers = [], []

    def run(command, cwd, *, env, timeout):
        commands.append(command)
        code, said = answers.pop(0)
        if not code:
            Path(command[-1]).write_text(said, encoding="utf-8")
        return proc.Result(code, said, 0.0, False)

    monkeypatch.setattr(proc, "run", run)
    monkeypatch.setattr(tools, "python_tool", lambda name: ["uv", "tool", "run", name])
    return folder, commands, answers


def test_the_rules_of_a_language_get_into_one_file_only_once(semgrep):
    folder, commands, answers = semgrep
    answers.append((0, '{"rules": []}'))
    one = tools.in_one_file(folder)
    assert (one, one.read_text(encoding="utf-8")) == (folder.parent / "python.json", '{"rules": []}')
    assert (tools.in_one_file(folder), len(commands)) == (one, 1)
    assert commands[0][:4] == ["uv", "tool", "run", "python"]
    assert commands[0][-2] == str(folder)
    assert sorted(path.name for path in folder.parent.iterdir()) == ["go", "javascript", "python", "python.json", "typescript"]
    assert tools.semgrep_rules(["python"]) == [folder]  # it is no folder of a language


def test_rules_that_cannot_be_put_into_one_file_stay_as_they_are(semgrep):
    folder, commands, answers = semgrep
    answers += [(1, "ImportError: cannot import name 'parse_yaml_preserve_spans'"), (0, "{}")]
    assert tools.in_one_file(folder) == folder
    assert "python stay in many files, which is slow: ImportError" in (paths.state() / "errors.log").read_text(encoding="utf-8")
    assert [path.name for path in folder.parent.iterdir() if path.is_file()] == []
    assert tools.in_one_file(folder).name == "python.json"  # and the next time it is tried again


def test_changed_rules_are_refused(rules):
    rules[0]["digest"] = "0" * 64
    with pytest.raises(NewflowError, match="not the checked"):
        tools.semgrep_rules(["python"])
    assert [path for path in paths.home().rglob("*") if path.is_file()] == []


def test_the_quiet_environment_keeps_other_programs_out_of_the_home_folder(sandbox):
    env = tools.quiet_env()
    assert (env["GRAPHIFY_NO_AUTO_REFRESH"], env["SEMGREP_SEND_METRICS"], env["SEMGREP_ENABLE_VERSION_CHECK"]) == ("1", "off", "0")
    places = [value for name, value in env.items() if name.endswith(("_FILE", "_PATH"))]
    assert len(places) == 3
    assert all(paths.state() in Path(place).parents for place in places)


def test_graphify_and_what_it_can_do(only, monkeypatch):
    assert tools.graphify() is None
    path = program(only, "graphify", "graphify 0.9.132")
    assert tools.graphify() == tools.Graphify(path, "0.9.132", has_lookup=True)
    program(only, "graphify", "graphify 0.9.126")
    assert tools.graphify() == tools.Graphify(path, "0.9.126", has_lookup=False)
    program(only, "graphify", "graphify 0.10.0")
    assert tools.graphify() == tools.Graphify(path, "0.10.0", has_lookup=True)


def test_graphify_by_its_variable(only, tmp_path, monkeypatch):
    program(only, "graphify", "graphify 0.9.1")
    mine = program(tmp_path / "Мой graphify", "graphify", "graphify 0.9.132")
    monkeypatch.setenv("NEWFLOW_GRAPHIFY", str(mine))
    found = tools.graphify()
    assert found and (found.path, found.version) == (mine, "0.9.132")
    monkeypatch.setenv("NEWFLOW_GRAPHIFY", str(tmp_path / "nothing"))
    with pytest.raises(NewflowError, match="NEWFLOW_GRAPHIFY"):
        tools.graphify()


@pytest.mark.parametrize(("answer", "code"), [("Traceback", 1), ("something else", 0)])
def test_a_graphify_that_does_not_work_is_not_a_missing_one(only, answer, code):
    program(only, "graphify", answer, code)
    with pytest.raises(NewflowError, match=re.compile("graphify.*does not work", re.DOTALL)):
        tools.graphify()
