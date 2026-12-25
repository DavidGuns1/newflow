"""`newflow promote`, for the owner: a lesson becomes a line that every chat in this project begins with.

Whatever else would be new in the committed AGENTS.md by that stands in the question too: the commit goes past the lock of the main branch.
"""

import argparse
import os
import tempfile
import textwrap
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import dropwhile, islice, takewhile
from pathlib import Path

from newflow import config, gitx, paths, textio, tokens
from newflow.brain import store
from newflow.catalog import library
from newflow.config import Config
from newflow.errors import NewflowError
from newflow.guard import owner
from newflow.install import block, machine, pieces
from newflow.mask import prose
from newflow.turn import finish

LONGEST = 240  # characters of a line that is made of a lesson
AGENTS = "AGENTS.md"
HEADER = "Permanent rules of the owner:"  # as `block` writes it


@dataclass(frozen=True)
class _Plan:
    """What the chats will begin with, compared with the AGENTS.md that is in git."""

    rules: str  # the new text of the file with the rules
    block: str
    others: list[str]  # new rules besides the one that the owner promotes
    gone: list[str]  # rules
    own: int  # new lines of the kit itself


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("id", help="the lesson, such as L-20261223-1412")
    parser.add_argument("text", nargs="?", default="", help="the rule in your own words")


def run(args: argparse.Namespace) -> int:
    root = paths.find_root()
    settings = config.load(root)
    if settings is None:
        raise owner.not_here(root)
    print(*_promote(root, settings, args.id, args.text), sep="\n")
    return 0


def _promote(root: Path, settings: Config, id: str, text: str) -> list[str]:
    note = store.find(root, id) if id else None
    if note is None:
        raise NewflowError(f"урока с номером {owner.short(id)!r} нет", "Номера видны в именах файлов в папке brain/lessons.")
    if library.active("ponytail") is None:
        raise NewflowError("на этом компьютере нет библиотеки, без неё общий текст потерял бы часть правил", "Сначала newflow install.")
    said = text or textwrap.shorten(": ".join(filter(None, (note.title, note.fix))), LONGEST, placeholder="...")
    line = f"- {prose(owner.clean(said))}"
    file = pieces.place(root, block.RULES)
    if all(line in (textio.read_text(place) or "").splitlines() for place in (file, pieces.place(root, AGENTS))):
        return ["Такое правило уже есть."]
    plan = _plan(root, settings, line)
    size = tokens.estimate(plan.block)
    if size > block.LIMIT:
        raise NewflowError(f"правило не помещается: текст для каждого чата занял бы {size} из {block.LIMIT} токенов",
                           f"Сократите правило или уберите старые из {block.RULES}.")
    if any(owner.clean(rule) != " ".join(rule.split()) for rule in plan.others):
        raise NewflowError(f"в файле {block.RULES} есть невидимые знаки: вы их не увидите, а ИИ прочтёт",
                           "Попросите ИИ убрать их и повторите команду.")
    owner.confirm([
        "ИИ будет читать это правило в начале каждого чата в этом проекте:", "", line, "",
        *_listed("Вместе с ним начнут действовать и другие новые правила:", plan.others),
        *_listed("А эти правила исчезнут:", plan.gone),
        *([f"Обновится и текст самого NEWFLOW, новых строк: {plan.own}."] if plan.own else []),
        f"Урок {note.id}: {owner.short(note.ru or note.title)}",
        *(["Внимание: этот урок уже устарел, его заменил другой."] if note.status == "outdated" else []),
        f"Цена: {tokens.estimate(line)} токенов в каждом чате. Весь постоянный текст займёт {size} из {block.LIMIT}."])

    names = {block.RULES, *(part.path for part in block.pieces(root, settings))}
    with owner.writing(root, pieces.backups(root) / pieces.RECORD, *(pieces.place(root, name) for name in names)):
        if _plan(root, settings, line) != plan:
            raise NewflowError("пока вы читали, правила изменились", "Повторите команду и посмотрите заново.")
        head = gitx.head(root) or ""
        busy = finish.paths_between(root, head, gitx.work_tree(root)) - {block.RULES}  # what is new in there has been shown
        textio.write_text(file, plan.rules)
        replaced = [line for part in block.pieces(root, settings) for line in pieces.replaced(part, pieces.apply(root, part, renew=True))]
        changed = finish.paths_between(root, head, gitx.work_tree(root)) & names
        clean = changed - busy if owner.may_commit(root) else set()
        commit = _commit(root, f"docs: a permanent rule from {note.id}", clean) if clean else ""
    if AGENTS in clean and _rules_in(_committed(root, commit)) != _rules_in(plan.block.splitlines()):
        raise NewflowError(f"пока команда работала, кто-то изменил {AGENTS}, и в коммите {commit[:10]} уже не то, что вы видели",
                           "Покажите это ИИ, пусть уберёт лишнее.")
    left = ", ".join(sorted(changed - clean))
    return ["Готово: правило записано, новые чаты начнутся с ним.", *replaced,
            *([f"Сохранено в git, коммит {commit[:10]}: {', '.join(sorted(clean))}."] if commit else []),
            *([f"Файлы ещё не сохранены в git, в них есть другие правки или открыто слияние: {left}."] if left else [])]


def _listed(title: str, rules: Sequence[str]) -> list[str]:
    return [title, "", *map(owner.clean, rules), ""] if rules else []


def _plan(root: Path, settings: Config, line: str) -> _Plan:
    old = textio.read_text(pieces.place(root, block.RULES)) or ""
    newline = "\r\n" if "\r\n" in old else "\n"
    rules = old if line in old.splitlines() else f"{old}{newline if old and not old.endswith(newline) else ''}{line}{newline}"
    with tempfile.TemporaryDirectory() as folder:  # not in the project: nobody has agreed yet
        textio.write_text(Path(folder, block.RULES), rules)
        text = block.render(Path(folder), settings)
    known = _committed(root, gitx.head(root) or "")
    before, after = _rules_in(known), _rules_in(text.splitlines())
    others = [rule for rule in after if rule not in (*before, line)]
    own = [each for each in text.splitlines() if each and each not in (*known, *after, HEADER)]
    return _Plan(rules, text, others, [rule for rule in before if rule not in after], len(own))


def _committed(root: Path, commit: str) -> list[str]:
    return (gitx.read(root, commit, AGENTS) or b"").decode(errors="replace").splitlines()


def _rules_in(lines: Sequence[str]) -> list[str]:
    after = islice(dropwhile(lambda line: line != HEADER, lines), 1, None)
    return list(takewhile(lambda line: line and line != block.END, after))


def _commit(root: Path, message: str, names: set[str]) -> str:
    """Without the hooks, like the installer: the lock of the main branch asks for tests, and none can check a rule for an AI."""
    number = int(os.environ.get("GIT_CONFIG_COUNT") or 0)
    with machine.environment({"GIT_CONFIG_COUNT": str(number + 1), f"GIT_CONFIG_KEY_{number}": "core.hooksPath",
                              f"GIT_CONFIG_VALUE_{number}": "/dev/null"}):
        return owner.commit(root, message, names)
