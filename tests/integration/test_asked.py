"""A project that keeps another way of working: a chat has the kit only after the words of the owner."""

import os
import time
from pathlib import Path

import pytest

from newflow import config, gitx, ides, paths
from newflow.config import Config
from newflow.errors import NewflowError
from newflow.flow import Flow
from newflow.guard import gitlock, policy
from newflow.hooks import asked, handlers
from newflow.ides import Event
from newflow.install import block, doctor, installer, pieces
from newflow.tokens import estimate

NO_HOOKS = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.hooksPath", "GIT_CONFIG_VALUE_0": "/dev/null"}


class Chat:
    def __init__(self, root: Path, session: str = "a", ide: str = "claude") -> None:
        self.root, self.session, self.ide = root, session, ide

    def send(self, kind: str, **fields: object) -> str | None:
        """What the hook says, None: the kit is at work and the event goes its usual way."""
        flow = Flow(self.root)
        try:
            reply = asked.heard(Event(self.ide, kind, self.session, str(self.root), **fields), self.root, flow, time.time)  # type: ignore[arg-type]
        finally:
            flow.close()
        return None if reply is None else reply.context + reply.block

    def says(self, prompt: str) -> str:
        said = self.send("prompt", prompt=prompt)
        assert said is not None
        return said

    @property
    def is_on(self) -> bool:
        return self.send("stop") is None


def settings(root: Path, **changed: object) -> None:
    (root / ".newflow").mkdir(exist_ok=True)
    (root / config.FILE).write_text(config.dumps(Config(**changed)), encoding="utf-8")  # type: ignore[arg-type]


@pytest.fixture
def waiting(project: Path) -> Path:
    settings(project, asked=("claude",), git_lock=False)
    return project


def edits(root: Path, session: str) -> set[str]:
    flow = Flow(root)
    try:
        return set(flow.edits(session))
    finally:
        flow.close()


# --- the words


@pytest.mark.parametrize("prompt", [
    "Новый FLOW", "новый flow", "НОВЫЙ ФЛОУ. Почини кнопку", "«Новый FLOW», почини кнопку", "Новый FLOW почини кнопку оплаты",
    "Давай новый FLOW: почини кнопку", "Работай по новому FLOW", "NEWFLOW", "new flow please", "Новый FLOW! Почему кнопка не жмётся?",
    "Новый FLOW\nпочему не работает оплата?", "Новый FLOW, почему не работает оплата?", "Новый FLOW почини кнопку. Она не нужна?",
    "**Новый FLOW** почини кнопку", "Давай по новому FLOW почини кнопку", "Новый FLOW - почему не работает оплата?",
    "Включи новый FLOW здесь, потом почини кнопку", "ок, теперь новый FLOW", "Let's use the new flow.", "Новый FLOW кнопка не жмётся"])
def test_these_words_bring_it_in(waiting, prompt):
    chat = Chat(waiting)
    assert "Работаю по новому FLOW" in chat.says(prompt)
    assert chat.is_on


@pytest.mark.parametrize("prompt", [
    "Почини кнопку", "Старый FLOW", "А новый FLOW уже стоит?", "Почини кнопку, потом расскажи мне, чем лучше новый FLOW", "",
    "новый файл flow.py", "Обнови новый overflow", "Новые flowers на странице", "Сделай новый flow оплаты", "Добавь новый flow, он нужен",
    "Начни новый flow регистрации", "Use the new flow of the checkout in the cart", "Новый FLOW не нужен, работай как раньше",
    "Новый FLOW мне пока не нужен", "Не новый FLOW", "Не надо новый FLOW", "Без нового FLOW",
    "Давай без нового флоу", "Не включай новый FLOW, чини",
    "Новый FLOW готов?", "Новый FLOW?",
    "Новый FLOW выключи", "Новый FLOW это что такое"])
def test_these_do_not(waiting, prompt):
    chat = Chat(waiting)
    assert chat.says(prompt) == ""
    assert not chat.is_on


@pytest.mark.parametrize("prompt", ["Старый FLOW", "старый флоу, почини кнопку", "Давай старый FLOW.", "Верни старый flow",
                                    "«Старый FLOW», почини кнопку", "**Старый FLOW**", "Старый FLOW почини кнопку",
                                    "Давай по старому FLOW"])
