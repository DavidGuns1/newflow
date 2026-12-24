"""interface.json: other people read it in a pull request, `done` writes it from the report of the contract step."""

import json

from newflow.checks.contract import Entry, step, to_json

ENTRIES = {
    "http GET /orders/{id}": Entry("http", "(id: int) -> Order", "Один заказ", "src/shop/api.py:14-18"),
    "cli shop export": Entry("cli", "<path>", 'Write "all" orders', "src/мой магазин/cli.py:3"),
}
TEXT = """\
{
  "cli shop export": {"signature": "<path>", "about": "Write \\"all\\" orders", "file": "src/мой магазин/cli.py"},
  "http GET /orders/{id}": {"signature": "(id: int) -> Order", "about": "Один заказ", "file": "src/shop/api.py"}
}
"""


def test_one_sorted_line_for_each_entry_and_no_line_numbers():
    assert to_json(ENTRIES) == TEXT
    assert list(json.loads(TEXT)) == sorted(ENTRIES)
    assert json.loads(to_json({})) == {}


def test_half_an_emoji_does_not_break_the_file():
    text = to_json({"http GET /": Entry("http", "()", "\ud83d", "src/\udcd0.py:1")})
    text.encode()
    assert json.loads(text)["http GET /"]["about"] == "\ud83d"


def test_the_step_carries_the_text_of_the_file_and_plain_lists():
    facts = step({}, ENTRIES).facts
    assert facts == {"found": {"cli": 1, "http": 1}, "added": sorted(ENTRIES), "changed": [], "removed": [], "interface": TEXT}
