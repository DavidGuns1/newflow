"""`newflow approve` and the real lock of the main branch: what the owner allows gets there, and nothing else does."""

import json
import os
from contextlib import closing
from dataclasses import replace
from types import SimpleNamespace

import pytest
import test_gitlock as lock
from test_gitlock import at, git, put, quietly, settle

from newflow import cli, config, gitx, paths, textio
from newflow.checks.report import Request
from newflow.flow import Flow
from newflow.guard import owner, policy
from newflow.ides import Event
from newflow.turn import finish, runs
from newflow.turn import lock as turn_lock

with_kit, with_lock, work, main = lock.with_kit, lock.with_lock, lock.work, lock.main
KEY = "sk_live_" + "4eC39HqLyjWDarjtT1zdp7dc"  # in two parts, or GitHub refuses the push of this file


@pytest.fixture
def person(monkeypatch):
    """Agrees to everything. `asked` is what they were shown, `meanwhile` happens while they read."""
    person = SimpleNamespace(asked=[], meanwhile=lambda: None)

    def confirm(lines):
        person.asked.append("\n".join(lines))
        person.meanwhile()

    monkeypatch.setattr(owner, "confirm", confirm)
    return person


@pytest.fixture
def newflow(person, monkeypatch, capsys):
    def newflow(root, *args):
        monkeypatch.chdir(root)
        code = cli.main(["approve", *args])
        said = capsys.readouterr()
        return code, said.out + said.err

    return newflow


def approvals(root):
    return json.loads(textio.read_text(paths.shared_state(root) / "approvals.json") or "{}")


def files_of(root, commit="HEAD"):
    return git(root, "-c", "core.quotePath=false", "show", "--format=", "--name-only", commit).split("\n")


def state(root):
    """All that a refusal must leave alone."""
    return (git(root, "for-each-ref"), git(root, "status", "--short"), approvals(root), textio.read_text(root / "brain/log.md"),
            sorted(paths.shared_state(root).glob("reports/*")), textio.read_text(root / gitx.SETTINGS))


# --- weaker rules


def test_exactly_these_rules_are_accepted_and_committed(main, person, newflow):
    settle(main, unit_lines=50)
    put(main, "src/новый файл.py", "x = 1\n")
    git(main, "add", "src")
    code, said = newflow(main)
    assert code == 0 and "разрешение записано" in said and "уже действуют" in said
    assert "80 → 50" in person.asked[0]
    assert files_of(main) == [gitx.SETTINGS], "the lock of main has let this commit pass"
    assert git(main, "-c", "core.quotePath=false", "status", "--short") == 'A  "src/новый файл.py"', "what else is staged stays staged"
    settle(main, unit_lines=49)
    assert "newflow approve" in git(main, "commit", "-q", "-m", "x", gitx.SETTINGS, ok=False)


def test_the_way_out_of_a_refused_merge(main, person, newflow):
    """git has the files of the other branch in the folder by then. A commit of ours on main would make the fast-forward impossible."""
    quietly(main, "switch", "-q", "work")
    settle(main, unit_lines=50)
    quietly(main, "commit", "-q", "-a", "-m", "rules")
    lock.passed(main)
    quietly(main, "switch", "-q", "main")
    assert "newflow approve" in git(main, "merge", "--ff-only", "work", ok=False)
    code, said = newflow(main)
    assert code == 0 and "ещё не сохранены" in said and "попадут" not in person.asked[0]
    git(main, "merge", "--ff-only", "work")
    assert at(main) == at(main, "work") and git(main, "status", "--short") == ""


@pytest.mark.parametrize(("name", "text"), [(gitx.SETTINGS, "main = "), (gitx.BASELINE, "{"), (gitx.SETTINGS, "Цена".encode("cp1251"))])
def test_rules_on_main_that_nobody_can_read(main, person, newflow, name, text):
    """`newflow approve` is the only way out of that, for the branch that repairs them as well."""
    settle(main, unit_lines=85)
    (main / name).write_bytes(text if isinstance(text, bytes) else text.encode())
    put(main, policy.CI, "on: push\n")
    quietly(main, "add", ".")
    quietly(main, "commit", "-q", "-m", "broken")
    settle(main, unit_lines=50)
    put(main, policy.CI, "on: never\n")
    code, said = newflow(main)
    assert code == 0, said
    assert f"{name} не читается" in person.asked[0] and f"проверяет GitHub: {policy.CI}" in person.asked[0]
    if name == gitx.SETTINGS:
        assert "80 → 50" in person.asked[0] and "ветка: main" in person.asked[0], "compared with the usual ones"
    else:
        assert "85 → 50" in person.asked[0], "the other file can be read, so it is compared"
    assert files_of(main) == [policy.CI, *([gitx.BASELINE] if name == gitx.BASELINE else []), gitx.SETTINGS]
    assert git(main, "status", "--short") == "" and gitx.main_branch(main) == "main"


