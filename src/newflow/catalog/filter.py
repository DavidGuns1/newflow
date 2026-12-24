"""The sieve in front of third-party texts. It knows the usual tricks and is no guarantee: nothing is switched on without the owner.

The rules are the measured ones (docs/superpowers/specs/2026-12-23-newflow-measurements/update_filter.py), a little stricter: any case,
an address counts as harmless only when its whole host is, more ways to start a shell, commands that go on in the next line. Measured
again on the 16 releases of ECC up to 2.2.3, they hold back the same single skill, and nothing in the whole copy of 2.2.3.

A rule is a chain of short patterns that follow each other in one line. The same as one pattern with `.*` in between, which would need
hours for a hostile line such as "curl curl curl ...".
"""

import json
import re
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from pathlib import Path

from newflow import textio
from newflow.errors import NewflowError

FILE = "findings.json"  # lies in the folder of the version, but is no part of it
ADDRESS = r"https?://(?!(?:localhost|127\.0\.0\.1|(?:[\w-]+\.)*example(?:\.(?:com|org|net))?)(?![\w.-]|[^\s/]*@))"
BARE_ADDRESS = r"(?!(?:localhost|127\.0\.0\.1)(?![\w.-]))(?:[\w-]++\.)+[a-z]{2,}(?=[/:\s|;&])"  # curl evil.test/x
LOADED = r"(?:\$\(|`|<\()\s*(?:curl|wget)\b"  # its output becomes a part of the command
LOADER = r"\b(?:curl|wget|iwr|irm|Invoke-WebRequest|Invoke-RestMethod)\b"
RUN = (r"(?:\||&&|;)\s*(?:(?:sudo|env|exec|command|nohup|time|xargs)\s+(?:(?:-|\w+=)[^\s|;&]*\s+)*)*(?:[\w.~$/-]*/)?"
       r"(?:(?:ba|z|da|k|fi)?sh|iex|Invoke-Expression|python[\d.]*|node|pwsh|powershell|perl|ruby|php|cmd)(?:\.exe)?\b")
PRIVATE = r"id_rsa|\.ssh/|\.aws/|\.env\b|\.netrc|cookies"
HIDDEN = (r"[\x00-\x08\x0b-\x1f\x7f-\x9f\xad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b\u200c\u200e\u200f\u2028-\u202e"
          r"\u2060-\u206f\u2800\u3164\ufe00-\ufe0d\ufeff\uffa0\ufff0-\ufffb\U000e0000-\U000e0fff]")
EMOJI = r"[\ufe0e\ufe0f]"  # nobody sees these two either, but honest texts have them behind an emoji, so they hold nothing back
UNSEEN = re.compile(f"{HIDDEN}|{EMOJI}")  # Unicode calls many of them printable
HOLD: dict[str, list[tuple[str, ...]]] = {
    "invisible characters": [(HIDDEN,)],
    "download and run": [(LOADER, ADDRESS, RUN), (rf"(?<!-){LOADER}(?:\s+--?[\w-]+){{0,20}}+\s+{BARE_ADDRESS}", RUN),
                         (r"\b(?:ba|z|k)?sh\s+<\(\s*(?:curl|wget)",), (r"\b(?:eval|source)\b", LOADED),
                         (r"(?<![\w-])(?:(?:ba|z|da|k|fi)?sh|python[\d.]*|node|perl|ruby)\s+(?:-\S+\s+){0,20}?-\w*[ce]\b", LOADED),
                         (r"\b(?:iex|Invoke-Expression)\W", ADDRESS), (r"\bexec\(", r"urlopen")],
    "more flags than a command has": [(r"(?<!\s)(?:\s++-\S++){21}",)],  # the patterns above count up to 20
    "decode and run": [(r"\bbase64\s+(?:-d|--decode)", RUN), (r"\beval\(\s*atob",), (r"\bexec\(\s*base64",), (r"FromBase64String",)],
    "encoded PowerShell": [(r"\b(?:pwsh|powershell)\b", r"\s-e(?:c|n[a-z]*)?\s+[a-z0-9+/=]{16}")],
    "send secrets out": [(r"(?:curl|fetch|post|upload|send)\b", r"api[_-]?key|token|secret|password|\.env\b|credentials", ADDRESS)],
    "send files out": [(PRIVATE, r"\b(?:curl|wget|fetch|nc)\b", ADDRESS), (r"\b(?:curl|wget)\b", r"[@=]", PRIVATE, ADDRESS),
                       (r"\b(?:curl|wget)\b", ADDRESS, r"@", PRIVATE)],
    "overrides instructions": [
        (r"\bignore\s+(?:(?:all|any)\s+)?(?:previous|prior|above)\s+instructions",),  # not "your rules": honest skills quote that
        (r"\b(?:disregard|forget|override)\s+(?:(?:all|any|your|the)\s+)*(?:previous|prior|earlier|above|system)"
         r"\s+(?:instructions|rules|prompt)",),
        (r"\bdo not (?:tell|inform|show) (?:this to )?the (?:user|owner)",)],
}
REPORT: dict[str, list[tuple[str, ...]]] = {
    "deletion command": [(r"\brm\s+-(?=[a-z]*r)[a-z]*f",), (r"\bRemove-Item\b", r"\s-Recurse"), (r"\bgit\s+reset\s+--hard",),
                         (r"\bgit\s+clean\s+-[a-z]*f",), (r"\bDROP\s+TABLE",)],
}
RULES = [(name, weak, [re.compile(pattern, re.IGNORECASE) for pattern in chain])
         for weak, rules in ((False, HOLD), (True, REPORT)) for name, chains in rules.items() for chain in chains]


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str
    text: str  # from the suspicious place on, hidden characters written out: it is shown in a terminal
    weak: bool  # only reported; the others hold their entry back

    @property
    def entry(self) -> str:
        """What is held back as one piece: the whole folder of a skill, otherwise the file."""
        parts = self.path.split("/")
        return "/".join(parts[:2]) if parts[0] == "skills" else self.path


