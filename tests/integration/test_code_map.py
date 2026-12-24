"""The answer of the code map to the first search of a chat, with a program in the place of Graphify."""

import os
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from newflow import paths, proc, tokens
from newflow.flow import Flow
from newflow.hooks import handlers
from newflow.ides import Event

PROGRAM = """
import os, sys, time
from pathlib import Path
here = Path(__file__).parent
with (here / "asked.txt").open("a", encoding="utf-8") as file:
    print(sys.argv[1:], os.environ.get("GRAPHIFY_NO_AUTO_REFRESH"), Path.cwd().name, sep="|", file=file)
while not (here / "go").exists():
    time.sleep(0.02)
print((here / "answer.txt").read_text(encoding="utf-8"))
sys.exit(int((here / "code.txt").read_text()))
"""
ANSWER = "Graph: graphify-out/graph.json (3 nodes) | 1 nodes found\n\nNODE оплата() [src=src/app.py loc=L1 community=0]"


class Chats:
    def __init__(self, root: Path, bin: Path) -> None:
        self.root, self.bin, self.flow = root, bin, Flow(root)

    def answers(self, text: str, code: int = 0) -> None:
        (self.bin / "answer.txt").write_text(text, encoding="utf-8")
        (self.bin / "code.txt").write_text(str(code))

    def finish(self) -> None:
        """Let the program end and wait for that."""
        (self.bin / "go").touch()
        pids = [row.data["pid"] for row in self.flow.rows("search") if "pid" in row.data]
        end = time.monotonic() + 60
        while any(proc.alive(pid) for pid in pids):
            assert time.monotonic() < end
            time.sleep(0.02)

    def send(self, session: str = "a", patience: float = 60, **fields: str) -> str:
        """`patience`: how much time the hook has. A real one has less than two seconds, which means nothing on a busy computer."""
        event = Event("claude", fields.pop("kind", "after"), session, str(self.root), **{"tool": "search", **fields})  # type: ignore[arg-type]
        return handlers.handle(event, self.root, self.flow, lambda: time.time() + patience - handlers.HINT_SECONDS).context

    def asked(self) -> list[str]:
        file = self.bin / "asked.txt"
        return file.read_text(encoding="utf-8").splitlines() if file.exists() else []


@pytest.fixture
def chats(project: Path, sandbox: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Chats]:
    for name in ("GRAPHIFY_NO_AUTO_REFRESH", "PYTHONUTF8"):  # the handlers set them for their own process
        monkeypatch.setenv(name, "0")
    monkeypatch.delenv("NEWFLOW_GRAPHIFY", raising=False)
    bin = sandbox / "bin"
    bin.mkdir(exist_ok=True)
    (bin / "graphify.py").write_text(PROGRAM, encoding="utf-8")
    if os.name == "nt":
        (bin / "graphify.cmd").write_text(f'@"{sys.executable}" "%~dp0graphify.py" %*\n', encoding="utf-8")
    else:
        (bin / "graphify").write_text(f"#!{sys.executable}\n{PROGRAM}", encoding="utf-8")
        (bin / "graphify").chmod(0o755)
    (project / "graphify-out").mkdir()
    (project / "graphify-out" / "graph.json").write_text("{}", encoding="utf-8")
    chats = Chats(project, bin)
    chats.answers(ANSWER)
    yield chats
    chats.finish()
    chats.flow.close()


def errors() -> str:
    log = paths.state() / "errors.log"
    return log.read_text(encoding="utf-8") if log.exists() else ""


def test_a_quick_answer_comes_at_once_and_only_once(chats):
    chats.finish()
    text = chats.send(query=r"\bоплата\(")
    first, rest = text.split("\n", 1)
    assert 'graphify query "оплата"' in first
    assert rest == ANSWER
    assert chats.asked() == [f"['query', 'оплата', '--budget', '500']|1|{chats.root.name}"]
    assert chats.flow.last("search", session="a").data == {"hint": True}
    assert chats.send(query="another") == ""
    assert len(chats.asked()) == 1
    assert "оплата" in chats.send("b", query="оплата")
    assert list(paths.project_state(chats.root).glob("map-*")) == []


