"""`newflow update`, for the owner: newer versions of the texts that the AI works by. Nothing changes before they have seen what is new.

The lines that the sieve found are shown only in the question, which no AI gets to read.
"""

import argparse
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from newflow import __version__, config, gitx, paths, textio, tokens, tools
from newflow.catalog import filter as sieve
from newflow.catalog import index, library, updates
from newflow.catalog.filter import Finding
from newflow.config import Config
from newflow.errors import NewflowError
from newflow.guard import owner
from newflow.install import block, installer, pieces
from newflow.turn import finish

RULES = "AGENTS.md"  # of Ponytail, a part of the block in every project. `block` leaves it out when it is held back
ABOUT = {"ecc": ("ECC", "роли, советы и команды, которые ИИ берёт под задачу"),
         "ponytail": ("Ponytail", "правила, как писать код, с них начинается каждый чат")}
WORDS = {
    "invisible characters": "невидимые знаки, человек их не видит, а ИИ прочтёт",
    "download and run": "скачать из сети и сразу запустить",
    "more flags than a command has": "у команды слишком много ключей, за ними легко спрятать другую",
    "decode and run": "расшифровать и сразу запустить",
    "encoded PowerShell": "зашифрованная команда для PowerShell",
    "send secrets out": "отправить ключи или пароли на чужой адрес",
    "send files out": "отправить личные файлы на чужой адрес",
    "overrides instructions": "просьба забыть прежние указания или скрыть что-то от вас",
    "not a text file": "это не текст, прочитать его нельзя",
}
PLACES = 5  # shown of one text


@dataclass(frozen=True)
class _Plan:
    """What happens to one library. `new` is the version in use when only a text is let in."""

    name: str
    old: str
    new: str
    counts: tuple[int, int, int]  # new, changed and removed texts
    deletions: int  # new lines that delete something
    held: dict[str, list[Finding]]  # by entry
    accepted: dict[str, list[Finding]]

    @property
    def title(self) -> str:
        return f"{ABOUT[self.name][0]} {self.new}"

    @property
    def folder(self) -> Path:
        return paths.library(self.name) / self.new


def add_arguments(parser: argparse.ArgumentParser) -> None:
    way = parser.add_mutually_exclusive_group()
    way.add_argument("--accept", metavar="NAME", action="append", default=[], help="let in a text that was held back, after reading it")
    way.add_argument("--rollback", action="store_true", help="return to what was in use before the last update")


def run(args: argparse.Namespace) -> int:
    if args.rollback:
        return _back()
    if not args.accept:  # those the owner has read, so nothing newer may take their place now
        if config.machine().updates == "off":
            print(f'Поиск новых версий выключен: updates = "off" в файле {paths.home() / "config.toml"}.')
            return 0
        print("Смотрю, нет ли новых версий. Это может занять минуту.", flush=True)
        updates.look()
    return _forward(args.accept)


def _forward(names: Sequence[str]) -> int:
    here = {name: version for name in ABOUT if (version := library.active(name))}
    if not here:
        raise NewflowError("на этом компьютере ещё нет библиотеки", "Её ставит newflow install.")
    new = updates.versions()
    kit, failures = new.pop(updates.KIT, ""), updates.failures()
    for name, reason in failures.items():
        print(f"{ABOUT[name][0] if name in ABOUT else 'NEWFLOW'}: узнать о новых версиях не удалось. Причина: {reason}")
    if kit:
        print(f"Вышел NEWFLOW {kit}, у вас {__version__}. Эта команда его не меняет, обновить можно так:",
              f"  {tools.install_kit(kit, updates.kit_commit())}", "После этого в каждом проекте нужен newflow install.", sep="\n")
    noted = [(ABOUT[name][0], tag, commit) for name in here for tag, commit in updates.notable(name).items()]
    for title, tag, commit in noted:
        day = time.strftime("%d.%m.%Y", time.localtime(commit["seen"]))
        if commit["exchanged"]:
            print(f"Внимание: выпуск {title} {tag} подменён или отозван и выложен заново. Так исправляют ошибки, но так же "
                  f"подсовывают и вредное. Набор заметил это {day} и предлагает такой выпуск только через три дня после этого.")
        else:
            print(f"Вышел {title} {tag}. Набор увидел его {day} и предложит через три дня после этого: вдруг в нём найдут вредное.")
    then = here | new
    accepted = _accepted(names, then)
    seen = _seen(then)
    plans = [_plan(name, here[name], then[name], accepted.get(name, set())) for name in here if name in new or name in accepted]
    stuck = [plan for plan in plans if plan.new != plan.old and RULES in plan.held]
    for plan in stuck:
        found = plan.held[RULES][0]
        print(f"{plan.title} пока не включить: придержан текст, с которого начинается каждый чат ({WORDS.get(found.rule, found.rule)}).",
              f"  {plan.folder / RULES}, строка {found.line}",
              f"Прочитайте его, и если согласны: newflow update --accept {RULES}", sep="\n")
    plans = [plan for plan in plans if plan not in stuck]
    if not plans:
        if not stuck:
            print(f"{'Пока включать нечего' if noted else 'Новых версий библиотек нет'}. Включены: {_listing(here)}.")
        return int(bool(stuck or failures))

    settings = _ready()
    owner.confirm(list(_question(plans)))
    if _seen(then) != seen:
        raise NewflowError("пока вы читали, файлы библиотеки изменились", "Повторите команду и посмотрите заново.")
    for plan in plans:
        library.accept(plan.name, plan.new, plan.accepted)
    if moved := {plan.name: plan.new for plan in plans if plan.new != plan.old}:
        library.switch(moved)
        print(f"Готово, включено: {_listing(moved)}. Вернуть прежнее: newflow update --rollback", flush=True)
    if entries := [owner.clean(entry) for plan in plans for entry in plan.accepted]:
        print(f"Разрешено: {', '.join(entries)}.", flush=True)
    code = _spread(settings, any(plan.name == "ponytail" for plan in plans))
    for name in moved:
        library.prune(name, updates.versions().get(name, ""))
    return code