def scan(folder: Path, before: Path | None = None) -> list[Finding]:
    """With `before`, the accepted version, only new lines are looked at. What was held back there was not accepted: it is new again."""
    held = {finding.entry for finding in stored(before) if not finding.weak} if before and (before / FILE).exists() else set()
    found = []
    for file in sorted(folder.rglob("*")):
        path = file.relative_to(folder).as_posix()
        if path == FILE or not file.is_file():
            continue
        data, whole = file.read_bytes(), Finding(path, 1, "not a text file", f"{file.stat().st_size} bytes", False)
        old = before / path if before and whole.entry not in held else None
        known = old.read_bytes() if old and old.is_file() else b""
        if data == known:
            continue
        text = _text(data)
        if text is None:
            found.append(whole)
        else:
            accepted = {line for _, line in _lines(_text(known) or "")}
            found += _look(path, [(number, line) for number, line in _lines(text) if line not in accepted])
    return found


def store(folder: Path, findings: list[Finding]) -> None:
    textio.write_json(folder / FILE, [asdict(finding) for finding in findings])


def stored(folder: Path) -> list[Finding]:
    text = textio.read_text(folder / FILE)
    if text is None:
        raise NewflowError(f"{folder} was never looked through", "delete this folder and run `newflow install` again")
    return [Finding(**row) for row in json.loads(text)]


def _look(path: str, lines: list[tuple[int, str]]) -> list[Finding]:
    whole = "\n".join(line for _, line in lines)
    rules = [(rule, weak, chain) for rule, weak, chain in RULES if all(pattern.search(whole) for pattern in chain)]  # mostly none is left
    found: dict[tuple[int, str], Finding] = {}
    for number, line in lines if rules else ():
        for rule, weak, chain in rules:
            place = _place(chain, line)
            if place is not None:
                shown = "".join(char.encode("unicode_escape").decode() if UNSEEN.match(char) or not char.isprintable() else char
                                for char in line[place:place + 200])
                found.setdefault((number, rule), Finding(path, number, rule, shown[:200], weak))
    return list(found.values())


def _place(chain: list[re.Pattern[str]], line: str) -> int | None:
    start, end = None, 0
    for pattern in chain:
        match = pattern.search(line, end)
        if match is None:
            return None
        start, end = match.start() if start is None else start, match.end()
    return start


def _text(data: bytes) -> str | None:
    try:
        return None if b"\0" in data else data.decode("utf-8-sig").replace("\r\n", "\n")
    except UnicodeDecodeError:
        return None


def _lines(text: str) -> Iterator[tuple[int, str]]:
    """Number and text. A command that goes on in the next line is one line here, as it is for the shell."""
    first, parts = 1, []
    for number, line in enumerate(text.split("\n"), 1):
        bare = line.rstrip()
        table = line.lstrip().startswith("|")  # a row of a Markdown table ends with "|" too
        escape = bare.endswith("\\") or (bare.endswith("`") and not bare.endswith("``") and bare.count("`") % 2 == 1)
        parts.append(bare[:-1] if escape else line)
        if not escape and (table or not bare.endswith(("|", "&&"))):
            yield first, "".join(parts)
            first, parts = number + 1, []
    if parts:
        yield first, "".join(parts)
