"""What `git push` must not send: keys on any branch, and unchecked code to the main branch of a server."""

import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from newflow import gitx, paths
from newflow.checks import gitleaks
from newflow.errors import NewflowError
from newflow.guard import gitlock

# Whatever the owner has set for `git log`: gitleaks reads its text, and finds nothing in one that it does not understand
PLAIN = ("--no-color", "--pretty=medium", "--date=default", "--no-show-signature", "--no-ext-diff", "--no-textconv",
         "--src-prefix=a/", "--dst-prefix=b/")


def check(root: Path, main: str, remote: str, updates: Sequence[Sequence[str]]) -> str | None:
    """Why git must not send these updates: local ref, commit, ref on the server, what the server has there."""
    going = [(commit, target, there) for _, commit, target, there in updates if commit.strip("0")]  # zeros take something away
    for commit, target, _ in going:
        # What is on the main branch here has passed the lock; `git push origin work:main` has not
        if gitlock.is_main(target, main) and (refused := gitlock.check_update(root, "", commit, f"refs/heads/{main}")):
            return refused
    # Another server may be a private one, so only what this one has does not count. Without a name (an address) nothing is known of it
    known = [f"--remotes={remote}"] if re.fullmatch(r"[\w.-]+", remote) else []
    commits = ["--ignore-missing", *dict.fromkeys(commit for commit, _, _ in going), "--not", *known,
               *dict.fromkeys(there for _, _, there in going if there.strip("0"))]
    if not going or not gitx.git(root, "rev-list", "--max-count=1", *commits):
        return None
    found = keys(root, commits)
    if not found:
        return None
    key = found[0]
    more = f", and {len(found) - 1} more" if len(found) > 1 else ""
    return gitlock.refusal(
        f"this push would give away a key: {key['RuleID']} in {key['File']}:{key['StartLine']}, commit {key['Commit'][:10]}{more}",
        f"have it replaced where it was issued, git reset --soft {key['Commit'][:10]}^, take it out and commit again. "
        f"A false alarm: write {key['Fingerprint']} into .gitleaksignore")


def keys(root: Path, commits: Sequence[str]) -> list[dict[str, Any]]:
    """What gitleaks finds in these commits. `git log -p`, which it reads, shows nothing of a merge, so it looks at those once more.

    Then they are shown as they differ from each of their parents, and only the lines that no parent has are new to the server.
    """
    found = _look(root, commits)
    if own := _merged(root, commits):
        # gitleaks may write such a name differently
        quoted = {(commit, line) for commit, file, line in own if file.startswith('"') or not file.isascii()}
        for key in _look(root, ["--merges", "--diff-merges=separate", *commits]):
            lines = range(key["StartLine"], key["EndLine"] + 1)
            if any((key["Commit"], key["File"], line) in own or (key["Commit"], line) in quoted for line in lines) and key not in found:
                found.append(key)
    skipped: list[str] = []
    found += gitleaks.behind_nul(root, gitleaks.contents(root, _new_files(root, commits), skipped), skipped)
    if skipped:
        print(f"newflow: not looked through for keys, too large: {' '.join(gitlock._some(skipped).split())}", file=sys.stderr)
    return found


def _new_files(root: Path, commits: Sequence[str]) -> dict[str, tuple[str, str]]:
    """The blobs that these commits bring, with commit and path. Of a merge only what differs from all its parents."""
    ids = gitx.git(root, "rev-list", *commits)
    fields = iter(gitx.git(root, "diff-tree", "--stdin", "-r", "-c", "--root", "--no-renames", "-z", input=f"{ids}\n").split("\0"))
    places, commit = {}, ""
    for field in fields:
        if field.startswith(":"):  # ":mode mode id id status", for a merge with a colon, a mode and an id for every parent
            places[field.split(" ")[-2]] = commit, next(fields)  # the oldest commit comes last
        else:
            commit = field
    return places


def _merged(root: Path, commits: Sequence[str]) -> set[tuple[str, str, int]]:
    """Commit, file and number of every line that only a merge has."""
    own: set[tuple[str, str, int]] = set()
    mark, commit, file, number = "", "", "", 0  # 0: not inside a hunk
    # As gitleaks does it, from inside .git: there no .gitattributes of the project can declare a file binary
    said = gitx.git(paths.common_dir(root), "-c", "core.quotePath=false", "log", "--merges", "-p", "--cc", *PLAIN,
                    "--format=commit %H %P", *commits)
    for line in said.split("\n"):
        if line.startswith("commit "):
            _, commit, *parents = line.split(" ")
            mark, number = "+" * len(parents), 0
        elif line.startswith("diff --cc "):
            file, number = line.removeprefix("diff --cc "), 0
        elif line.startswith("@@@"):
            hunk = re.match(r"@@@+(?: -\d+(?:,\d+)?)+ \+(\d+)(?:,\d+)? @@@", line)
            if not hunk:
                raise NewflowError(f"nobody knows whether this push gives away a key, git shows a merge in an unknown way: {line[:100]}")
            number = int(hunk[1])
        elif number and "-" not in line[:len(mark)]:
            if line.startswith(mark):
                own.add((commit, file, number))
            number += 1
    return own


def _look(root: Path, commits: Sequence[str]) -> list[dict[str, Any]]:
    return gitleaks.ask(root, ["git", str(paths.common_dir(root)), f"--log-opts={' '.join([*PLAIN, *commits])}"])
