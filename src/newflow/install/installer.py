"""Puts the kit into a project, renews it there and takes it out again.

What can be refused is refused before the first change. A report has short English lines for the AI; those that begin with "OWNER:" are
Russian, for the owner. Only the owner calls `uninstall`, so its report is Russian.
"""

import json
import os
import re
import shutil
from collections.abc import Callable, Generator, Iterable, Iterator, Mapping, Sequence
from dataclasses import replace
from functools import partial
from pathlib import Path

from newflow import __version__, config, gitx, ides, paths, textio, tools
from newflow.brain import views
from newflow.catalog import library
from newflow.checks import baseline, gitleaks
from newflow.config import Config
from newflow.errors import NewflowError
from newflow.guard import gitlock, policy
from newflow.hooks import asked
from newflow.ides import Adapter, Piece
from newflow.install import block, detect, machine, pieces, preflight, survey

SAVED = "chore: save the project as it was before NEWFLOW"
ADDED, RENEWED = pieces.ADDED, pieces.RENEWED
UNFINISHED, MISSING, INSTALLED = "NOT FINISHED", "missing", f"NEWFLOW {__version__} is installed in this project"
BEGINNING = "this can take several minutes; if it is cut off, run `newflow install` again, nothing gets lost"
START, END = survey.MARKS
# For .gitignore, the survey adds others. The last three come from macOS and Windows, and nobody shall be asked whose they are
OWN_RULES = ("*.newflow-tmp", "graphify-out/", "brain/.obsidian/", "brain/.trash/", ".DS_Store", "Thumbs.db", "desktop.ini")
NOTES = {"brain/Home.md": views.HOME, "brain/views/Lessons.base": views.LESSONS}
GITHUB = re.compile(r"(?:https://|ssh://)?(?:[^@/\s]+@)?github\.com[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?")


def install(root: Path, *, dry_run: bool = False, private_brain: bool = False,
            tell: Callable[[str], object] = lambda line: None) -> list[str]:
    """`tell` gets every line of the report as soon as it is true, because the shell of an AI may end the command at any moment."""
    lines = []
    for line in _install(root, dry_run, private_brain):
        tell(line)
        lines.append(line)
    return lines


def _install(root: Path, dry_run: bool, private_brain: bool) -> Iterator[str]:
    preflight.strange_place(root)
    known = config.load(root)  # of an installation that was not finished, when there is no commit with it
    preflight.older_program(root, __version__)
    preflight.folder_of_notes(root)
    if preflight.has_kit(root, "HEAD"):
        missing = {}
        if not dry_run:
            yield BEGINNING
            missing = yield from _keys_again(root)
        yield from _renew(root, dry_run, private_brain, missing)
        return
    fresh = not (root / ".git").exists()
    if not fresh:
        preflight.other_branch(root)
        preflight.no_commit(root)
    settings = known or replace(detect.config(root), main="main" if fresh else gitx.main_branch(root))
    if private_brain:
        settings = replace(settings, brain_in_git=False)
    if not settings.brain_in_git:
        preflight.only_notes(root)
        preflight.out_of_git(root)
    found = survey.look(root)
    parts = _parts(root, settings, found.lines())
    preflight.no_room(root, parts, *NOTES, config.FILE, gitx.BASELINE)
    if survey.ignores(root, config.FILE, gitx.BASELINE):
        raise NewflowError(f"git ignores {config.FILE}, but the rules of the kit have to be under git",
                           f"`git check-ignore -v {config.FILE}` shows the line that does it")
    if not dry_run:
        yield BEGINNING
        yield from _add(root, fresh, settings, found)
        return
    work = _foreign(root, settings, found.work)
    yield from ["dry run: nothing was changed, and nobody looked for keys yet", *(["would start a git repository"] if fresh else []),
                *([f'would commit "{SAVED}": {survey.some(work)}'] if work else []),
                *([f"would keep out of git: {survey.some(found.rules())}"] if found.rules() else []),
                f'would write and commit "{ADDED}": {", ".join([*(part.path for part in parts), gitx.BASELINE, *NOTES])}',
                "would bring the checked programs to this computer, draw the code map and guard the main branch"]


