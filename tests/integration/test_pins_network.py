"""Every pin once for real: `uv run pytest -m network`. The programs run with the separate home folder of the test."""

import json
from pathlib import Path

import pytest

from newflow import paths, proc, tools
from newflow.catalog import library

pytestmark = pytest.mark.network


@pytest.fixture(autouse=True)
def nothing_instead_of_the_download(monkeypatch):
    for name in ("NEWFLOW_SOURCE_ECC", "NEWFLOW_SOURCE_PONYTAIL", "NEWFLOW_GRAPHIFY"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize("name", ["ecc", "ponytail"])
def test_a_library_is_the_checked_one_and_nothing_in_it_is_held_back(sandbox, name):
    folder = library.ensure(name)
    assert library.digest(folder) == tools.pins()["libraries"][name]["digest"]
    assert [finding for finding in library.findings(name) if not finding.weak] == []


def test_gitleaks_starts(sandbox):
    assert proc.run([str(tools.gitleaks()), "version"], sandbox).out.strip() == tools.pins()["gitleaks"]["version"]


@pytest.mark.parametrize("name", ["ruff", "mypy"])
def test_a_python_tool_starts(sandbox, name):
    assert tools.pins()["python"][name] in proc.run([*tools.python_tool(name), "--version"], sandbox).out
    assert "--offline" in tools.python_tool(name)
    assert tools.pins()["python"][name] in proc.run([*tools.python_tool(name), "--version"], sandbox).out


def strangers(home):
    """Files that somebody else put into the home folder."""
    return {path for path in home.rglob("*") if path.is_file() and not path.is_relative_to(paths.home()) and "uv-tools" not in path.parts}


def test_semgrep_uses_our_rules_and_leaves_the_home_folder_alone(sandbox, project):
    (project / "src" / "app.py").write_text("import subprocess\n\n\ndef go(x):\n    subprocess.call(x, shell=True)\n", encoding="utf-8")
    [rules] = tools.semgrep_rules(["python"])
    before = strangers(sandbox)
    command = [*tools.python_tool("semgrep"), "scan", "--json", "--quiet", "--config", str(rules), "src"]
    answer = proc.run(command, project, env=tools.quiet_env())
    found = json.loads(answer.out[answer.out.index("{"):])["results"]
    ids = {result["check_id"].partition(f".{rules.parent.name}.")[2] for result in found}
    assert "python.lang.security.audit.subprocess-shell-true" in ids
    assert strangers(sandbox) == before


def test_graphify_is_recognised(sandbox):
    pins = tools.pins()["python"]
    installed = proc.run([tools.uv(), "tool", "install", "--exclude-newer", pins["before"], f"graphifyy=={pins['graphifyy']}"], sandbox)
    found = tools.graphify()
    assert found, installed.out
    assert (found.version, found.has_lookup) == (pins["graphifyy"], True)
    assert Path(found.path).is_relative_to(sandbox)
    assert not (sandbox / ".claude" / "skills").exists()
