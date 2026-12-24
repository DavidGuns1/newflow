"""Every test runs with a separate home folder. The process moves there before any test or product code is imported."""

import atexit
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "tools"))
import sandbox as separate_home  # noqa: E402

REAL_HOME = Path.home()
SESSION_HOME = Path(tempfile.mkdtemp(prefix="newflow-tests-"))
atexit.register(shutil.rmtree, SESSION_HOME, ignore_errors=True)
_env = separate_home.environment(SESSION_HOME)
os.environ.clear()
os.environ.update(_env)


def pytest_configure() -> None:
    if REAL_HOME in (Path.home(), Path(os.environ["NEWFLOW_HOME"]).parent):
        pytest.exit("the tests did not leave the real home folder", returncode=3)


@pytest.fixture(scope="session", autouse=True)
def quick_servers() -> Iterator[None]:
    """Every HTTPServer asks for the name of this computer. On the macOS machines of GitHub the answer takes 35 seconds."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(socket, "getfqdn", lambda name="": name)
        yield


@pytest.fixture
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fresh home folder for one test."""
    home = tmp_path / "home"
    home.mkdir()
    for name, value in separate_home.environment(home).items():
        monkeypatch.setenv(name, value)
    return home


@pytest.fixture(scope="session")
def first_commit(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Made once and copied for every test: three calls of git cost up to a second on Windows."""
    root = tmp_path_factory.mktemp("template")
    (root / "src").mkdir()
    (root / "src" / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    for args in (["init", "-q", "-b", "main", "--template="], ["add", "."], ["commit", "-q", "-m", "first"]):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
    for folder in ("hooks", "info"):  # git makes them as well, the first one with a dozen of examples
        (root / ".git" / folder).mkdir(exist_ok=True)
    return root


@pytest.fixture
def project(sandbox: Path, first_commit: Path, tmp_path: Path) -> Path:
    """A git project with one commit on `main`. Its path has a space and Russian letters on purpose."""
    return Path(shutil.copytree(first_commit, tmp_path / "Мой проект"))
