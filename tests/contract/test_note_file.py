"""The shape of a note: Obsidian shows it, the search reads it, and notes written today must be readable in later versions."""

from newflow.brain import notes
from newflow.brain.notes import Note

NOTE = Note(
    id="L-20261223-1412", type="fix", status="active", scope="project", date="2026-12-23", tool="cursor",
    ru="Кнопка оплаты не нажимается на айфоне",
    keywords=["pay", "tap", "checkout", "оплатить", "кнопка", "не нажимается", "айфон", "мобильный"],
    error="", files=["src/checkout.css"], test="tests/e2e/checkout.spec.ts::pay on phone", helped=0,
    title="Pay button does not react on phones",
    symptom="tapping Pay on iPhone does nothing.",
    cause="the transparent header layer covered the button.",
    fix="`pointer-events: none` on that layer.",
    failed="raising the button's z-index.",
)
FILE = """\
---
id: L-20261223-1412
type: fix
status: active
scope: project
date: 2026-12-23
tool: cursor
ru: Кнопка оплаты не нажимается на айфоне
keywords: [pay, tap, checkout, оплатить, кнопка, не нажимается, айфон, мобильный]
error: ""
files: [src/checkout.css]
test: tests/e2e/checkout.spec.ts::pay on phone
helped: 0
aliases: [Кнопка оплаты не нажимается на айфоне]
---
# Pay button does not react on phones
**Symptom:** tapping Pay on iPhone does nothing.
**Cause:** the transparent header layer covered the button.
**Fix:** `pointer-events: none` on that layer.
**Did not work:** raising the button's z-index.
"""


def test_the_note_of_the_design():
    assert notes.dump(NOTE) == FILE
    assert notes.parse(FILE) == NOTE


def test_keys_that_only_some_notes_have():
    full = Note(id="L-20261224-0900", repeats="L-20261201-1010", supersedes="L-20261202-1010", superseded_by="L-20261225-1010",
                branch="wip/menu", source="3fa9c1d2e4b7/L-20261224-0900", title="T", body="Free text.\n\n- a list")
    text = notes.dump(full)
    assert text.split("helped: 0\n")[1] == """\
repeats: L-20261201-1010
supersedes: L-20261202-1010
superseded_by: L-20261225-1010
branch: wip/menu
source: "3fa9c1d2e4b7/L-20261224-0900"
---
# T

Free text.

- a list
"""
    assert notes.parse(text) == full