def _back() -> int:
    steps = library.steps()
    if not steps:
        raise NewflowError("вернуться не к чему: прежних версий на этом компьютере нет", "Прежняя версия появляется после newflow update.")
    now = {name: library.active(name) or "" for name in steps[0]}
    settings = _ready()
    owner.confirm(["Вернутся прежние тексты, по которым работает ИИ:", "",
                   *(f"- {ABOUT[name][0]} {version} вместо {now[name]}" for name, version in steps[0].items()), "",
                   "Сам ИИ об этих новых версиях больше не напомнит. Включить их снова: newflow update."])
    if library.steps() != steps:
        raise NewflowError("пока вы читали, версии поменялись", "Повторите команду и посмотрите заново.")
    library.back()
    updates.leave(now)
    print(f"Готово, снова включено: {_listing(steps[0])}.", flush=True)
    return _spread(settings, "ponytail" in now)


# --- what the owner is told -------------------------------------------------------------------------------------------


def _question(plans: Sequence[_Plan]) -> Iterator[str]:
    for plan in plans:
        if plan.new != plan.old:
            yield f"{plan.title}, сейчас включена {plan.old}. Это {ABOUT[plan.name][1]}."
            if updates.left(plan.name) == plan.new:
                yield "От этой версии вы уже возвращались к прежней."
            yield "Новых текстов: {}, изменённых: {}, убранных: {}.".format(*plan.counts)
            if plan.deletions:
                yield f"Новых строк с командами удаления файлов: {plan.deletions}. Такие есть почти в каждом выпуске, они не придержаны."
            was, will = (tokens.estimate(textio.read_text(paths.library(plan.name) / version / RULES) or "")
                         for version in (plan.old, plan.new))
            if was != will:
                yield f"Правила в начале каждого чата занимали {was} токенов, будут занимать {will}."
        if plan.accepted:
            yield f"Вы разрешаете то, что набор придержал ({plan.title}). ИИ будет это читать и выполнять:"
            yield from _listed(plan.folder, plan.accepted, len(plan.accepted))
        if plan.held and plan.new != plan.old:
            yield f"Похоже на опасное и придержано: {len(plan.held)}. ИИ увидит прежний текст, а если прежнего не было, то никакого:"
            yield from _listed(plan.folder, plan.held, owner.SHOWN)
            yield "Прочитать и разрешить можно и потом: newflow update --accept <имя из этого списка>"
        yield ""
    yield "Набор ищет только известные уловки и ничего не обещает: эти тексты написали чужие люди."
    if any(plan.name == "ponytail" for plan in plans):
        yield f"Правила записаны и в {RULES} ваших проектов: в этой папке он обновится сразу, в остальных со следующим newflow install."


def _listed(folder: Path, held: Mapping[str, Sequence[Finding]], limit: int) -> Iterator[str]:
    for entry, findings in list(held.items())[:limit]:
        for finding in findings[:PLACES]:
            yield f"- {owner.clean(entry)}: {WORDS.get(finding.rule, finding.rule)}"
            yield f"  {folder / owner.clean(finding.path)}, строка {finding.line}"
            yield f"  {owner.short(finding.text)}"
        if len(findings) > PLACES:
            yield f"  и ещё таких мест в нём: {len(findings) - PLACES}"
    if len(held) > limit:
        yield f"- и ещё текстов: {len(held) - limit}"


def _listing(versions: Mapping[str, str]) -> str:
    return ", ".join(f"{ABOUT[name][0]} {version}" for name, version in versions.items())


