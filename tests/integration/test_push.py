"""What `git push` must not send. gitleaks itself takes part only in the test marked `network`."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from newflow import config, gitx, paths, proc, textio, tools
from newflow.checks import gitleaks
from newflow.config import Config
from newflow.errors import NewflowError
from newflow.guard import gitlock, push

KEY = "ghp_" + "aB3dE6gH9jK2mN5pQ8sT1vW4yZ7012345678"
NONE = "0" * 40
real_run = proc.run


def git(root, *args, ok=True):
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, check=False)
    said = (done.stdout + done.stderr).decode(errors="replace").strip()
    assert (done.returncode == 0) is ok, said
    return said


def commit(root, name, text="x = 1\n"):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text if isinstance(text, bytes) else text.encode())
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", f"change {name}")
    return git(root, "rev-parse", "HEAD")


@pytest.fixture
def clone(project, tmp_path):
    """The branch `work` of a clone is checked out. The folder of the server has a space in its name."""
    root = tmp_path / "clone"
    git(tmp_path, "clone", "-q", str(project), root.name)
    git(root, "switch", "-q", "-c", "work")
    return root


@pytest.fixture
def looked(monkeypatch):
    """gitleaks that writes down which commits it gets, and answers as told."""
    seen = {"commits": [], "code": 0, "out": "3:04AM INF no leaks found\n", "found": [], "merges": None,  # None: nobody asks
            "copies": []}  # what `gitleaks dir` gets; there it really looks

    def run(command, cwd, **options):
        if command[0] != "gitleaks":
            return real_run(command, cwd, **options)
        given = dict(part.split("=", 1) if "=" in part else (part, value) for part, value in zip(command, [*command[1:], ""], strict=True))
        if command[1] == "dir":
            files = {str(path.relative_to(cwd)): path.read_bytes() for path in cwd.rglob("*") if path.is_file()}
            seen["copies"] += files.values()
            rows = [{"RuleID": "fake", "File": name, "StartLine": number, "EndLine": number, "Commit": ""}
                    for name, content in files.items() for number, line in enumerate(content.split(b"\n"), 1) if b"KEY-" in line]
            Path(given["--report-path"]).write_text(json.dumps(rows), encoding="utf-8")
            return proc.Result(seen["code"], seen["out"], 0.0, seen["code"] == 124)
        revisions = [part for part in given["--log-opts"].split(" ") if not part.startswith("--pretty")]
        if "--merges" in revisions:  # the second look
            Path(given["--report-path"]).write_text(json.dumps(seen["merges"]), encoding="utf-8")
            return proc.Result(seen["code"], seen["out"], 0.0, seen["code"] == 124)
        seen["commits"].append(git(Path(command[2]), "log", "--format=%H", *revisions).split())
        if seen["found"] is not None:
            Path(given["--report-path"]).write_text(json.dumps(seen["found"]), encoding="utf-8")
        return proc.Result(seen["code"], seen["out"], 0.0, seen["code"] == 124)

    monkeypatch.setattr(proc, "run", run)
    monkeypatch.setattr(tools, "gitleaks", lambda: Path("gitleaks"))
    return seen


def going(root, *lines, remote="origin"):
    return push.check(root, "main", remote, [line.split(" ") for line in lines])


def test_exactly_the_commits_that_go_out(clone, looked):
    first = git(clone, "rev-parse", "HEAD")
    one, two = commit(clone, "a.py"), commit(clone, "b.py")
    assert going(clone, f"refs/heads/work {two} refs/heads/work {NONE}") is None
    git(clone, "push", "-q", "origin", "work")
    three = commit(clone, "c.py")
    going(clone, f"refs/heads/work {three} refs/heads/work {two}")
    going(clone, f"refs/heads/work {three} refs/heads/other {NONE}")  # the server has two of them under another name
    # What a private server has is new to a public one
    going(clone, f"refs/heads/work {three} refs/heads/work {NONE}", remote="public")
    # An address: only what the server itself says is known. Somebody else may have pushed there, and that commit is not here
    going(clone, f"refs/heads/work {three} refs/heads/work {two}", remote=str(clone.parent / "Мой проект"))
    going(clone, f"refs/heads/work {three} refs/heads/work {'1' * 40}")
    assert looked["commits"] == [[two, one], [three], [three], [three, two, one, first], [three], [three]]


def test_a_push_without_new_commits_asks_nobody(clone, looked):
    head = git(clone, "rev-parse", "HEAD")
    assert going(clone) is None
    assert going(clone, f"(delete) {NONE} refs/heads/old {head}") is None
    assert going(clone, f"refs/tags/v1 {head} refs/tags/v1 {NONE}") is None
    assert looked["commits"] == []


def test_a_key_stops_the_push(clone, looked):
    head = commit(clone, "a.py")
    row = {"RuleID": "github-pat", "File": "src/новый\nфайл.py", "StartLine": 3, "Commit": head, "Fingerprint": f"{head}:a.py:github-pat:3"}
    looked["found"] = [row, row]
    refused = going(clone, f"refs/heads/work {head} refs/heads/work {NONE}")
    why, helps = refused.split("\n")
    assert f"github-pat in src/новый файл.py:3, commit {head[:10]}, and 1 more" in why
    assert helps.startswith("hint: ")
    assert row["Fingerprint"] in helps


def test_passwords_stop_the_push_by_the_name_of_their_file(clone, looked):
    """People make them up, so gitleaks finds nothing. The commits are older than the kit, and a later one has taken the file away."""
    def tried(head: str) -> str | None:
        return going(clone, f"refs/heads/work {head} refs/heads/work {NONE}")

    commit(clone, "api/.env.example", "DB_PASSWORD=lena1987\n")
    first = commit(clone, "api/.env", "DB_PASSWORD=lena1987\n")  # the same text: for git both are one blob
    second = commit(clone, "api/.env", "DB_PASSWORD=lena1988\n")
    git(clone, "rm", "-q", "--cached", "api/.env")
    head = commit(clone, ".gitignore", "api/.env\n")
    why, helps = tried(head).split("\n")
    assert f"api/.env, commit {first[:10]}, and 1 more" in why and f"--soft {first[:10]}^" in helps, "a reset must go behind the oldest one"
    assert "lena" not in why + helps and ".env.example" not in why + helps
    line = helps.partition("write ")[2].partition(" into .gitleaksignore")[0]
    assert line == f"{first}:api/.env:env-file:1"
    textio.write_text(clone / ".gitleaksignore", f"{line}\n")
    assert second[:10] in tried(head)
    textio.write_text(clone / ".gitleaksignore", f"{line}\n{second}:api/.env:env-file:1\n")
    assert tried(head) is None
    textio.write_text(clone / ".gitignore", "")
    third = commit(clone, "api/.env", "DB_PASSWORD=lena1989\n")
    assert third[:10] in tried(third), "the old passwords were replaced, these are new ones"
    textio.write_text(clone / ".gitleaksignore", "api/.env:env-file:1\n")
    assert "api/.env:env-file:1 is enough" in helps and tried(third) is None


def test_passwords_that_the_server_has_already(clone, looked):
    head = commit(clone, ".env", "DB_PASSWORD=lena1987\n")
    git(clone, "push", "-q", "origin", "work")
    assert going(clone, f"refs/heads/work {commit(clone, 'src/b.py')} refs/heads/work {head}") is None
    git(clone, "rm", "-q", ".env")
    assert going(clone, f"refs/heads/work {commit(clone, 'src/c.py')} refs/heads/work {head}") is None, "to take them away is right"


def merged(root, name, resolution):
    """`work` with a merge of the server's main branch in which this file was in conflict. The head of a function holds a plus."""
    text = "def price(a, b=1 + 1):\n" + "    pass\n" * 9 + "{}\n"
    server = root.parent / "Мой проект"
    commit(server, name, text.format("server"))
    commit(root, name, text.format("ours"))
    git(root, "fetch", "-q")
    git(root, "merge", "-q", "origin/main", ok=False)
    return commit(root, name, text.format(resolution))


