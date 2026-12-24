"""The measured sets of the design. Their own scripts run here, so a test has the texts and the numbers of the measurement at hand."""

import sys
from pathlib import Path
from typing import Any

FOLDER = Path(__file__).parent.parent / "docs/superpowers/specs/2026-12-23-newflow-measurements"
NOTES, QUESTIONS = str(FOLDER / "blind_notes.json"), str(FOLDER / "blind_questions.json")


def script(name: str, *args: str, until: str = "") -> dict[str, Any]:
    """Every name the script defines. `until` is the text before which it stops."""
    path = FOLDER / name
    text = path.read_text(encoding="utf-8")
    values: dict[str, Any] = {"__name__": "measured", "__file__": str(path)}
    before, sys.argv = sys.argv, [name, NOTES, QUESTIONS, *args]
    try:
        exec(compile(text[:text.index(until)] if until else text, str(path), "exec"), values)
    finally:
        sys.argv = before
    return values
