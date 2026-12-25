"""`newflow approve`, for the owner: accept weaker rules, or let one change pass without tests.

What the owner allows is what they have seen: after the question the files are looked at again, and only that content is written down.
"""

import argparse
import json
import time
from collections.abc import Iterator
from contextlib import closing
from dataclasses import fields, replace
from pathlib import Path

from newflow import __version__, config, gitx, paths, textio
from newflow.brain import store
from newflow.checks import baseline, gitleaks
from newflow.checks.report import Report
from newflow.config import Config
from newflow.errors import NewflowError
from newflow.flow import Flow
from newflow.guard import owner, policy
from newflow.guard.policy import Snapshot
from newflow.mask import prose
from newflow.turn import finish, runs

FILES = 30  # names in one question


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--once", metavar="REASON", help="let the files pass without tests exactly as they are now, and why")


def run(args: argparse.Namespace) -> int:
    root = paths.find_root()
    if not (root / ".git").exists():
        raise owner.not_here(root)
    print(*(_rules(root) if args.once is None else _once(root, prose(owner.clean(args.once)))), sep="\n")
    return 0


# --- weaker rules


def _rules(root: Path) -> list[str]:
    new, changes = _compared(root)
    if not changes or policy.approved(root, new):
        return [f"Разрешать нечего: {'именно эти правила вы уже разрешили' if changes else 'правила не стали мягче'}."]
    names, saves = _unsaved(root, gitx.work_tree(root))
    owner.confirm(["Правила проекта станут мягче:", "", *changes, "",
                   *([f"В git попадут файлы целиком: {', '.join(names)}."] if saves else []),
                   "Если вы об этом не просили, сначала спросите у ИИ, зачем это нужно."])
    file = paths.shared_state(root) / "approvals.json"
    commit = ""
    with owner.writing(root, file):
        tree = gitx.work_tree(root)
        if policy.snapshot(root, tree).key != new.key or _unsaved(root, tree) != (names, saves):
            raise NewflowError("пока вы читали, правила изменились ещё раз", "Повторите команду и посмотрите заново.")
        known = json.loads(textio.read_text(file) or "{}")
        textio.write_json(file, {**known, new.key: {"at": time.time()}})  # first: the lock of the main branch asks for it
        if saves:
            commit = owner.commit(root, "chore: weaker rules, accepted by the owner", names)
    if commit and policy.snapshot(root, commit).key != new.key:
        raise NewflowError(f"git-хук проекта переписал файлы правил, и в коммите {commit[:10]} уже не то, что вы видели",
                           "Повторите newflow approve и посмотрите на новый вид.")
    where = f"Файлы сохранены в git, коммит {commit[:10]}: {', '.join(names)}." if commit else (
        f"Файлы ещё не сохранены в git: {', '.join(names)}. Их сохранит слияние или newflow done." if names else
        "Файлы уже были сохранены в git.")
    return ["Готово, разрешение записано. Оно только для этих правил, точно в таком виде.", where,
            "Новые правила уже действуют." if _count(root, new) else "Действовать они начнут, когда попадут в главную ветку."]


def _unsaved(root: Path, tree: str) -> tuple[list[str], bool]:
    """The files of the rules that are not in git yet, and whether this command saves them."""
    names = sorted(finish.paths_between(root, gitx.head(root) or "", tree) & {*policy.protected_paths(root)})
    return names, bool(names) and owner.may_commit(root) and not _is_on_a_branch(root, tree)


def _compared(root: Path) -> tuple[Snapshot, list[str]]:
    """The rules as they lie in the folder, and lines for the owner about what is weaker in them.

    When nobody can read the rules on the main branch, this command is the only way out. So nothing here may need them.
    """
    tree = gitx.work_tree(root)
    try:
        new = policy.snapshot(root, tree)
        policy.weakened(new, new)
    except NewflowError as error:
        raise NewflowError(f"новые правила не читаются, поэтому разрешить их нельзя: {error.message}",
                           "Покажите это ИИ, пусть исправит файл.") from error
    main = config.parse(new.settings).main if new.settings else ""
    changes = [line for commit in _before(root, main) for line in _weaker(root, commit, new, main)]
    if new.settings is None and not changes:
        raise owner.not_here(root)
    return new, list(dict.fromkeys(changes))


def _weaker(root: Path, commit: str, new: Snapshot, main: str) -> Iterator[str]:
    """Compared with the rules of this commit. The usual ones stand in for a file there that nobody can read."""
    nothing = json.dumps({"version": baseline.VERSION, "commit": "", "findings": [], "tests": []})
    old = Snapshot(config.dumps(Config(main=main)), nothing, None)
    for part, path in zip(fields(Snapshot), policy.protected_paths(root), strict=True):
        try:
            found = replace(old, **{part.name: gitx.ruled(root, path, commit)})
            policy.weakened(found, found)
            old = found
        except NewflowError as error:
            yield f"- Действующий файл {path} не читается, для сравнения вместо него взят обычный. Ошибка: {owner.short(error.message)}"
            if path == gitx.SETTINGS and new.settings:
                yield f"- Охраняться будет ветка: {owner.short(main) or 'та, которую главной считает git'}"
    yield from owner.weaker(old, new)