def _add(root: Path, fresh: bool, settings: Config, found: survey.Survey) -> Iterator[str]:
    missing = machine.bring(settings)
    if "gitleaks" not in missing:
        found = survey.look(root, survey.keys(root, found))
    elif work := _foreign(root, settings, found.work):
        raise NewflowError(f"{len(work)} files are not committed, and nobody can look for keys in them: {missing['gitleaks']}",
                           "repeat it with the network, or commit them yourself; nothing was changed")
    kept, old = _earlier(root, found)
    found = replace(found, apart={**found.apart, "key": [*dict.fromkeys([*kept, *found.apart.get("key", [])])]}, old=old)
    if fresh:
        gitx.git(root, "init", "-q")
        gitx.git(root, "symbolic-ref", "HEAD", "refs/heads/main")
        yield "started a git repository"
    if found.staged:  # .gitignore does not count for them otherwise; the files themselves stay
        gitx.git(root, "--literal-pathspecs", "rm", "-q", "--cached", "--force", *gitx.PATHS_FROM_INPUT, input="\0".join(found.staged))
    if work := _foreign(root, settings, found.work):
        yield _commit(root, SAVED, work)
    parts = _parts(root, settings, found.lines())  # again: the keys are known now, and the rules of Ponytail are on this computer
    yield from _write(root, parts[0])  # .gitignore, of which the owner hears now
    yield from [*found.told(), *_still_seen(root, found)]
    for piece in parts[1:]:
        yield from _write(root, piece)
    views.write(root)
    reasons = {name: why for name, why in missing.items() if name not in machine.LIBRARY}
    if not reasons:
        try:
            yield from _remember_old_errors(root, settings)
            yield _commit(root, ADDED, [name for name in _ours(root, survey.changed(root)) if name not in found.withheld()])
        except NewflowError as error:
            reasons["the last step"] = machine.reason(error)
    if reasons:
        why = "; ".join(f"{name}: {reason}" for name, reason in reasons.items())
        yield (f"{UNFINISHED}: the files are in place, but not committed, and nothing guards the main branch yet. "
               f"Repeat `newflow install` when this works: {why}")
        return
    failed = yield from _computer(root, parts, missing)
    yield from [*_public(root, settings), *_by_hand(), _last_line(failed)]


def _last_line(failed: Mapping[str, str]) -> str:
    """INSTALL.md tells the AI to wait for it, so every call that comes to its end has one, also in a clone."""
    return f"NEWFLOW {__version__} is in this project, but something is missing, see above" if failed else INSTALLED


def _write(root: Path, piece: Piece, renew: bool = False) -> list[str]:
    return [f"OWNER: {line}" for line in pieces.replaced(piece, pieces.apply(root, piece, renew=renew))]


def _keys_again(root: Path) -> Generator[str, None, dict[str, str]]:
    """Every call says what is still so about keys: the one before may have been cut off, and nobody has read it.

    In the end it returns the reason why nobody could look for them.
    """
    found, missing = survey.look(root), dict[str, str]()
    try:
        found = survey.look(root, survey.keys(root, found))
    except NewflowError as error:
        missing["the look for keys"] = machine.reason(error)
    kept, old = _earlier(root, found)
    again = replace(found, junk=[], apart={"key": kept}, held={"key": found.held.get("key", [])}, old=old)
    yield from [*again.told(), *_still_seen(root, again)]
    return missing


