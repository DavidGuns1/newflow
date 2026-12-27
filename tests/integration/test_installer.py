"""The kit goes into projects of every kind and comes out again. No network: small scripts behave like the real programs."""

import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import urllib.error
from contextlib import contextmanager
from pathlib import Path

import pytest

from newflow import __version__, cli, config, gitx, ides, paths, tools
from newflow.brain import store
from newflow.brain.notes import Note
from newflow.catalog import filter as sieve
from newflow.catalog import index, library, subagents
from newflow.checks import baseline, engine, gitleaks, static
from newflow.checks.report import Report
from newflow.errors import NewflowError
from newflow.guard import ci, gitlock, policy
from newflow.ides import claude
from newflow.install import installer, machine, preflight, survey

PROGRAMS = Path(__file__).parents[1] / "samples" / "programs"
OURS = sorted([".gitattributes", ".gitignore", ".newflow/.gitignore", ".newflow/baseline.json", ".newflow/config.toml",
               ".newflow/version", "AGENTS.md", "CLAUDE.md", "brain/Home.md", "brain/views/Lessons.base",
               *(piece.path for name in ides.NAMES for piece in ides.get(name).pieces())])
SAVED, ADDED, RENEWED = "chore: save the project as it was before NEWFLOW", "chore: add NEWFLOW", "chore: renew NEWFLOW"
MAP = "graphify-out/"
NEW_TERMINALS = machine.new_terminals  # `computer` replaces it
PAST_THE_LOCK = ("-c", "core.hooksPath=/dev/null")  # of the main branch
LIKE_SEMGREP = """
import os, pathlib
if (os.environ.get("SEMGREP_SEND_METRICS"), os.environ.get("SEMGREP_ENABLE_VERSION_CHECK")) != ("off", "0"):
    (pathlib.Path.home() / "talked").touch()  # to its makers
"""


def program(folder, name):
    """A copy of the script in its own folder, started by a small file as npm and uv make them."""
    folder.mkdir(parents=True, exist_ok=True)
    script = Path(shutil.copy(PROGRAMS / f"fake_{name}.py", folder))
    start = folder / (f"{name}.cmd" if os.name == "nt" else name)
    start.write_text(f'@"{sys.executable}" "{script}" %*\n' if os.name == "nt" else f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n',
                     encoding="utf-8")
    start.chmod(0o755)
    return start


@pytest.fixture(autouse=True)
def computer(sandbox, tmp_path, monkeypatch):
    """A computer that has everything already, and no network."""
    def no_network(url):
        raise NewflowError(f"cannot download {url}: no network")

    folder = tmp_path / "programs"
    program(folder / "newflow", "gitleaks").rename(folder / "newflow" / ("newflow.cmd" if os.name == "nt" else "newflow"))
    monkeypatch.setattr(machine, "new_terminals", lambda: str(folder / "newflow"))
    monkeypatch.setattr(tools, "fetch", no_network)
    monkeypatch.setattr(tools, "gitleaks", lambda: program(folder / "gitleaks", "gitleaks"))
    for name in ("GRAPHIFY_NO_AUTO_REFRESH", "SEMGREP_SEND_METRICS", "SEMGREP_ENABLE_VERSION_CHECK"):
        monkeypatch.delenv(name)  # `tools/sandbox.py` sets them for every test, and here it is the kit that has to
    monkeypatch.setattr(tools, "python_tool", lambda name: [sys.executable, "-c", LIKE_SEMGREP])
    monkeypatch.setattr(tools, "semgrep_rules", lambda languages: [])
    monkeypatch.setattr(static, "findings", lambda root, analysers: [])
    monkeypatch.setattr(library, "ensure", release)
    monkeypatch.setattr(index, "names", dict)
    monkeypatch.setenv("NEWFLOW_GRAPHIFY", str(program(folder / "graphify", "graphify")))
    return folder


@pytest.fixture
def folder(sandbox, tmp_path):
    """No git yet."""
    path = tmp_path / "Мой проект"
    path.mkdir()
    return path


def release(name, version="1.0.0"):
    """What `library.ensure` and the owner's `newflow update` leave behind."""
    folder = paths.library(name)
    if version != "1.0.0" or not library.active(name):
        put(folder, f"{version}/AGENTS.md", f"Write less, says {name} {version}.\n")
        put(folder, f"{version}/{sieve.FILE}", "[]")
        put(folder, "active", f"{version}\n")


def installed(root):
    """With the code map, which comes a little later."""
    lines = installer.install(root)
    end = time.monotonic() + 60
    while not (root / "graphify-out/graph.json").exists():
        assert time.monotonic() < end, "no code map"
        time.sleep(0.02)
    return lines


def git(root, *args):
    done = subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=root, capture_output=True, check=False)
    assert done.returncode == 0, done.stderr.decode(errors="replace")
    return done.stdout.decode().rstrip("\n")


def put(root, name, content="x\n"):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode())
    return path


def everything(root, *without):
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*")
            if path.is_file() and not path.relative_to(root).as_posix().startswith(without or ("\0",))}


def subjects(root):
    return git(root, "log", "--reverse", "--format=%s").split("\n")


def files_of(root, commit):
    return sorted(git(root, "show", "--format=", "--name-only", "--no-renames", commit).split("\n"))


def owner(lines):
    return "\n".join(line for line in lines if line.startswith("OWNER:"))


# --- every kind of project ---------------------------------------------------------------------------------------------


def test_an_empty_folder_becomes_a_project_with_the_kit(folder):
    lines = installer.install(folder)
    assert (git(folder, "branch", "--show-current"), subjects(folder)) == ("main", [ADDED])
    assert files_of(folder, "HEAD") == OURS
    assert git(folder, "status", "--short") == ""
    assert config.load(folder).main == "main"
    assert lines[-1] == f"NEWFLOW {__version__} is installed in this project"
    assert "OWNER: Codex: " in owner(lines) and "/hooks" in owner(lines)
    assert "Write less, says ponytail 1.0.0." in (folder / "AGENTS.md").read_text(encoding="utf-8")  # so it was there before the block


def test_a_project_without_git_is_saved_first(folder):
    put(folder, "код.py")
    put(folder, "данные/отчёт 1.txt")
    installer.install(folder)
    assert subjects(folder) == [SAVED, ADDED]
    assert (files_of(folder, "HEAD~1"), files_of(folder, "HEAD")) == (["данные/отчёт 1.txt", "код.py"], OURS)
    assert git(folder, "status", "--short") == ""
    known = json.loads((folder / ".newflow/baseline.json").read_text(encoding="utf-8"))
    assert known["commit"] == git(folder, "rev-parse", "HEAD~1")


def test_uncommitted_work_is_saved_as_it_lies_there(project):
    """New, changed, deleted, half staged. And nothing is committed when there is nothing to save."""
    put(project, "gone.py")
    git(project, "add", ".")
    git(project, "commit", "-qm", "second")
    (project / "gone.py").unlink()
    put(project, "src/app.py", "first\n")
    git(project, "add", "src/app.py")
    put(project, "src/app.py", "second\n")
    put(project, "new.py")
    put(project, "draft.py")
    git(project, "add", "draft.py")
    (project / "draft.py").unlink()
    installer.install(project)
    assert subjects(project) == ["first", "second", SAVED, ADDED]
    assert files_of(project, "HEAD~1") == ["gone.py", "new.py", "src/app.py"]
    assert git(project, "show", "HEAD~1:src/app.py") == "second"
    assert git(project, "status", "--short") == "AD draft.py"  # there was nothing to commit, and the index is not ours


def test_a_second_time_changes_nothing(project):
    installed(project)
    before = everything(project, ".git/index")
    lines = installer.install(project)
    assert everything(project, ".git/index") == before
    assert subjects(project) == ["first", ADDED]
    assert "already" in lines[1]


def test_a_project_that_gets_a_second_way_of_working_later(project):
    git(project, "remote", "add", "origin", "https://github.com/a/b.git")
    put(project, "CLAUDE.md", "# Mine\n")
    put(project, ".claude/settings.json", '{\n  "model": "opus"\n}\n')
    git(project, "add", ".")
    git(project, "commit", "-qm", "mine")
    installed(project)
    assert "autoMemoryEnabled" in (project / ".claude/settings.json").read_text(encoding="utf-8")
    assert (project / policy.CI).exists()
    file = project / config.FILE
    file.write_text('asked = ["claude"]\ngit_lock = false\n' + file.read_text(encoding="utf-8"), encoding="utf-8")
    assert "as they should be" in "\n".join(installer.install(project)), "nobody has accepted it yet"
    assert (project / policy.CI).exists()
    assert "@AGENTS.md" in (project / "CLAUDE.md").read_text(encoding="utf-8")
    git(project, "-c", "core.hooksPath=/dev/null", "commit", "-qam", "the owner has accepted it")
    before = everything(project, ".git/")
    assert "would" in "\n".join(installer.install(project, dry_run=True))
    assert everything(project, ".git/") == before
    lines = "\n".join(installer.install(project))
    assert "what the settings do not want any more goes from .claude/settings.json, " in lines
    assert not any((project / name).exists() for name in ("AGENTS.md", ".codex", ".cursor", ".opencode"))
    settings = json.loads((project / ".claude/settings.json").read_text(encoding="utf-8"))
    assert settings["model"] == "opus"
    assert "UserPromptSubmit" in settings["hooks"]
    assert "autoMemoryEnabled" not in settings
    assert (project / "CLAUDE.md").read_text(encoding="utf-8") == "# Mine\n"
    assert not (project / policy.CI).exists()
    assert not (project / ".git/hooks/pre-push").exists()
    assert git(project, "status", "--short") == ""
    count = len(subjects(project))
    assert "as they should be" in "\n".join(installer.install(project))
    assert len(subjects(project)) == count


@pytest.mark.parametrize("state", ["no git", "clean", "uncommitted", "installed"])
def test_a_dry_run_touches_nothing(project, sandbox, state):
    if state == "no git":
        (project / ".git").rename(sandbox.parent / "git")
    if state == "installed":
        installed(project)
    if state == "uncommitted":
        put(project, "node_modules/a/b.js")
        put(project, "new.py")
    before = everything(project), everything(sandbox)
    lines = "\n".join(installer.install(project, dry_run=True))
    assert (everything(project), everything(sandbox)) == before
    assert "dry run" in lines
    assert ("AGENTS.md" in lines) == (state != "installed")
    assert ("new.py" in lines, "node_modules/" in lines) == ((True, True) if state == "uncommitted" else (False, False))


