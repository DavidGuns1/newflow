"""Chats that work with the kit only when the owner says so, for a project that keeps another way of working beside it.

The settings name the IDEs: `asked = ["claude"]`. There a chat begins as if the kit was not installed. The words «Новый FLOW» at the start
of a message bring it in, «Старый FLOW» send it away again. A chat without it still writes down which files it edits, or another chat with
the kit would take them for its own.
"""

import json
import os
import re
import time
from collections.abc import Callable, Iterator
from contextlib import suppress
from pathlib import Path

from newflow import paths
from newflow.errors import NewflowError
from newflow.flow import Flow
from newflow.ides import Event, Reply

NOTE = ".newflow/asked.md"  # what the project says to such a chat, for example which of its other rules do not count there
AGAIN = ("startup", "resume", "compact")  # a chat that goes on, but may have lost the text
SETTINGS = ".newflow/config.toml"  # config.FILE, which takes longer to import than a quiet call has
COUNTED = "counted.json"  # a chat has no dot in its name
DAY = 86400
# What may stand before our words: «Давай по новому FLOW». Any other word makes them the matter of a task: «Сделай новый flow оплаты»
FILLING = (r"а|и|ну|так|итак|ок|окей|привет|теперь|тогда|сейчас|здесь|тут|дальше|снова|опять|лучше|пожалуйста|по|на|в|во|с|через|дава\w*"
           r"|ok|okay|hi|please|now|let|s|the|with|on|in|to")
# After these ours must stand alone, or it is a task again: «Начни новый flow регистрации»
WISH = (r"буде\w*|работа\w*|включ\w*|верн\w*|возвра\w*|перей\w*|перех\w*|начн\w*|начин\w*|использ\w*|бери|возьми|хочу|нужен"
        r"|use|work|start|switch|go|back|turn|take")
WORDS = rf"\W*(?P<before>(?:(?:{FILLING}|{WISH})\W+){{0,5}})"
CALL = re.compile(rf"{WORDS}(?:(?P<new>нов\w*|new)[\s_-]*|(?:стар\w*|old)\s*)"
                  r"(?:flow|флоу)\b(?P<rest>[^\n]*)", re.IGNORECASE)
ALONE = re.compile(r"[»\"'*_)]*\s*(?:(?:пожалуйста|здесь|тут|сейчас|please|here|now)\s*)?(?:$|[.,:;!—–]|-\s)", re.IGNORECASE)
# Without a sign between them it speaks of the kit itself: «Новый FLOW не нужен», «Новый FLOW мне пока не нужен», «Новый FLOW готов?»
ABOUT = re.compile(r"\W*(?:не|нет|это|он|был|меня|уже|ещё|еще|выключи|отключи|not|no|is|was|off)\b"
                   r"|\W*(?:\w+\W+)?(?:бесит|надоел|мешает|работает|работал)\b"
                   r"|[^.!]*(?:\bне\s+(?:нужен|надо|хочу)\b|\?)", re.IGNORECASE)
BEGUN = ("The owner has chosen NEWFLOW for this chat («Новый FLOW»). From now on these rules count here, and where another text says "
         "something else about the way of working, about agents, checks, memory or reports, these win. Begin your next answer with the "
         "line «Работаю по новому FLOW».")
ENDED = ("The owner has sent NEWFLOW away from this chat («Старый FLOW»): its rules, `newflow done` and its subagents do not count here "
         "any more, the other rules of this project do. Begin your next answer with the line «Работаю по старому FLOW».")


def heard(event: Event, root: Path, flow: Flow, called: Callable[[], float]) -> Reply | None:
    """The answer to this event. None: the kit is at work in this chat, and the event goes its usual way. `called`: as in handlers."""
    if event.ide not in counting(root):
        return Reply() if event.kind == "prompt" else None
    file = _file(root, event.session)
    is_on = file.exists()
    if event.kind == "prompt":
        word = _word(event.prompt)
        if word is None or word == is_on:
            return Reply()
        if word:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.touch()
            return Reply(context=_begun(event, root, flow))
        file.unlink(missing_ok=True)
        flow.add("asked", session=event.session, ide=event.ide, on=False)
        return Reply(context=ENDED)
    if is_on:
        with suppress(OSError):
            os.utime(file)
        return Reply(context=_begun(event, root, flow)) if event.kind == "start" and event.source in AGAIN else None
    if event.kind == "after" and event.tool == "edit" or event.kind in ("after", "failed") and event.tool == "shell" and _beside(root):
        from newflow.hooks import handlers

        handlers._edits(event, root, flow, called)
    return Reply()