@pytest.mark.parametrize("broken", ["refs/heads/main", "refs/remotes/origin/main", "refs/remotes/upstream/main"])
def test_rules_that_can_be_read_count_beside_those_that_cannot(main, person, newflow, broken):
    settle(main, unit_lines=85)
    quietly(main, "commit", "-q", "-a", "-m", "strict")
    refs = dict.fromkeys(["refs/heads/main", "refs/remotes/origin/main"], at(main))
    put(main, gitx.SETTINGS, "main = ")
    quietly(main, "commit", "-q", "-a", "-m", "broken")
    for ref, commit in {**refs, broken: at(main)}.items():
        quietly(main, "update-ref", ref, commit)
    settle(main, unit_lines=50)
    code, said = newflow(main)
    assert code == 0, said
    assert "85 → 50" in person.asked[0] and "не читается" in person.asked[0]


def test_another_branch_to_guard_is_named_when_nobody_knows_the_old_one(main, person, newflow):
    put(main, gitx.SETTINGS, "main = ")
    quietly(main, "commit", "-q", "-a", "-m", "broken")
    put(main, gitx.SETTINGS, config.dumps(replace(lock.RULES, main="dev")))
    assert newflow(main)[0] == 0
    assert "ветка: dev" in person.asked[0]


def test_every_file_of_the_commit_is_named(main, person, newflow):
    """A new way to check the project on GitHub is not weaker, but the owner should know that it goes along."""
    settle(main, unit_lines=50)
    put(main, policy.CI, "on: push\n")
    assert newflow(main)[0] == 0
    assert f"попадут файлы целиком: {policy.CI}, {gitx.SETTINGS}" in person.asked[0]
    assert files_of(main) == [policy.CI, gitx.SETTINGS]


def test_new_rules_that_nobody_can_read(main, person, newflow):
    put(main, gitx.SETTINGS, "main = ")
    before = state(main)
    code, said = newflow(main)
    assert code == 1 and "не читаются" in said
    assert (state(main), person.asked) == (before, [])


def test_nothing_to_accept(work, person, newflow):
    assert newflow(work) == (0, "Разрешать нечего: правила не стали мягче.\n")
    settle(work, unit_lines=90)
    assert newflow(work) == (0, "Разрешать нечего: правила не стали мягче.\n")
    settle(work, unit_lines=50)
    code, said = newflow(work)
    assert code == 0 and "когда попадут в главную ветку" in said
    assert newflow(work) == (0, "Разрешать нечего: именно эти правила вы уже разрешили.\n")
    assert len(person.asked) == 1


def test_the_rules_of_the_server_count_too(main, person, newflow):
    """The lock compares with them, so its hint must not end in "nothing to accept"."""
    git(main, "update-ref", "refs/remotes/origin/main", "main")
    settle(main, unit_lines=50)
    newflow(main)
    settle(main, unit_lines=60)
    assert "newflow approve" in git(main, "commit", "-q", "-m", "x", gitx.SETTINGS, ok=False)
    code, _ = newflow(main)
    assert code == 0 and "80 → 60" in person.asked[1]
    assert files_of(main) == [gitx.SETTINGS]


def test_a_branch_that_brings_the_kit(work, person, newflow):
    """There are no rules on main yet, and the lock looks at all that the branch has done to its own."""
    quietly(work, "update-ref", "refs/heads/main", "main^")
    for lines in (90, 80):
        settle(work, unit_lines=lines)
        quietly(work, "commit", "-q", "-a", "-m", f"{lines}")
    lock.passed(work)
    quietly(work, "switch", "-q", "main")
    assert "newflow approve" in git(work, "merge", "--ff-only", "work", ok=False)
    assert newflow(work)[0] == 0 and "90 → 80" in person.asked[0]
    git(work, "merge", "--ff-only", "work")


def test_a_clone_without_its_history(work, tmp_path, person, newflow):
    """Nothing shows there what the rules were at first, so the lock lets nothing pass either."""
    quietly(work, "update-ref", "refs/heads/main", "main^")
    git(tmp_path, "clone", "-q", "--depth=1", "--no-single-branch", "--branch=work", work.as_uri(), "shallow")
    settle(tmp_path / "shallow", unit_lines=50)
    code, said = newflow(tmp_path / "shallow")
    assert code == 1 and "git fetch --unshallow" in said and not person.asked