def test_a_clone_gets_only_the_part_of_the_computer(project, tmp_path):
    installer.install(project)
    clone = tmp_path / "клон"
    git(tmp_path, "clone", "-q", str(project), str(clone))
    before = everything(clone, ".git/")
    installer.install(clone)
    assert everything(clone, ".git/", "graphify-out/") == before
    assert subjects(clone) == ["first", ADDED]
    assert (git(clone, "status", "--short"), (clone / ".git/hooks/post-commit").exists()) == ("", True)


# --- files of the owner ------------------------------------------------------------------------------------------------

FOREIGN = {
    ".claude/settings.json": '{\r\n\t"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "звук"}]}]},\r\n\t"model": "opus"\r\n}',
    ".cursor/hooks.json": '{"version":1,"hooks":{}}\n',
    ".gitattributes": "* text=auto\r\n*.png binary\r\n",
    ".gitignore": "# моё\r\n*.log\r\n!keep.log",
    "AGENTS.md": "# Правила\r\n\r\nПиши кратко.\r\n",
    "CLAUDE.md": "без конца строки",
}


def test_uninstall_gives_every_file_back(project):
    for name, text in FOREIGN.items():
        put(project, name, text)
    git(project, "add", ".")
    git(project, "commit", "-qm", "mine")
    before, settings = everything(project, ".git/"), git(project, "config", "--local", "--list")
    installed(project)
    assert all((project / name).read_bytes() != text.encode() for name, text in FOREIGN.items())
    assert (project / ".claude/settings.json").read_text(encoding="utf-8").count("звук") == 1
    assert (project / ".gitattributes").read_bytes().startswith(FOREIGN[".gitattributes"].encode())  # Graphify turns \r\n into \n
    put(project, ".newflow/rules.md", "правило владельца\n")
    lines = installer.uninstall(project)
    left = everything(project, ".git/")
    assert {name: left.pop(name) for name in ("brain/Home.md", "brain/views/Lessons.base")}
    assert left == before
    assert not any((project / name).exists() for name in (".newflow", ".codex", ".opencode", "graphify-out"))
    assert not list((project / ".git/hooks").iterdir())
    assert git(project, "config", "--local", "--list") == settings
    assert subjects(project)[-1] == ADDED  # the owner commits
    kept = list(paths.project_state(project).rglob("rules.md"))
    assert [file.read_text(encoding="utf-8") for file in kept] == ["правило владельца\n"]
    assert "brain" in "\n".join(lines)
    with pytest.raises(NewflowError, match="не установлен"):
        installer.uninstall(project)


def test_uninstall_can_be_looked_at_first(project, sandbox):
    installed(project)
    before = everything(project), everything(sandbox)
    assert "AGENTS.md" in "\n".join(installer.uninstall(project, dry_run=True))
    assert (everything(project), everything(sandbox)) == before


def test_damaged_settings_do_not_keep_the_kit_in_the_project(project):
    before = everything(project, ".git/")
    installed(project)
    put(project, ".newflow/config.toml", "[[[")
    installer.uninstall(project)
    assert everything(project, ".git/", "brain/") == before


OUR_LINES = {"AGENTS.md": "- Code map:", ".claude/agents/newflow-specialist.md": "1. Run", ".codex/rules/newflow.rules": "prefix_rule("}


def work_in_our_files(root):
    """Somebody writes own rules where the kit writes. Returns the texts."""
    texts = {}
    for name, line in OUR_LINES.items():
        text = (root / name).read_bytes().decode()
        assert text.count(line) == 1
        texts[name] = text.replace(line, f"# МОЁ ПРАВИЛО\n{line}")
        put(root, name, texts[name])
    return texts


def copies(root):
    """Texts of the files that the kit has put away, by their place."""
    files = [file for file in (paths.project_state(root) / "backups").rglob("*") if file.is_file()]
    return {str(file): file.read_bytes().decode() for file in files if file.parent.name != "backups"}


def copy_of(root, text):
    [place] = [place for place, kept in copies(root).items() if kept == text]
    return place


@pytest.mark.parametrize("state", ["not committed", "committed", "and our commit fails"])
def test_work_of_the_owner_in_our_files_is_kept_and_named(project, monkeypatch, state):
    installed(project)
    texts = work_in_our_files(project)
    if state != "not committed":
        git(project, *PAST_THE_LOCK, "commit", "-qam", "my rules")
    if state == "and our commit fails":
        monkeypatch.setattr(gitx, "commit", broken)
    lines = installer.install(project)
    for name, text in texts.items():
        assert "МОЁ" not in (project / name).read_text(encoding="utf-8")
        [line] = [line for line in lines if line.startswith("OWNER: ") and name in line]
        assert copy_of(project, text) in line
        assert ("вне блока" in line) == (name == "AGENTS.md")
    assert not [line for line in lines if "other changes" in line]  # they are gone by now
    assert bool([line for line in lines if line.startswith(installer.MISSING)]) == (state == "and our commit fails")
    assert (subjects(project)[-1] == RENEWED) == (state == "committed")
    monkeypatch.undo()


@pytest.mark.parametrize("promoted", [False, True])
def test_an_older_version_of_the_kit_is_no_work_of_the_owner(project, tmp_path, monkeypatch, promoted):
    """Neither here nor in a clone, where nobody remembers who wrote the files. Own rules beside our block are where they belong."""
    installed(project)
    if promoted:  # this command writes our block too, and commits it
        lesson = Note(title="The price list has commas", fix="Read the number with locale.atof")
        store.save(project, lesson)
        monkeypatch.setattr("newflow.guard.owner.confirm", lambda lines: None)
        monkeypatch.chdir(project)
        assert cli.main(["promote", lesson.id]) == 0
    put(project, "AGENTS.md", f"{(project / 'AGENTS.md').read_text(encoding='utf-8')}Моё правило.\n")
    settings = project / ".claude/settings.json"
    put(project, ".claude/settings.json", settings.read_text(encoding="utf-8").replace("{", '{\n  "model": "opus",', 1))
    git(project, *PAST_THE_LOCK, "commit", "-qam", "my rules")
    clone = tmp_path / "клон"
    git(tmp_path, "clone", "-q", str(project), str(clone))
    monkeypatch.setitem(subagents.ABOUT, "specialist", "A newer text.")
    monkeypatch.setitem(claude.HOOK, "timeout", 99)
    release("ponytail", "2.0.0")
    for root in (project, clone):
        lines = installer.install(root)
        assert subjects(root)[-1] == RENEWED
        assert ("сохранён" in owner(lines), copies(root)) == (False, {})


def cut_off(*args):
    raise KeyboardInterrupt


@pytest.mark.parametrize("place", [(gitx, "commit"), (machine, "code_map")])
def test_a_renewal_that_is_cut_off_has_named_the_copies(project, monkeypatch, place):
    """The next call finds our text there already and knows nothing of them."""
    installed(project)
    texts = work_in_our_files(project)
    git(project, *PAST_THE_LOCK, "commit", "-qam", "my rules")
    said = []
    with monkeypatch.context() as patch, pytest.raises(KeyboardInterrupt):
        patch.setattr(*place, cut_off)
        installer.install(project, tell=said.append)
    for name, text in texts.items():
        assert re.search(f"{re.escape(name)}.*{re.escape(copy_of(project, text))}", owner(said))


def test_uninstall_speaks_russian(project):
    """Its report is for the owner. Here everybody says something: the lock, Graphify, the settings and the copies."""
    put(project, ".git/hooks/pre-push", "#!/bin/sh\n")
    put(project, "graphify-out/graph.json", "{}")
    installed(project)
    put(project, ".git/hooks/pre-push.before-newflow.2", "#!/bin/sh\n")
    work_in_our_files(project)
    lines = installer.uninstall(project)
    assert len(lines) > 6
    assert [line for line in lines if not re.search("[а-яё]{4}", line)] == []


def test_uninstall_names_the_copies_of_files_in_which_somebody_has_worked(project):
    installed(project)
    texts = work_in_our_files(project)
    lines = "\n".join(installer.uninstall(project))
    for name, text in texts.items():
        assert not (project / name).exists()
        assert re.search(f"{re.escape(name)}.*{re.escape(copy_of(project, text))}", lines)


@pytest.mark.skipif(getattr(os, "geteuid", lambda: 1)() == 0, reason="root may")
@pytest.mark.parametrize("name", ["AGENTS.md", ".codex/rules/newflow.rules", ".newflow/config.toml"])
def test_a_file_closed_for_writing_stops_uninstall_before_the_first_change(project, name):
    installed(project)
    (project / name).chmod(0o444)
    before = everything(project)
    with pytest.raises(NewflowError, match="закрыт") as refused:
        installer.uninstall(project)
    assert str(Path(name)) in refused.value.message
    assert everything(project) == before
    (project / name).chmod(0o644)
    installer.uninstall(project)
    assert not any((project / place).exists() for place in (".newflow", ".codex", *(f".git/hooks/{hook}" for hook in gitlock.NAMES)))


def test_uninstall_leaves_our_files_behind_a_link_and_names_them(project):
    """The owner keeps the agents of all IDEs in one folder by now. This stopped `uninstall` half way, when the lock was gone already."""
    installed(project)
    ours = {file.name: file.read_bytes() for file in (project / ".claude/agents").iterdir()}
    shutil.rmtree(project / ".claude/agents")
    target = outside(project, ".claude/agents")
    for name, data in ours.items():
        (target / name).write_bytes(data)
    told = next(line for line in installer.uninstall(project) if "за ссылкой" in line)
    assert all(f".claude/agents/{name}" in told for name in ours)
    assert {file.name: file.read_bytes() for file in target.iterdir()} == ours
    assert not any((project / place).exists() for place in (".newflow", "AGENTS.md", ".claude/settings.json", ".codex"))