def test_the_way_back(waiting, prompt):
    chat = Chat(waiting)
    chat.says("Новый FLOW")
    assert "Работаю по старому FLOW" in chat.says(prompt)
    assert not chat.is_on
    assert "Работаю по новому FLOW" in chat.says("Новый FLOW")


@pytest.mark.parametrize("prompt", ["Старый FLOW меня бесит, убери оттуда хук", "Почини кнопку", "Новый FLOW", "А старый FLOW ещё живой?",
                                    "Почини старый flow.", "Не старый FLOW!", "Удали старый flow, он мешает",
                                    "Старый FLOW мне надоел", "Старый FLOW не нужен", "Старый FLOW был медленный", "Старый FLOW?"])
def test_a_chat_with_the_kit_keeps_it(waiting, prompt):
    chat = Chat(waiting)
    chat.says("Новый FLOW")
    assert chat.says(prompt) == ""  # the rules came already
    assert chat.is_on


# --- what a chat gets


def test_the_rules_come_with_the_words(waiting):
    (waiting / asked.NOTE).write_text("Our rules about agents do not count there.\n", encoding="utf-8")
    said = Chat(waiting).says("Новый FLOW")
    assert block.render(waiting, Config()).strip() in said
    assert "Our rules about agents do not count there." in said
    assert said.index("Our rules about agents") < said.index("newflow done` (")
    assert len(said) < 9500, "Claude Code puts more than 10 000 characters into a file"
    assert estimate(said) < 2000


@pytest.mark.parametrize("source", ["resume", "compact", "startup"])
def test_they_come_again_when_the_chat_may_have_lost_them(waiting, source):
    chat = Chat(waiting)
    assert chat.send("start", source=source) == ""
    chat.says("Новый FLOW")
    assert "Работаю по новому FLOW" in str(chat.send("start", source=source))


def test_another_chat_hears_nothing(waiting):
    Chat(waiting, "a").says("Новый FLOW")
    assert not Chat(waiting, "b").is_on


def test_a_chat_that_moves_into_a_working_copy_of_its_own(waiting, tmp_path):
    gitx.git(waiting, "add", "-A")
    gitx.git(waiting, "commit", "-qm", "kit")
    copy = tmp_path / "copy"
    gitx.git(waiting, "worktree", "add", "-q", str(copy))
    Chat(waiting).says("Новый FLOW")
    assert Chat(copy).is_on
    assert not Chat(copy, "b").is_on


def test_the_name_of_a_chat_leads_nowhere_else(waiting):
    chat = Chat(waiting, "../../x")
    chat.says("Новый FLOW")
    assert chat.is_on
    assert [file.name for file in (paths.shared_state(waiting) / "asked").glob("*x")] == ["______x"]


# --- a chat without the kit


def test_it_is_left_alone_but_its_edits_are_known(waiting):
    chat = Chat(waiting)
    (waiting / "a.py").write_text("x = 1\n", encoding="utf-8")
    for kind, fields in (("start", {"source": "startup"}), ("before", {"tool": "shell"}),
                         ("failed", {"tool": "shell", "output": "Error: x"}),
                         ("after", {"tool": "shell", "command": "python x.py"}), ("after", {"tool": "search", "query": "add"}),
                         ("after", {"tool": "edit", "paths": (str(waiting / "a.py"), str(waiting / "brain" / "x.md"))}), ("stop", {})):
        assert chat.send(kind, **fields) == "", kind
    assert edits(waiting, "a") == {"a.py"}
    flow = Flow(waiting)
    assert {row.kind for row in flow.rows()} == {"edit"}
    flow.close()


def test_a_chat_with_the_kit_does_not_answer_for_its_commands(waiting):
    """Beside a chat with the kit the other one also writes down what its commands have changed, as every chat of a usual project does."""
    gitx.git(waiting, "add", "-A")
    gitx.git(waiting, "commit", "-qm", "kit")
    other, ours = Chat(waiting, "other"), Chat(waiting, "ours")
    ours.says("Новый FLOW")
    for kind, name in (("after", "a.py"), ("failed", "b.py")):
        (waiting / name).write_text("x = 1\n", encoding="utf-8")
        assert other.send(kind, tool="shell", command="python x.py", seconds=1.0) == ""
    assert edits(waiting, "other") == {"a.py", "b.py"}
    flow = Flow(waiting)
    event = Event("claude", "after", "ours", str(waiting), tool="shell", command="python y.py", seconds=1.0)
    handlers.handle(event, waiting, flow, time.time)
    flow.close()
    assert edits(waiting, "ours") == set()


