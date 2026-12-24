"""Messages that quote the end of what a program said. A key that the quotation cuts in two must not come through as its second half."""

from pathlib import Path

import pytest

from newflow import gitx, proc, textio, tools
from newflow.checks import gitleaks, runners
from newflow.config import Suite
from newflow.errors import NewflowError
from newflow.install import doctor, machine, survey
from newflow.turn import done, runs

KEY = "ghp_" + "aB3dE6gH9jK2mN5pQ8sT1vW4yZ7012345678"
NOTHING = survey.Survey([], [], [], {}, [], {}, [])
LONG = "\n".join(["the beginning", "-----BEGIN PRIVATE KEY-----", *["aB3d" * 16] * 100, "-----END PRIVATE KEY-----", "yyy"])


# What says so, how much of the program it shows, and the function
QUOTED = {
    "a tool": (300, lambda root: machine._start("ruff")),
    "uv": (150, lambda root: machine.code_map(root, code=False)),
    "the hooks of Graphify": (300, lambda root: machine._install_hooks(root, Path("graphify"))),
    "the look for keys": (500, lambda root: survey.keys(root, NOTHING)),
    "gitleaks": (300, lambda root: gitleaks.ask(root, ["dir", "."])),
    "Python": (200, lambda root: doctor._python(root, Suite("pytest"))),
    "the version of Graphify": (500, lambda root: tools.graphify()),
}


@pytest.fixture
def told(sandbox, tmp_path, monkeypatch):
    """The message about a program that ended so, and its hint."""
    monkeypatch.setattr(tools, "python_tool", lambda name: [name])
    monkeypatch.setattr(tools, "gitleaks", lambda: Path("gitleaks"))
    monkeypatch.setattr(tools, "uv", lambda: "uv")
    monkeypatch.setattr(tools, "_program", lambda name: name)

    def tell(name, say, done):
        monkeypatch.setattr(proc, "run", lambda *args, **more: done)
        if name == "uv":
            monkeypatch.setattr(tools, "graphify", lambda: None)
        try:
            return str(say(tmp_path)), ""
        except NewflowError as error:
            return error.message, error.hint

    return tell


@pytest.mark.parametrize(("name", "limit", "say"), [
    *((name, *row) for name, row in QUOTED.items()), ("a reason", 300, lambda root: machine.short(f"{KEY} {'y' * 280}"))])
def test_no_half_of_a_key(told, name, limit, say):
    said = f"the beginning {KEY} {'y' * (limit - 20)}"  # a plain cut goes through the middle of the key
    text, _ = told(name, say, proc.Result(1, said, 0.1, False))
    assert ("yyy" in text, KEY[-10:] in text, "***" in text) == (True, False, True)


@pytest.mark.parametrize("name", QUOTED)
def test_who_had_no_time_left_says_so(told, name):
    """On a busy computer the reason was empty, and an AI was told to reinstall a program or to repair settings that were right."""
    text, hint = told(name, QUOTED[name][1], proc.Result(124, "Downloading", 600.4, True))
    assert proc.BUSY in text + hint and "600 s" in text
    assert "Downloading" not in text and "reinstall" not in hint and "uv venv" not in text


def _interrupted(root):
    textio.write_text(root / "output.txt", LONG)
    return done.show(runs.Run(root), runs.Status("crashed"))


def _drawn(root):
    log = machine.map_log(root)
    textio.write_text(log, LONG)
    textio.write_text(log.with_suffix(".pid"), "0")
    return machine.last_drawing(root)[1]


@pytest.mark.parametrize("say", [
    lambda root: runners.tail(LONG), _interrupted, _drawn, lambda root: gitx._refusal(["commit"], b"", LONG).message,
], ids=["a test runner", "checks that were interrupted", "the code map", "git"])
def test_the_last_lines_show_no_half_of_a_private_key(sandbox, tmp_path, say):
    text = say(tmp_path)
    assert ("yyy" in text, "aB3d" in text) == (True, False)