def _earlier(root: Path, found: survey.Survey) -> tuple[list[str], list[str]]:
    """Files with keys: those that our lines in .gitignore keep out, and those in the history, where a key stays when its file is mended.

    Who calls the latter a false alarm writes its fingerprint into .gitleaksignore.
    """
    file = paths.shared_state(root) / "keys.json"
    old = sorted({*found.old, *json.loads(textio.read_text(file) or "[]")})
    if old:
        textio.write_json(file, old)
    marks = (re.fullmatch(r"(?:[0-9a-f]{40,64}:)?(.+):[^:]+:\d+", line) for line in gitleaks.allowed(root))
    alarms = {mark[1] for mark in marks if mark}
    return survey.kept_out(root, found, _rules_of_block(root)), [name for name in old if name in found.old or name not in alarms]


def _renew(root: Path, dry_run: bool, private_brain: bool, missing: Mapping[str, str]) -> Iterator[str]:
    """The kit is under git already. This computer gets its part, and what differs from what this version writes is written anew."""
    settings = config.load(root)
    if settings is None:
        raise NewflowError(f"{config.FILE} is in the last commit but not in the folder",
                           "commit the removal of the kit, or bring it back with `git restore .newflow`, then repeat")
    if private_brain or not settings.brain_in_git:
        preflight.only_notes(root)
    if private_brain and settings.brain_in_git:
        raise NewflowError("the notes are under git already",
                           f"set `brain_in_git = false` in {config.FILE}, run {preflight.OUT_OF_GIT}, then `newflow install` for "
                           ".gitignore and `newflow done` for the rest; what is in the history stays there")
    if not settings.brain_in_git:
        preflight.out_of_git(root)
    preflight.no_room(root, _parts(root, settings, []), *NOTES)
    new_here = not paths.project_state(root).exists()
    missing = {} if dry_run else {**missing, **machine.bring(settings)}
    busy = survey.changed(root)
    surplus = _surplus(root, settings)
    if surplus and not dry_run:
        preflight.no_commit(root)
        for piece in surplus:
            pieces.remove(root, piece)
    parts = _parts(root, settings, [])
    # Without the library the block would lose the rules of Ponytail
    lost = [part for part in parts if not pieces.present(root, part) and (part.path != "AGENTS.md" or library.active("ponytail"))]
    names = survey.some([part.path for part in lost])
    if lost:
        preflight.no_commit(root)
    title = f"NEWFLOW is in this project already, {'renewed: ' + names if lost else 'and its files are as they should be'}"
    without = f"what the settings do not want any more goes from {survey.some([piece.path for piece in surplus])}"
    if dry_run:
        yield from ["dry run: nothing was changed", title.replace("renewed", "would renew and commit"), *([without] if surplus else [])]
        return
    left = _ours(root, busy)  # by an installation that was interrupted, or because there is a key in it
    if left:
        found = survey.look(root)
        left = [] if "gitleaks" in missing else sorted({*left} - survey.look(root, survey.keys(root, found)).withheld())
    told = [line for part in lost for line in _write(root, part, renew=True)]
    if not settings.brain_in_git:
        views.write(root)
    kit = {os.path.normcase(part.path) for part in [*parts, *surplus]}
    yield from [title, *([without] if surplus else [])]
    yield from told  # now, because the next call finds our text there already and knows nothing of the copies
    states = [name for name in survey.changed(root) if os.path.normcase(name) in kit]
    if clean := [name for name in states if name not in busy or name in left]:
        try:
            yield _commit(root, RENEWED, clean)
        except NewflowError as error:  # the next call commits them
            missing["the commit"] = machine.reason(error)
    if mixed := [part.path for part in [*lost, *surplus] if part.path in states and part.path not in clean]:
        yield f"not committed, because they hold other changes as well: {survey.some(mixed)}"
    failed = yield from _computer(root, parts, missing)
    yield from [*(_by_hand() if new_here else []), _last_line(failed)]