def test_nobody_asks_git_for_such_a_chat_when_it_is_alone(waiting, monkeypatch):
    chat = Chat(waiting)
    Chat(waiting, "old").says("Новый FLOW")
    assert not chat.is_on
    file = paths.shared_state(waiting) / "asked" / "old"
    os.utime(file, (time.time() - 2 * asked.DAY,) * 2)
    monkeypatch.setattr(handlers, "_look", lambda root: pytest.fail("git was asked"))
    assert chat.send("after", tool="shell", command="python x.py") == ""
    assert Chat(waiting, "old").is_on  # it goes on after two days, and is at work again
    assert time.time() - file.stat().st_mtime < 60


def test_where_nobody_waits_for_words_they_mean_nothing(project):
    settings(project)
    chat = Chat(project)
    assert chat.is_on
    assert chat.says("Старый FLOW") == ""
    assert chat.is_on


def test_another_ide_works_with_the_kit_as_ever(waiting):
    assert Chat(waiting, ide="codex").is_on


def test_the_question_of_every_hook_call_is_quick(waiting):
    gitx.git(waiting, "add", "-A")
    gitx.git(waiting, "commit", "-qm", "kit")
    chat = Chat(waiting)
    began = time.perf_counter()
    for _ in range(20):
        assert asked.is_on(waiting, "claude", chat.session) is False
    assert (time.perf_counter() - began) / 20 < 0.05


@pytest.mark.parametrize("text", ["", "{}", "[]", "null", '{"text": 1}', "{broken"])
def test_a_damaged_note_about_the_setting_does_not_count(waiting, text):
    gitx.git(waiting, "add", "-A")
    gitx.git(waiting, "commit", "-qm", "kit")
    chat = Chat(waiting)
    assert not chat.is_on
    note = paths.shared_state(waiting) / "asked" / asked.COUNTED
    assert note.exists()
    note.write_text(text, encoding="utf-8")
    assert not chat.is_on
    assert '"main"' in note.read_text(encoding="utf-8")


@pytest.mark.parametrize("name", ["//server/share/x", "\\\\server\\share", "C:/x", "/etc/x", "../../x", "a/../../../x", "a\\b", ""])
def test_the_name_of_the_main_branch_leads_nowhere_else(waiting, name):
    assert asked._stamp(waiting, name) == ""


# --- the installation


def test_the_files_of_such_a_project(waiting):
    gitx.git(waiting, "remote", "add", "origin", "https://github.com/a/b.git")
    given = config.load(waiting)
    parts = {part.path: part for part in installer._parts(waiting, given, [])}
    hooks = parts[".claude/settings.json"].body
    assert "UserPromptSubmit" in hooks["hooks"]
    assert "autoMemoryEnabled" not in hooks  # the other chats keep theirs
    assert "CLAUDE.md" not in parts
    assert "AGENTS.md" not in parts
    assert not [path for path in parts if path.startswith((".codex", ".cursor", ".opencode"))], "they would get the kit without the words"
    assert policy.CI not in parts


@pytest.mark.parametrize("record", [True, False], ids=["here", "installed on another computer"])
@pytest.mark.parametrize("now", ["asked", "usual", "broken"])
@pytest.mark.parametrize("then", ["asked", "usual"])
def test_all_of_it_goes_whatever_the_settings_say_now(project, then, now, record):
    given = {"asked": {"asked": ("claude",), "git_lock": False}, "usual": {}}
    settings(project, **given[then])
    for part in installer._parts(project, config.load(project), []):
        pieces.apply(project, part)
    file = project / ".claude" / "settings.json"
    assert file.exists()
    if now == "broken":
        (project / config.FILE).write_text("asked = [", encoding="utf-8")
    else:
        settings(project, **given[now])
    if not record:
        (pieces.backups(project) / pieces.RECORD).unlink()
    told = installer.uninstall(project)
    assert not file.exists(), file.read_text(encoding="utf-8")
    assert not [line for line in told if "settings.json кто-то" in line]