# --- what is compared -------------------------------------------------------------------------------------------------


def _seen(versions: Mapping[str, str]) -> list[object]:
    """What the owner agrees to: exactly this content in place of exactly this version."""
    return [(library.active(name), library.digest(paths.library(name) / version), library.findings(name, version))
            for name, version in versions.items()]


def _plan(name: str, old: str, new: str, accept: set[str]) -> _Plan:
    held: dict[str, list[Finding]] = {}
    accepted: dict[str, list[Finding]] = {}
    findings = library.findings(name, new)
    for finding in findings:
        if not finding.weak:
            (accepted if finding.entry in accept else held).setdefault(finding.entry, []).append(finding)
    before, after = _entries(paths.library(name) / old), _entries(paths.library(name) / new)
    changed = sum(before[entry] != after[entry] for entry in before.keys() & after.keys())
    counts = len(after.keys() - before.keys()), changed, len(before.keys() - after.keys())
    return _Plan(name, old, new, counts, sum(finding.weak for finding in findings), held, accepted)


def _entries(folder: Path) -> dict[str, dict[str, bytes]]:
    """The files of every text; a skill is one text with all of its folder."""
    found: dict[str, dict[str, bytes]] = {}
    for file in folder.rglob("*"):
        path = file.relative_to(folder).as_posix()
        if file.is_file() and path != sieve.FILE:
            found.setdefault(Finding(path, 0, "", "", True).entry, {})[path] = file.read_bytes()
    return found


def _accepted(names: Sequence[str], versions: Mapping[str, str]) -> dict[str, set[str]]:
    """Entries by library. A name may be written as `doctor` does it, `skills/canvas`, or as `newflow show` does, `canvas`."""
    held = [(library_name, entry) for library_name, version in versions.items() for entry in sorted(library.held(library_name, version))]
    accepted: dict[str, set[str]] = {}
    for name in names:
        wanted = name.replace("\\", "/")
        found = [(place, entry) for place, entry in held if wanted in (entry, entry.partition("/")[2].removesuffix(".md"))]
        if not found:
            listed = ", ".join(owner.clean(entry) for _, entry in held[:owner.SHOWN])
            raise NewflowError(f"среди придержанного нет {owner.short(name)!r}", f"Придержано: {listed or 'ничего'}.")
        if len(found) > 1:
            raise NewflowError(f"так называется не один текст: {', '.join(entry for _, entry in found)}", "Напишите имя целиком.")
        accepted.setdefault(found[0][0], set()).add(found[0][1])
    return accepted


# --- the project in this folder, and the index ------------------------------------------------------------------------


def _ready() -> Config | None:
    """The settings when AGENTS.md of the project here is exactly what the kit writes today. Then nothing but the library changes it,
    and no rule comes along that somebody has put into `.newflow/rules.md` and the owner has not seen."""
    root = paths.find_root()
    try:
        settings = config.load(root)
        if settings and all(pieces.present(root, part) for part in block.pieces(root, settings)):
            return settings
    except NewflowError:  # `newflow install` says what is wrong here; the library belongs to all projects
        pass
    return None


def _spread(settings: Config | None, rules: bool) -> int:
    """The new texts reach the project in this folder and the index. The library is switched by now, so a trouble here is told as such."""
    code = 0
    if settings:
        try:
            line = _renew(paths.find_root(), settings)
        except NewflowError as error:
            line, code = f"{RULES} в этой папке не обновился: {error.message} Его обновит newflow install.", 1
        print(line, end="\n" if line else "", flush=True)
    elif rules:
        print(f"{RULES} в проектах пока прежний, его обновит newflow install.", flush=True)
    if all(library.active(name) for name in ABOUT):  # otherwise it would download the missing one
        print("Читаю тексты заново, чтобы поиск по ним был быстрым.", flush=True)
        index.names()
    return code


def _renew(root: Path, settings: Config) -> str:
    parts = [part for part in block.pieces(root, settings) if not pieces.present(root, part)]
    if not parts:
        return ""
    with owner.writing(root, pieces.backups(root) / pieces.RECORD, *(pieces.place(root, part.path) for part in parts)):
        head = gitx.head(root) or ""
        busy = finish.paths_between(root, head, gitx.work_tree(root))
        for part in parts:
            pieces.apply(root, part, renew=True)
        changed = finish.paths_between(root, head, gitx.work_tree(root)) & {part.path for part in parts}
        clean = changed - busy if owner.may_commit(root) else set()
        commit = owner.commit(root, installer.RENEWED, clean) if clean else ""
    if commit:
        return f"{RULES} в этой папке обновлён и сохранён в git, коммит {commit[:10]}."
    return f"{RULES} в этой папке обновлён" + (", но не сохранён в git: в нём есть другие правки или открыто слияние." if changed else ".")
