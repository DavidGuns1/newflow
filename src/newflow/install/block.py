"""The text that every chat starts with: a block in AGENTS.md, and a line in CLAUDE.md that leads Claude Code to it."""

import re
from pathlib import Path

from newflow import paths, textio
from newflow.brain import notes
from newflow.catalog import library
from newflow.config import Config
from newflow.errors import NewflowError
from newflow.hooks import asked
from newflow.ides import Piece

START, END = "<!-- newflow start -->", "<!-- newflow end -->"
IMPORT_START, IMPORT_END = "<!-- newflow import start -->", "<!-- newflow import end -->"  # others, because both files may be one
RULES = ".newflow/rules.md"  # one rule per line, written by `newflow promote`
LIMIT = 1500  # tokens
LANGUAGES = {"ru": "Russian", "en": "English"}


def pieces(root: Path, config: Config) -> list[Piece]:
    # There the hook brings the rules with the words of the owner, and the other chats must not see them
    if config.asked and asked.counting(root):
        return []
    agents, claude = _file(root, "AGENTS.md"), _file(root, "CLAUDE.md")
    found = [Piece("AGENTS.md", "block", render(root, config), START, END)]
    if agents != claude and not _imports(textio.read_text(claude) or ""):
        found.append(Piece("CLAUDE.md", "block", "@AGENTS.md\n", IMPORT_START, IMPORT_END))
    return found


def render(root: Path, config: Config) -> str:
    """Without the marks. Ponytail is left out while its library is not on this computer: nothing is downloaded here."""
    code = config.language
    if not re.fullmatch(r"[A-Za-z]{2,20}(-[A-Za-z]{2,8})?", code):
        raise NewflowError(f".newflow/config.toml: language: {code!r} is none", 'write a code such as "ru" or "en"')
    own = textio.read_text(Path(__file__).parents[1] / "data" / "block.md") or ""
    lines = _lines(own.replace("{language}", LANGUAGES.get(code, f"the language `{code}`")))
    return "\n".join([*lines, *_rules(root), *_ponytail()]) + "\n"


def _rules(root: Path) -> list[str]:
    file = root / RULES
    if paths.is_link(file.parent) or paths.is_link(file):  # its text would go into a file under git
        raise NewflowError(f"{RULES} is behind a link, and the kit does not follow it", "put a real file in its place and repeat")
    rules = [line for line in _lines(textio.read_text(file) or "") if line]
    return ["", "Permanent rules of the owner:", *rules] if rules else []


def _ponytail() -> list[str]:
    version = library.active("ponytail")
    if version is None or any(finding.entry == "AGENTS.md" and not finding.weak for finding in library.findings("ponytail")):
        return []
    text = textio.read_text(paths.library("ponytail") / version / "AGENTS.md") or ""
    return ["", f"How to write code, from Ponytail {version} (https://github.com/DietrichGebert/ponytail, MIT):", "", *_lines(text.strip())]


def _lines(text: str) -> list[str]:
    """Without a line that is one of our marks: it would cut the block in two."""
    return [line.rstrip() for line in text.splitlines() if line.strip() not in (START, END)]


def _imports(text: str) -> bool:
    """Whether Claude Code finds AGENTS.md without our line. Not sure means no: a file that is imported twice is read once."""
    text = textio.drop_block(text, IMPORT_START, IMPORT_END)
    if text in ("AGENTS.md", "./AGENTS.md"):  # a symlink of the repository, which git for Windows writes as a text
        return True
    lines = text.splitlines()
    code = notes.code_lines(lines)
    return any(line.rstrip() in ("@AGENTS.md", "@./AGENTS.md") and number not in code for number, line in enumerate(lines))


def _file(root: Path, name: str) -> Path:
    """A link is followed only from one of the two files to the other: a foreign repository could lead it anywhere, also to a server."""
    file = root / name
    if not paths.is_link(file):
        return file
    target = file.readlink()
    if target not in (Path("AGENTS.md"), Path("CLAUDE.md")) or paths.is_link(root / target):
        raise NewflowError(f"{name} is a link to {target}, and the kit does not follow it", "put a real file in its place and repeat")
    return root / target
