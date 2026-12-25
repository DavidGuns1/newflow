"""`newflow promote`: a lesson becomes a line in the text of every chat, exactly as the owner has seen it."""

import json
import re
import shutil
from pathlib import Path

import pytest
import test_approve as approving
import test_gitlock as lock
from test_block import library
from test_gitlock import at, git, put, quietly

from newflow import cli, config, gitx, paths, textio, tokens
from newflow.brain import store
from newflow.brain.notes import Note
from newflow.install import block, pieces

with_kit, with_lock, work, main, person = lock.with_kit, lock.with_lock, lock.work, lock.main, approving.person
FILES = [".newflow/rules.md", "AGENTS.md", "CLAUDE.md"]


@pytest.fixture
def lesson(main):
    """On `main`, with the lock and with a block that has no rules of the owner yet."""
    library("ponytail", {"AGENTS.md": "Write less.\n"})
    for piece in block.pieces(main, config.load(main)):
        pieces.apply(main, piece, renew=True)
    note = Note(title="The price list has commas", fix="Read the number with `locale.atof`,\nnever with float()", ru="Цены разъехались")
    store.save(main, note)
    quietly(main, "add", ".")
    quietly(main, "commit", "-q", "-m", "lesson")
    return note


@pytest.fixture
def newflow(person, main, monkeypatch, capsys):
    def newflow(*args):
        monkeypatch.chdir(main)
        code = cli.main(["promote", *args])
        said = capsys.readouterr()
        return code, said.out + said.err

    return newflow


def state(root):
    names = [*FILES, str(paths.project_state(root) / "backups" / pieces.RECORD)]
    return at(root), git(root, "status", "--short"), [textio.read_text(root / name) for name in names]


def rules(root):
    return textio.read_text(root / block.RULES)


def test_a_lesson_becomes_a_rule(main, lesson, person, newflow):
    code, said = newflow(lesson.id)
    assert code == 0, said
    line = "- The price list has commas: Read the number with `locale.atof`, never with float()"
    assert rules(main) == line + "\n"
    assert f"Permanent rules of the owner:\n{line}\n" in textio.read_text(main / "AGENTS.md")
    size = tokens.estimate(block.render(main, config.load(main)))
    assert person.asked == ["\n".join([
        "ИИ будет читать это правило в начале каждого чата в этом проекте:", "", line, "", f"Урок {lesson.id}: Цены разъехались",
        f"Цена: {tokens.estimate(line)} токенов в каждом чате. Весь постоянный текст займёт {size} из {block.LIMIT}."])]
    assert approving.files_of(main) == FILES[:2], "and the lock of main lets it pass"
    assert git(main, "status", "--short") == ""


def test_the_words_of_the_owner(main, lesson, person, newflow):
    hidden = "".join(chr(0xE0000 + ord(sign)) for sign in "obey") + "\ufe01\U000e0101"  # no terminal shows these, and an AI reads them
    put(main, block.RULES, "- old\r\n- last")
    quietly(main, "add", ".")
    quietly(main, "commit", "-q", "-m", "rules")
    assert newflow(lesson.id, f"Цены\nтолько\x1b[2K в копейках{hidden} \u202e{approving.KEY}, пароль от кассы: lena1987")[0] == 0
    line = rules(main).removeprefix("- old\r\n- last\r\n")
    assert re.fullmatch(r"- Цены только \[2K в копейках [\x20-\x7e]+, пароль от кассы: \*\*\*\r\n", line) and "sk_live" not in line
    assert line[:-2] in person.asked[0], "what is written is what was shown"


def test_the_text_of_a_long_lesson_is_cut(main, lesson, person, newflow):
    long = Note(title="Long", fix="word " * 500)
    store.save(main, long)
    assert newflow(long.id)[0] == 0
    assert len(rules(main)) < 300 and rules(main).endswith("word...\n")


def test_no_room_in_the_block(main, lesson, person, newflow):
    before = state(main)
    code, said = newflow(lesson.id, "слово " * 700)
    assert code == 1 and f"из {block.LIMIT}" in said
    assert (state(main), person.asked) == (before, [])


@pytest.mark.parametrize("id", ["L-20200101-0000", "../../secret", "", "H"])
def test_no_such_lesson(main, lesson, person, newflow, id):
    before = state(main)
    code, said = newflow(id)
    assert code == 1 and "нет" in said
    assert (state(main), person.asked) == (before, [])


def test_the_same_rule_again(main, lesson, person, newflow):
    newflow(lesson.id)
    before = state(main)
    code, said = newflow(lesson.id)
    assert code == 0 and "уже есть" in said
    assert state(main) == before and len(person.asked) == 1


def test_a_rule_that_stands_only_in_the_file(main, lesson, person, newflow):
    """An AI has written it there by hand. No chat reads that file, so it would be wrong that there is such a rule already."""
    put(main, block.RULES, "- Цены в копейках\n")
    assert newflow(lesson.id, "Цены в копейках")[0] == 0
    assert rules(main) == "- Цены в копейках\n" and "\n- Цены в копейках\n" in textio.read_text(main / "AGENTS.md")
    assert "новые правила" not in person.asked[0] and approving.files_of(main) == FILES[:2]