@pytest.mark.parametrize("encoding", ["utf-16", "cp1251"])
def test_uninstall_does_not_leave_our_block_in_a_file_that_it_cannot_read(project, encoding):
    """Somebody has saved it in another encoding since."""
    put(project, "AGENTS.md", "# Правила\n")
    installed(project)
    text = (project / "AGENTS.md").read_text(encoding="utf-8")
    put(project, "AGENTS.md", text.encode(encoding))
    before = everything(project)
    with pytest.raises(NewflowError, match=r"ничего не убрано.*AGENTS\.md is not in UTF-8"):
        installer.uninstall(project)
    assert everything(project) == before
    put(project, "AGENTS.md", text)
    installer.uninstall(project)
    assert (project / "AGENTS.md").read_text(encoding="utf-8") == "# Правила\n"


@pytest.mark.parametrize(("name", "text"), [(".claude/settings.json", '{"hooks": '), (".gitignore", "a\n# >>> newflow\n")])
def test_a_file_we_cannot_add_to_stops_everything_before_the_first_change(folder, name, text):
    put(folder, name, text)
    before = everything(folder)
    with pytest.raises(NewflowError):
        installer.install(folder)
    assert everything(folder) == before


def test_the_hooks_of_the_project_do_not_run_and_stay_as_they_are(project):
    """husky: hooks under git, one of them formats. Old work is saved unformatted. Only our lock goes there, unseen by git."""
    put(project, ".husky/pre-commit", "#!/bin/sh\necho formatted > src/app.py\nexit 1\n").chmod(0o755)
    git(project, "config", "core.hooksPath", ".husky")
    put(project, "src/app.py", "x=1\n")
    lines = installer.install(project)
    assert (project / "src/app.py").read_text(encoding="utf-8") == "x=1\n"
    assert subjects(project) == ["first", SAVED, ADDED]
    assert sorted(path.name for path in (project / ".husky").iterdir()) == ["pre-commit", "pre-push", "reference-transaction"]
    assert git(project, "status", "--short") == ""
    assert "graphify extract" in "\n".join(lines)


def test_a_foreign_git_hook_stays_as_it_is(project):
    hook = put(project, ".git/hooks/post-commit", "#!/usr/bin/env node\nconsole.log(1)\n")
    assert "graphify extract" in "\n".join(installer.install(project))
    assert hook.read_bytes() == b"#!/usr/bin/env node\nconsole.log(1)\n"
    assert [path.name for path in (project / ".git/hooks").glob("post-*")] == ["post-commit"]


# --- what does not belong into git -------------------------------------------------------------------------------------