def test_the_files_of_every_other_project(project):
    settings(project)
    gitx.git(project, "remote", "add", "origin", "https://github.com/a/b.git")
    parts = {part.path: part for part in installer._parts(project, config.load(project), [])}
    hooks = parts[".claude/settings.json"].body
    assert "UserPromptSubmit" not in hooks["hooks"]
    assert hooks["autoMemoryEnabled"] is False
    assert {"CLAUDE.md", policy.CI} <= parts.keys()


def test_an_edit_in_the_working_folder_does_not_get_rid_of_the_kit(project):
    settings(project)
    gitx.git(project, "add", "-A")
    gitx.git(project, "commit", "-qm", "kit")
    gitlock.wanted(project)
    settings(project, asked=("claude",), git_lock=False)
    chat = Chat(project)
    assert chat.is_on
    assert {piece.path for piece in block.pieces(project, config.load(project))} == {"AGENTS.md", "CLAUDE.md"}
    assert gitlock.is_wanted(project)
    assert not any(line.startswith("OWNER") for line in gitlock.wanted(project))
    assert (paths.common_dir(project) / "hooks" / "pre-push").exists()
    found = {check.name: check for check in doctor.checks(project)}
    assert "not wanted" not in found["git lock"].text + found["ci"].text
    gitx.git(project, "commit", "-qam", "the owner has accepted it", "--no-verify", env=NO_HOOKS)
    assert not chat.is_on
    assert not gitlock.is_wanted(project)
    settings(project)
    assert chat.is_on
    settings(project, asked=("claude",))  # the note about it is gone with the word, but the main branch still says so
    assert not chat.is_on
    (project / config.FILE).write_text("# asked = []\n", encoding="utf-8")  # what was written down was about another text
    assert chat.is_on
    settings(project, asked=("claude",))
    main = gitx.main_branch(project)
    commit = gitx.git(project, "rev-parse", "HEAD~1")
    gitx.git(project, "checkout", "-q", "--detach")
    gitx.git(project, "update-ref", f"refs/heads/{main}", commit, env=NO_HOOKS)
    assert chat.is_on  # the owner took it back there, the working folder still has it


def test_no_git_hooks_where_the_settings_do_not_want_them(waiting):
    folder = paths.common_dir(waiting) / "hooks"
    assert gitlock.wanted(waiting) == []
    assert not (folder / "pre-push").exists()
    Chat(waiting).says("Новый FLOW")  # the start of a chat repairs them elsewhere
    assert not (folder / "pre-push").exists()
    settings(waiting)
    gitlock.wanted(waiting)
    assert (folder / "pre-push").exists()
    settings(waiting, git_lock=False)
    assert all(line.startswith("OWNER: ") for line in gitlock.wanted(waiting))
    assert not (folder / "pre-push").exists()


def test_the_doctor_finds_nothing_wrong_with_that(waiting):
    given = config.load(waiting)
    for part in installer._parts(waiting, given, []):
        pieces.apply(waiting, part)
    found = {check.name: check for check in doctor.checks(waiting)}
    assert found["git lock"].state == "ok"
    assert found["block"].state == "ok"
    assert (found["codex"].state, "not wanted here" in found["codex"].text) == ("ok", True)
    assert found["ci"].state == "ok"
    assert "files in place" in found["claude"].text


def test_only_an_ide_that_can_wait(project):
    with pytest.raises(NewflowError, match="'codex' cannot wait"):
        config.parse('asked = ["codex"]')
    assert config.parse(config.dumps(Config(asked=("claude",), git_lock=False))) == Config(asked=("claude",), git_lock=False)
    assert "asked" not in config.dumps(Config())


def test_both_settings_are_weaker_rules():
    old, new = (policy.Snapshot(config.dumps(one), None, None) for one in (Config(), Config(asked=("claude",), git_lock=False)))
    assert policy.weakened(old, new) == ["git_lock: true -> false", "asked: claude"]
    assert policy.weakened(new, old) == []


def test_the_adapter_gives_the_same_hooks_beside_that():
    usual, waits = (ides.pieces(ides.get("claude"), names)[0].body["hooks"] for names in ((), ("claude",)))
    assert {name: rows for name, rows in waits.items() if name != "UserPromptSubmit"} == usual