def uninstall(root: Path, *, dry_run: bool = False) -> list[str]:
    folder = pieces.place(root, config.FILE).parent
    parts = [Piece("AGENTS.md", "block", "", block.START, block.END), Piece("CLAUDE.md", "block", "", block.IMPORT_START, block.IMPORT_END),
             Piece(policy.CI, "own", ""), Piece(".gitattributes", "block", "", START, END), Piece(".gitignore", "block", "", START, END)]
    try:
        parts = [*(piece for adapter in _adapters() for piece in _form(root, ides.forms(adapter))), *parts]
        there = [piece for piece in parts if pieces.found(root, piece)]
        rest = pieces.written(root) - {piece.path for piece in there}  # of an IDE whose description is gone or changed
        there += [piece for piece in (Piece(name, "own", "") for name in sorted(rest)) if pieces.found(root, piece)]
    except NewflowError as error:
        raise NewflowError(f"пока ничего не убрано, потому что один файл не читается: {error.message}",
                           f"исправьте его сами или попросите ИИ ({error.hint})") from error
    if not there and not folder.exists():
        raise NewflowError("NEWFLOW не установлен в этой папке")
    names = ", ".join([*(piece.path for piece in there), *([folder.name] if folder.exists() else [])])
    if dry_run:
        return [f"Будет убрано всё наше отсюда: {names}. Сейчас ничего не изменилось."]
    if shut := preflight.closed([*(root / piece.path for piece in there), *folder.rglob("*")]):
        raise NewflowError(f"эти файлы закрыты для записи, поэтому пока ничего не убрано: {survey.some(shut)}",
                           "разрешите запись в них (в Windows: Свойства, снять «Только для чтения») и повторите")
    hidden = (gitx.try_git(root, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory") or "").split("\0")
    folders = {f"{name[:-1].rpartition('/')[2]}/" for name in hidden if name.endswith("/")}
    never = {f"{name}/" for name in survey.JUNK} - folders  # these lines have hidden nothing
    revealed = [line for line in _rules_of_block(root) if line not in OWN_RULES and line not in never]
    lines = [*(gitlock.remove(root) if (root / ".git").exists() else []), *machine.forget(root)]
    if folder.exists():
        lines.append(f"Настройки набора лежат в {_put_away(root, folder)}.")
    for piece in reversed(there):
        if copy := pieces.remove(root, piece).copy:
            lines.append(f"В файле {piece.path} кто-то изменил то, что пишет NEWFLOW. Прежний файл сохранён здесь: {copy}")
    if behind := sorted(pieces.written(root)):
        lines.append(f"Эти файлы набора лежат за ссылкой и остались на месте, уберите их сами: {survey.some(behind)}")
    (pieces.backups(root) / pieces.RECORD).unlink(missing_ok=True)
    if revealed:
        lines.append(f"Наши строки ушли из .gitignore, и git снова видит: {survey.some(revealed)}. "
                     "Впишите туда сами всё, что не должно попасть в git: файлы с ключами, папки библиотек, личные заметки.")
    return [f"NEWFLOW убран из проекта, наше было здесь: {names}.", *lines,
            "Папка brain/ с заметками, тесты и их библиотеки остались: это часть проекта.",
            "Изменения не закоммичены: посмотрите их и сохраните в git сами."]


# --- what is written ---------------------------------------------------------------------------------------------------


def _adapters() -> list[Adapter]:
    described = sorted(file.stem for file in (paths.home() / "adapters").glob("*.toml"))
    return [ides.get(name) for name in dict.fromkeys((*ides.NAMES, *described))]


def _form(root: Path, forms: Sequence[list[Piece]]) -> list[Piece]:
    """The one that lies there. The settings may say something else by now, or be broken. In doubt the largest."""
    def is_there(form: list[Piece]) -> bool:
        return all(pieces.present(root, piece) for piece in form if piece.how == "json" and pieces.found(root, piece))

    return next(filter(is_there, forms), forms[0])


def _parts(root: Path, settings: Config, rules: Sequence[str]) -> list[Piece]:
    """`rules`: what the survey adds to .gitignore. What it added before stays, because git does not show these files any more."""
    private = [] if settings.brain_in_git else ["/brain/"]  # the pictures too; not `brain/`, which means a folder of that name anywhere
    ignored = "\n".join(dict.fromkeys([*_rules_of_block(root), *OWN_RULES, *private, *rules]))
    found = [Piece(".gitignore", "block", ignored, START, END)]
    if settings.brain_in_git:
        found.append(Piece(".gitattributes", "block", "brain/log.md merge=union", START, END))
    waiting = _waiting(root, settings)
    # The other IDEs cannot wait for these words, and their chats would get the kit without being asked
    found += [piece for adapter in _adapters() if not waiting or adapter.name in waiting for piece in ides.pieces(adapter, waiting)]
    found += block.pieces(root, settings)
    found += [Piece(".newflow/.gitignore", "own", "local/\n"), Piece(config.VERSION, "own", f"{__version__}\n")]
    if _guarded(root, settings) and "github.com" in (gitx.try_git(root, "remote", "-v") or ""):  # `doctor` asks the same
        found.append(Piece(policy.CI, "own", policy.ci_file(settings.main)))
    if config.load(root) != settings:
        found.append(Piece(config.FILE, "own", config.dumps(settings)))
    return found


def _waiting(root: Path, settings: Config) -> tuple[str, ...]:
    """The IDEs that wait for the owner's words. `settings` may not be written yet, then they name none."""
    return asked.counting(root) if settings.asked else ()


def _guarded(root: Path, settings: Config) -> bool:
    return settings.git_lock or (config.load(root) is not None and gitlock.is_wanted(root))


def _surplus(root: Path, settings: Config) -> list[Piece]:
    """What an earlier call has written and these settings do not want: it would reach the chats that work without the kit."""
    waiting = _waiting(root, settings)
    usual = [piece for name in waiting for piece in ides.pieces(ides.get(name)) if piece.how == "json"]
    there = [piece for piece in usual if pieces.present(root, piece)]
    if waiting:
        there += [piece for adapter in _adapters() if adapter.name not in waiting for piece in ides.pieces(adapter)]
        there += [Piece("AGENTS.md", "block", "", block.START, block.END),
                  Piece("CLAUDE.md", "block", "", block.IMPORT_START, block.IMPORT_END)]
    if not _guarded(root, settings):
        there.append(Piece(policy.CI, "own", ""))
    return [piece for piece in there if pieces.found(root, piece)]


def _rules_of_block(root: Path) -> list[str]:
    text = textio.read_text(pieces.place(root, ".gitignore")) or ""
    lines = [line.rstrip("\r") for line in text.split("\n")]
    return lines[lines.index(START) + 1:lines.index(END)] if START in lines and END in lines[lines.index(START):] else []


def _remember_old_errors(root: Path, settings: Config) -> list[str]:
    textio.say("analysers and tests run once, so that old errors are not taken for new ones ...")
    known = baseline.make(root, settings)
    textio.write_json(root / gitx.BASELINE, known)
    left = survey.look(root)  # its test runs leave folders like __pycache__ behind
    pieces.apply(root, _parts(root, settings, left.rules())[0])
    old = f"counted as old: errors of analysers: {len(known['findings'])}, failing tests: {len(known['tests'])}"
    return [old, *(f"cannot tell which tests fail: {reason}" for reason in known.get("broken", [])),
            *replace(left, held={}, old=[]).told()]


def _ours(root: Path, names: Iterable[str]) -> list[str]:
    """Those of them that are files of the kit as it left them."""
    kit = {*pieces.written(root), *(name for name, text in NOTES.items() if textio.read_text(root / name) == text)}
    known = {os.path.normcase(name) for name in kit}
    return [name for name in names if name.startswith(".newflow/") or os.path.normcase(name) in known]


def _foreign(root: Path, settings: Config, names: Sequence[str]) -> list[str]:
    """The work of the owner, without notes that shall not be in git."""
    ours = {*_ours(root, names)}
    return [name for name in names if name not in ours and (settings.brain_in_git or not name.startswith("brain/"))]


def _commit(root: Path, message: str, files: Sequence[str]) -> str:
    """Without the hooks of the project: one could refuse, or rewrite files that nobody has worked on."""
    number = int(os.environ.get("GIT_CONFIG_COUNT") or 0)
    with machine.environment({"GIT_CONFIG_COUNT": str(number + 1), f"GIT_CONFIG_KEY_{number}": "core.hooksPath",
                              f"GIT_CONFIG_VALUE_{number}": "/dev/null"}):
        commit = gitx.commit(root, message, files)
    return f'commit {commit[:10]} "{message}": {survey.some(files)}'


def _put_away(root: Path, folder: Path) -> Path:
    place = pieces.free(root, folder.name)
    try:
        place.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(folder, place)
    except OSError as error:
        raise NewflowError(f"папку {folder} не удалось убрать: {error}",
                           "закройте программы, которые держат её файлы, и повторите") from error
    return place


# --- the rest of the report --------------------------------------------------------------------------------------------


def _computer(root: Path, parts: Sequence[Piece], missing: Mapping[str, str]) -> Generator[str, None, dict[str, str]]:
    """After the commits, or the git lock would stop them. In the end it returns what is missing, with the reasons."""
    seen = {os.path.normcase(name) for name in (*gitx.git(root, "ls-files", "-z").split("\0"), *survey.changed(root))}
    unseen = [part.path for part in parts if os.path.normcase(part.path) not in seen]
    if unseen:
        yield f"git ignores these files here, `newflow install` writes them on every computer: {survey.some(unseen)}"
    failed = dict(missing)
    kit, names = {part.path for part in parts}, survey.names(root)
    code = any(name not in kit and not name.startswith((".newflow/", "brain/")) for name in names) or bool(preflight.code_in_brain(names))
    steps: dict[str, Callable[[], list[str]]] = {
        "the code map of Graphify": partial(machine.code_map, root, code), "newflow on PATH": machine.on_path,
        "the lock of the main branch": partial(gitlock.wanted, root), "the list of experts": machine.read_library}
    for name, step in steps.items():
        try:
            yield from step()
        except (NewflowError, OSError) as error:
            failed[name] = machine.reason(error)
    for name, reason in failed.items():
        why, owner, told = reason.partition(" -> OWNER: ")
        yield f"{MISSING}: {name}: {why}. Repeat `newflow install`"
        if owner:  # an AI would take it for an order
            yield f"OWNER: {told}"
    return failed


def _still_seen(root: Path, found: survey.Survey) -> list[str]:
    states = survey.changed(root)
    seen = [name for names in found.apart.values() for name in names if name in states]
    return [f"OWNER: Эти файлы git всё ещё видит, их возвращает другая строка в .gitignore: {survey.some(seen)}. "
            "Не добавляйте их через git add."] if seen else []


def _public(root: Path, settings: Config) -> list[str]:
    place = GITHUB.fullmatch(gitx.try_git(root, "remote", "get-url", "origin") or "")
    if not place or not settings.brain_in_git:
        return []
    name = f"{place[1]}/{place[2]}"
    try:
        with tools.fetch(f"https://api.github.com/repos/{name}"):
            return [f"OWNER: Репозиторий {name} на GitHub открыт: заметки из папки brain/ увидят все. "
                    "Если это не нужно, скажите ИИ убрать их из git."]
    except NewflowError as error:
        if getattr(error.__cause__, "code", None) == 404:
            return []
        return [f"OWNER: Не удалось узнать, открыт ли репозиторий {name} на GitHub. Если открыт, заметки из папки brain/ увидят все."]


def _by_hand() -> list[str]:
    return [f"OWNER: {adapter.manual_ru}" for adapter in _adapters() if adapter.manual_ru]