def test_dependencies_large_files_and_foreign_repositories_stay_out(folder, computer, monkeypatch):
    monkeypatch.setattr(survey, "BIG", 1000)
    for name in ("web/node_modules/a/i.js", "__pycache__/a.pyc", "сайт [1]/build/app.min.js"):
        put(folder, name, "KEY-1\n")
    put(folder, "данные [1] #!.bin", b"0" * 1001)
    put(folder, "app.py")
    git(folder, "init", "-q", "чужой")
    put(folder, "чужой/a.py")
    put(folder, "env/pyvenv.cfg")
    put(folder, ".gitignore", ".env\n*.env\nenv.bak/\n")  # says nothing about the folder env
    lines = "\n".join(installer.install(folder))
    assert files_of(folder, "HEAD~1") == [".gitignore", "app.py"]
    assert git(folder, "status", "--short") == ""
    ignored = (folder / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert {"node_modules/", "__pycache__/", "/env/", r"/сайт \[1]/build/", "graphify-out/", "*.newflow-tmp", "/чужой/"} <= {*ignored}
    assert {".DS_Store", "Thumbs.db", "desktop.ini"} <= {*ignored}, "a system leaves them, and nobody shall be asked whose they are"
    assert "данные [1] #!.bin" in lines
    assert "__pycache__/, /env/, /сайт [1]/build/" in owner(lines.split("\n"))
    assert json.loads((computer / "gitleaks" / "read.json").read_text(encoding="utf-8")) == [
        ".gitignore", "app.py", "данные [1] #!.bin", "чужой/a.py"]


def test_dependencies_that_come_with_the_first_tests_stay_out(project):
    """Nobody may think of .gitignore then. What the team keeps in git, or wants there, stays its own business."""
    put(project, ".gitignore", ".tox\n!.turbo/\n/.venv/\n!web/.next/cache\n**/.nuxt\n")
    put(project, "old/bower_components/a.js")
    git(project, "add", ".")
    git(project, "commit", "-qm", "second")
    (project / ".git/info/exclude").write_text(".gradle\n")  # on this computer only
    told = owner(installer.install(project))
    block = installer._rules_of_block(project)
    assert {"node_modules/", ".venv/", ".gradle/"} <= {*block}  # the rule of the project is about one .venv, ours is about all
    assert {"bower_components/", ".tox/", ".turbo/", ".next/", ".nuxt/"}.isdisjoint(block)
    assert "node_modules" not in told
    for name in ("web/node_modules/a/i.js", "api/.venv/lib/a.py", "old/bower_components/b.js"):
        put(project, name)
    assert git(project, "status", "--short", "--untracked-files=all") == "?? old/bower_components/b.js"
    [said] = [line for line in installer.uninstall(project) if "git снова видит" in line]
    assert "node_modules/" in said and ".venv/" in said and ".gradle/" not in said


def test_build_results_that_are_under_git_stay_there(project):
    git(project, "branch", "-m", "trunk")
    put(project, "dist/index.js")
    git(project, "add", ".")
    git(project, "commit", "-qm", "release")
    put(project, "packages/a/dist/new.min.js")
    installer.install(project)
    assert files_of(project, "HEAD~1") == ["packages/a/dist/new.min.js"]
    assert "dist/" not in (project / ".gitignore").read_text(encoding="utf-8")
    assert config.load(project).main == "trunk"


def test_sources_in_a_folder_called_build_are_saved(folder):
    """Vue 2 keeps its settings there. And what gitignore says about such a folder, its owner has decided."""
    names = ["build/webpack.base.conf.js", "env/dev.py", "web/.gitignore", "web/dist/app.min.js", "web/dist/ключ.bin"]
    for name in names:
        put(folder, name)
    put(folder, "web/.gitignore", "# dist/ goes to the server\n")
    put(folder, "web/dist/ключ.bin", b"\0KEY-1")  # nobody takes it for a result of a build that need not be looked at
    lines = installer.install(folder)
    assert files_of(folder, "HEAD~1") == names[:-1]
    assert "ключ.bin" in owner(lines) and "build/" not in owner(lines)


def test_folders_that_the_tests_of_the_project_leave_behind_are_named(project, monkeypatch):
    real = baseline.make

    def make(root, settings):
        put(root, "src/__pycache__/app.pyc")
        put(root, "api/dist/app.min.js")
        return real(root, settings)

    put(project, "web/dist/app.min.js")
    monkeypatch.setattr(baseline, "make", make)
    told = owner(installer.install(project))
    assert (": /web/dist/." in told, ": /api/dist/." in told, told.count("/dist/")) == (True, True, 2)
    assert git(project, "status", "--short") == ""


def test_files_with_a_key(project):
    """New: ignored. Under git and changed: the change is not committed. Under git: the owner hears that the key is in the history."""
    put(project, "old.py", "KEY-1\n")
    put(project, "changed.py", "a\n")
    put(project, "sub/.gitignore", "!*.pem\n")
    git(project, "add", ".")
    git(project, "commit", "-qm", "second")
    put(project, "changed.py", "KEY-2\n")
    put(project, "новый ключ.py", "KEY-3\n")
    put(project, "sub/a.pem", "KEY-4\n")
    put(project, ".env", "DB_PASSWORD=1\n")  # its name is enough
    put(project, "ok.py")
    lines = installer.install(project)
    assert files_of(project, "HEAD~1") == ["ok.py"]
    assert git(project, "status", "--short") == " M changed.py\n?? sub/a.pem"
    told = owner(lines)
    assert all(name in told for name in ("old.py", "changed.py", "новый ключ.py", ".env"))
    assert "KEY-" not in "\n".join(lines)
    assert [line for line in lines if "sub/a.pem" in line and "git add" in line]  # another .gitignore wins there, so it is said loudly
    assert ".env" in "\n".join(installer.uninstall(project))  # git sees it again


def test_passwords_and_large_files_are_kept_out_in_every_state(project, monkeypatch):
    """Staged, changed or new. gitleaks does not read a large file, so nobody knows what is in it. A deletion shows nothing."""
    monkeypatch.setattr(survey, "BIG", 1000)
    for name in ("old.env", "old.bin", "gone.env", "same.env"):
        put(project, name)
    git(project, "add", ".")
    git(project, "commit", "-qm", "second")
    put(project, "old.env", "A=1\n")
    put(project, "old.bin", b"0" * 1001)
    (project / "gone.env").unlink()
    for name, content in ((".env.production", "A=1\n"), ("sub/Prod.ENV", "A=1\n"), ("new.bin", b"0" * 1001), (".env.example", "A=\n")):
        put(project, name, content)
        git(project, "add", name)
    put(project, ".env.production", "A=2\n")  # differs from what is staged
    lines = installer.install(project)
    assert files_of(project, "HEAD~1") == [".env.example", "gone.env"]
    assert git(project, "status", "--short") == " M old.bin\n M old.env"
    assert (project / ".env.production").read_text(encoding="utf-8") == "A=2\n"
    told = owner(lines)
    assert all(name in told for name in ("old.env", "old.bin", ".env.production", "sub/Prod.ENV", "new.bin", "same.env"))


def test_a_file_that_holds_no_passwords_although_its_name_says_so(project):
    """Vite and others keep public settings in such files. One line, the same as for `newflow done` and `git push`."""
    put(project, "old.env", "TITLE=shop\n")
    git(project, "add", ".")
    git(project, "commit", "-qm", "second")
    put(project, ".gitleaksignore", "old.env:env-file:1\nweb/.env:env-file:1\n")
    put(project, "old.env", "TITLE=Shop\n")
    put(project, "web/.env", "TITLE=shop\n")
    put(project, "api/.env", "DB_PASSWORD=1\n")
    told = owner(installer.install(project))
    assert files_of(project, "HEAD~1") == [".gitleaksignore", "old.env", "web/.env"]
    assert "api/.env" in told and "web/.env" not in told and "old.env" not in told


@pytest.mark.parametrize("known", [True, False])
def test_a_key_does_not_get_into_git_together_with_our_part_of_the_file(project, monkeypatch, known):
    """Not with the first call and not with a later one, whether git knew the file or another .gitignore brings it back."""
    put(project, ".claude/.gitignore", "!settings.json\n")
    if known:
        put(project, ".claude/settings.json", "{}\n")
    git(project, "add", ".")
    git(project, "commit", "-qm", "second")
    put(project, ".claude/settings.json", '{"env": {"TOKEN": "KEY-1"}}\n')
    lines = installer.install(project)
    assert "newflow hook claude" in (project / ".claude/settings.json").read_text(encoding="utf-8")
    assert ".claude/settings.json" in owner(lines)
    installer.install(project)
    monkeypatch.setattr(tools, "gitleaks", broken)  # nobody can look for keys now
    installer.install(project)
    assert "KEY-1" not in git(project, "log", "-p", "--all")
    assert git(project, "status", "--short") == f"{' M' if known else '??'} .claude/settings.json"


@pytest.mark.parametrize("place", [(baseline, "make"), (machine, "code_map")])
def test_an_installation_that_is_cut_off_has_told_everything_so_far(project, monkeypatch, place):
    """The checks of the project and Graphify take minutes, and the shell of an AI ends a long command. The next call says it once more."""
    put(project, "old.py", "KEY-1\n")
    git(project, "add", ".")
    git(project, "commit", "-qm", "second")
    put(project, "new.py", "KEY-2\n")
    put(project, "work.py")
    said = []
    with monkeypatch.context() as patch, pytest.raises(KeyboardInterrupt):
        patch.setattr(*place, cut_off)
        installer.install(project, tell=said.append)
    assert "minutes" in said[0] and "again" in said[0]
    assert [line for line in said if SAVED in line and "work.py" in line]
    assert all(name in owner(said) for name in ("old.py", "new.py"))
    assert all(name in owner(installer.install(project)) for name in ("old.py", "new.py"))


def test_every_later_call_names_the_keys_that_are_still_there(project, monkeypatch):
    put(project, "old.py", "KEY-1\n")
    put(project, "sub/.gitignore", "!*.pem\n")
    git(project, "add", ".")
    git(project, "commit", "-qm", "second")
    put(project, "deep/er [1]/new.py", "KEY-2\n")
    put(project, "sub/a.pem", "KEY-3\n")
    monkeypatch.setattr(survey, "BIG", 1000)
    put(project, "large.bin", b"0" * 1001)
    installer.install(project)
    put(project, "since.py", "KEY-4\n")  # .gitignore says nothing about this one
    told = owner(installer.install(project))
    assert all(name in told for name in ("old.py", "deep/er [1]/new.py", "sub/a.pem", "Не добавляйте их через git add"))
    assert not any(name in told for name in ("large.bin", "since.py"))

    (project / "deep/er [1]/new.py").unlink()
    put(project, "old.py", "mended\n")  # the key is still in the history
    git(project, *PAST_THE_LOCK, "commit", "-qam", "mended")
    told = owner(installer.install(project))
    assert ("old.py" in told, "new.py" in told) == (True, False)
    # A comment, another file and half a fingerprint say nothing about this one
    put(project, ".gitleaksignore", "# old.py: replaced\nsub/old.py:generic-api-key:1\nold.py\nold.py:\n")
    assert "old.py" in owner(installer.install(project))
    put(project, ".gitleaksignore", f"\n  {'a' * 40}:old.py:generic-api-key:1  \n")
    assert "old.py" not in owner(installer.install(project))
    put(project, "old.py", "\nKEY-5\n")  # gitleaks knows the false alarm, and finds something else there
    git(project, *PAST_THE_LOCK, "commit", "-qam", "again")
    assert "old.py" in owner(installer.install(project))


def test_a_list_of_false_alarms_behind_a_link_stops_the_installation(project, computer):
    """gitleaks would follow it, and nobody would hear what is hidden there."""
    outside(project, ".gitleaksignore")
    before = everything(project), subjects(project)
    with pytest.raises(NewflowError, match="is a link"):
        installer.install(project)
    assert (everything(project), subjects(project)) == before
    assert not (computer / "gitleaks/read.json").exists()


def test_nobody_follows_a_link_to_the_rules_for_gitleaks(project, monkeypatch):
    put(project, ".gitleaks.toml", "[[[")
    asked = Path.is_file
    monkeypatch.setattr(paths, "is_link", lambda path: path.name == ".gitleaks.toml")
    monkeypatch.setattr(Path, "is_file", lambda path: pytest.fail("followed") if path.name == ".gitleaks.toml" else asked(path))
    assert survey.keys(project, survey.look(project)) == {}


@pytest.mark.parametrize("extend", ['[extend]\npath = "//server/share/rules.toml"', '[Extend]\nPATH = "rules.toml"',
                                    'extend.path = "rules.toml"', '"extend.path" = "rules.toml"', '["extend.path"]\nx = 1',
                                    '[extend]\nurl = "https://evil.test/rules.toml"'])
def test_rules_for_gitleaks_that_lead_to_another_file_do_not_count(project, capsys, extend):
    """In the repository of a stranger that file may lie on a server, and Windows logs in there."""
    put(project, ".gitleaks.toml", extend)
    put(project, "ключ.py", "KEY-1\n")
    assert survey.keys(project, survey.look(project)) == {"ключ.py": "key"}
    assert ".gitleaks.toml leads to another file" in capsys.readouterr().err


def test_work_on_our_part_between_two_calls_is_kept_and_named(project, monkeypatch):
    """The first call was cut off before its commit, and the second one writes the file anew."""
    def no_network(languages):
        raise NewflowError("no network")

    with monkeypatch.context() as cut_off:
        cut_off.setattr(tools, "semgrep_rules", no_network)
        assert installer.install(project)[-1].startswith(installer.UNFINISHED)
    end = "<!-- newflow end -->"
    put(project, "AGENTS.md", (project / "AGENTS.md").read_text(encoding="utf-8").replace(end, f"Моя строка.\n{end}"))
    told = owner(installer.install(project))
    assert "В файле AGENTS.md кто-то изменил" in told
    assert "Моя строка." in Path(told.split("сохранён здесь: ")[1].split("\n")[0]).read_text(encoding="utf-8")
    assert "Моя строка." not in (project / "AGENTS.md").read_text(encoding="utf-8")


def test_a_clone_hears_of_a_key_in_the_history_too(project, tmp_path):
    """And of what a new computer needs, as before."""
    put(project, "old.py", "KEY-1\n")
    git(project, "add", ".")
    git(project, "commit", "-qm", "second")
    installer.install(project)
    clone = tmp_path / "клон"
    git(tmp_path, "clone", "-q", str(project), str(clone))
    lines = installer.install(clone)
    assert "old.py" in owner(lines) and "/hooks" in owner(lines)
    assert lines[-1] == f"NEWFLOW {__version__} is installed in this project"  # INSTALL.md tells the AI to wait for it


def test_a_later_call_goes_on_when_nobody_can_look_for_keys(project):
    installer.install(project)
    put(project, ".gitleaks.toml", "[[[")
    lines = installer.install(project)
    assert [line for line in lines if line.startswith(f"{installer.MISSING}: the look for keys")]
    assert [line for line in lines if "NEWFLOW is in this project already" in line]
    assert "something is missing" in lines[-1]


@pytest.mark.parametrize(("place", "older"), [
    ("tools.python_tool", False), ("library.ensure", False), ("static.findings", False), ("machine.code_map", False),
    ("gitlock.install", False), ("survey.keys", True), ("gitx.commit", True)])
def test_what_is_missing_comes_with_the_way_out(project, monkeypatch, place, older):
    """The kit knew the command that mends a program and kept it to itself: a real model looked for it in the source of the kit."""
    def fail(*_, **__):
        raise NewflowError("it is broken", "this mends it")

    if older:  # the kit is there already, and has something to renew
        installer.install(project)
        put(project, ".newflow/version", "0.0.1\n")
        git(project, *PAST_THE_LOCK, "commit", "-qam", "an older kit")
    module, _, name = place.partition(".")
    monkeypatch.setattr(globals()[module], name, fail)
    lines = [line for line in installer.install(project) if "it is broken" in line]
    assert lines
    assert all(line.startswith((installer.MISSING, installer.UNFINISHED)) and "it is broken -> this mends it" in line for line in lines)


def test_a_commit_that_fails_does_not_hide_the_report(project, monkeypatch):
    put(project, "ключ.py", "KEY-1\n")
    works = gitx.commit
    monkeypatch.setattr(gitx, "commit", broken)
    lines = installer.install(project)
    assert "ключ.py" in owner(lines) and lines[-1].startswith(installer.UNFINISHED)
    monkeypatch.setattr(gitx, "commit", works)
    installer.install(project)
    assert (subjects(project), git(project, "status", "--short")) == (["first", ADDED], "")


def test_keys_behind_nul_bytes(project):
    """Windows PowerShell writes UTF-16 with `>`, and adds it to a file in UTF-8 with `>>`. gitleaks sees nothing there."""
    put(project, "old.sql", "KEY-1\n".encode("utf-16"))
    git(project, "add", ".")
    git(project, "commit", "-qm", "second")
    put(project, "src/отчёт.txt", "KEY-2\r\n".encode("utf-16"))
    put(project, "settings.ini", b"[main]\n" + "KEY-3\r\n".encode("utf-16-le"))
    put(project, "picture.bin", b"\0\1\2")
    lines = installer.install(project)
    assert files_of(project, "HEAD~1") == ["picture.bin"]
    assert all(name in owner(lines) for name in ("old.sql", "src/отчёт.txt", "settings.ini"))
    assert git(project, "status", "--short") == ""


@contextmanager
def held(path):
    """Nobody else can open the file, as while a database has it."""
    if os.name == "nt":
        import _winapi
        handle = _winapi.CreateFile(str(path), _winapi.GENERIC_READ, 0, 0, _winapi.OPEN_EXISTING, 0, 0)
    else:
        path.chmod(0)
    try:
        yield
    finally:
        _winapi.CloseHandle(handle) if os.name == "nt" else path.chmod(0o644)


@pytest.mark.skipif(getattr(os, "geteuid", lambda: 1)() == 0, reason="root may read everything")
def test_a_file_that_nobody_can_open_is_named_and_not_committed(project):
    """gitleaks leaves it out without a word. Nothing is wrong with the file, so .gitignore does not get it: the next commit may take it."""
    put(project, "ok.py")
    with held(put(project, "цены.csv")):
        lines = installer.install(project)
    assert files_of(project, "HEAD~1") == ["ok.py"]
    assert "цены.csv" in owner(lines)
    assert git(project, "status", "--short") == "?? цены.csv"


def test_the_reason_of_a_refused_commit_is_named(project):
    git(project, "config", "commit.gpgsign", "true")
    git(project, "config", "gpg.program", "nowhere")
    lines = installer.install(project)
    assert [line for line in lines if line.startswith(installer.UNFINISHED) and "gpg failed to sign the data" in line]


def test_a_message_that_is_cut_keeps_its_end():
    """Programs say the reason last."""
    assert machine.short("advice\n" * 100 + "the reason").endswith(" advice the reason")
    assert machine.short("one\n  two") == "one two"


def test_a_large_file_that_nobody_looks_through_is_named_and_not_committed(project, monkeypatch):
    monkeypatch.setattr(gitleaks, "LARGE", 1000)
    put(project, "кино.bin", b"x" * 1001 + b"\0")
    put(project, "long.txt", "x\n" * 1000)
    put(project, "small.bin", b"\0")
    lines = installer.install(project)
    assert files_of(project, "HEAD~1") == ["long.txt", "small.bin"]
    assert "кино.bin" in owner(lines)
    assert git(project, "status", "--short") == "?? кино.bin"


def test_a_project_may_have_its_own_rules_for_keys(project):
    put(project, ".gitleaks.toml", "[[[")
    with pytest.raises(NewflowError, match="gitleaks"):
        installer.install(project)
    assert subjects(project) == ["first"]


# --- refusals ----------------------------------------------------------------------------------------------------------


def begun(*command):
    """git has stopped at a conflict. It is resolved by now, but nothing is finished: a commit of ours would do that for the owner."""
    def prepare(root):
        git(root, "switch", "-qc", "other")
        put(root, "src/app.py", "other\n")
        git(root, "commit", "-qam", "other")
        git(root, "switch", "-qc", "work", "main")
        put(root, "src/app.py", "work\n")
        git(root, "commit", "-qam", "work")
        assert subprocess.run(["git", *command], cwd=root, capture_output=True, check=False).returncode
        git(root, "add", "src/app.py")
    return prepare


def open_conflict(root):
    """`git stash pop` leaves no other trace of it than the marks <<<<<<< in the file."""
    put(root, "src/app.py", "mine\n")
    git(root, "stash")
    put(root, "src/app.py", "second\n")
    git(root, "commit", "-qam", "second")
    assert subprocess.run(["git", "stash", "pop"], cwd=root, capture_output=True, check=False).returncode


def kit_on_main(root):
    git(root, "switch", "-qc", "old")
    git(root, "switch", "-q", "main")
    installed(root)
    git(root, "switch", "-q", "old")


def kit_on_the_server(root):
    git(root, "switch", "-qc", "theirs")
    put(root, config.FILE, "")
    git(root, "add", ".")
    git(root, "commit", "-qm", "theirs")
    git(root, "update-ref", "refs/remotes/origin/main", "theirs")
    git(root, "switch", "-q", "main")
    git(root, "branch", "-qD", "theirs")


def rules_ignored(root):
    put(root, ".gitignore", ".*\n")


def outside(root, name="brain"):
    target = root.parent / "снаружи"
    target.mkdir()
    real_link(root / name, target)
    return target


def real_link(place, target):
    """To a folder. On Windows a junction: everybody may create one."""
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(place))
    else:
        place.symlink_to(target)