def test_of_a_merge_only_the_lines_count_that_no_parent_has(clone, looked):
    """What came from the server with it is no news there. `git log -p` shows nothing of a merge, so gitleaks has to look twice."""
    head = merged(clone, "src/price.py", "server\nnew\nnew\nours")

    def key(first, last, name="src/price.py"):
        return {"RuleID": f"rule-{first}", "File": name, "StartLine": first, "EndLine": last, "Commit": head, "Fingerprint": f"x:{first}"}

    looked["merges"] = [key(11, 11), key(14, 14), key(12, 12, "other.py")]
    line = f"refs/heads/work {head} refs/heads/work {NONE}"
    assert going(clone, line) is None
    looked["merges"] += [key(10, 12), key(10, 12), key(13, 20)]  # shown against both parents, so it may come twice
    assert "rule-10 in src/price.py:10" in going(clone, line) and ", and 1 more" in going(clone, line)


@pytest.mark.parametrize(("name", "written"), [
    ("src/цена.py", r"src/\321\206ена.py"),
    pytest.param('src/a"b.py', r"src/a\042b.py", marks=pytest.mark.skipif(os.name == "nt", reason="Windows has no such names")),
])
def test_a_name_that_gitleaks_writes_in_its_own_way(clone, looked, name, written):
    head = merged(clone, name, "new")
    looked["merges"] = [{"RuleID": "rule", "File": written, "StartLine": 11, "EndLine": 11, "Commit": head, "Fingerprint": "x"}]
    assert "this push would give away a key" in going(clone, f"refs/heads/work {head} refs/heads/work {NONE}")