def _before(root: Path, main: str) -> list[str]:
    """The commits whose rules the lock compares with: the main branch here and on the servers, else all that have touched the rules.

    Those of every branch: after a refused merge the folder holds the files of another one than HEAD.
    """
    try:
        names = [gitx.main_branch(root)]
    except NewflowError:  # only the settings there say which branch it is, and nobody can read them: all that it may be
        server = gitx.try_git(root, "symbolic-ref", "-q", f"{gitx.SERVER}HEAD") or ""
        names = [name for name in (server.removeprefix(gitx.SERVER), "main", "master", main) if name]
    refs = [ref for name in names for ref in (f"refs/heads/{name}", f"refs/remotes/*/{name}")]
    tips = gitx.git(root, "for-each-ref", "--format=%(objectname)", *refs).split()
    found = [tip for tip in dict.fromkeys(tips) if gitx.read(root, tip, gitx.SETTINGS) is not None]
    if found or gitx.head(root) is None:
        return found
    found = gitx.git(root, "rev-list", "--full-history", "--branches", "HEAD", "--", *policy.protected_paths(root)).split()
    if found and (paths.common_dir(root) / "shallow").exists():  # the lock says the same, whatever the owner accepts
        raise NewflowError("в этой копии проекта нет всей истории git, и не видно, какими были правила сначала",
                           "Попросите ИИ выполнить: git fetch --unshallow origin +refs/heads/*:refs/remotes/origin/*")
    return found


def _is_on_a_branch(root: Path, tree: str) -> bool:
    """The branch whose merge the lock has refused holds these rules already: after a commit on main it could not be fast-forwarded."""
    tips = gitx.git(root, "for-each-ref", "--format=%(objectname)", "refs/heads").split()
    of = {commit: [gitx.read(root, commit, path) for path in policy.protected_paths(root)] for commit in (tree, *tips)}
    return any(of[tip] == of[tree] for tip in tips)


def _count(root: Path, rules: Snapshot) -> bool:
    try:
        return policy.snapshot(root).key == rules.key
    except NewflowError:  # those on main still cannot be read
        return False


# --- one change without tests


def _once(root: Path, reason: str) -> list[str]:
    if not reason:
        raise NewflowError("нужна причина, она останется в журнале",
                           'Например: newflow approve --once "магазин стоит, тесты допишем завтра"')
    rules, changes = _compared(root)
    if changes and not policy.approved(root, rules):
        raise NewflowError("вместе с этим изменением правила проекта становятся мягче, а это решают отдельно",
                           "Сначала newflow approve, потом повторите эту команду.")
    if gitx.branch(root) is None or gitx.git(root, "ls-files", "-u"):
        raise NewflowError("сейчас это нельзя сохранить: в файлах конфликт слияния или не выбрана ветка",
                           "Попросите ИИ разобрать конфликт или выбрать ветку, потом повторите команду.")
    head, tree = gitx.head(root) or "", gitx.work_tree(root)
    key = gitx.code_key(root, tree)
    old = head if head and finish.checked(root, gitx.code_key(root, head)) else gitx.base(root) or ""
    names = sorted(path for path in finish.paths_between(root, old, tree) if not gitx.is_note(path))
    if not names or finish.checked(root, key):
        return [f"Пропускать нечего: {'всё, что лежит в папке, уже прошло' if names else 'в папке нет изменений, которые ждут проверки'}."]
    if keep := [*(f"{name} (пароли)" for name in gitleaks.env_files(root, gitx.files(root, tree).keys() & {*names})),
                *(f"{name} (отдельный репозиторий git)" for name in gitx.lone_repositories(root, old, tree))]:
        raise NewflowError(f"этого в git быть не должно: {', '.join(keep)}",
                           "Попросите ИИ внести это в .gitignore, потом повторите команду. Если паролей там нет, строка для такого файла "
                           "нужна в .gitleaksignore.")
    owner.confirm([
        f"Без тестов пройдут эти файлы, точно в таком виде, как сейчас ({len(names)}):", "",
        *(f"- {owner.short(name)}" for name in names[:FILES]), *([f"- и ещё {len(names) - FILES}"] if len(names) > FILES else []), "",
        f"Причина, она останется в журнале: {owner.short(reason)}",
        "Ошибку в этих файлах никто не поймает. GitHub такой пропуск не признаёт, его проверка будет красной."])

    report, log = finish.report_file(root, key), store.place(root / "brain", "log.md")
    with owner.writing(root, report, log):
        until, head = time.time(), gitx.head(root) or ""  # before the look at the folder: a later edit is not covered
        tree = gitx.work_tree(root)
        if gitx.code_key(root, tree) != key:
            raise NewflowError("пока вы читали, файлы изменились", "Повторите команду и посмотрите заново.")
        # Before the commit: the lock of the main branch asks for it
        finish.remember(root, key, Report(ok=True, change="", tree=tree, key=key, base=old, steps=[], seconds=0.0, interface={}, tests=[],
                                          test_changes=[], unknown=[], kit=__version__, owner_skip=reason))
        store.log(root, f"пропущено без тестов, так решил владелец: {reason}")
        known = finish.paths_between(root, head, tree)
        going = {path for path in finish.paths_between(root, head, gitx.work_tree(root)) if path in known or gitx.is_note(path)}
        message = f"chore: {owner.short(reason, 80)}\n\nNewflow-Owner-Skip: {reason}"
        commit = owner.commit(root, message, going) if going else head
        if last := runs.latest(root):
            last.stop("The owner has let this change pass without tests.")
    if gitx.code_key(root, commit) != key:
        raise NewflowError(f"git-хук проекта переписал файлы, и в коммите {commit[:10]} уже не то, что вы видели",
                           "В главную ветку этот вид не пройдёт. Повторите команду и посмотрите на него.")
    with closing(Flow(root)) as flow:
        flow.add("settled", by="done", until=max(until, flow.settled_at()), ref=commit)
    return [f"Готово: файлы сохранены без тестов, коммит {commit[:10]}, ветка {gitx.branch(root)}.",
            "Следующее изменение снова пойдёт через проверки."]