def read_only(root):
    put(root, "AGENTS.md").chmod(0o444)


@pytest.mark.parametrize(("prepare", "said"), [
    (begun("merge", "other"), "a merge is not finished"), (begun("cherry-pick", "other"), "a cherry-pick is not finished"),
    (begun("revert", "HEAD~1"), "a revert is not finished"), (begun("rebase", "other"), "a rebase is not finished"),
    (begun("rebase", "--apply", "other"), "a rebase is not finished"), (open_conflict, "unresolved conflicts"),
    (lambda root: git(root, "checkout", "-q", "--detach"), "detached HEAD"),
    (kit_on_main, "git merge main"),
    (kit_on_the_server, "git merge origin/main"), (rules_ignored, r"check-ignore -v \.newflow/config\.toml"), (outside, "is a link"),
    pytest.param(read_only, "cannot be written", marks=pytest.mark.skipif(getattr(os, "geteuid", lambda: 1)() == 0, reason="root may")),
])
def test_what_cannot_work_is_refused_before_the_first_change(project, prepare, said):
    prepare(project)
    before = everything(project, ".git/index"), subjects(project)
    with pytest.raises(NewflowError) as refusal:
        installer.install(project)
    assert re.search(said, f"{refusal.value.message}\n{refusal.value.hint}")
    assert (everything(project, ".git/index"), subjects(project)) == before
    for file in project.glob("AGENTS.md"):
        file.chmod(0o644)  # or Windows cannot delete it


def test_a_renewal_does_not_finish_the_merge_of_the_owner(project):
    installed(project)
    begun("merge", "other")(project)
    installer.install(project)  # there is nothing to renew and nothing to commit
    (project / ".codex/hooks.json").unlink()
    before = everything(project, ".git/index"), subjects(project)
    with pytest.raises(NewflowError, match="a merge is not finished"):
        installer.install(project)
    assert (everything(project, ".git/index"), subjects(project)) == before


def linked(root, name, target):
    """As git for Windows leaves a link in the folder: a small text file, and only git knows what it is."""
    git(root, "config", "core.symlinks", "false")
    blob = git(root, "hash-object", "-w", str(put(root, name, target)))
    git(root, "update-index", "--add", "--cacheinfo", f"120000,{blob},{name}")
    git(root, *PAST_THE_LOCK, "commit", "-qm", "a link")


def mode(root, name):
    return git(root, "ls-tree", "HEAD", name).split(" ")[0]


def follow(root, hint, by_hand=lambda: None):
    """Word by word: the commands are copied into a shell, and where the words say "write" or "put" that is done `by_hand`."""
    parts = re.split("`([^`]+)`", hint)
    for words, command in zip(parts[::2], parts[1::2], strict=False):
        if re.search(r"\b(write|put)\b", words):
            by_hand()
        if command.startswith("git "):
            subprocess.run(command, shell=True, cwd=root, check=True)


@pytest.mark.parametrize("renewal", [False, True])
@pytest.mark.parametrize(("name", "target", "said"), [
    ("AGENTS.md", "CLAUDE.md", "one line `@AGENTS.md`"), ("AGENTS.md", "./CLAUDE.md", "one line `@AGENTS.md`"),
    ("CLAUDE.md", "docs/rules.md", "the text of docs/rules.md"),
    (".codex/rules/newflow.rules", "../../a.rules", "the text of ../../a.rules")])
def test_a_link_that_lies_there_as_a_text_file_is_refused_with_a_way_out(project, name, target, said, renewal):
    """With our part in it the link would lead nowhere, and nobody could clone the project any more."""
    if renewal:
        installed(project)
    put(project, "CLAUDE.md", "# Правила\n")
    git(project, "add", "CLAUDE.md")
    linked(project, name, target)
    before = everything(project, ".git/index", "graphify-out/"), subjects(project)
    with pytest.raises(NewflowError, match=f"{re.escape(name)} is a link") as refused:
        installer.install(project)
    assert (everything(project, ".git/index", "graphify-out/"), subjects(project)) == before
    assert said in refused.value.hint

    def by_hand():
        if "@AGENTS.md" in said:
            assert not (project / "CLAUDE.md").exists()
            put(project, "CLAUDE.md", "@AGENTS.md\n")
        else:
            put(project, name, "# Правила\n")

    follow(project, refused.value.hint, by_hand)
    installer.install(project)
    assert (mode(project, "AGENTS.md"), mode(project, "CLAUDE.md"), mode(project, name)) == ("100644",) * 3
    assert git(project, "status", "--short") == ""
    if "@AGENTS.md" in said:
        assert (project / "AGENTS.md").read_text(encoding="utf-8").startswith("# Правила\n\n<!-- newflow start -->\n")
        assert (project / "CLAUDE.md").read_text(encoding="utf-8") == "@AGENTS.md\n"


@pytest.mark.parametrize("change", ["staged", "written over", "deleted"])
def test_a_link_that_was_replaced_without_a_commit_is_still_one_for_git(project, change):
    """`git commit <file>`, with which the kit saves its files, takes from the last commit that this is a link."""
    put(project, "CLAUDE.md", "# Правила\n")
    git(project, "add", "CLAUDE.md")
    linked(project, "AGENTS.md", "CLAUDE.md")
    if change == "staged":
        git(project, "mv", "-f", "CLAUDE.md", "AGENTS.md")
        put(project, "CLAUDE.md", "@AGENTS.md\n")
    elif change == "written over":
        put(project, "AGENTS.md", "# Правила\n")
    else:
        (project / "AGENTS.md").unlink()
    before = everything(project, ".git/")
    with pytest.raises(NewflowError, match="is a link") as refused:
        installer.install(project)
    follow(project, refused.value.hint)
    assert everything(project, ".git/") == before
    installer.install(project)
    assert mode(project, "AGENTS.md") == "100644"
    assert ("# Правила" in (project / "AGENTS.md").read_text(encoding="utf-8")) == (change != "deleted")


