"""Whose files the next commit would take along. Real git, and the facts as the hooks write them down."""

import os
import subprocess
import time
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest

from newflow import config, gitx, textio
from newflow.checks.report import Report, Step
from newflow.errors import NewflowError
from newflow.flow import Flow
from newflow.hooks import handlers
from newflow.ides import Event
from newflow.turn import done, finish, going, lock, pause, runs
from newflow.turn.done import Wishes
from newflow.turn.runs import Run, Status

TYPO = Wishes(change="fix", no_lesson="only a typo")
CODE = "def add(a, b):\n    return b + a\n"


def git(root: Path, *args: str) -> str:
    run = subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=root, capture_output=True, check=False)
    assert run.returncode == 0, run.stderr.decode()
    return run.stdout.decode().strip()


def write(root: Path, name: str, text: str = "x\n") -> None:
    textio.write_text(root / name, text)


class Chat:
    """One chat in an IDE with hooks."""

    def __init__(self, root: Path, flow: Flow, session: str = "a") -> None:
        self.root, self.flow, self.session = root, flow, session
        time.sleep(0.03)  # the clock of Windows goes in steps of 16 ms, the times of its files do not
        flow.add("start", session=session, ide="claude", source="startup")
        handlers._remember(self.event("start"), flow, time.time(), *handlers._look(root))

    def event(self, kind: str = "after", **fields: object) -> Event:
        return Event("claude", kind, self.session, str(self.root), **fields)  # type: ignore[arg-type]

    def edit(self, name: str, text: str = CODE) -> None:
        write(self.root, name, text)
        handlers._edits(self.event(tool="edit", paths=(str(self.root / name),)), self.root, self.flow, time.time)

    def shell(self, *names: str) -> None:
        """A command that has written these files."""
        for name in names:
            write(self.root, name)
        handlers._edits(self.event(tool="shell", command="python make.py", seconds=0.0), self.root, self.flow, time.time)

    def strangers(self) -> tuple[list[str], list[str]]:
        return going.strangers(self.root, self.flow, done._last_hook(self.flow), gitx.work_tree(self.root))

    def stop(self) -> str:
        return lock.on_stop(self.event("stop"), self.flow).block


