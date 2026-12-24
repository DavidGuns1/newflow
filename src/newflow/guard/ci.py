"""`newflow verify --ci`: GitHub repeats every check in a fresh clone and tells the owner in Russian what it found.

A change does not decide how strictly it is judged: settings, baseline and preparation come from the commit before it, and only the
push that brings the kit has none before it. No report of `done` is read. What the commits say about themselves chooses what has to
be proven, and proves nothing.
"""

import json
import os
import re
import secrets
import time
import traceback
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from newflow import config, gitx, proc
from newflow.checks import changes, engine, plan
from newflow.checks.report import Report, Request
from newflow.checks.runners import ended, tail
from newflow.config import Config
from newflow.errors import NewflowError
from newflow.guard import policy, push
from newflow.mask import COLOUR, mask
from newflow.turn.draft import pairs

PATIENCE = 1200.0  # seconds for one command of [ci] setup
LONGEST = 20_000  # characters of a block; GitHub drops a page over 1 MiB as a whole
STRICTEST = ("feature", "fix", "refactor")
SAID = re.compile(r"^Newflow-(Change|Proof|Pause|Owner-Skip):(.*)$", re.MULTILINE)
UNSEEN = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\ud800-\udfff]")  # control marks, halves of characters

PASSED, FAILED = "## NEWFLOW: проверка пройдена", "## NEWFLOW: проверка не пройдена"
OWN_RULES = ("Раньше на GitHub в главной ветке не было правил NEWFLOW, поэтому эта отправка проверена по её собственным правилам. "
             "Следующие проверяются по правилам главной ветки.")
ALL_NEW = "Сравнить не с чем, поэтому новым считается весь код."
REWRITTEN = ("**Историю главной ветки переписали** (`git push --force`), её прежнего состояния на GitHub больше нет. Неизвестно, не стали "
             "ли правила мягче, поэтому результат красный, даже если проверки ниже прошли. Если так было задумано, делать ничего не нужно: "
             "следующая отправка проверяется как обычно. Если нет, спросите у ИИ, что пропало из истории.")
BROUGHT = ("**Этот PR впервые приносит в проект NEWFLOW.** Прежних правил нет, а сам себя он разрешить не может, поэтому результат "
           "красный, даже если проверки ниже прошли. Если набор ставите вы, влейте PR: дальше правила берутся из главной ветки.")
WEAKER = ("**Правила проверки стали мягче.** Проверено по прежним правилам, новые можете принять только вы. Если вы об этом просили, {}. "
          "Если нет, скажите ИИ вернуть правила.")
ACCEPT = ("делать ничего не нужно: они действуют со следующей отправки", "влейте PR, и они начнут действовать")
SKIPPED = ("**Часть кода прошла без тестов, по разовому пропуску владельца.** GitHub таких пропусков не признаёт, поэтому результат "
           "красный. Если пропуск давали вы, всё в порядке. Если нет, скажите ИИ проверить этот код через `newflow done`.")
KEYS = ("**В новых коммитах есть ключ или пароль, и на GitHub его уже видно.** Убрать строку мало: замените его на новый там, где его "
        "выдали, а старый отключите. Когда это сделано или если это не настоящий ключ, скажите ИИ внести находку в `.gitleaksignore`.")
MARKS = ("gitleaks:allow hides ", ".gitleaksignore hides ")  # how the notes of the static step begin where that search is silent
SILENT = "Места, где поиску ключей и паролей велено молчать; если вы о них ничего не знаете, спросите у ИИ, зачем это:"
UNTOLD = ("Коммит {} сделан не через `newflow done`, и в нём не сказано, что это за изменение. Поэтому всё вместе проверено как новое "
          "поведение, а для него нужны новые тесты.")
LATER = "Новые команды из `[ci] setup` сейчас не выполнялись: команды берутся из главной ветки, какой она была до этого изменения."
ONLY_TEXTS = "Изменились только тексты и комментарии, тесты для этого не нужны."
TO_DO = "**Что делать:** напишите ИИ «Проверка на GitHub не пройдена, исправь». Подробности ниже он найдёт и сам, в журнале этой проверки."
BROKE_OFF = "**Проверка оборвалась и ничего не доказала.** Напишите ИИ «Проверка на GitHub оборвалась, исправь». Причина:"
LEVELS = {  # step of the report -> its name, and what is wrong when it failed
    "static": ("Статический анализ", "в коде появились ошибки, опасные места или ключи"),
    "unit": ("Тесты отдельных функций", "тесты упали или не дошли до нового кода"),
    "integration": ("Тесты частей вместе", "части программы не работают вместе, или тесты не дошли до нового кода"),
    "contract": ("То, на что опираются другие", "изменились команды, адреса или функции, которыми пользуются другие, и тестов на это не "
                                                "хватает"),
    "proof": ("Проверка на старом коде", "тесты не подтверждают, что изменение такое, как сказано: новое и исправленное обязан замечать "
                                         "тест, а перестройка кода ничего не меняет для пользователя"),
    "e2e": ("Программа целиком", "программа не прошла путь пользователя, или этот путь не доходит до нового кода"),
    "mutation": ("Нарочные поломки", "набор сломал новый код, а тесты этого не заметили"),
}