@pytest.mark.parametrize("meanwhile", [lambda root: settle(root, unit_lines=1),
                                       lambda root: quietly(root, "reset", "-q", "--soft", "main^")], ids=["rules", "files of the commit"])
def test_rules_that_change_while_the_owner_reads(main, person, newflow, meanwhile):
    settle(main, unit_lines=50)
    person.meanwhile = lambda: meanwhile(main)
    code, said = newflow(main)
    assert code == 1 and "пока вы читали" in said
    assert approvals(main) == {} and "accepted by the owner" not in git(main, "log", "--format=%s", "--all")


@pytest.mark.parametrize("args", [(), ("--once", "срочно")])
def test_a_hook_of_the_project_that_refuses(work, person, newflow, args):
    put(work, "src/app.py", "x = 1\n")
    if not args:
        settle(work, unit_lines=50)
    hook = put(work, ".git/hooks/pre-commit", "#!/bin/sh\necho no tabs here >&2\nexit 1\n")
    hook.chmod(0o755)
    before = state(work)
    code, said = newflow(work, *args)
    assert code == 1 and "no tabs here" in said and "осталось как было" in said
    assert state(work) == before


def test_an_open_merge_is_not_ended_by_that(work, person, newflow):
    settle(work, unit_lines=50)
    quietly(work, "commit", "-q", "-a", "-m", "rules")
    quietly(work, "switch", "-q", "-c", "other", "main")
    put(work, "other.py", "x = 1\n")
    quietly(work, "add", ".")
    quietly(work, "commit", "-q", "-m", "other")
    quietly(work, "merge", "-q", "--no-commit", "--no-ff", "work")
    settle(work, unit_lines=40)
    before = at(work, "HEAD")
    code, said = newflow(work)
    assert code == 0 and "ещё не сохранены" in said
    assert at(work, "HEAD") == before and (work / ".git/MERGE_HEAD").exists() and len(approvals(work)) == 1


def test_a_hook_that_rewrites_the_rules(work, person, newflow):
    """The approval is about other text then."""
    settle(work, unit_lines=50)
    hook = put(work, ".git/hooks/pre-commit", f"#!/bin/sh\necho '# formatted' >> {gitx.SETTINGS}\ngit add {gitx.SETTINGS}\n")
    hook.chmod(0o755)
    code, said = newflow(work)
    assert code == 1 and "переписал" in said
    hook.unlink()
    assert newflow(work)[0] == 0
    assert policy.approved(work, policy.snapshot(work, "HEAD"))


def test_a_folder_without_the_kit(project, sandbox, person, newflow):
    for folder in (project, sandbox):
        for args in ((), ("--once", "x")):
            code, said = newflow(folder, *args)
            assert code == 1 and "NEWFLOW не установлен" in said


# --- one change without tests


def end_of_the_answer(root):
    """What the AI is told when it wants to stop."""
    with closing(Flow(root)) as flow:
        return turn_lock.on_stop(Event("codex", "stop", "chat", str(root)), flow).block


def test_one_change_passes_without_tests(main, person, newflow, monkeypatch):
    monkeypatch.setattr(turn_lock, "SECONDS", 100)  # the computer may be busy
    put(main, "src/новый файл.py", "x = 1\n")
    put(main, "README.md", "x\n")
    with closing(Flow(main)) as flow:
        flow.add("edit", session="chat", ide="codex", path="src/новый файл.py")
    assert "src/новый файл.py" in end_of_the_answer(main)
    code, said = newflow(main, "--once", f"магазин\nстоит, {KEY}, пароль от базы: lena1987")
    assert code == 0, said
    assert "src/новый файл.py" in person.asked[0] and "магазин стоит" in person.asked[0]
    message = git(main, "log", "-1", "--format=%B")
    assert message.split("\n")[-1].startswith("Newflow-Owner-Skip: магазин стоит, ")
    assert "магазин стоит" in (main / "brain/log.md").read_text(encoding="utf-8")
    assert git(main, "status", "--short") == "" and at(main) == at(main, "HEAD")
    report = finish.checked(main, gitx.code_key(main, "HEAD"))
    assert report.ok and report.owner_skip.startswith("магазин стоит") and not report.steps
    written = message + report.owner_skip + (main / "brain/log.md").read_text(encoding="utf-8") + person.asked[0]
    assert "sk_live" not in written and "lena1987" not in written
    assert end_of_the_answer(main) == "", "the turn is settled"
    with closing(Flow(main)) as flow:
        assert flow.last("settled").data["ref"] == at(main)
    put(main, "src/новый файл.py", "x = 2\n")
    git(main, "add", ".")
    assert "no passed check" in git(main, "commit", "-q", "-m", "x", ok=False), "only once"