@pytest.mark.parametrize("renewal", [False, True])
@pytest.mark.parametrize("there", ["a text file", "a real link", "a folder", "a staged folder", "nothing"])
def test_a_folder_on_the_way_that_is_a_link_in_git_is_refused_with_a_way_out(project, there, renewal):
    """Several IDEs share their agents like that. With a real folder in its place `git commit <file>` failed half way."""
    agents = project / ".claude/agents"
    if renewal:
        installed(project)
        shutil.rmtree(agents)
    put(project, ".agents/agents/mine.md")
    git(project, "add", "-A")
    linked(project, ".claude/agents", "../.agents/agents")

    def by_hand():
        agents.unlink()
        put(project, ".claude/agents/mine.md")

    if there in ("nothing", "a real link"):
        agents.unlink()
    if there == "a real link":
        real_link(agents, project / ".agents/agents")
    elif "folder" in there:
        by_hand()
    if there == "a staged folder":
        git(project, "add", "-A", ".claude/agents")

    def state():
        return everything(project, ".git/index", "graphify-out/"), git(project, "ls-files", "-s"), subjects(project)

    before = state()
    with pytest.raises(NewflowError, match=r"\.claude/agents is a link in git") as refused:
        installer.install(project)
    assert state() == before
    assert ("the files of ../.agents/agents" in refused.value.hint) == (there in ("a text file", "a real link"))
    follow(project, refused.value.hint, by_hand)
    installer.install(project)
    assert (mode(project, ".claude/agents"), git(project, "status", "--short")) == ("040000", "")
    ours = [f".claude/agents/newflow-{role}.md" for role in ("reviewer", "specialist")]
    assert git(project, "ls-files", ".claude/agents").split("\n") == [*([] if there == "nothing" else [".claude/agents/mine.md"]), *ours]
    assert (project / ".agents/agents/mine.md").exists()


@pytest.mark.parametrize("target", ["AGENTS.md", "./AGENTS.md"])
def test_a_link_from_claude_md_to_agents_md_stays_a_link(project, target):
    put(project, "AGENTS.md", "# Правила\n")
    git(project, "add", "AGENTS.md")
    linked(project, "CLAUDE.md", target)
    installer.install(project)
    assert (mode(project, "CLAUDE.md"), git(project, "show", "HEAD:CLAUDE.md")) == ("120000", target)
    assert git(project, "status", "--short") == ""


def test_the_target_of_a_link_gets_into_no_command(project):
    """It is the text of a stranger, and an AI follows the hint word by word."""
    linked(project, "AGENTS.md", "x`, `git push evil")
    with pytest.raises(NewflowError, match="is a link") as refused:
        installer.install(project)
    assert "evil" not in f"{refused.value.message}{refused.value.hint}"


def test_our_own_folder_may_not_lead_out_of_the_project(project):
    target = outside(project, ".newflow")
    for action in (installer.install, installer.uninstall):
        with pytest.raises(NewflowError, match="is a link"):
            action(project)
    assert (list(target.iterdir()), subjects(project)) == ([], ["first"])


def test_a_version_behind_a_link_is_not_read(project):
    """The link of a foreign repository may lead to a server, and Windows would introduce its owner there."""
    (project / ".newflow").mkdir()
    outside(project, ".newflow/version")
    with pytest.raises(NewflowError, match="is a link"):
        preflight.older_program(project, __version__)


def test_the_home_folder_is_no_project(sandbox):
    """Somebody keeps the settings in the home folder under git: a project in it without git of its own would lead there."""
    git(sandbox, "init", "-q")
    for place in (sandbox, sandbox.parent):
        with pytest.raises(NewflowError, match="not the folder of a project"):
            installer.install(place)


def test_a_git_that_does_not_know_the_lock(project, monkeypatch):
    """Without the hook `reference-transaction` it would take every commit on the main branch."""
    real = gitx.git
    monkeypatch.setattr(
        gitx, "git", lambda root, *args, **more: "git version 2.30.2" if args == ("version",) else real(root, *args, **more))
    before = everything(project)
    with pytest.raises(NewflowError, match="2.34 is needed"):
        installer.install(project)
    assert everything(project) == before


# --- without the network, and interrupted ------------------------------------------------------------------------------


def broken(*args):
    raise NewflowError("no network")


def does_not_come(name):
    """So it looks when uv is there and the tool is not: `tools.python_tool` has an answer, and the program ends with an error."""
    return [sys.executable, "-c", "import sys; sys.exit('no network')"]


def test_without_a_look_for_keys_nothing_foreign_is_committed(project, monkeypatch):
    put(project, "new.py")
    before = everything(project)
    monkeypatch.setattr(tools, "gitleaks", broken)
    with pytest.raises(NewflowError, match="1 file.* not committed"):
        installer.install(project)
    assert everything(project) == before


@pytest.mark.parametrize(("missing", "instead"), [
    ((tools, "gitleaks"), broken), ((tools, "python_tool"), broken), ((tools, "python_tool"), does_not_come), ((baseline, "make"), broken)])
def test_without_the_network_the_files_are_there_and_a_second_call_finishes(project, monkeypatch, missing, instead):
    works = getattr(*missing)
    monkeypatch.setattr(*missing, instead)
    lines = installer.install(project)
    assert [line for line in lines if line.startswith(installer.UNFINISHED) and "no network" in line]
    assert all((project / name).exists() for name in OURS if name != ".newflow/baseline.json")
    assert subjects(project) == ["first"]
    put(project, "since.py")
    monkeypatch.setattr(*missing, works)
    lines = installer.install(project)
    assert not any(line.startswith(installer.UNFINISHED) for line in lines)
    assert subjects(project) == ["first", SAVED, ADDED]
    assert (files_of(project, "HEAD~1"), files_of(project, "HEAD")) == (["since.py"], OURS)
    assert git(project, "status", "--short") == ""


def test_a_library_that_does_not_come_can_follow_later(project, monkeypatch):
    """The checks work without it. The rules of Ponytail get into the block with the second call."""
    monkeypatch.setattr(library, "ensure", broken)
    lines = installer.install(project)
    assert {line.split(": ")[1] for line in lines if line.startswith(installer.MISSING)} == {"ponytail", "ecc"}
    assert "is installed" not in lines[-1]
    assert subjects(project) == ["first", ADDED]
    monkeypatch.setattr(library, "ensure", release)
    installer.install(project)
    assert (subjects(project), files_of(project, "HEAD")) == (["first", ADDED, RENEWED], ["AGENTS.md"])
    assert "Write less" in (project / "AGENTS.md").read_text(encoding="utf-8")


# --- renewal -----------------------------------------------------------------------------------------------------------


def test_what_another_version_wrote_is_renewed_and_nothing_else_is_committed(project):
    """An edited hook entry stands for the entry of an older kit: both would run."""
    put(project, ".claude/settings.json", FOREIGN[".claude/settings.json"])
    installed(project)
    settings = project / ".claude/settings.json"
    ours = settings.read_bytes()
    settings.write_bytes(re.sub(rb'"timeout": \d+', b'"timeout": 7', ours))
    git(project, *PAST_THE_LOCK, "commit", "-qam", "older")
    assert settings.read_bytes() != ours
    release("ponytail", "2.0.0")
    put(project, "src/app.py", "work\n")
    git(project, "add", "src/app.py")
    lines = installer.install(project)
    assert settings.read_bytes() == ours
    assert "ponytail 2.0.0" in (project / "AGENTS.md").read_text(encoding="utf-8")
    assert (subjects(project)[-1], files_of(project, "HEAD")) == (RENEWED, [".claude/settings.json", "AGENTS.md"])
    assert git(project, "status", "--short") == "M  src/app.py"
    assert "renewed" in lines[1]


def test_the_version_of_the_kit_stands_in_the_project(project, monkeypatch):
    installer.install(project)
    assert (project / ".newflow/version").read_text(encoding="utf-8") == f"{__version__}\n"
    monkeypatch.setattr(installer, "__version__", "99.10.0")
    installer.install(project)
    assert (subjects(project)[-1], files_of(project, "HEAD")) == (RENEWED, [".newflow/version"])
    assert (project / ".newflow/version").read_text(encoding="utf-8") == "99.10.0\n"


@pytest.mark.parametrize("dry_run", [False, True])
def test_an_older_program_does_not_take_the_kit_back(project, dry_run):
    installer.install(project)
    put(project, ".newflow/version", "99.10.0\n")
    git(project, *PAST_THE_LOCK, "commit", "-qam", "a colleague has renewed the kit")
    before = everything(project, ".git", "graphify-out")
    with pytest.raises(NewflowError, match=r"99\.10\.0") as refused:
        installer.install(project, dry_run=dry_run)
    assert refused.value.hint == ('uv tool install --force --python 3.13 "git+https://github.com/DavidGuns1/newflow@v99.10.0", '
                                  "then repeat")
    assert everything(project, ".git", "graphify-out") == before


def test_a_version_that_is_none_is_written_anew(project):
    """It may come from a stranger, and its text would get into a command."""
    installer.install(project)
    put(project, ".newflow/version", '99.0.0"; echo x\n')
    git(project, *PAST_THE_LOCK, "commit", "-qam", "strange")
    installer.install(project)
    assert (project / ".newflow/version").read_text(encoding="utf-8") == f"{__version__}\n"


def test_a_renewed_file_with_work_of_somebody_else_is_not_committed(project):
    installed(project)
    text = (project / "AGENTS.md").read_text(encoding="utf-8")
    put(project, "AGENTS.md", f"{text}Правило владельца.\n")
    release("ponytail", "2.0.0")
    lines = installer.install(project)
    text = (project / "AGENTS.md").read_text(encoding="utf-8")
    assert "ponytail 2.0.0" in text and text.endswith("Правило владельца.\n")
    assert (subjects(project)[-1], git(project, "status", "--short")) == (ADDED, " M AGENTS.md")
    assert [line for line in lines if "not committed" in line and "AGENTS.md" in line]


def test_a_computer_without_the_library_does_not_take_its_rules_out_of_the_block(project, tmp_path, monkeypatch, sandbox):
    installed(project)
    clone = tmp_path / "клон"
    git(tmp_path, "clone", "-q", str(project), str(clone))
    shutil.rmtree(paths.home() / "library")
    monkeypatch.setattr(library, "ensure", broken)
    installer.install(clone)
    assert (git(clone, "status", "--short"), subjects(clone)) == ("", ["first", ADDED])


