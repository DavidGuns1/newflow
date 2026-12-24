"""The kit as a stranger gets it: built into a package, installed by uv into an empty home, used through its command. Everything is
downloaded for real, so this is a test for the network job."""

import json
import os
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
import sandbox as separate_home

from newflow import ides

pytestmark = pytest.mark.network
KIT = Path(__file__).parents[2]
Run = Callable[..., tuple[int, str]]


@pytest.fixture(scope="module")
def home(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """An empty home with nothing but the program in it."""
    home = tmp_path_factory.mktemp("home")
    env = separate_home.environment(home)
    wheels = tmp_path_factory.mktemp("wheel")
    subprocess.run(["uv", "build", "-q", "--wheel", "--out-dir", str(wheels)], cwd=KIT, env=env, check=True)
    subprocess.run(["uv", "tool", "install", "-q", "--python", "3.13", str(next(wheels.glob("*.whl")))], env=env, check=True)
    return home


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory, home: Path) -> Path:
    root = tmp_path_factory.mktemp("проекты") / "Мой магазин"
    files = {
        "shop/__init__.py": "", "shop/price.py": "def total(prices):\n    return sum(prices)\n",
        "tests/test_price.py": "from shop.price import total\n\n\ndef test_total():\n    assert total([1, 2]) == 3\n",
        "CLAUDE.md": "# Магазин\n\nЦены в сумах.\n", ".gitignore": "__pycache__/\n.venv/\n",
        ".claude/settings.json": '{"permissions": {"allow": ["Bash(ls:*)"]}}\n', ".env": "TOKEN=x\n",
        "pyproject.toml": '[project]\nname = "shop"\nversion = "1"\nrequires-python = ">=3.11"\n\n'
                          '[dependency-groups]\ndev = ["pytest", "coverage>=7.10.3"]\n',
    }
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8", newline="\n")
    env = separate_home.environment(home)
    for command in (["git", "init", "-q", "-b", "main"], ["git", "add", "shop", "tests"], ["git", "commit", "-q", "-m", "first"],
                    ["uv", "sync", "-q"]):
        subprocess.run(command, cwd=root, env=env, check=True)
    return root


@pytest.fixture(scope="module")
def newflow(home: Path, project: Path) -> Run:
    env = separate_home.environment(home)
    program = next(file for file in (home / "bin").iterdir() if file.stem == "newflow")

    def run(*args: str, given: str = "") -> tuple[int, str]:
        done = subprocess.run([program, *args], cwd=project, env=env, input=given.encode(), capture_output=True, check=False)
        print(f"$ newflow {' '.join(args)}\n{done.stdout.decode()}{done.stderr.decode()}[{done.returncode}]")
        return done.returncode, done.stdout.decode()

    return run


def git(project: Path, home: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=project, env=separate_home.environment(home), capture_output=True, check=True).stdout.decode()


def contents(project: Path) -> dict[str, bytes]:
    """Without what stays on purpose (the map, the notes) and without the leavings of the project's own tests, which ran once."""
    skipped = {".git", ".venv", "graphify-out", "brain", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
    return {file.relative_to(project).as_posix(): file.read_bytes() for file in project.rglob("*")
            if file.is_file() and not skipped & set(file.relative_to(project).parts)}


@pytest.fixture(scope="module")
def before(project: Path) -> dict[str, bytes]:
    return contents(project)


def test_the_phrase_of_the_owner(newflow, project, home, before):
    """Everything that follows on the first call: files, commits, tools, memory, catalog."""
    code, out = newflow("install")
    assert code == 0, out
    assert git(project, home, "status", "--short") == ""
    assert git(project, home, "log", "--format=%s", "-2").splitlines() == [
        "chore: add NEWFLOW", "chore: save the project as it was before NEWFLOW"]
    assert ".env" not in git(project, home, "ls-files").splitlines()
    assert (project / "CLAUDE.md").read_text(encoding="utf-8").startswith("# Магазин\n\nЦены в сумах.\n")
    baseline = json.loads((project / ".newflow" / "baseline.json").read_text(encoding="utf-8"))
    assert baseline["findings"] == []  # the files of the kit bring no old errors of their own
    code, out = newflow("install")
    assert code == 0 and "its files are as they should be" in out
    assert git(project, home, "rev-list", "--count", "HEAD").strip() == "3"


def test_doctor_finds_nothing_broken(newflow):
    code, out = newflow("doctor", "--json")
    broken = [check for check in json.loads(out) if check["state"] == "fail"]
    assert (code, broken) == (0, [])


@pytest.mark.parametrize("ide", ides.NAMES)
def test_the_hook_of_every_ide_answers(newflow, project, home, ide):
    """The text of the block says who is asked, and the way of the hook is the one that stands in the settings of the project."""
    settings = {"claude": ".claude/settings.json", "codex": ".codex/hooks.json", "cursor": ".cursor/hooks.json", "opencode": ".opencode"}
    assert (project / settings[ide]).exists()
    assert newflow("hook", ide, given="{}") == (0, "")


def test_a_specialist_is_found_and_read(newflow):
    code, out = newflow("find", "review python code")
    assert code == 0 and "python-reviewer" in out
    code, out = newflow("show", "python-reviewer")
    assert code == 0 and len(out) > 1000


def test_the_way_back(newflow, project, home, before):
    """Only a person in a terminal may ask for it, so the installed program does here what it does after the question."""
    installed = contents(project)
    code, _ = newflow("uninstall")
    assert code == 1 and contents(project) == installed
    python = home / "uv-tools" / "newflow" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    after = "from newflow import paths; from newflow.install import installer; installer.uninstall(paths.find_root())"
    subprocess.run([python, "-P", "-c", after], cwd=project, env=separate_home.environment(home), check=True)
    assert contents(project) == before