def test_passwords_do_not_pass_with_the_word_of_the_owner(main, person, newflow):
    """Among thirty names nobody notices one, and no test is about that."""
    put(main, "src/b.py", "x = 1\n")
    put(main, "api/.env", "DB_PASSWORD=lena1987\n")
    before = state(main)
    code, said = newflow(main, "--once", "срочно")
    assert (code, person.asked, state(main)) == (1, [], before)
    assert "пароли" in said and "api/.env" in said and ".gitignore" in said
    put(main, ".gitignore", "api/.env\n")
    assert newflow(main, "--once", "срочно")[0] == 0
    assert "api/.env" not in files_of(main)


def test_code_that_was_committed_by_hand_is_named_too(work, person, newflow):
    put(work, "src/b.py", "x = 1\n")
    assert newflow(work, "--once", "срочно")[0] == 0
    assert "src/app.py" in person.asked[0] and "src/b.py" in person.asked[0]
    put(work, "src/c.py", "x = 1\n")
    assert newflow(work, "--once", "срочно")[0] == 0
    assert "src/c.py" in person.asked[1] and "src/app.py" not in person.asked[1], "the first two were accepted before"
    quietly(work, "switch", "-q", "main")
    git(work, "merge", "-q", "--ff-only", "work")


def test_it_does_not_accept_weaker_rules(main, person, newflow):
    settle(main, unit_lines=50)
    put(main, "src/app.py", "x = 1\n")
    before = state(main)
    code, said = newflow(main, "--once", "срочно")
    assert code == 1 and "newflow approve" in said
    assert (state(main), person.asked) == (before, [])
    assert newflow(main)[0] == 0
    assert newflow(main, "--once", "срочно")[0] == 0


def test_files_that_change_while_the_owner_reads(main, person, newflow):
    put(main, "src/app.py", "x = 1\n")
    person.meanwhile = lambda: put(main, "src/app.py", "import os\n")
    code, said = newflow(main, "--once", "срочно")
    assert code == 1 and "пока вы читали" in said
    assert finish.checked(main, gitx.code_key(main, gitx.work_tree(main))) is None and not (main / "brain").exists()


@pytest.mark.parametrize("reason", ["", " \n"])
def test_a_reason_is_needed(main, person, newflow, reason):
    put(main, "src/app.py", "x = 1\n")
    code, said = newflow(main, "--once", reason)
    assert code == 1 and "причин" in said and not person.asked


def test_nothing_to_let_through(main, person, newflow):
    code, said = newflow(main, "--once", "срочно")
    assert code == 0 and "Пропускать нечего" in said
    put(main, "src/app.py", "x = 1\n")
    tree = gitx.work_tree(main)
    lock.passed(main, tree)
    code, said = newflow(main, "--once", "срочно")
    assert code == 0 and "уже прошло" in said and not person.asked


def test_checks_that_are_running_are_stopped(work, person, newflow, monkeypatch):
    """Otherwise they would hold the AI, or tell it later that something is wrong with this code."""
    run = runs.create(work, Request(id=runs.new_id(work), root=str(work), base="", tree=gitx.work_tree(work), change="fix", proof={},
                                    until=1.0, recall=True, draft="", no_lesson="x", message="", session="", ide=""))
    run.write(runs.Status("running", pid=os.getpid()))
    killed = []
    monkeypatch.setattr(runs.proc, "kill_tree", killed.append)
    assert newflow(work, "--once", "срочно")[0] == 0
    assert killed == [os.getpid()] and run.status().phase == "stale"


def test_conflicts_are_not_committed(work, person, newflow):
    quietly(work, "switch", "-q", "-c", "other", "main")
    lock.commit(work, text="def add(a, b):\n    return a * b\n", by=quietly_ok)
    with pytest.raises(AssertionError):
        quietly(work, "merge", "-q", "work")
    before = state(work)
    code, said = newflow(work, "--once", "срочно")
    assert code == 1 and "конфликт" in said
    assert (state(work), person.asked) == (before, [])


def quietly_ok(root, *args, **_):
    return quietly(root, *args)
