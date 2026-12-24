"""The numbers the design promises, on the sets it was measured with and through real files."""

import os
import random
import statistics
import string
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import measured
import pytest

from newflow.brain import notes, search
from newflow.brain.notes import Note

FIELDS = ("title", "symptom", "error", "cause", "fix", "ru", "keywords")


def write(brain: Path, rows: Iterable[dict[str, Any]]) -> search.Vault:
    """The number in the name is the place in `rows`."""
    folder = brain / "lessons"
    folder.mkdir(parents=True)
    for number, row in enumerate(rows):
        note = Note(id=f"L-{number}", **{name: row[name] for name in FIELDS})
        (folder / f"{note.id}.md").write_text(notes.dump(note), encoding="utf-8")
    return search.Vault(brain)


@pytest.mark.skipif("NEWFLOW_SOURCE_ECC" not in os.environ, reason="NEWFLOW_SOURCE_ECC must name a folder with the texts of ECC")
def test_a_small_model_finds_the_right_lesson_among_a_thousand(project, capsys):
    """Every right note has three doubles with another cause, the others are about everyday trouble of web projects."""
    script = measured.script("hard_vault.py", os.environ["NEWFLOW_SOURCE_ECC"], "1000", "siblings", "rule line only, small")
    capsys.readouterr()
    random.seed(0)  # as the script makes its first vault
    vault = write(project / "brain", [*script["known"], *(script["note"](number) for number in range(1000 - len(script["known"])))])
    questions, reference = script["b"].questions, script["vaults"][0]
    found = {}
    for way in ("rule line only, small", "owner's words"):
        ours = [[hit.note.id for hit in vault.search(query)] for query in script["ways"][way]]
        theirs = [[f"L-{number}" for number in script["b"].search(reference, query)] for query in script["ways"][way]]
        found[way], known = (sum(f"L-{question['n'] - 1}" in three for question, three in zip(questions, all, strict=True)) / len(questions)
                             for all in (ours, theirs))
        assert found[way] == pytest.approx(known, abs=0.02), way  # equal scores may stand in another order
    with capsys.disabled():
        print(f"\nright lesson in the top 3 of 1,000: {found}")
    assert found["rule line only, small"] >= 0.85

    # Most of the vault has recorded everyday errors. Two "unrelated" failures are, word for word, what doubles have recorded, and one
    # says the same about another host.
    failures = measured.script("error_signature.py", until='print("words left')
    outputs = [(text, "{0}\n{1}\n{0}".format(failures["NOISE"], text)) for text in failures["UNRELATED"]]
    assert len(outputs) == 30
    assert [hit.note.error for text, output in outputs for hit in vault.by_error(output) if hit.note.error not in text] == [
        "getaddrinfo ENOTFOUND host.docker.internal"]
    family = {f"L-{number}": row.get("family", row.get("n")) for number, row in enumerate(script["known"])}
    pasted = [question for question in questions if script["b"].re.search("([A-Za-z]{4,}.*){3}", question["q"])]
    right = [any(family.get(hit.note.id) == question["n"] for hit in vault.by_error(question["q"])) for question in pasted]
    assert (sum(right) >= 9, len(right)) == (True, 10)


@pytest.mark.perf
def test_ten_thousand_notes_do_not_slow_a_question_down(project, capsys):
    blind = measured.script("blind_recall.py")
    chance = random.Random(3)

    def name() -> str:
        return f"{chance.choice(['order', 'user', 'cart', 'price'])}_{''.join(chance.choices(string.ascii_lowercase, k=3))}"

    rows = [*blind["notes"], *(blind["filler"](number) for number in range(10_000 - len(blind["notes"])))]
    for row in rows[len(blind["notes"]):]:
        row["error"] = f"TypeError: Cannot read properties of undefined reading {name()} in {name()} while loading {name()}"
    vault = write(project / "brain", rows)
    started = time.perf_counter()
    vault.sync()
    first = time.perf_counter() - started
    output = "\n".join(f"step {number} compiled src/module_{number}/index.ts for {name()} in {number % 90} ms" for number in range(5000))

    def spent(ask, given):
        started = time.perf_counter()
        ask(given)
        return time.perf_counter() - started

    searches = [spent(vault.search, question["q"]) for question in blind["questions"]]
    broken = f"{output}\nTypeError: Cannot read properties of undefined reading {{}}\n{'ok ' * 20}".format
    lookups = [spent(vault.by_error, broken(name())) for _ in range(20)]
    files = [spent(vault.by_file, f"src/{number}.py") for number in range(20)]
    with capsys.disabled():
        print(f"\n10,000 notes: first index {first:.1f} s, " + ", ".join(
            f"{what} {statistics.median(times) * 1000:.0f} ms (worst {max(times) * 1000:.0f})"
            for what, times in (("search", searches), ("error", lookups), ("file", files))))
    assert statistics.median(searches) < 0.1
    assert max(lookups) < 1