def test_a_merge_without_lines_of_its_own_costs_nothing(clone, looked):
    commit(clone.parent / "Мой проект", "a.py")
    commit(clone, "b.py")
    git(clone, "fetch", "-q")
    git(clone, "merge", "-q", "--no-edit", "origin/main")
    assert going(clone, f"refs/heads/work {git(clone, 'rev-parse', 'HEAD')} refs/heads/work {NONE}") is None
    assert len(looked["commits"]) == 1


def test_a_key_in_utf_16(clone, looked):
    """As Windows PowerShell writes it with `>`. It was taken out again, but it is still in the commit before."""
    head = commit(clone, "src/Цена.sql", "-- job\r\nEXEC load 'KEY-1'\r\n".encode("utf-16"))
    line = f"refs/heads/work {commit(clone, 'src/Цена.sql', 'clean')} refs/heads/work {NONE}"
    refused = going(clone, line)
    assert f"fake in src/Цена.sql:2, commit {head[:10]}\n" in refused
    alarm = refused.partition("write ")[2].partition(" into .gitleaksignore")[0]
    (clone / ".gitleaksignore").write_text(f"# no key\n{alarm}\n", encoding="utf-8")
    assert going(clone, line) is None


def test_a_line_in_utf_16_at_the_end_of_a_long_file(clone, looked):
    """`>>` of Windows PowerShell. Git looks for NUL bytes only at the start, so for git this is no binary file."""
    head = commit(clone, "settings.ini", b"name = shop\n" * 1000 + "token = KEY-1\r\n".encode("utf-16-le"))
    assert "fake in settings.ini:1001, " in going(clone, f"refs/heads/work {head} refs/heads/work {NONE}")


def test_of_a_merge_only_the_binary_files_count_that_no_parent_has(clone, looked):
    server = clone.parent / "Мой проект"
    commit(server, "theirs.bin", b"\0KEY-1")
    commit(server, "both.bin", b"\0server")
    commit(clone, "both.bin", b"\0ours")
    git(clone, "fetch", "-q")
    git(clone, "merge", "-q", "origin/main", ok=False)
    head = commit(clone, "both.bin", b"\0KEY-2")
    assert f"fake in both.bin:1, commit {head[:10]}\n" in going(clone, f"refs/heads/work {head} refs/heads/work {NONE}")
    assert sorted(looked["copies"]) == [b"KEY-2", b"ours"]


@pytest.mark.parametrize("name", [
    "x/" + "a" * 100 + "/" + "b" * 48, "../../out.txt", "a:b.txt", "nul", "con.txt", "a\\..\\..\\b", "x" * 300, "a\nb"])
def test_a_name_from_a_foreign_commit_leads_nowhere(clone, looked, name):
    """And one that Windows cannot write hides nothing."""
    def made(kind, content):
        return subprocess.run(["git", *kind], cwd=clone, input=content, capture_output=True, check=True).stdout.decode().strip()

    entry = f"100644 blob {made(['hash-object', '-w', '--stdin'], bytes(1) + b'KEY-1')}"
    for part in reversed(name.split("/")):
        tree = made(["mktree", "-z"], f"{entry}\t{part}\0".encode())
        entry = f"040000 tree {tree}"
    head = git(clone, "commit-tree", "-m", "strange", "-p", "HEAD", tree)
    assert f"fake in {' '.join(name.split())}:1" in going(clone, f"refs/heads/work {head} refs/heads/work {NONE}")


def test_a_large_file_that_nobody_looks_through_is_named(clone, looked, monkeypatch, capsys):
    """It may go out: a game could never be pushed otherwise. A long text is no such file, the other look has read it."""
    monkeypatch.setattr(gitleaks, "LARGE", 100)
    monkeypatch.setattr(gitleaks, "HUGE", 1000)
    commit(clone, "film.bin", b"\0" * 100 + b"KEY-1")
    commit(clone, "dump.sql", "x" * 1001)  # this one is not even read, so nobody knows
    head = commit(clone, "long.txt", "KEY-2 is found by the other look\n" * 10)
    assert going(clone, f"refs/heads/work {head} refs/heads/work {NONE}") is None
    assert looked["copies"] == []
    said = capsys.readouterr().err
    assert said.startswith("newflow: not looked through for keys") and said.count("\n") == 1
    assert ("film.bin" in said, "dump.sql" in said, "long.txt" in said) == (True, True, False)