@pytest.fixture
def kit(project: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    write(project, config.FILE, config.dumps(config.Config()))
    write(project, ".gitignore", ".newflow/local/\n")
    for name in ("README.md", "gone.md", "src/old.py"):
        write(project, name)
    git(project, "add", ".")
    git(project, "commit", "-qm", "kit")
    monkeypatch.setattr(lock, "SECONDS", 100)
    monkeypatch.setenv("NEWFLOW_WAIT", "0")
    return project


@pytest.fixture
def flow(kit: Path) -> Iterator[Flow]:
    with closing(Flow(kit)) as flow:
        yield flow


@pytest.fixture
def owner(kit: Path) -> list[str]:
    """What the owner has done before the chat: a table with clients, notes, a draft in a text of the project, a file that is not needed."""
    write(kit, "clients.csv", "Лена,+79990000000\n")
    write(kit, "Мои заметки.txt")
    write(kit, "README.md", "a draft\n")
    (kit / "gone.md").unlink()
    return ["README.md", "clients.csv", "gone.md", "Мои заметки.txt"]


def refused(root: Path, wishes: Wishes = TYPO) -> list[str]:
    with pytest.raises(NewflowError) as caught:
        done.done(root, wishes)
    return caught.value.message.split("\n- ")[1:]


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[Run]:
    """The runs that begin, instead of processes."""
    runs_: list[Run] = []

    def start(run: Run, request: object = None, step: str = "") -> None:
        runs_.append(run)
        run.write(Status(step=step))

    monkeypatch.setattr(Run, "start", start)
    return runs_


def test_what_lay_here_before_the_chat(kit, flow, owner, started):
    """All of it went to the main branch in the commit of the AI, and no text said so."""
    chat = Chat(kit, flow)
    chat.edit("src/app.py")
    chat.shell("src/made.py")
    assert chat.strangers() == (owner, [])
    flow.add("recall", session="a", ide="claude", query="q", ids=[])
    [reason] = refused(kit)
    assert reason.startswith(f"{', '.join(owner)}: ") and "src/" not in reason
    assert reason.index("Ask the owner") < reason.index("git add") < reason.index(".gitignore") < reason.index("newflow pause")
    assert (started, gitx.head(kit)) == ([], git(kit, "rev-parse", "HEAD"))


def test_a_file_with_passwords_has_only_one_reason(kit, flow):
    """The other one would say `git add`."""
    write(kit, "api/.env")
    assert Chat(kit, flow).strangers() == ([], [])
    write(kit, ".gitleaksignore", "api/.env:env-file:1\n")
    assert Chat(kit, flow, "b").strangers() == ([".gitleaksignore", "api/.env"], []), "nothing in it is secret, and somebody has to want it"


def test_the_ways_out(kit, flow, owner, started):
    chat = Chat(kit, flow)
    chat.edit("src/app.py")
    flow.add("recall", session="a", ide="claude", query="q", ids=[])
    git(kit, "add", "gone.md", "Мои заметки.txt")  # the owner says that they belong to this work
    assert chat.strangers() == (["README.md", "clients.csv"], ["gone.md", "Мои заметки.txt"])
    chat.edit(".gitignore", ".newflow/local/\n/clients.csv\n")
    git(kit, "stash", "push", "-q", "-u", "--", "README.md")
    assert done.done(kit, TYPO)[0] == 3
    assert started[0].request().strangers == ["gone.md", "Мои заметки.txt"]
    git(kit, "stash", "pop", "-q")
    assert (kit / "README.md").read_text(encoding="utf-8") == "a draft\n" and (kit / "clients.csv").exists()


def test_the_way_out_when_nobody_answers(kit, flow, owner):
    """`done` refuses, so the lock at the end of the answer must let the AI go another way."""
    chat = Chat(kit, flow)
    chat.edit("src/app.py")
    assert "src/app.py" in chat.stop()
    assert refused(kit)
    before = {name: (kit / name).exists() and (kit / name).read_bytes() for name in owner}
    assert "Saved as" in pause.pause(kit, "a fix", "whose files are these?", "ask the owner", None)
    assert chat.stop() == ""
    assert {name: (kit / name).exists() and (kit / name).read_bytes() for name in owner} == before


def test_a_branch_does_not_take_them_along_either(kit, flow, owner):
    """They would leave the folder together with the work."""
    chat = Chat(kit, flow)
    chat.edit("src/app.py")
    with pytest.raises(NewflowError) as caught:
        pause.pause(kit, "a", "b", "c", "wip/x")
    assert f"{', '.join(owner)}: " in caught.value.message and git(kit, "branch", "--list", "wip/*") == ""
    git(kit, "add", *owner)
    assert "wip/x" in pause.pause(kit, "a", "b", "c", "wip/x")


@pytest.mark.parametrize(("place", "rule", "by"), [
    (".gitignore", "data/", "an edit"),
    ("data/.gitignore", "*.csv", "an edit"),
    (".git/info/exclude", "*.csv", "an edit"),
    (".gitignore", "*.csv", "another branch"),
    (".gitignore", "*.csv", "git restore"),  # nobody has committed the rule
])
def test_what_git_ignored_when_the_chat_began(kit, flow, place, rule, by):
    """That rule has gone since, for example because of a module in the same folder. No look at the folder has ever named the table."""
    git(kit, "branch", "without")
    rules = ".newflow/local/\n" * (place == ".gitignore")
    write(kit, place, f"{rules}{rule}\n")
    if by != "git restore":
        git(kit, "add", ".")
        git(kit, "commit", "-qm", "clients stay here", "--allow-empty")
    write(kit, "data/clients.csv", "Лена,+79990000000\n")
    chat = Chat(kit, flow)
    chat.edit("data/prices.py")
    assert "data/clients.csv" not in str(chat.strangers())
    if by == "an edit":
        chat.edit(place, rules or "# nothing\n")
    else:
        git(kit, *{"another branch": ("switch", "-q", "without"), "git restore": ("restore", ".gitignore")}[by])
    assert chat.strangers() == (["data/clients.csv"], [])
    git(kit, "add", "data/clients.csv")
    assert chat.strangers() == ([], [])


# --- whose it is not --------------------------------------------------------------------------------------------------------


def test_what_git_had_when_the_chat_began(kit, flow):
    """`git reset HEAD~1` takes a commit back. Its files are as old as before, and the look at the start did not name them."""
    write(kit, "src/made.py", CODE)
    git(kit, "add", ".")
    git(kit, "commit", "-qm", "by an earlier chat")
    chat = Chat(kit, flow)
    git(kit, "reset", "-q", "HEAD~1")
    chat.edit(".gitignore", ".newflow/local/\n*.log\n")
    assert "src/made.py" in gitx.unstaged(kit) and chat.strangers() == ([], [])


def test_the_work_of_an_earlier_chat_goes_on(kit, flow):
    """Also after a pause and after a draft of the lock: only `done` ends a work."""
    earlier = Chat(kit, flow, "earlier")
    earlier.edit("src/app.py")
    earlier.shell("src/made.py")
    for by in ("pause", "draft"):
        flow.add("settled", session="earlier", ide="claude", by=by, until=time.time() + 100, ref="H-1")
    chat = Chat(kit, flow)
    assert chat.strangers() == ([], [])
    flow.add("settled", session="earlier", ide="claude", by="done", until=time.time() + 100, ref="1234")
    assert Chat(kit, flow, "later").strangers() == (["src/app.py", "src/made.py"], []), "somebody has changed them after that commit"


def test_what_has_changed_since_the_chat_began(kit, flow, owner):
    """No hook has written down who it was: it stopped too late, or the owner works at the same time. That is said, and holds nobody."""
    chat = Chat(kit, flow)
    chat.edit(".gitignore", ".newflow/local/\n*.log\n")
    with (kit / "clients.csv").open("a", encoding="utf-8") as file:
        file.write("Пётр,+79990000001\n")
    os.utime(kit / "clients.csv", (1, 1))  # as when an old table is copied over it
    write(kit, "new.txt")
    write(kit, "gone.md")
    (kit / "src/old.py").unlink()
    assert chat.strangers() == (["README.md", "Мои заметки.txt"], [])
    time.sleep(1.1)  # what is seen in the first second belongs to the look at the start
    past = time.time() + 60
    handlers._edits(chat.event(tool="shell", command="ls; x", seconds=0.0), kit, flow, lambda: past)  # its hook sees them, but older ones
    sure, unsure = chat.strangers()
    assert sure == ["README.md", "Мои заметки.txt"] and {"clients.csv", "new.txt"} <= {*unsure}


@pytest.mark.parametrize("text", ["x\n", "Лена,+79990000000\n"])
def test_what_the_owner_has_moved_here_since(kit, flow, text):
    """On Windows a file keeps both its times then, so nobody can tell it from one that git ignored at the start. A text that git has
    already gives nothing away."""
    write(kit.parent, "old.csv", text)
    chat = Chat(kit, flow)
    (kit.parent / "old.csv").replace(kit / "old.csv")
    time.sleep(1.1)
    flow.add("dirty", session="a", ide="claude", files={"old.csv": handlers._state((kit / "old.csv").lstat())}, head="")
    assert chat.strangers() == ((["old.csv"], []) if os.name == "nt" and text != "x\n" else ([], ["old.csv"]))


@pytest.mark.parametrize("cut", ["before it wrote a word", "before its look"])
def test_a_busy_computer_that_cut_off_the_hook_at_the_start(kit, flow, owner, monkeypatch, cut):
    """In a trial 30 seconds were not enough for it, and then nobody asked whose the files are."""
    monkeypatch.setattr(handlers, "SLACK", 0)
    git(kit, "restore", "gone.md")  # a file that is not there has no time, and without a look the lock takes it for the work of the chat
    chat = Chat(kit, flow)
    flow._db.execute("DELETE FROM rows" + " WHERE kind = 'dirty'" * (cut == "before its look"))
    chat.edit("src/app.py")
    assert chat.strangers() == ([], [])
    time.sleep(1.1)  # its first look at the folder comes later than its first sign
    chat.shell()
    write(kit, "new.txt")
    assert chat.strangers() == (["README.md", "clients.csv", "Мои заметки.txt"], [])


@pytest.mark.parametrize("facts", ["no hooks", "another chat", "no look"])
def test_without_the_facts_of_the_hooks_nobody_is_held(kit, flow, owner, facts):
    if facts == "no look":
        flow.add("start", session="a", ide="claude", source="startup")
    elif facts == "another chat":  # the hooks came while this chat was at work
        flow.add("edit", session="a", ide="claude", path="src/app.py")
    assert going.strangers(kit, flow, done._last_hook(flow), gitx.work_tree(kit)) == ([], [])


def test_a_look_of_a_repository_that_is_gone(kit, flow):
    """Somebody has deleted .git and begun anew. Git does not know the commit of that look any more, and that must not stop `done`."""
    write(kit, "notes.txt")
    chat = Chat(kit, flow)
    flow._db.execute("UPDATE rows SET data = replace(data, ?, ?)", (gitx.head(kit), "1" * 40))
    chat.edit(".gitignore", ".newflow/local/\n*.log\n")
    assert chat.strangers() == (["notes.txt"], [])


def test_files_of_the_kit_and_notes(kit, flow):
    for name in (".newflow/rules.md", "brain/lessons/L-1.md", "graphify-out/graph.json"):
        write(kit, name, f"{name}\n")  # a text that git does not have
    assert Chat(kit, flow).strangers() == ([], [])


def test_what_a_program_touches_without_changing_it(kit, flow, owner):
    """The time of a file goes back with it, that of its entry does not: then the lock takes the file for the work of this chat."""
    chat = Chat(kit, flow)
    began = flow.rows("start")[0].at
    flow._db.execute("UPDATE rows SET at = at - 100")
    there = (kit / "clients.csv").stat()
    time.sleep(0.05)
    (kit / "clients.csv").rename(kit / "x")
    (kit / "clients.csv").write_bytes((kit / "x").read_bytes())
    os.utime(kit / "clients.csv", ns=(there.st_atime_ns, there.st_mtime_ns))
    (kit / "x").unlink()
    young = lock._younger(kit, flow, "clients.csv", began - 100)
    assert ("clients.csv" in chat.strangers()[0]) is not young


def test_the_lock_asks_for_no_record_that_done_refuses(kit, flow, owner):
    """Whatever the lock holds the AI for, `done` must not call somebody else's."""
    chat = Chat(kit, flow)
    flow._db.execute("UPDATE rows SET at = at - 100")
    write(kit, "README.md", "another draft\n")
    write(kit, "src/new.py")
    (kit / "src/old.py").unlink()
    chat.edit("src/app.py")
    demanded = set(lock._without_record(kit, flow, set(flow.edits("a")), flow.rows("start")[0].at))
    assert {"src/app.py", "src/new.py", "src/old.py"} <= demanded
    assert not demanded & {*chat.strangers()[0]}


# --- what would be missing --------------------------------------------------------------------------------------------------


def missing(root: Path) -> str:
    return "\n".join(going.hidden(root, gitx.base(root) or "", gitx.work_tree(root)))


@pytest.mark.parametrize(("ignored", "name", "by", "line"), [
    ("lib/", "lib/tax.py", "src/shop.py", "from lib.tax import rate"),
    ("lib/", "lib/tax.py", "tests/test_shop.py", "    from lib import tax  # noqa"),
    ("lib", "lib/__init__.py", "src/shop.py", "import lib"),
    ("data/*", "data/deep/tax.py", "src/shop.py", "import data.deep.tax as tax"),
    ("lib/", "lib/tax.js", "shop.js", 'import { rate } from "./lib/tax.js";'),
    ("lib/", "lib/index.ts", "shop.ts", "} from './lib'"),
    ("lib/", "lib/index.js", "shop.js", 'const lib = require("./lib");'),
    ("var/", "var/tax/rates.go", "main.go", '\t"example.com/shop/var/tax"'),
    ("parts/", "parts/tax.h", "main.c", '#include "parts/tax.h"'),
    ("lib/", "lib/tax.js", "index.html", '<script type="module" src="lib/tax.js"></script>'),
    ("lib/", "lib/tax.sh", "shop.sh", ". ./lib/tax.sh"),
    ("lib/", "lib/tax.rs", "main.rs", "pub mod tax;"),
    ("lib/", "lib/Tax.java", "Shop.java", "import com.shop.lib.Tax;"),
    ("lib/", "lib/налог.py", "src/shop.py", "from lib.налог import rate"),
    ("data/", "data/prices.json", "shop.js", 'import prices from "./data/prices.json";'),
])
def test_a_module_that_git_ignores(kit, ignored, name, by, line):
    """`lib/` stands in the template of GitHub for Python. All tests passed, and every clone of the main branch was broken."""
    write(kit, ".gitignore", f".newflow/local/\n{ignored}\n")
    write(kit, name)
    write(kit, by, f"{line}\n")
    said = missing(kit)
    assert said.startswith(f"{name}: {by} ") and f".gitignore:2 `{ignored}`" in said
    assert said.index("passwords") < said.index(f"`/{name}`") < said.index("`!/"), "the harmless way first"
    assert said.endswith(f" at the end of .gitignore: then git takes {name}")
    line = said.partition("A line `")[2].partition("`")[0]
    write(kit, ".gitignore", f".newflow/local/\n{ignored}\n{line}\n")
    assert missing(kit) == "" and name in gitx.files(kit, gitx.work_tree(kit))


@pytest.mark.parametrize(("ignored", "beside"), [
    ("data/", "data/clients.csv"), ("data/", "data/clients.json"), ("data/", "data/.cache/clients.txt"), ("data/", "data/tax.pyc")])
def test_what_lies_beside_a_hidden_module(kit, ignored, beside):
    """A line for the whole folder would take the clients along. Of what git ignores for another reason nobody has to speak."""
    write(kit, ".gitignore", f".newflow/local/\n{ignored}\n*.log\n")
    for name in ("data/tax.py", "data/last.log", beside):
        write(kit, name)
    write(kit, "src/shop.py", "from data.tax import rate\n")
    said = missing(kit)
    assert said.endswith(f"A part of the program? `git add -f <file>`, but not the whole folder: {beside} lies there too")
    git(kit, "add", "-f", "data/tax.py")
    assert missing(kit) == ""


@pytest.mark.parametrize(("place", "rule", "line"), [
    ("backend/.gitignore", "lib/", "!/lib/"),  # it beats the file above it
    ("backend/.gitignore", "/lib/*", "!/lib/tax.py"),
    (".git/info/exclude", "lib/", "!/backend/lib/"),  # nobody else has that one
    ("backend/.gitignore", "*", ""),  # it takes every file by itself, so a line for the folder does not help
])
def test_the_line_belongs_where_it_works(kit, place, rule, line):
    write(kit, place, f"{rule}\n")
    write(kit, "backend/lib/tax.py")
    write(kit, "backend/shop.py", "from lib.tax import rate\n")
    git(kit, "add", "-f", "backend/shop.py")
    said = missing(kit)
    file = place if place.endswith(".gitignore") else ".gitignore"
    assert f"({place}:1 `{rule}`)" in said
    if line:
        assert said.endswith(f"A line `{line}` at the end of {file}: then git takes backend/lib/tax.py")
        with (kit / file).open("a", encoding="utf-8") as rules:
            rules.write(f"{line}\n")
        assert missing(kit) == "" and "backend/lib/tax.py" in gitx.files(kit, gitx.work_tree(kit))
    else:
        assert said.endswith("A part of the program? `git add -f <file>`")


def test_the_line_for_a_folder_with_brackets(kit):
    """Next.js calls folders like that, and for git `[id]` is one letter."""
    write(kit, ".gitignore", ".newflow/local/\nlib/\n")
    write(kit, "app/[id]/lib/tax.js")
    write(kit, "app/[id]/page.js", 'import { rate } from "./lib/tax.js";\n')
    line = missing(kit).partition("A line `")[2].partition("`")[0]
    write(kit, ".gitignore", f".newflow/local/\nlib/\n{line}\n")
    assert missing(kit) == "" and "app/[id]/lib/tax.js" in gitx.files(kit, gitx.work_tree(kit))


def test_the_other_way_out_of_a_hidden_module(kit):
    write(kit, ".gitignore", ".newflow/local/\nlib/\n")
    write(kit, "lib/keys.py")
    write(kit, "src/shop.py", "try:\n    from lib.keys import token\nexcept ImportError:\n    token = ''\n")
    line = missing(kit).partition("a line `")[2].partition("`")[0]
    assert line == "/lib/keys.py"
    write(kit, ".gitignore", f".newflow/local/\nlib/\n{line}\n")
    assert missing(kit) == ""


@pytest.mark.parametrize(("ignored", "name", "text", "line"), [
    ("local_settings.py", "src/local_settings.py", "x", "from src.local_settings import x"),  # the rule is about this very file
    ("*_local.py", "src/keys_local.py", "x", "from src.keys_local import x"),
    ("gen/", "gen/api.py", "# Code generated by protoc. DO NOT EDIT.\nx = 1", "from gen.api import x"),
    ("gen/", "gen/api.py", "x", "# the prices come from gen.api"),
    ("gen/", "gen/api.py", "x", "def api(): return 'import api from gen'"),
    ("old/", "old/app.py", "x", "from src.app import add"),  # another file has this name, and that one is in git
    ("build/", "build/tax.py", "x", "from build.tax import rate"),  # the copies for the tests do not have it, so they break
    ("build/*", "build/tax.py", "x", "from build.tax import rate"),
    ("data/", "data/prices.csv", "x", "from data import prices"),
    ("data/", "data/prices.json", "{}", "from data import prices"),
    ("env/", "env/lib/tax.py", "x", "import tax"),
    (".venv/", ".venv/lib/tax.py", "x", "import tax"),
    ("node_modules/", "node_modules/tax/index.js", "x", 'import tax from "tax"'),
])
def test_what_git_ignores_for_a_good_reason(kit, ignored, name, text, line):
    write(kit, ".gitignore", f".newflow/local/\n{ignored}\n")
    write(kit, "env/pyvenv.cfg")
    write(kit, name, f"{text}\n")
    write(kit, "src/shop.js" if name.endswith(".js") else "src/shop.py", f"{line}\n")
    assert missing(kit) == ""


def test_a_module_that_has_just_gone(kit, monkeypatch):
    """Between the look at the folder and the look into the file a program may have taken it away. That stops nothing."""
    write(kit, ".gitignore", ".newflow/local/\nlib/\n")
    write(kit, "src/shop.py", "from lib.tax import rate\n")
    monkeypatch.setattr(going, "_ignored", lambda root: [("lib/tax.py", "lib/")])
    assert missing(kit).startswith("lib/tax.py: src/shop.py ")


def test_the_compiled_code_of_a_library(kit):
    """`tsc` writes lib/tax.js, and the tests take that one, as those do who use the library."""
    write(kit, ".gitignore", ".newflow/local/\nlib/\n")
    write(kit, "src/tax.ts")
    write(kit, "lib/tax.js")
    write(kit, "tests/tax.test.ts", 'import { rate } from "../lib/tax.js";\n')
    assert missing(kit) == ""


def test_a_module_that_was_hidden_before_this_change(kit):
    """The owner has it like that, and the code of today imports it already."""
    write(kit, ".gitignore", ".newflow/local/\nlib/\n")
    write(kit, "lib/keys.py")
    write(kit, "src/shop.py", "from lib.keys import token\n")
    git(kit, "add", ".")
    git(kit, "commit", "-qm", "from before")
    write(kit, "src/other.py", "from lib.keys import token\n")
    assert missing(kit) == ""


def test_a_module_that_becomes_a_package(kit):
    """No import changes then, and the old file is gone."""
    write(kit, "lib.py")
    write(kit, "src/shop.py", "import lib\n")
    write(kit, ".gitignore", ".newflow/local/\nlib/\n")
    git(kit, "add", ".")
    git(kit, "commit", "-qm", "from before")
    assert missing(kit) == ""
    (kit / "lib.py").unlink()
    write(kit, "lib/__init__.py")
    assert missing(kit).startswith("lib/__init__.py: src/shop.py ")


def test_a_folder_with_very_many_files_costs_no_time(kit, monkeypatch):
    monkeypatch.setattr(going, "MANY", 3)
    write(kit, ".gitignore", ".newflow/local/\ndata/\n")
    for number in range(9):
        write(kit, f"data/{number}.csv")
    write(kit, "data/tax.py")
    write(kit, "src/shop.py", "from data.tax import rate\n")
    seen = []
    monkeypatch.setattr(going, "_is_module", lambda path: seen.append(path))
    assert (missing(kit), len(seen) <= 4) == ("", True)


def test_a_link_in_an_ignored_folder_is_not_followed(kit):
    """It may lead to another computer, or back to where it stands."""
    write(kit.parent, "elsewhere/tax.py")
    write(kit, ".gitignore", ".newflow/local/\ndata/\n")
    write(kit, "data/a.csv")
    if os.name == "nt":  # git and Python take a junction for a folder
        import _winapi
        _winapi.CreateJunction(str(kit.parent / "elsewhere"), str(kit / "data/link"))
    else:
        (kit / "data/link").symlink_to(kit.parent / "elsewhere")
    write(kit, "src/shop.py", "from data.link.tax import rate\n")
    assert missing(kit) == ""


def test_done_says_it_before_the_tests_run(kit, flow, started):
    chat = Chat(kit, flow)
    chat.edit(".gitignore", ".newflow/local/\nlib/\n")
    chat.edit("lib/tax.py")
    chat.edit("src/app.py", "from lib.tax import rate\n")
    flow.add("recall", session="a", ide="claude", query="q", ids=[])
    [reason] = refused(kit)
    assert reason.startswith("lib/tax.py: ") and started == []


def test_a_hidden_module_that_is_older_than_the_chat(kit, flow, started):
    """It goes into git for the first time. So after the line for .gitignore comes the question whose it is, and that has a way out too."""
    write(kit, ".gitignore", ".newflow/local/\nlib/\n")
    git(kit, "commit", "-qam", "a rule out of a template")
    write(kit, "lib/tax.py", "rate = 1.2\n")
    chat = Chat(kit, flow)
    chat.edit("src/app.py", "from lib.tax import rate\n")
    flow.add("recall", session="a", ide="claude", query="q", ids=[])
    [reason] = refused(kit)
    assert reason.startswith("lib/tax.py: src/app.py imports that")
    chat.edit(".gitignore", f".newflow/local/\nlib/\n{reason.partition('A line `')[2].partition('`')[0]}\n")
    [reason] = refused(kit)
    assert reason.startswith("lib/tax.py: as far as the hooks know no chat has written that") and "`git add <file>`" in reason
    git(kit, "add", "lib/tax.py")
    assert done.done(kit, TYPO)[0] == 3 and "lib/tax.py" in gitx.files(kit, started[0].request().tree)


def broken(failure: str) -> Report:
    return Report(ok=False, change="fix", tree="", key="", base="", steps=[Step("static", False, {}, [failure], [], 0.1)], seconds=1.0,
                  interface={}, tests=[], test_changes=[], unknown=[], kit="")


# --- what is said at the end ------------------------------------------------------------------------------------------------


def test_the_result_names_what_nobody_has_seen_written(kit, flow, owner, started, monkeypatch):
    monkeypatch.setattr(finish, "needs", lambda *args: type("Plan", (), {"code": [], "proof": [], "nothing": True}))
    chat = Chat(kit, flow)
    chat.edit("docs/a.md")
    git(kit, "add", "clients.csv", "gone.md", "README.md", "Мои заметки.txt")
    assert done.done(kit, TYPO)[0] == 3
    with runs.alone(kit, 5):
        phase, text = finish.finish(started[0], None)
    assert (phase, git(kit, "status", "--short")) == ("passed", "")
    assert "README.md, clients.csv, gone.md, Мои заметки.txt" in text and "docs/a.md" not in text and "owner" in text


def test_a_broken_file_of_the_owner(kit, flow, started):
    """The report said \"Repair these places\" about a file that nobody here had written."""
    write(kit, "old_script.py", "def (:\n")
    chat = Chat(kit, flow)
    chat.edit("src/app.py")
    flow.add("recall", session="a", ide="claude", query="q", ids=[])
    git(kit, "add", "old_script.py")
    done.done(kit, TYPO)
    theirs, ours = (finish.failed(started[0], broken(f"{name}:1: ruff invalid-syntax: x")) for name in ("old_script.py", "src/app.py"))
    assert "No chat has written old_script.py" in theirs and "ask the owner" in theirs
    assert "No chat" not in ours