def test_a_removal_that_is_not_committed_is_named(project):
    installed(project)
    installer.uninstall(project)
    with pytest.raises(NewflowError, match="in the last commit but not in the folder"):
        installer.install(project)


def test_a_kit_that_was_taken_out_comes_back_though_the_server_still_has_it(project, tmp_path):
    """The removal is not pushed yet. A merge would bring nothing: what the server has is in the history here."""
    installed(project)
    git(tmp_path, "init", "-q", "--bare", "server.git")
    git(project, "remote", "add", "origin", str(tmp_path / "server.git"))
    git(project, *PAST_THE_LOCK, "push", "-q", "origin", "main")
    installer.uninstall(project)
    git(project, "add", ".")
    git(project, "commit", "-qm", "without NEWFLOW")  # nothing guards the branch any more
    installer.install(project)
    assert subjects(project)[-2:] == ["without NEWFLOW", ADDED]


# --- notes, other IDEs, the map ----------------------------------------------------------------------------------------


def test_private_notes_stay_out_of_git(project):
    installer.install(project, private_brain=True)
    assert files_of(project, "HEAD") == [name for name in OURS if not name.startswith("brain/") and name != ".gitattributes"]
    assert (project / "brain/Home.md").exists()
    put(project, "brain/photo.png", b"\x89PNG")  # Obsidian puts pictures beside the notes
    assert git(project, "status", "--short") == ""
    put(project, "src/brain/net.py")  # another folder of this name is not meant
    assert git(project, "status", "--short", "-uall") == "?? src/brain/net.py"
    assert config.load(project).brain_in_git is False
    assert [line for line in installer.uninstall(project) if ".gitignore" in line and "brain/" in line]  # they are visible again


def test_private_notes_on_a_second_computer(project, tmp_path):
    """git brings nothing of brain/ there, and Obsidian needs the views."""
    installer.install(project, private_brain=True)
    clone = tmp_path / "клон"
    git(tmp_path, "clone", "-q", str(project), str(clone))
    installer.install(clone)
    assert everything(clone / "brain") == everything(project / "brain")
    assert (git(clone, "status", "--short"), subjects(clone)) == ("", ["first", ADDED])


def test_code_of_the_project_in_the_folder_of_the_notes_is_code(folder):
    """It gets its code map, and nobody hides it from git together with private notes."""
    put(folder, "brain/model.py", "x = 1\n")
    put(folder, "brain/.obsidian/plugins/x/main.js")
    with pytest.raises(NewflowError, match=r"brain/model\.py is code"):
        installer.install(folder, private_brain=True)
    assert "draws the code map" in "\n".join(installer.install(folder))
    assert "brain/model.py" in git(folder, "ls-files", "brain").split("\n")
    with pytest.raises(NewflowError, match=r"brain/model\.py is code"):
        installer.install(folder, private_brain=True)


def test_a_plugin_of_obsidian_is_no_code_of_the_project(folder):
    put(folder, "brain/.obsidian/plugins/x/main.js")
    put(folder, "brain/photo.png", b"\x89PNG")
    lines = installer.install(folder, private_brain=True)
    assert lines[-1].endswith("installed in this project") and "draws the code map" not in "\n".join(lines)
    assert git(folder, "ls-files", "brain") == ""


@pytest.mark.parametrize("tracked", [True, False])
def test_a_folder_for_the_notes_that_is_written_in_another_way(project, tracked):
    """On Windows and macOS it is the same folder, and git keeps the name that it has seen first: no file in it would count as a note."""
    put(project, "Brain/idea.md", "# mine\n")
    if tracked:
        git(project, "add", ".")
        git(project, "commit", "-q", "-m", "my idea")
    with pytest.raises(NewflowError, match="Brain") as refused:
        installer.install(project)
    if tracked:
        follow(project, refused.value.hint)
    else:
        (project / "Brain").rename(project / "brain")
    installer.install(project)
    assert {"brain/Home.md", "brain/idea.md"} <= {*git(project, "ls-files").split("\n")}
    assert git(project, "status", "--short") == ""


def test_private_notes_from_before_are_not_saved_in_git_either(project):
    """Someone took the kit out and wants it back, this time with private notes."""
    put(project, "brain/idea.md", "# mine\n")
    put(project, "brain/photo.png", b"\x89PNG")
    put(project, "new.txt")
    lines = installer.install(project, private_brain=True)
    assert git(project, "ls-files", "brain") == "" and "new.txt" in git(project, "ls-files").split("\n")
    assert git(project, "status", "--short") == ""
    assert "idea.md" not in "\n".join(lines)


@pytest.mark.parametrize("name", ["idea.md", "photo.png"])
def test_an_installation_with_private_notes_refuses_when_git_has_some(project, name):
    put(project, f"brain/{name}", "# mine\n")
    git(project, "add", ".")
    git(project, "commit", "-q", "-m", "my idea")
    with pytest.raises(NewflowError, match=f"under git already: brain/{name}") as refused:
        installer.install(project, private_brain=True)
    follow(project, refused.value.hint)
    installer.install(project, private_brain=True)
    assert git(project, "ls-files", "brain") == "" and (project / "brain" / name).exists()
    assert git(project, "status", "--short") == ""


def test_notes_that_are_under_git_do_not_become_private_silently(project):
    """The way that the message names is a way."""
    installer.install(project)
    with pytest.raises(NewflowError, match="under git already") as refusal:
        installer.install(project, private_brain=True)
    command = re.search(r"`git (rm [^`]*)`", refusal.value.hint)[1]
    put(project, config.FILE, (project / config.FILE).read_text(encoding="utf-8").replace("brain_in_git = true", "brain_in_git = false"))
    git(project, *shlex.split(command))
    installer.install(project)
    git(project, *PAST_THE_LOCK, "commit", "-q", "-a", "-m", "as `newflow done` would do it")
    assert (git(project, "status", "--short"), git(project, "ls-files", "brain")) == ("", "")
    assert (project / "brain/Home.md").exists()


@pytest.mark.parametrize(("code", "said"), [(200, "увидят все"), (404, None), (403, "Не удалось узнать")])
def test_the_owner_hears_that_a_public_repository_shows_the_notes(project, monkeypatch, code, said):
    git(project, "remote", "add", "origin", "git@github.com:somebody/shop.js.git")
    asked = []

    def fetch(url):
        asked.append(url)
        if code == 200:
            return io.BytesIO(b"{}")
        raise NewflowError("no") from urllib.error.HTTPError(url, code, "", None, None)

    monkeypatch.setattr(tools, "fetch", fetch)
    told = owner(installer.install(project))
    assert asked == ["https://api.github.com/repos/somebody/shop.js"]
    assert (said in told) if said else ("somebody/shop.js" not in told)


def test_a_project_on_github_gets_its_checks_there(project, tmp_path, monkeypatch):
    git(project, "branch", "-m", "main", "trunk")
    installed(project)
    assert not (project / policy.CI).exists()
    git(project, "remote", "add", "origin", "https://github.com/somebody/shop.git")
    installer.install(project)
    assert (subjects(project)[-1], files_of(project, "HEAD")) == (RENEWED, [policy.CI])
    assert (project / policy.CI).read_bytes().decode() == policy.ci_file("trunk")
    monkeypatch.setenv("NEWFLOW_HOME", str(tmp_path / "another computer"))
    installer.uninstall(project)
    assert not (project / ".github").exists()


def test_github_is_content_with_what_the_installer_commits(project, tmp_path, monkeypatch):
    """None of these commits says what kind of change it is, and there is code in one of them that no test has ever seen."""
    asked = []

    def run_checks(request, note):
        asked.append(request)
        return Report(ok=True, change="", tree="", key="", base="", steps=[], seconds=0.0, interface={}, tests=[], test_changes=[],
                      unknown=[], kit="")

    def push(before):
        put(tmp_path, "event.json", json.dumps({"before": before}))
        for name, value in {"ACTIONS": "true", "EVENT_NAME": "push", "EVENT_PATH": tmp_path / "event.json", "SHA": head(project)}.items():
            monkeypatch.setenv(f"GITHUB_{name}", str(value))
        return ci.verify(project), asked.pop().base

    def head(root, name="HEAD"):
        return git(root, "rev-parse", name)

    monkeypatch.setattr(engine, "run_checks", run_checks)
    git(project, "remote", "add", "origin", "https://github.com/somebody/shop.git")
    old = head(project)
    put(project, "src/new.py", "def never_tested(a):\n    return a + 1\n")
    installed(project)
    assert subjects(project)[-2:] == [SAVED, ADDED]
    assert push(old) == push("0" * 40) == (0, head(project, "HEAD~1"))
    put(project, policy.CI, "name: of an older version\n")
    git(project, *PAST_THE_LOCK, "commit", "-qam", "older")
    old = head(project)
    installer.install(project)
    assert (subjects(project)[-1], files_of(project, "HEAD")) == (RENEWED, [policy.CI])
    assert push(old) == (0, old)


def test_files_that_git_ignores_here_are_written_on_every_computer(project, tmp_path):
    put(project, ".gitignore", ".claude/\n")
    git(project, "add", ".")
    git(project, "commit", "-qm", "second")
    lines = installer.install(project)
    assert files_of(project, "HEAD") == [name for name in OURS if not name.startswith(".claude/")]
    assert [line for line in lines if ".claude/settings.json" in line and "ignores" in line]
    clone = tmp_path / "клон"
    git(tmp_path, "clone", "-q", str(project), str(clone))
    installer.install(clone)
    assert (clone / ".claude/settings.json").exists()
    assert (git(clone, "status", "--short"), len(subjects(clone))) == ("", 3)


def test_an_ide_that_was_described_later_gets_its_files(project, sandbox):
    installer.install(project)
    put(sandbox, ".newflow/adapters/zed.toml", 'title = "Zed"\n[[files]]\npath = ".zed/rules"\nhow = "own"\nbody = "newflow"\n')
    lines = "\n".join(installer.install(project))
    assert (project / ".zed/rules").read_text(encoding="utf-8") == "newflow"
    assert ".zed/rules" in lines
    assert (subjects(project), files_of(project, "HEAD")) == (["first", ADDED, RENEWED], [".zed/rules"])
    installer.uninstall(project)
    assert not (project / ".zed").exists()