@dataclass(frozen=True)
class Commit:
    id: str
    parents: list[str]
    said: list[tuple[str, str]]  # the lines of `done`, `pause` and `approve`: name, value

    def values(self, name: str) -> list[str]:
        return [value.strip() for key, value in self.said if key == name]


def verify(root: Path) -> int:
    """The exit code. The page goes to the summary of the run for the owner, and into the log, where an AI can read it."""
    event, before = _event()
    print(f"::stop-commands::{secrets.token_hex(16)}", flush=True)  # GitHub obeys lines of the log, and from here on some are foreign
    page: list[str] = []
    try:
        passed = _judge(root, event == "pull_request", before, page)
    except Exception as error:  # it goes no further, because whoever prints it would show the keys that the page hides
        passed = False
        page += [BROKE_OFF, _block([error.message, error.hint] if isinstance(error, NewflowError) else [traceback.format_exc()])]
    _publish("\n\n".join([PASSED if passed else FAILED, *page]) + "\n")
    return 0 if passed else 1


def _event() -> tuple[str, str]:
    """Its name, and for a push the commit where the branch stood before."""
    name, file = os.environ.get("GITHUB_EVENT_NAME"), os.environ.get("GITHUB_EVENT_PATH")
    if os.environ.get("GITHUB_ACTIONS") != "true" or not name or not file:
        raise NewflowError("`newflow verify --ci` works only in GitHub Actions, which says what is new; on a computer it is `newflow done`")
    if name not in ("pull_request", "push"):
        raise NewflowError(f"`newflow verify --ci` judges pull requests and pushes, and this run was started by {name}")
    return name, json.loads(Path(file).read_text(encoding="utf-8"))["before"] if name == "push" else ""


def _judge(root: Path, pull: bool, before: str, page: list[str]) -> bool:
    """Whether all is well. Every reason against it goes to the page, and only a judgement that is impossible ends the checks early."""
    head = gitx.git(root, "rev-parse", "HEAD")
    if gitx.git(root, "rev-parse", "--is-shallow-repository") == "true":
        raise NewflowError("this clone is shallow: the old code and its rules are missing", "actions/checkout needs `fetch-depth: 0`")
    if head != os.environ.get("GITHUB_SHA"):
        raise NewflowError("the commit in this folder is not the one that this run is about", "actions/checkout must not get a `ref`")
    tip = head
    if pull:  # GitHub has merged the branch into the main one to try it: that commit is nobody's work
        before, tip = gitx.git(root, "rev-parse", "HEAD^1", "HEAD^2").split("\n")
    known = bool(before.strip("0"))  # zeros: there was no such branch
    lost = known and gitx.try_git(root, "cat-file", "-e", f"{before}^{{commit}}") is None
    old = before if known and not lost else ""
    rules = old if old and gitx.read(root, old, gitx.SETTINGS) is not None else head
    settings = gitx.ruled(root, gitx.SETTINGS, rules)
    if settings is None:
        raise NewflowError(f"there is no {gitx.SETTINGS}, so nobody says how to check this project", "newflow install")

    if lost:
        page.append(REWRITTEN)
    elif pull and rules == head:
        page.append(BROUGHT)
    if weaker := policy.weakened(policy.snapshot(root, rules), now := policy.snapshot(root, head)):
        page += [WEAKER.format(ACCEPT[pull]), _block(weaker)]
    base = _newest_old(root, old, rules)
    commits = _commits(root, base, tip)
    if skipped := [f"{commit.id[:10]}: {reason}" for commit in commits for reason in commit.values("Owner-Skip")]:
        page += [SKIPPED, _block(skipped)]
    if keys := push.keys(root, [tip, *(["--not", old] if old else [])]):  # not `base`: what was old at the installation is new here
        page += [KEYS, _block(f"{key['RuleID']} in {key['File']}:{key['StartLine']}, for .gitleaksignore: {key['Fingerprint']}"
                              for key in keys)]
    red = bool(page)  # so far it holds nothing but reasons against the change
    if rules == head and not (lost or pull):
        page.append(OWN_RULES)
    if not base:
        page.append(ALL_NEW)

    change, untold = _change(root, commits)
    if _plan(root, base, head).nothing:
        page.append(ONLY_TEXTS)
        return not red
    if untold:
        page.append(UNTOLD.format(untold[:10]))
    setup = config.parse(settings).ci_setup
    if Counter(config.parse(now.settings or "").ci_setup) - Counter(setup):
        page.append(LATER)
    _prepare(root, setup)
    tree = gitx.git(root, "rev-parse", "HEAD^{tree}")
    proof = pairs(value for commit in commits for value in commit.values("Proof"))
    report = engine.run_checks(Request(
        id=f"ci-{head[:12]}", root=str(root), base=base, tree=tree, change=change,
        proof={file: test for file, test in proof.items() if test}, until=time.time(), recall=True, draft="", no_lesson="CI", message="",
        session="", ide="", rules=rules, seed=int(tree[:8], 16)), _say)  # the same code gets the same mutants, however often it runs
    page += _told(report)
    return report.ok and not red