@pytest.mark.parametrize("later", [{"tool": "edit"}, {"tool": "shell", "command": "ls"}, {"tool": "search", "query": "x"},
                                   {"kind": "failed", "tool": "shell", "command": "ls x"}])
def test_a_late_answer_goes_out_with_the_next_call(chats, later):
    assert chats.send(patience=0, query="оплата") == ""
    assert chats.send(**later) == ""  # not ready yet, and nobody waits for it a second time
    chats.finish()
    assert chats.send("b", tool="shell", command="ls") == ""
    assert chats.send(**later).endswith(ANSWER)
    assert chats.send(**later) == ""


@pytest.mark.parametrize(("text", "code"), [("error: could not load graph: Expecting value", 1), ("", 0), ("Traceback\nboom", 1)])
def test_a_broken_map_gives_no_hint_but_a_record(chats, text, code):
    chats.answers(text, code)
    chats.finish()
    assert chats.send(query="payment") == ""
    assert "hook claude: NewflowError: graphify" in errors()
    assert chats.flow.last("search", session="a").data == {"hint": False}
    assert chats.send(query="payment") == ""
    assert len(chats.asked()) == 1


def test_half_of_a_key_does_not_get_into_the_record(chats):
    key = "ghp_" + "aB3dE6gH9jK2mN5pQ8sT1vW4yZ7012345678"
    chats.answers(f"Traceback {key} {'y' * 480}", 1)
    chats.finish()
    assert chats.send(query="payment") == ""
    assert ("yyy" in errors(), key[-10:] in errors()) == (True, False)


def test_nothing_found_is_no_error(chats):
    chats.answers("No matching nodes found.", 4)
    chats.finish()
    assert chats.send(query="payment") == ""
    assert errors() == ""


def test_a_missing_program_is_recorded_once(chats, monkeypatch):
    monkeypatch.setenv("NEWFLOW_GRAPHIFY", "no-such-graphify")
    assert chats.send(query="payment") == ""
    assert "no-such-graphify" in errors()
    assert chats.send(query="payment") == ""
    assert len([line for line in errors().splitlines() if not line.startswith(" ")]) == 1


@pytest.mark.parametrize("fields", [
    {"query": "**/*.tsx"}, {"tool": "shell", "command": "npm test | grep FAIL"}, {"tool": "shell", "command": "npm run build"},
    {"kind": "failed", "tool": "shell", "command": "grep payment src"}, {"tool": "edit"},
])
def test_what_is_no_search_in_the_code_leaves_the_question_for_later(chats, fields):
    chats.finish()
    assert chats.send(**fields) == ""
    assert chats.asked() == []
    assert ANSWER in chats.send(tool="shell", command="cd src && grep -rn payment . | head")


def test_without_a_map_nothing_is_asked(chats):
    (chats.root / "graphify-out" / "graph.json").unlink()
    assert chats.send(query="payment") == ""
    assert chats.asked() == []
    assert chats.flow.rows() == []


def test_a_long_answer_is_cut(chats):
    chats.answers("Graph: x\n" + "NODE something [src=src/app.py]\n" * 2000)
    chats.finish()
    text = chats.send(query="payment")
    assert 400 < tokens.estimate(text) <= 500


def together(count: int, action: Callable[[], str]) -> list[str]:
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(count) as pool:
        return list(pool.map(lambda _: action(), range(count)))


def test_searches_at_the_same_moment_ask_once(chats):
    chats.finish()
    answers = [text for text in together(4, lambda: chats.send(query="payment")) if text]
    assert len(chats.asked()) == 1
    chats.finish()
    answers += [text for text in together(4, lambda: chats.send(query="payment")) if text]
    assert len(answers) == 1
