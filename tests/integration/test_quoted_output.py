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


@pytest.mark.parametrize(("limit", "say"), [
    (300, lambda root: machine._start("ruff")),
    (150, lambda root: machine.code_map(root, code=False)),
    (300, lambda root: machine._install_hooks(root, Path("graphify"))),
    (300, lambda root: machine.short(f"{KEY} {'y' * 280}")),
    (500, lambda root: survey.keys(root, NOTHING)),
    (300, lambda root: gitleaks.ask(root, ["dir", "."])),
    (200, lambda root: doctor._python(root, Suite("pytest"))),
    (500, lambda root: tools.graphify()),
], ids=["a tool", "uv", "the hooks of Graphify", "a reason", "the look for keys", "gitleaks", "Python", "the version of Graphify"])
def test_no_half_of_a_key(sandbox, tmp_path, monkeypatch, limit, say):
    said = f"the beginning {KEY} {'y' * (limit - 20)}"  # a plain cut goes through the middle of the key
    monkeypatch.setattr(proc, "run", lambda *args, **more: proc.Result(1, said, 0.1, False))
    monkeypatch.setattr(tools, "python_tool", lambda name: [name])
    monkeypatch.setattr(tools, "gitleaks", lambda: Path("gitleaks"))
    monkeypatch.setattr(tools, "uv", lambda: "uv")
    monkeypatch.setattr(tools, "_program", lambda name: name)
    if limit == 150:
        monkeypatch.setattr(tools, "graphify", lambda: None)
    try:
        text = str(say(tmp_path))
    except NewflowError as error:
        text = error.message
    assert ("yyy" in text, KEY[-10:] in text, "***" in text) == (True, False, True)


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