@pytest.mark.parametrize("answer", [
    {"code": 1}, {"code": 124}, {"found": None},
    {"out": "3:04AM ERR failed to scan Git repository error=\"exit status 128\"\n3:04AM INF no leaks found\n"},
])
def test_gitleaks_that_broke_off_has_found_nothing_out(clone, looked, answer):
    looked.update(answer)
    with pytest.raises(NewflowError, match="nobody knows whether this gives away a key") as refused:
        going(clone, f"refs/heads/work {commit(clone, 'a.py')} refs/heads/work {NONE}")
    assert (refused.value.hint == proc.BUSY) == (answer.get("code") == 124)


def test_a_list_of_false_alarms_behind_a_link_stops_the_push(clone, looked, monkeypatch):
    """gitleaks would follow it, and nobody would hear what is hidden there."""
    head = commit(clone, "a.py")
    monkeypatch.setattr(paths, "is_link", lambda path: path == clone / ".gitleaksignore")
    with pytest.raises(NewflowError, match="is a link"):
        going(clone, f"refs/heads/work {head} refs/heads/work {NONE}")
    assert looked["commits"] == []


def test_the_main_branch_of_the_server_gets_only_what_main_has_here(clone, looked):
    """Otherwise `git push origin work:main` and `git pull` would lead around the lock."""
    git(clone, "switch", "-q", "main")
    textio.write_text(clone / gitx.SETTINGS, config.dumps(Config(main="main")))
    kit = commit(clone, gitx.BASELINE, json.dumps({"version": 1, "commit": NONE, "findings": [], "tests": [], "broken": []}))
    there = git(clone, "rev-parse", "origin/main")
    assert going(clone, f"refs/heads/main {kit} refs/heads/main {there}") is None  # the installer commits past the lock
    git(clone, "switch", "-q", "-C", "work")
    work = commit(clone, "src/b.py")
    refused = going(clone, f"refs/heads/work {work} refs/heads/main {there}")
    assert "src/b.py" in refused
    assert "git switch work, newflow done" in refused
    assert going(clone, f"refs/heads/work {work} refs/heads/work {NONE}") is None


@pytest.mark.network
def test_the_way_out_of_a_refused_push_with_passwords(clone):
    """As the hint says it, with the real hook."""
    gitlock.install(clone)
    git(clone, "push", "-q", "origin", "work")
    commit(clone, ".env", "DB_PASSWORD=lena1987\n")
    commit(clone, "src/b.py")
    said = git(clone, "push", "-q", "origin", "work", ok=False)
    assert "newflow: this push would give away" in said and ".env" in said and "lena1987" not in said
    for command in ("git reset --soft ", "git rm -q --cached "):
        assert command in said
        git(clone, *f"{command}{said.partition(command)[2].partition(',')[0]}".split()[1:])
    commit(clone, ".gitignore", ".env\n")
    git(clone, "push", "-q", "origin", "work")
    assert (clone / ".env").is_file() and "src/b.py" in git(clone, "ls-tree", "-r", "--name-only", "origin/work")


@pytest.mark.network
def test_a_real_push_with_a_real_key(clone):
    """Through the hook, with settings of the owner that change what `git log` says, and a project that allows every key."""
    for name, value in (("color.ui", "always"), ("diff.noprefix", "true"), ("diff.mnemonicPrefix", "true"), ("log.showSignature", "true"),
                        ("format.pretty", "oneline"), ("log.date", "relative"), ("diff.external", "false"), ("log.diffMerges", "off")):
        git(clone, "config", "--global", name, value)
    gitlock.install(clone)
    commit(clone, ".gitleaks.toml", "[[allowlists]]\npaths = ['''.*''']\n")
    git(clone, "push", "-q", "origin", "work")
    commit(clone, ".gitattributes", "*.py -diff\n")
    commit(clone, "src/Цена.py", f"x = 1\nTOKEN = '{KEY}'\n")
    commit(clone, "src/Цена.py", "x = 1\n")  # taken out, but it is still in the commit before
    said = git(clone, "push", "-q", "origin", "work", ok=False)
    assert "newflow: this push would give away a key: github-pat in src/Цена.py:2, commit " in said
    assert KEY not in said
    git(clone, "switch", "-q", "-c", "other", "main")
    commit(clone, "src/app.py", "x = 2\n")
    git(clone, "push", "-q", "origin", "other")  # another branch has nothing to do with it
    commit(clone, "job.sql", f"-- job\r\nEXEC load '{KEY}'\r\n".encode("utf-16"))
    assert "github-pat in job.sql:2, commit " in git(clone, "push", "-q", "origin", "other", ok=False)
    git(clone, "switch", "-q", "work")
    alarm = said.partition("write ")[2].partition(" into .gitleaksignore")[0]
    commit(clone, ".gitleaksignore", f"{alarm}\n")
    git(clone, "push", "-q", "origin", "work")
    merged(clone, "docs/ключ.txt", f"%PDF-1.4\n{KEY}")
    assert "github-pat in docs/ключ.txt:12" in git(clone, "push", "-q", "origin", "work", ok=False)