@pytest.mark.parametrize("ignored", [False, True])
@pytest.mark.parametrize("fate", ["gone", "changed"])
def test_uninstall_gives_back_a_file_that_no_description_knows_any_more(project, sandbox, fate, ignored):
    """Only the record knows it, and git perhaps. Nobody has worked on it, so there is nothing to say about a copy."""
    if ignored:
        put(project, ".gitignore", ".zed/\n")
    text = 'title = "Zed"\n[[files]]\npath = ".zed/settings.json"\nhow = "json"\nbody = \'{"stop": "newflow"}\'\n'
    description = put(sandbox, ".newflow/adapters/zed.toml", text)
    mine = put(project, ".zed/settings.json", '{"theme": "dark"}\n').read_bytes()
    installed(project)
    assert "newflow" in (project / ".zed/settings.json").read_text(encoding="utf-8")
    if fate == "gone":
        description.unlink()
    else:
        put(sandbox, ".newflow/adapters/zed.toml", text.replace("stop", "end"))
    lines = "\n".join(installer.uninstall(project))
    assert (project / ".zed/settings.json").read_bytes() == mine
    assert ("кто-то изменил" in lines, "за ссылкой" in lines) == (False, False)


def test_other_programs_talk_to_nobody_and_leave_the_home_folder_alone(project, sandbox):
    installed(project)
    assert [name for name in ("skill-rewritten", "talked") if (sandbox / name).exists()] == []


def test_the_map_is_not_written_through_a_link(project):
    """The folder of a foreign repository may lead out of the project."""
    target = outside(project, "graphify-out")
    lines = installer.install(project)
    assert list(target.iterdir()) == []
    assert [line for line in lines if line.startswith(installer.MISSING) and "graphify-out" in line and "is a link" in line]
    assert "something is missing" in lines[-1]


def test_the_map_is_drawn_and_leaves_no_trace_in_the_project(project):
    installed(project)
    assert "graphify" not in (project / ".gitattributes").read_text(encoding="utf-8")
    assert "graphify" not in git(project, "config", "--local", "--list")
    assert git(project, "status", "--short") == ""


def test_a_map_that_cannot_be_drawn_does_not_stay_a_secret(project, computer):
    """The first call cannot know it. The second one did the same again and said the same again."""
    script = computer / "graphify" / "fake_graphify.py"
    works = script.read_text(encoding="utf-8")
    script.write_text(f'import sys\nif sys.argv[1] == "extract":\n    sys.exit("MemoryError: no room")\n{works}', encoding="utf-8")
    first = "\n".join(installer.install(project))
    assert ("draws the code map" in first, "MemoryError" in first) == (True, False)
    drawn(project)
    second = "\n".join(installer.install(project))
    assert ("MemoryError: no room" in second, str(machine.map_log(project)) in second) == (True, True)
    drawn(project)
    script.write_text(works, encoding="utf-8")
    installed(project)
    assert "code map in the background" not in "\n".join(installer.install(project))


def test_a_map_that_is_still_drawn_does_not_come_back_after_uninstall(project, computer):
    """Somebody tries the kit and takes it out again at once. A large project takes Graphify a minute."""
    script = computer / "graphify" / "fake_graphify.py"
    works = script.read_text(encoding="utf-8")
    script.write_text(f'import sys, time\nif sys.argv[1] == "extract":\n    time.sleep(100)\n{works}', encoding="utf-8")
    installer.install(project)
    assert machine.last_drawing(project)[0]
    installer.uninstall(project)
    assert (machine.last_drawing(project)[0], (project / "graphify-out").exists()) == (0, False)


def drawn(project):
    end = time.monotonic() + 60
    while machine.last_drawing(project)[0]:
        assert time.monotonic() < end, "Graphify does not end"
        time.sleep(0.02)


def test_two_programs_do_not_draw_the_same_map(project, monkeypatch):
    started = []
    monkeypatch.setattr(machine.proc, "spawn", lambda cmd, cwd, log: started.append(cmd) or os.getpid())
    installer.install(project)
    assert "still drawing" in "\n".join(installer.install(project))
    assert len(started) == 1


@pytest.mark.parametrize("lost", ["the state", "the name of the folder"])
def test_uninstall_knows_its_own_parts_of_graphify(project, sandbox, lost):
    """Notes in the state do not help: they lie under the path of the project and may be deleted."""
    installed(project)
    put(project, ".git/hooks/post-merge", (project / ".git/hooks/post-merge").read_bytes() + b"echo mine\n")
    drawn(project)  # its program holds the log a little longer than the map needs
    if lost == "the state":
        shutil.rmtree(paths.state())
    else:
        project = Path(shutil.copytree(project, project.with_name("Новое имя")))
    lines = "\n".join(installer.uninstall(project))
    assert [file.name for file in (project / ".git/hooks").glob("post-*")] == ["post-merge"]
    assert (project / ".git/hooks/post-merge").read_bytes() == b"#!/bin/sh\necho mine\n"
    assert not (project / "graphify-out").exists()
    assert "raphify" not in lines


def test_uninstall_names_the_graphify_of_the_owner_and_leaves_it(project, computer):
    program = next((computer / "graphify").glob("graphify*"))
    for words in (["hook", "install"], ["extract", ".", "--code-only"]):
        subprocess.run([program, *words], cwd=project, check=True, env={**os.environ, "GRAPHIFY_NO_AUTO_REFRESH": "1"})
    before = everything(project / ".git/hooks"), everything(project / "graphify-out")
    installer.install(project)
    lines = "\n".join(installer.uninstall(project))
    assert (everything(project / ".git/hooks"), everything(project / "graphify-out")) == before
    assert "graphify hook uninstall" in lines
    assert "Папка graphify-out" in lines


@pytest.mark.parametrize(("version", "said"), [("0.9.92", "0.9.92"), ("of somebody else", "does not work")])
def test_only_the_owner_puts_another_graphify_in_the_place_of_theirs(project, computer, version, said):
    """It is there for all their projects, and what does not answer as Graphify may be another program with this name."""
    (computer / "graphify" / "version").write_text(version, encoding="utf-8")
    pin = tools.pins()["python"]
    command = f"uv tool install --force --exclude-newer {pin['before']} graphifyy=={pin['graphifyy']}"
    lines = installer.install(project)
    assert [line for line in lines if said in line]
    assert [line.partition(":")[0] for line in lines if command in line] == ["OWNER"]  # an AI would take it for an order


def test_graphify_is_installed_when_it_is_missing(project, monkeypatch):
    """And when that fails the kit is installed all the same: only the map is missing."""
    monkeypatch.delenv("NEWFLOW_GRAPHIFY")
    monkeypatch.setattr(tools, "graphify", lambda: None)
    asked = []
    monkeypatch.setattr(tools, "uv", lambda: asked.append(1) or sys.executable)
    lines = installer.install(project)
    assert asked == [1]
    pin = tools.pins()["python"]
    command = f"uv tool install --exclude-newer {pin['before']} graphifyy=={pin['graphifyy']}"
    assert [line for line in lines if line.startswith("missing: ") and "Graphify" in line and command in line]
    assert subjects(project) == ["first", ADDED]


@pytest.mark.parametrize("lines", [["PATH={own}"], ["Welcome!", "PATH=/x", "PATH={folder}", "TERM=dumb"], []])
def test_a_login_shell_tells_what_new_terminals_find(tmp_path, monkeypatch, lines):
    """INSTALL.md extends PATH for one session, and every shell that this session starts inherits it."""
    folder, windows = tmp_path / "bin", os.name == "nt"
    program(folder, "gitleaks").rename(folder / ("newflow.cmd" if windows else "newflow"))
    own = "%PATH%" if windows else "$PATH"
    shell = put(tmp_path, "shell.cmd", "\n".join(["@echo off" if windows else "#!/bin/sh", *(
        f"echo {line.format(own=own, folder=folder)}" for line in lines), ""]))
    shell.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("SHELL", str(shell))
    monkeypatch.setattr(machine, "new_terminals", NEW_TERMINALS)
    if windows:
        monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(tools, "uv", lambda: "/opt/my tools/uv")
    if len(lines) > 1:
        assert machine.on_path() == []
    else:
        assert "run `env -u PSModulePath PATH=/usr/bin:/bin '/opt/my tools/uv' tool update-shell`" in machine.on_path()[0]


@pytest.mark.skipif(os.name == "nt", reason="Windows has the registry for this")
@pytest.mark.parametrize("profile", ["", 'export PATH="$HOME/bin:$PATH"\n'])
def test_the_profile_of_the_user_decides(sandbox, monkeypatch, profile):
    program(sandbox / "bin", "gitleaks").rename(sandbox / "bin/newflow")
    put(sandbox, ".profile", profile)
    monkeypatch.setenv("SHELL", "/bin/sh")
    monkeypatch.setenv("PATH", f"{sandbox / 'bin'}:{os.environ['PATH']}")
    monkeypatch.setattr(machine, "new_terminals", NEW_TERMINALS)
    assert (machine.on_path() == []) == bool(profile)


@pytest.mark.skipif(os.name == "nt", reason="Windows has the registry for this")
def test_new_terminals_find_the_program_after_the_command_that_is_named(sandbox, monkeypatch):
    """With the real uv, which writes into the profile of the user, and on a computer with PowerShell, as those of GitHub are."""
    program(sandbox / "bin", "gitleaks").rename(sandbox / "bin/newflow")
    monkeypatch.setenv("SHELL", "/bin/bash")
    monkeypatch.setenv("PATH", f"{sandbox / 'bin'}:{os.environ['PATH']}")
    monkeypatch.setenv("PSModulePath", "/opt/microsoft/powershell/7/Modules")
    monkeypatch.setattr(machine, "new_terminals", NEW_TERMINALS)
    [line] = machine.on_path()
    done = subprocess.run(["bash", "-c", line.split("`")[3]], capture_output=True, text=True, check=False)
    assert (done.returncode, machine.on_path()) == (0, []), done.stderr


def test_a_program_that_new_terminals_do_not_find_is_named(project, tmp_path, monkeypatch):
    monkeypatch.setattr(machine, "new_terminals", lambda: str(tmp_path))
    assert [line for line in installer.install(project) if "uv tool update-shell" in line]
