"""What `done` leaves for others: status.json for the end of a turn, the trailers of a commit for the git lock and CI."""

import json
import subprocess
from pathlib import Path

from newflow.brain.notes import Note
from newflow.checks.report import Request
from newflow.turn import finish
from newflow.turn.runs import Run, Status

PROOF = {"src/a b.css": "tests/a.py::test_a", "b.sql": "tests/b.py::test_b"}
REQUEST = Request(id="", root="", base="", tree="", change="fix", proof=PROOF, until=0, recall=True, draft="", no_lesson="", message="",
                  session="", ide="")


def test_the_file_has_exactly_these_fields(tmp_path):
    Run(tmp_path).write(Status("failed", step="unit", pid=1, text="Mend it."))
    status = json.loads((tmp_path / "status.json").read_text(encoding="utf-8"))
    assert status.pop("at") > 1_700_000_000
    assert status == {"phase": "failed", "step": "unit", "pid": 1, "seen": False, "text": "Mend it."}


def trailers(root: Path, request: Request, note: Note | None) -> list[str]:
    text = finish._message(request, note, "fix: a sum")
    return subprocess.run(["git", "interpret-trailers", "--parse"], cwd=root, input=text.encode(), capture_output=True,
                          check=True).stdout.decode().splitlines()


def test_git_reads_the_trailers(tmp_path):
    assert trailers(tmp_path, REQUEST, Note(type="fix", title="x", id="L-20261224-0101")) == [
        "Newflow-Change: fix", "Newflow-Lesson: L-20261224-0101", "Newflow-Proof: src/a b.css=tests/a.py::test_a",
        "Newflow-Proof: b.sql=tests/b.py::test_b"]
    said = Request(**{**vars(REQUEST), "proof": {}, "no_lesson": "a typo", "message": "x\n\nWhy.\n\nCo-Authored-By: A <a@b.c>"})
    assert trailers(tmp_path, said, None) == ["Newflow-Change: fix", "Newflow-No-Lesson: a typo", "Co-Authored-By: A <a@b.c>"]
    without = Request(**{**vars(REQUEST), "change": "", "proof": {}, "no_lesson": "only\n\na typo: x"})
    assert trailers(tmp_path, without, None) == ["Newflow-No-Lesson: only a typo: x"]