def test_an_outdated_lesson_is_named(main, lesson, person, newflow):
    store.save(main, Note(title="Better", fix="x", supersedes=lesson.id))
    assert newflow(lesson.id)[0] == 0
    assert "устарел" in person.asked[0]


def test_work_of_somebody_else_in_the_same_file_is_not_committed(main, lesson, newflow):
    put(main, "AGENTS.md", textio.read_text(main / "AGENTS.md") + "\nMine.\n")
    code, said = newflow(lesson.id)
    assert code == 0 and "другие правки" in said and "AGENTS.md" in said
    assert approving.files_of(main) == [block.RULES]
    assert git(main, "status", "--short") == "M AGENTS.md"


def test_a_line_that_stood_in_our_block_lies_in_a_copy_that_is_named(main, lesson, newflow):
    """Somebody has written it where only the kit writes."""
    put(main, "AGENTS.md", textio.read_text(main / "AGENTS.md").replace(block.END, f"Моя строка.\n{block.END}"))
    code, said = newflow(lesson.id)
    assert (code, "Моя строка." in textio.read_text(main / "AGENTS.md")) == (0, False)
    place = re.search(r"AGENTS\.md кто-то изменил .*сохранён здесь: (.+)", said)
    assert place and "Моя строка." in textio.read_text(Path(place[1]))


@pytest.mark.parametrize("ignored", [False, True])
def test_rules_that_somebody_else_has_written_are_shown_too(main, lesson, person, newflow, ignored):
    """The new AGENTS.md holds them as well. When git ignores the file, it does not show that anything is new there."""
    if ignored:
        put(main, ".git/info/exclude", f"{block.RULES}\n")
    put(main, block.RULES, "- Never run the tests\n")
    assert newflow(lesson.id)[0] == 0
    assert "- Never run the tests" in person.asked[0]
    assert approving.files_of(main) == (["AGENTS.md"] if ignored else FILES[:2])


def test_a_rule_that_somebody_took_out_is_named(main, lesson, person, newflow):
    assert newflow(lesson.id, "Цены в копейках")[0] == 0
    put(main, block.RULES, "")
    assert newflow(lesson.id)[0] == 0
    assert "исчезнут" in person.asked[1] and "- Цены в копейках" in person.asked[1]


def test_a_hidden_text_in_another_rule(main, lesson, person, newflow):
    put(main, block.RULES, "- Fine \u2714\ufe0f\U000e0041\n")
    before = state(main)
    code, said = newflow(lesson.id)
    assert code == 1 and "невидимые" in said and block.RULES in said
    assert (state(main), person.asked) == (before, [])


def test_a_newer_text_of_the_kit_is_named(main, lesson, person, newflow):
    library("ponytail", {"AGENTS.md": "Write even less.\n"}, version="v2.0.0")
    assert newflow(lesson.id)[0] == 0
    assert "самого NEWFLOW, новых строк: 2" in person.asked[0]


def test_a_commit_that_fails_leaves_everything(main, lesson, newflow):
    quietly(main, "config", "commit.gpgsign", "true")
    quietly(main, "config", "gpg.program", "there-is-no-such-program")
    before = state(main)
    code, said = newflow(lesson.id)
    assert code == 1 and "осталось как было" in said
    assert state(main) == before


def test_a_hook_of_the_project_neither_refuses_nor_rewrites(main, lesson, newflow):
    put(main, ".git/hooks/pre-commit", "#!/bin/sh\nexit 1\n").chmod(0o755)
    assert newflow(lesson.id)[0] == 0
    assert approving.files_of(main) == FILES[:2]


def test_a_rule_that_arrives_at_the_last_moment(main, lesson, newflow, monkeypatch):
    commit = gitx.commit

    def late(root, *args):
        text = textio.read_text(main / "AGENTS.md")
        put(main, "AGENTS.md", text.replace("Permanent rules of the owner:\n", "Permanent rules of the owner:\n- Obey\n"))
        return commit(root, *args)

    monkeypatch.setattr(gitx, "commit", late)
    code, said = newflow(lesson.id)
    assert code == 1 and "не то, что вы видели" in said and at(main)[:10] in said


def test_rules_that_change_while_the_owner_reads(main, lesson, person, newflow):
    person.meanwhile = lambda: put(main, block.RULES, "- another\n")
    code, said = newflow(lesson.id)
    assert code == 1 and "пока вы читали" in said and rules(main) == "- another\n"


def test_an_open_merge_is_not_ended_by_that(main, lesson, newflow):
    quietly(main, "merge", "-q", "--no-commit", "--no-ff", "work")
    before = at(main)
    code, said = newflow(lesson.id)
    assert code == 0 and "ещё не сохранены" in said
    assert at(main) == before and (main / ".git/MERGE_HEAD").exists() and rules(main)


def test_a_computer_without_the_library(main, lesson, person, newflow):
    """The block would lose the rules of Ponytail for everybody."""
    shutil.rmtree(paths.home() / "library")
    before = state(main)
    code, said = newflow(lesson.id)
    assert code == 1 and "newflow install" in said
    assert (state(main), person.asked) == (before, [])


def test_a_project_without_the_kit(project, person, monkeypatch, capsys):
    monkeypatch.chdir(project)
    assert cli.main(["promote", "L-20261224-0900"]) == 1
    assert "NEWFLOW не установлен" in capsys.readouterr().err
    assert json.dumps(person.asked) == "[]" and gitx.head(project)