def _newest_old(root: Path, old: str, rules: str) -> str:
    """`old`, or the state before the installation when that is newer, see section 7 of the architecture. `weakened` has read the file."""
    text = gitx.ruled(root, gitx.BASELINE, rules)
    commit = str(json.loads(text)["commit"]) if text else ""

    def leads_to(one: str, other: str) -> bool:
        return gitx.try_git(root, "merge-base", "--is-ancestor", one, other) is not None

    is_newer = re.fullmatch("[0-9a-f]{40,64}", commit) and leads_to(commit, "HEAD") and (not old or leads_to(old, commit))
    return commit if is_newer else old


def _commits(root: Path, old: str, tip: str) -> list[Commit]:
    """Oldest first. The lines of `done` count wherever they stand: when GitHub squashes, it puts the messages one below the other."""
    fields = gitx.git(root, "log", "-z", "--no-show-signature", "--reverse", "--topo-order", "--format=%H%x00%P%x00%B", tip,
                      *([f"^{old}"] if old else [])).split("\0")
    return [Commit(id, parents.split(), SAID.findall(message))
            for id, parents, message in zip(fields[::3], fields[1::3], fields[2::3], strict=False)]


def _change(root: Path, commits: Sequence[Commit]) -> tuple[str, str]:
    """The strictest type that is named. A commit that needs tests and names none counts as new behaviour, and its id comes back too.
    Not so the unfinished work of `pause`, when a `done` came after it: that one has judged both together."""
    types = [{*STRICTEST}.intersection(commit.values("Change")) for commit in commits]
    named = set().union(*types)
    if "feature" in named:
        return "feature", ""
    for number, commit in enumerate(commits):
        if types[number] or (commit.values("Pause") and any(types[number:])):
            continue
        needed = _plan(root, _parent(root, commit), commit.id)
        if needed.code or needed.proof:
            return "feature", commit.id
    return next((type for type in STRICTEST if type in named), "feature"), ""


def _parent(root: Path, commit: Commit) -> str:
    """What the commit started from. For a merge what git makes of its sides, which have commits of their own: left is what somebody has
    changed in the merge itself, and the answer to a conflict."""
    if len(commit.parents) != 2:
        return commit.parents[0] if commit.parents else ""
    merged = gitx.git(root, "merge-tree", "--stdin", "--allow-unrelated-histories", input=" ".join(commit.parents) + "\n")
    return merged.split("\0")[1]  # with --stdin a conflict is no error, and the first field says whether there was one


def _plan(root: Path, old: str, new: str) -> plan.Plan:
    return plan.make(root, changes.collect(root, old, new, Config()), "feature")


def _prepare(root: Path, commands: Iterable[str]) -> None:
    for command in commands:
        _say(command)
        done = proc.run(command, root, timeout=PATIENCE)
        if done.code:
            # Masked before it is cut: without its first line nothing tells a private key from other text
            raise NewflowError(f"`{command}` in [ci] setup {ended(done, PATIENCE)}:\n{tail(done.out)}",
                               f"correct the files that it reads, or the command in {config.FILE}")


# --- the page ----------------------------------------------------------------------------------------------------------


def _told(report: Report) -> list[str]:
    steps = {step.name: step for step in report.steps}
    lines = []
    for name, (title, wrong) in LEVELS.items():
        step = steps.get(name)
        if step and not step.ok:
            result = f"**не пройдено**, {wrong}"
        elif step and step.needed:
            result = "пройдено"
        else:
            result = "для этого изменения не нужно" if step or report.ok else "не проверялось, сначала нужно исправить то, что выше"
        lines.append(f"- {title} ({name}): {result}")
    told = ["\n".join(lines), *([] if report.ok else [TO_DO])]
    for title, texts in (("Что не прошло:", [failure for step in report.steps if not step.ok for failure in step.failures]),
                         (SILENT, [note for step in report.steps for note in step.notes if note.startswith(MARKS)]),
                         ("Прежние тесты, которые изменились, отключены или исчезли. Посмотрите, так ли задумано:", report.test_changes),
                         ("Файлы, которые набор не узнал и сам не проверил:", report.unknown)):
        told += [title, _block(texts)] if texts else []
    return told


def _block(lines: Iterable[str]) -> str:
    """Texts of the project, maybe of a stranger. No line in them can end the block, so nothing in it is Markdown or HTML."""
    text = mask(UNSEEN.sub("?", COLOUR.sub("", "\n".join(lines))))  # first, because half a key is not recognised any more
    if len(text) > LONGEST:
        text = f"{text[:LONGEST]}\n... дальше не поместилось, знаков: {len(text) - LONGEST}"
    fence = "`" * max(3, 1 + max(map(len, re.findall("`+", text)), default=0))
    return f"{fence}text\n{text}\n{fence}"


def _say(step: str) -> None:
    print(f"{mask(step)} ...", flush=True)


def _publish(page: str) -> None:
    print(page, flush=True)
    if file := os.environ.get("GITHUB_STEP_SUMMARY"):  # written anew: the tests of the project know the file too
        Path(file).write_text(page, encoding="utf-8", newline="\n")