def is_on(root: Path, ide: str, session: str) -> bool:
    return ide not in counting(root) or _file(root, session).exists()


def _word(prompt: str) -> bool | None:
    """True: «Новый FLOW». False: «Старый FLOW». None: neither, or a sentence about it."""
    call = CALL.match(prompt)
    if not call:
        return None
    wished = re.search(rf"\b(?:{WISH})\b", call["before"], re.IGNORECASE)
    if not ALONE.match(call["rest"]) and (wished or ABOUT.match(call["rest"])):
        return None
    return call["new"] is not None


def counting(root: Path) -> tuple[str, ...]:
    """The setting that counts. An AI that edits the file in the working folder does not get rid of the kit that way.

    Every hook call asks, and to look at the main branch costs several calls of git. So the settings are read as a whole only where the word
    stands in them, and an answer that counts is written down until this text changes or the main branch moves.
    """
    try:
        text = (root / SETTINGS).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as error:
        raise NewflowError(f"cannot read {SETTINGS}: {error}") from error
    if "asked" not in text:
        return ()
    counted = paths.shared_state(root) / "asked" / COUNTED
    try:
        known = json.loads(counted.read_text(encoding="utf-8"))
        if known["text"] == text and known["stamp"] == _stamp(root, known["main"]):
            return tuple(known["asked"])
    except (OSError, ValueError, LookupError, TypeError):  # not yet there, of another version, or another hook writes it at this moment
        pass
    from newflow import config, gitx, textio

    names = config.parse(text).asked
    if not (root / ".git").exists():  # an installation begins with this file
        return names
    main = gitx.main_branch(root)
    stamp = _stamp(root, main)  # before the question: a branch that moves meanwhile is looked at again
    ruled = gitx.ruled(root, SETTINGS)
    names = tuple(name for name in names if ruled is not None and name in config.parse(ruled).asked)
    if stamp and gitx.on_main(root):
        textio.write_text(counted, json.dumps({"text": text, "asked": names, "main": main, "stamp": stamp}))
    return names


def _stamp(root: Path, main: str) -> str:
    """Another text as soon as the main branch may have moved, here or on the server. From the files of git, whose program is slow.

    "": the name comes from a project that may be foreign, and as a path it could lead to another folder or computer.
    """
    if not re.fullmatch(r"[\w-]+(?:[./][\w-]+)*", main):
        return ""
    folder = paths.common_dir(root)
    files = [folder / name for name in ("packed-refs", "reftable/tables.list", "refs/remotes/origin/HEAD")]
    files += [folder / place / name for place in ("refs/heads", "refs/remotes/origin") for name in ("main", "master", main)]
    said = []
    for file in files:
        try:
            said.append((file.stat().st_mtime_ns, file.stat().st_size))
        except OSError:
            said.append((0, 0))
    return repr(said)


def _file(root: Path, session: str) -> Path:
    """One for all working copies of a repository: a chat may move into one of its own."""
    return paths.shared_state(root) / "asked" / (re.sub(r"[^\w-]", "_", session)[:100] or "_")


def _beside(root: Path) -> bool:
    """Whether a chat with the kit is at work, for whose own the files of a command could be taken. To look for them costs a call of git."""
    with suppress(OSError):
        return any(file.name != COUNTED and time.time() - file.stat().st_mtime < DAY
                   for file in (paths.shared_state(root) / "asked").iterdir())
    return False


def _begun(event: Event, root: Path, flow: Flow) -> str:
    from newflow.hooks import handlers

    told = handlers._start(event, root, flow)
    return "\n\n".join(filter(None, [*_rules(root), told]))


def _rules(root: Path) -> Iterator[str]:
    from newflow import config, textio
    from newflow.install import block

    yield BEGUN
    file = root / NOTE
    if not paths.is_link(file.parent) and not paths.is_link(file):
        yield (textio.read_text(file) or "").strip()
    yield block.render(root, config.load(root) or config.Config()).strip()
