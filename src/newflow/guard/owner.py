"""The word of the owner: who may give it, what they are told, and how it is written down. They read Russian and are no programmer."""

import os
import secrets
import sys
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import TextIO

from newflow import gitx, textio
from newflow.catalog import filter as sieve
from newflow.errors import NewflowError
from newflow.guard import policy
from newflow.guard.policy import Snapshot
from newflow.turn import finish, runs

# Set for the commands of an AI by Claude Code, Codex (two) and Cursor. OpenCode sets its own for the terminal in its window as well.
# CLAUDECODE, CLAUDE_CODE_SSE_PORT and CURSOR_TRACE_ID prove nothing: terminals that a person opens in VS Code and Cursor have them too.
AI = ("CLAUDE_CODE_CHILD_SESSION", "CODEX_CI", "CODEX_THREAD_ID", "CURSOR_AGENT", "OPENCODE")
SHOWN = 10  # lines of one kind
WAIT = 30.0  # seconds, for another newflow that is writing

LEVELS = {"static": "проверка кода без запуска", "unit": "быстрые тесты", "integration": "тесты связей между частями",
          "contract": "тесты того, на что опираются другие", "e2e": "тесты программы целиком"}
# How a line of `policy.weakened` begins, and the same in the words of the owner. The first one that fits counts
WORDS = {
    "main: ": "Охраняться будет другая ветка: ",
    "limits.unit_lines: ": "Быстрые тесты обязаны проверить меньше изменённых строк, %: ",
    "limits.mutation_killed: ": "Тесты обязаны поймать меньше намеренных поломок, %: ",
    "limits.mutants: ": "Намеренных поломок за одну проверку будет меньше: ",
    "limits.minutes: ": "Времени на всю проверку будет меньше, минут: ",
    "git_lock: ": "Главную ветку больше ничто не охраняет, GitHub тоже ничего не проверяет: ",
    "asked: ": "Чаты в этой IDE будут работать без NEWFLOW, пока вы не напишете «Новый FLOW»: ",
    **{f"[[{level}]] removed or changed: ": f"Убрано или изменено, {title}: " for level, title in LEVELS.items()},
    "[ci] setup removed or changed: ": "Убрана или изменена команда, которая готовит проверку на GitHub: ",
    f"{gitx.BASELINE} forgives more: everything up to commit ": "Весь код до этого коммита будет считаться старым, его не проверяют: ",
    f"{gitx.BASELINE} forgives more: test ": "Этот тест может падать и никого не остановит: ",
    f"{gitx.BASELINE} forgives more: ": "Эта ошибка в коде больше никого не остановит: ",
    f"{policy.CI} was changed": f"Изменён файл, по которому проект проверяет GitHub: {policy.CI}",
    f"{gitx.SETTINGS} is gone, and all rules with it": f"Удалён файл с правилами, проверок не останется совсем: {gitx.SETTINGS}",
}
INSTEAD = {f"[[{level}]] removed or changed: ": f"Появится, {title}: " for level, title in LEVELS.items()}


def confirm(lines: Sequence[str]) -> None:
    """Shows the lines and waits for a person who types the code below them. NewflowError when it is an AI, a script, or a wrong code."""
    if any(os.environ.get(name) for name in AI) or not (_is_terminal(sys.stdin) and _is_terminal(sys.stdout)):
        raise NewflowError("only the owner can confirm this, by hand in a terminal of their own: an AI cannot do it for them",
                           "Откройте отдельное окно терминала (в Windows это PowerShell), перейдите в папку проекта и повторите команду.")
    code = f"{secrets.randbelow(10_000):04}"
    print(*lines, "", f"Если согласны, введите код {code} и нажмите Enter. Любой другой ответ ничего не изменит.", sep="\n", flush=True)
    if sys.stdin.buffer.readline().strip() != code.encode():
        raise NewflowError("код не совпал, ничего не изменилось", "Если согласны, повторите команду: код будет новым.")


def _is_terminal(stream: TextIO | None) -> bool:
    if stream is None or not stream.isatty():
        return False
    if sys.platform != "win32":
        return True
    import ctypes
    import msvcrt
    from ctypes import wintypes

    ask = ctypes.WinDLL("kernel32").GetConsoleMode  # for NUL `isatty` says yes as well
    ask.argtypes = (wintypes.HANDLE, wintypes.LPDWORD)
    return bool(ask(msvcrt.get_osfhandle(stream.fileno()), ctypes.byref(wintypes.DWORD())))


def weaker(old: Snapshot, new: Snapshot) -> list[str]:
    """What gets weaker, and which checks come instead. [] when nothing does.

    A line of `policy.weakened` without words here is shown as it is, and what is too much is counted: nothing may be left out.
    """
    gone = policy.weakened(old, new)
    come = [line for line in policy.weakened(new, old) if line.startswith("[[")]
    return [*_told(gone, WORDS), *_told(come, INSTEAD)] if gone else []


def _told(lines: Iterable[str], words: Mapping[str, str]) -> Iterator[str]:
    kinds: dict[str, list[str]] = {}
    for line in lines:
        begin = next(filter(line.startswith, words), "")
        rest = line.removeprefix(begin)
        if begin.startswith(("main", "limits")):
            rest = rest.removesuffix(", another branch would be guarded").replace(" -> ", " → ")
        kinds.setdefault(words.get(begin, ""), []).append(rest)
    for said, found in kinds.items():
        yield from (f"- {said}{short(rest)}" for rest in found[:SHOWN])
        if len(found) > SHOWN:
            yield f"- И ещё столько таких же строк: {len(found) - SHOWN}"


def clean(text: str) -> str:
    """One line, and nothing in it that a person does not see but an AI reads. What gets written down is then what was shown."""
    return " ".join("".join(sign if sign.isprintable() else " " for sign in sieve.UNSEEN.sub(" ", text)).split())


def short(text: str, limit: int = 200) -> str:
    """The end of a long path says more than its middle."""
    line, half = clean(text), (limit - 5) // 2
    return line if len(line) <= limit else f"{line[:half]} ... {line[-half:]}"


@contextmanager
def writing(root: Path, *files: Path) -> Iterator[None]:
    """No other newflow writes meanwhile, and when something goes wrong these files are as they were before."""
    try:
        with runs.alone(root, WAIT):
            finish.recover(root)
            before = {file: textio.read_text(file) for file in files}
            try:
                yield
            except BaseException:
                for file, text in before.items():
                    if text is None:
                        file.unlink(missing_ok=True)
                    else:
                        textio.write_text(file, text)
                raise
    except runs.Busy as error:
        raise NewflowError("другой newflow сейчас записывает свой итог в этой папке", "Повторите через минуту.") from error


def not_here(root: Path) -> NewflowError:
    return NewflowError(f"NEWFLOW не установлен в папке {root}", "Перейдите в папку проекта и повторите команду.")


def may_commit(root: Path) -> bool:
    """A commit of single files would end an open merge with everything in it, and without a branch it would get lost."""
    merges = gitx.git(root, "rev-parse", "--git-path", "MERGE_HEAD", "--git-path", "CHERRY_PICK_HEAD").split("\n")
    return gitx.branch(root) is not None and not any((root / file).exists() for file in merges)


def commit(root: Path, message: str, names: Iterable[str]) -> str:
    try:
        return gitx.commit(root, message, sorted(names))
    except NewflowError as error:
        raise NewflowError(f"git не принял коммит, всё осталось как было. Он ответил: {error.message}",
                           "Покажите этот ответ ИИ, потом повторите команду.") from error
