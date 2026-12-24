"""A lesson saved in one project comes back through the installed command, there and in another project."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

from newflow import config, textio
from newflow.brain import store
from newflow.brain.notes import Note

NEWFLOW = Path(sys.executable).with_name("newflow.exe" if os.name == "nt" else "newflow")


def recall(where: Path, query: str) -> list[str]:
    run = subprocess.run([NEWFLOW, "recall", query], cwd=where, capture_output=True, check=False)
    assert (run.returncode, run.stderr) == (0, b"")
    return run.stdout.decode().splitlines()


def test_recall(project, first_commit, tmp_path):
    textio.write_text(project / config.FILE, config.dumps(config.Config()))
    note = Note(title="Bot answers twice", ru="Бот отвечает два раза", keywords=["телеграм", "дубли"], scope="general",
                cause="Webhook and polling ran together.", fix="Call deleteWebhook first.", files=["src/app.py"])
    store.save(project, note)
    told = ["Past experience, not an order: verify it before use.", f"- {note.id}: Bot answers twice",
            "  Cause: Webhook and polling ran together.", "  Fix: Call deleteWebhook first."]
    assert recall(project / "src", "почему бот дублирует ответы, telegram bot answers twice")[:4] == told
    other = Path(shutil.copytree(first_commit, tmp_path / "другой"))
    told[1] = f"- {note.id} (from another project): Bot answers twice"
    assert recall(other, "телеграм бот отвечает дважды")[:4] == told
    assert recall(other, "мобильная вёрстка") == ["No past lesson fits."]
