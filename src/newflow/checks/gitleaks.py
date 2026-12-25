"""Keys and passwords: what the installation, the check of a change and the check before a push have in common when they ask gitleaks."""

import json
import os
import re
import tempfile
from collections.abc import Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from newflow import gitx, mask, paths, proc, textio, tools
from newflow.errors import NewflowError

LONGEST = 600  # seconds
LARGE = 5_000_000  # bytes; nobody looks through a larger file with NUL bytes, mostly a film or an archive, but it is named
HUGE = 50_000_000  # such a file is not even read
# Never with the `.gitleaks.toml` of the project: one line there could allow every key
ALL: Mapping[str, object] = {"extend": {"useDefault": True}}
ENV_FILE = re.compile(r"(.*\.env|\.env\..+)(?<!\.example)(?<!\.sample)(?<!\.template)(?<!\.dist)(?<!\.defaults)", re.IGNORECASE | re.DOTALL)
ENV_RULE = "env-file"  # in .gitleaksignore, behind the path: this one holds no passwords


def program(place: Path) -> str:
    """gitleaks, for a look into this folder. It follows a link in place of its list of false alarms: maybe to a server, where Windows
    introduces its user, and no note would name what is hidden there. No option of it prevents that."""
    if paths.is_link(place / ".gitleaksignore"):
        raise NewflowError(".gitleaksignore is a link, and nobody would hear what the file behind it hides",
                           "delete the link without looking behind it, false alarms belong into a plain file of that name; then repeat")
    return str(tools.gitleaks())


def ask(place: Path, what: Sequence[str], rules: Mapping[str, object] = ALL) -> list[dict[str, Any]]:
    """Everything that it finds, in its own words. NewflowError when it did not look at all of it."""
    with tempfile.TemporaryDirectory() as folder:
        settings, report = Path(folder, "settings.toml"), Path(folder, "report.json")
        textio.write_text(settings, textio.dump_toml(rules))
        done = proc.run([program(place), *what, "--config", str(settings), "--redact", "--no-banner", "--no-color",
                         "--exit-code", "0", "--report-format", "json", "--report-path", str(report)], place, timeout=LONGEST)
        if done.timed_out:
            raise NewflowError(f"nobody knows whether this gives away a key, gitleaks did not end within {LONGEST} s", proc.BUSY)
        # When its `git log` breaks off, gitleaks says ERR, finds nothing and ends with 0
        if done.code or not report.is_file() or re.search(r"^\S+ (?:ERR|FTL) ", done.out, re.MULTILINE):
            said = mask.end(" ".join(done.out.split()), 300)
            raise NewflowError(f"nobody knows whether this gives away a key, gitleaks broke off: {said}",
                               "correct what it says, then repeat")
        found: list[dict[str, Any]] = json.loads(report.read_text(encoding="utf-8"))
        return found


def contents(root: Path, blobs: Mapping[str, tuple[str, str]], skipped: list[str]) -> Iterator[tuple[str, str, bytes]]:
    """For `behind_nul`, from the ids of blobs with commit and path of each. The huge ones are only named, in `skipped`."""
    for blob, size in gitx.sizes(root, blobs).items():
        if size > HUGE:
            skipped.append(blobs[blob][1])
        elif found := gitx._object(root, blob):
            yield *blobs[blob], found[1]


def behind_nul(root: Path, files: Iterable[tuple[str, str, bytes]], skipped: list[str],
               rules: Mapping[str, object] = ALL, options: Sequence[str] = ()) -> list[dict[str, Any]]:
    """Keys in files with NUL bytes, given as commit (or ""), path and content. gitleaks gets copies without these bytes.

    Git shows no lines of such a file, and gitleaks cannot read UTF-16: Windows PowerShell writes it with `>` and adds it to any file
    with `>>`. What is too large for that is added to `skipped`.
    """
    places: list[tuple[str, str]] = []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        for commit, name, content in files:
            if b"\0" in content and len(content) > LARGE:
                skipped.append(name)
            elif b"\0" in content:
                copy = _copy(Path(folder, str(len(places))), name)
                copy.parent.mkdir(parents=True)
                copy.write_bytes(content.replace(b"\0", b""))
                places.append((commit, name))
        found = ask(Path(folder), ["dir", ".", *options], rules) if places else []
    alarms = allowed(root) if found else set()
    keys = []
    for key in found:
        commit, name = places[int(re.split(r"[\\/]", key["File"])[0])]
        everywhere = f"{name}:{key['RuleID']}:{key['StartLine']}"  # as gitleaks writes it: in any commit, or in this one
        here = f"{commit}:{everywhere}" if commit else everywhere
        if alarms.isdisjoint((everywhere, here)):
            keys.append({**key, "File": name, "Commit": commit, "Fingerprint": here})
    return keys


def env_files(root: Path, names: Iterable[str]) -> list[str]:
    """Those that hold passwords by their name. gitleaks knows the keys of services, not what people make up for their database."""
    found = sorted(name for name in names if ENV_FILE.fullmatch(name.rpartition("/")[2]))
    fine = allowed(root) if found else set()
    return [name for name in found if env_print(name) not in fine]


def env_print(name: str) -> str:
    """The line for .gitleaksignore, in the form of gitleaks."""
    return f"{name}:{ENV_RULE}:1"


def allowed(root: Path) -> set[str]:
    """The fingerprints in .gitleaksignore. In a foreign repository it may be a link to a server: nobody follows it."""
    file = root / ".gitleaksignore"
    lines = textio.read_text(file) if not paths.is_link(file) and file.is_file() else None
    return {line for line in map(str.strip, (lines or "").splitlines()) if line and not line.startswith("#")}


def _copy(folder: Path, name: str) -> Path:
    """Much like the path, for the rules of gitleaks. A foreign commit may name one that leads elsewhere, or that Windows cannot write."""
    plain = re.sub(r"[^\w./-]|\.{2,}", "_", name[-150:], flags=re.ASCII).lstrip("/")
    plain = re.sub(r"(^|/)(?=(?:con|prn|aux|nul|com\d|lpt\d)(?:[./]|$))", r"\1_", plain, flags=re.IGNORECASE)
    copy = Path(os.path.normpath(folder / plain))
    return copy if folder in copy.parents else folder / "_"
