"""What a change consists of: the kind of every changed file, its changed lines of code, and what happened to its tests.

The path says what a file is. Its content can only make that milder: only comments changed, only types, only deletions. In doubt the
stricter kind stays: a wrong `code` costs a test, a wrong `docs` lets untested code through.
"""

import ast
import json
import re
import tomllib
import warnings
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, NamedTuple

from newflow import gitx
from newflow.checks.lexer import Token, doubtful, tokens
from newflow.config import Config


@dataclass(frozen=True)
class Change:
    path: str
    old_path: str | None
    status: str  # A, M, D, R
    kind: str  # code style markup settings migration test types deletion moved deps asset service docs comments unknown
    language: str  # python javascript typescript other, "" for what is no code
    lines: frozenset[int]  # changed lines with code in the new file
    tests: tuple[str, ...] = ()  # "removed: path::name", "disabled: ...", "rewritten: ...", "added: ..." for what says which tests run


@dataclass(frozen=True)
class _File:
    path: str
    data: bytes | None  # None: a project in the project
    text: str | None  # None: no text, or a link
    syntax: str  # for the lexer: the extension, or that of the program in the first line
    language: str
    kind: str


def collect(root: Path, old: str, new: str, cfg: Config) -> list[Change]:
    """Other rights alone are no change. `cfg` decides nothing: whoever edits it could declare code to be tests."""
    tested = {folder for tree in (old, new) for path in gitx.files(root, tree) if _has_test_name(path) for folder in _parents(path.lower())}
    older = _had_tests(root, old)
    pairs: list[tuple[_File | None, _File | None, gitx.FileDiff]] = []
    for diff in gitx.diff(root, old, new):
        before = None if diff.status == "A" else _file(root, old, diff.old_path or diff.path, diff.binary, tested)
        after = None if diff.status == "D" else _file(root, new, diff.path, diff.binary, tested)
        if before and after and (before.kind != after.kind or (_is_found(before) and not _is_found(after))):
            pairs += [(before, None, diff), (None, after, diff)]
        elif diff.status == "R" or (after and _STEERS.search(after.path)) or not (before and _is_same(before, after)):
            pairs.append((before, after, diff))
    tests = [(_units(before), _units(after)) if (before or after or _NO_FILE).kind == "test" else ({}, {}) for before, after, _ in pairs]
    arrived = {(unit.body, found) for (_, after, _), (olds, news) in zip(pairs, tests, strict=True) for name, unit in (news or {}).items()
               if after and unit.is_test and name not in (olds or {}) for found in {False, _is_found(after)}}
    changes = []
    for (before, after, diff), (olds, news) in zip(pairs, tests, strict=True):
        change = _change(before, after, diff)
        if change.kind == "test" or _STEERS.search(change.path):
            change = replace(change, tests=tuple(_what_happened(before, after, diff, olds, news, arrived)))
        else:
            was, now = _steering(before), _steering(after)
            if was != now:
                change = replace(change, tests=(_steered(was[0], now[0]),))
        if not older:  # a file that says which tests run can only turn off those that were there before
            change = replace(change, tests=tuple(line for line in change.tests if not line.startswith("added: ")))
        changes.append(change)
    return sorted(changes, key=lambda change: change.path)


def _steering(file: _File | None) -> tuple[str, Any]:
    """The table that says which tests run, after its name in the report. Both are empty when there is none."""
    name = _STEERING.get(file.path.rpartition("/")[2].lower()) if file else None
    found = table(file.path, file.text or "", name) if file and name else None
    return ("", None) if file is None or found is None else (f"{file.path}::{name}", found)


def _had_tests(root: Path, tree: str) -> bool:
    """Settings can give tests any name, so this says yes sooner than `_kind`: otherwise a new file could turn them off unseen."""
    files = gitx.files(root, tree)
    return any(_has_test_name(path) or _STEERS.search(path) or not _TEST_WORDS.isdisjoint(re.split("[^a-z0-9]+", path.lower()))
               for path in files) or any(_steering(_file(root, tree, path, False, set()))[0] for path in files
                                         if path.rpartition("/")[2].lower() in _STEERING)


def _steered(was: str, now: str) -> str:
    return f"{'added' if not was else 'rewritten' if now else 'removed'}: {now or was}"


def table(path: str, text: str, name: str) -> Any:
    """One table out of the settings of many programs, None: it is not there. When nobody can read the file, all of it counts."""
    try:
        if path.lower().endswith((".ini", ".cfg")):
            rows, inside = list[str](), False
            for row in text.splitlines():
                if row.startswith("["):
                    inside = row.startswith(f"[{name}")
                if inside and row.strip() and row.strip()[0] not in "#;":
                    rows.append(row.rstrip())
            return rows or None
        found = tomllib.loads(text) if path.lower().endswith(".toml") else json.loads(text or "{}")
        for word in name.split("."):
            found = found.get(word, {})
        return found or None
    except (ValueError, AttributeError, RecursionError):
        return text


def _change(before: _File | None, after: _File | None, diff: gitx.FileDiff) -> Change:
    file = after or before
    assert file
    kind, lines = file.kind, set[int]()
    if before and diff.status == "R" and _is_same(before, after):
        kind = "moved" if kind in _WITH_CODE and kind not in ("test", "types") else kind  # who imports it may look at the old place
    elif not after:
        kind = "deletion" if kind in _WITH_CODE and kind != "test" else kind
    elif kind in _WITH_CODE and after.text is not None:
        code = _code_lines(after)
        if not before:
            kind, lines = kind if code else "comments", code
        elif before.text is None or diff.binary:
            lines = code
        elif _program(before) == _program(after):
            kind = "comments"
        else:
            lines = code & _changed_lines(before.text, after.text, diff.added)
            has_types = kind == "code" and file.language in ("python", "typescript")
            if has_types and _program(before, types=False) == _program(after, types=False):
                kind = "types"
            elif kind == "code" and not lines and diff.removed and ("\r\n" in before.text) == ("\r\n" in after.text):
                kind = "deletion"
            lines = lines or code & diff.added
    elif before and _manifest(before) == _manifest(after) is not None:
        kind = "deps"
    old_path, status = (diff.old_path, diff.status) if before and after else (None, "A" if after else "D")
    return Change(file.path, old_path, status, kind, file.language, frozenset(lines))


def _is_same(before: _File, after: _File | None) -> bool:
    """Of a project in the project nobody knows it."""
    return after is not None and before.data is not None and (before.data, before.text) == (after.data, after.text)


def _changed_lines(before: str, after: str, added: frozenset[int]) -> set[int]:
    """By git. When the line ends of the whole file changed: the lines that the old file does not have, or not as often."""
    if ("\r\n" in before) == ("\r\n" in after):
        return set(added)
    known = Counter(before.replace("\r\n", "\n").split("\n"))
    changed = set()
    for number, line in enumerate(after.replace("\r\n", "\n").split("\n"), 1):
        known[line] -= 1
        if known[line] < 0:
            changed.add(number)
    return changed


def _code_lines(file: _File) -> set[int]:
    documentation: set[int] = set()
    if file.syntax in _PYTHON and (tree := _tree(file)):
        for text in _docstrings(tree):
            documentation.update(range(text.lineno, (text.end_lineno or text.lineno) + 1))
    lines: set[int] = set()
    for token in tokens(file.text or "", file.syntax):
        if token.kind not in ("comment", "space", "newline") and not (token.kind == "string" and token.line in documentation):
            lines.update(range(token.line, token.line + token.text[:-1].count("\n") + 1))
    return lines


# --- the kind of a file, by its path -----------------------------------------------------------------------------------


def word_set(words: str) -> frozenset[str]:
    return frozenset(words.split())


def is_code(path: str) -> bool:
    """By the ending of its name, for those who do not look into the file."""
    return path.lower().rpartition(".")[2] in _CODE


_PYTHON = word_set("py pyw pyi")
_SCRIPTS = {**dict.fromkeys(word_set("js jsx mjs cjs"), "javascript"), **dict.fromkeys(word_set("ts tsx mts cts"), "typescript")}
_CODE = word_set("py pyw js jsx mjs cjs ts tsx mts cts vue svelte astro go java kt kts scala groovy rs rb php cs vb fs fsx swift m mm c h "
                 "cc cpp cxx hh hpp hxx dart lua pl pm r jl ex exs erl hs ml mli clj cljs cljc elm nim zig d pas sol cu cuda glsl vert "
                 "frag hlsl wgsl coffee sh bash zsh fish ksh ps1 psm1 bat cmd awk")
_KINDS = {
    "code": _CODE,
    "style": word_set("css scss sass less styl pcss postcss"),
    "markup": word_set("html htm xhtml hbs handlebars mustache ejs erb haml slim pug jade njk liquid twig jinja jinja2 j2 tmpl tpl gohtml "
                       "cshtml razor jsp mdx"),
    "settings": word_set("yaml yml toml ini cfg conf json jsonc json5 xml plist properties env graphql gql proto"),
    "asset": word_set("png jpg jpeg gif webp avif ico bmp tif tiff svg eps psd ai fig sketch woff woff2 ttf otf eot mp3 mp4 webm wav ogg "
                      "m4a mov avi flac pdf"),
    "docs": word_set("md markdown rst adoc asciidoc"),
}
_WITH_CODE = ("code", "style", "markup", "settings", "migration", "types", "test")  # may hold comments
# Nothing below them is generated or a test only because of its folder; in `pages` of Next.js the folders are the address
_SOURCES = word_set("src app lib source sources internal cmd pkg pages")
_FOREIGN = word_set("dist build vendor node_modules bower_components third_party third-party")
_TEST_FOLDERS = word_set("test tests e2e cypress playwright")
_TEST_WORDS = _TEST_FOLDERS | {"spec", "specs"}
TOOL_FOLDERS = word_set(".github .gitlab .gitea .circleci .buildkite .husky .devcontainer .vscode .idea .fleet .zed .claude .codex "
                        ".cursor .opencode .agents .agent .gemini .windsurf .kiro .antigravity .newflow .storybook .changeset .config "
                        ".yarn .cargo .mvn .semgrep .obsidian")
_DOCUMENTS = word_set("readme changelog license licence notice authors contributors contributing copying security code_of_conduct history")
_ARTICLES = word_set("docs doc content posts blog articles pages wiki notes")
_LOCK = re.compile(r"(?:package-lock|npm-shrinkwrap|packages\.lock)\.json|pnpm-lock\.yaml|bun\.lockb|[\w.-]+\.lock|go(?:\.work)?\.sum"
                   r"|gradle\.lockfile|(?:requirements|constraints)[\w.-]*\.(?:txt|in)")
_TOOL = re.compile(
    r"(?:[\w-]+\.)?(?:docker|container)file(?:\.[\w.-]+)?|(?:docker-)?compose[\w.-]*\.ya?ml|(?:gnu)?makefile|[\w.-]+\.(?:mk|cmake|gradle)"
    r"|cmakelists\.txt|justfile|procfile|jenkinsfile|vagrantfile|rakefile|gemfile|podfile|brewfile|pipfile|codeowners|pom\.xml|gradlew(?:\.bat)?"
    r"|[\w-]+\.gradle\.kts|gradle\.properties|mvnw(?:\.cmd)?|(?:ts|js|pyright)config[\w.-]*\.json|(?:package|composer|deno|nx|turbo|lerna|biome|vercel"
    r"|firebase|renovate|components|tslint|opencode)\.jsonc?|(?:pyproject|cargo|ruff|uv|poetry|clippy|rustfmt|netlify|fly|wrangler)\.toml|go\.(?:mod|work)"
    r"|(?:tox|pytest|mypy)\.ini|setup\.(?:py|cfg)|noxfile\.py|(?:gulp|grunt)file\.\w+|pnpm-workspace\.yaml|(?:mkdocs|codecov)\.ya?ml"
    r"|(?:vite|vitest|webpack|rollup|rspack|rsbuild|esbuild|tsup|tsdown|jest|karma|playwright|cypress|eslint|prettier|stylelint|commitlint|lint-staged"
    r"|tailwind|postcss|babel|metro|next|nuxt|svelte|astro|knip|uno|unocss|drizzle|docusaurus)\.config\.\w+")
_OTHER_TOOL = re.compile(r"[\w-]+\.config\.[cm]?[jt]s")
_TEST_NAME = re.compile(
    r"tests?\.(?:pyw?|[cm]?[jt]sx?)|test_.*\.pyw?|.*_test\.(?:pyw?|go|dart|exs|cc|cpp|c|rb|lua|php)|.*_spec\.(?:rb|lua)|.*[._-](?:test|spec|cy|e2e)\.[cm]?[jt]sx?"
    r"|(?-i:Test[A-Z_]\w*|\w*(?:Test|Tests|TestCase|Spec|[a-z]IT))\.(?:java|kt|scala|groovy|cs|swift|php|vb)", re.IGNORECASE)
_PROGRAM = re.compile(rb"#!(?:.{0,99}?\b(?:(python)|(node|deno|bun)|(ruby)|((?:ba|z|da|k|a)?sh)\b))?")
# Which tests run: these files as a whole, and one table in the settings of many programs
_STEERS = re.compile(r"(?:^|/)(?:conftest\.py|\.?pytest\.ini|(?:vite|vitest|jest|playwright)\.config\.[^/]+)$", re.IGNORECASE)
_STEERING = {"pyproject.toml": "tool.pytest", "package.json": "jest", "tox.ini": "pytest", "setup.cfg": "tool:pytest"}
_TEST_LIBRARY = re.compile(r"@(?:Parameterized|Repeated)?Test\b|\[(?:Fact|Theory|Test)|\bTestCase\b|XCTest|PHPUnit|junit|kotest|scalatest"
                           r"|minitest|RSpec|\bTEST(?:_[FP])?\(|package:test|flutter_test|import Testing", re.IGNORECASE)


def _file(root: Path, tree: str, path: str, binary: bool, tested: set[str]) -> _File:
    data = gitx.read(root, tree, path)
    is_link = binary and data is not None and gitx.git(root, "ls-tree", "-z", "--full-tree", tree, "--", path).startswith("120000")
    text = None if data is None or b"\0" in data or is_link else data.decode("utf-8", "surrogateescape")
    name = path.rpartition("/")[2].lower()
    syntax = name.rpartition(".")[2] if "." in name.strip(".") else "env" if name.startswith(".env") else ""
    program = _PROGRAM.match(data or b"") if syntax in ("", "txt") else None
    if program:
        syntax = ("script", "py", "js", "rb", "sh")[program.lastindex or 0]
    language = "python" if syntax in _PYTHON else _SCRIPTS.get(syntax, "other" if program or syntax in _CODE else "")
    file = _File(path, data, text, syntax, language, "deps")
    return file if data is None else replace(file, kind=_kind(file, tested))


def _kind(file: _File, tested: set[str]) -> str:
    *folders, name = file.path.lower().split("/")
    is_code, syntax = bool(file.language), file.syntax
    has_sources = not _SOURCES.isdisjoint(folders)
    if _LOCK.fullmatch(name) or (folders[-1:] == ["requirements"] and syntax in ("txt", "in")):
        return "deps"
    if re.search(r"\.min\.(?:m?js|css)$|\.map$", name) or any(
            folder in _FOREIGN and (_SOURCES | _TEST_FOLDERS).isdisjoint(folders[:i]) for i, folder in enumerate(folders)):
        return "asset"
    if name.partition(".")[0] in _DOCUMENTS and (syntax in _KINDS["docs"] or syntax in ("", "txt")):
        return "docs"
    if _is_test(file, folders, name, tested):
        return "test"
    if name.startswith(".env"):
        return "service" if re.search(r"\.(?:example|sample|template|dist)$", name) else "settings"
    hidden = any(folder.startswith(".") for folder in folders)
    if (not TOOL_FOLDERS.isdisjoint(folders) or _TOOL.fullmatch(name) or (_OTHER_TOOL.fullmatch(name) and not has_sources)
            or (name.startswith(".") and (not is_code or re.match(r"\.[\w-]+rc\.", name))) or (hidden and not is_code)):
        return "service"
    if folders[:1] == ["brain"] and not is_code:
        return "docs"
    if re.search(r"\.d\.[cm]?ts$|\.pyi$", name):
        return "types"
    if syntax in ("sql", "prisma") or not {"migrations", "migration", "alembic"}.isdisjoint(folders) or "db/migrate/" in file.path.lower():
        return "migration"
    if syntax == "txt" or syntax in _KINDS["docs"]:
        if (has_sources and _ARTICLES.isdisjoint(folders)) or not {"prompts", "templates"}.isdisjoint(folders):
            return "settings"  # the program reads it: a prompt, a letter
        return "unknown" if syntax == "txt" else "docs"
    kind = "code" if is_code else next((kind for kind, extensions in _KINDS.items() if syntax in extensions), "unknown")
    is_data_of_a_text = kind == "settings" and (_SOURCES - {"pages"}).isdisjoint(folders) and not {"docs", "doc"}.isdisjoint(folders)
    return "unknown" if is_data_of_a_text else kind


def _is_test(file: _File, folders: list[str], name: str, tested: set[str]) -> bool:
    """Known gap: one file named like a test makes a test of everything in its folder `tests`, also below `src`."""
    if name == "conftest.py":
        return True
    for i, folder in enumerate(folders):
        if folder in ("__tests__", "__mocks__", "__snapshots__", "testdata") or (folders[i - 1:i] == ["src"] and folder in (
                "test", "androidtest", "integrationtest", "testfixtures")):
            return True
        if folder.rpartition(".")[2] in _TEST_FOLDERS and _SOURCES.isdisjoint(folders[:i]):  # Shop.Tests of .NET too
            return True
        if (folder in _TEST_FOLDERS or folder in ("spec", "specs")) and "/".join(folders[:i + 1]) in tested:
            return True
    if not _has_test_name(file.path) or "src/main/" in file.path:
        return False
    if file.language in ("python", "javascript", "typescript"):
        return any(unit.is_test for unit in (_units(file) or {}).values())
    return name.endswith("_test.go") or bool(_TEST_LIBRARY.search(file.text or ""))


def _has_test_name(path: str) -> bool:
    return bool(_TEST_NAME.fullmatch(path.rpartition("/")[2]))


def _is_found(file: _File) -> bool:
    """Do runners of tests collect it, or read it, because of its name?"""
    return (file.kind == "test" and _has_test_name(file.path)) or bool(_STEERS.search(file.path))


def _parents(path: str) -> Iterator[str]:
    while path := path.rpartition("/")[0]:
        yield path


# --- what stays of a file without its comments, or without its types ---------------------------------------------------

_LINES = word_set("yaml yml ini cfg conf properties env")
_CLEAR_LINE = re.compile(r"\s*+(?:$|[-#;\[\]{}]|[^\s:=][^:=]*+[:=])")
_TEXT_GOES_ON = re.compile(r"[|>][-+\d]*+\s*+(?:#.*+)?$|\\$")
_KEEPS_LINE_ENDS = ("sh", "bash", "zsh", "rb", "sql", "env")  # there they are a part of the program
_KNOWN = word_set("go java rs rb css scss less sql sh bash zsh html htm vue svelte xml svg")  # their comments
_MARKS = word_set("html htm vue svelte xml svg")
_NO_BREAK_BEFORE = ("++", "--", "=>", "!", "as", "satisfies")
_NO_BREAK_AFTER = ("return", "throw", "break", "continue", "yield", "async", "type", "interface", "declare", "abstract", "namespace",
                   "module")


def _program(file: _File, types: bool = True) -> object:
    """Equal for two versions that differ in comments and in spaces without a meaning only; the text itself when nobody can tell."""
    text, syntax = file.text or "", file.syntax
    if syntax not in _KEEPS_LINE_ENDS:
        text = text.replace("\r\n", "\n")
    try:
        if syntax in _PYTHON:
            return _python_program(file, types)
        if syntax == "json":
            return json.loads(text, object_pairs_hook=lambda pairs: ("object", pairs), parse_int=_number, parse_float=_number)
        if syntax == "toml":
            return repr(tomllib.loads(text))
    except (ValueError, RecursionError):
        return file.text
    if syntax in _LINES:
        return _lines(text) or file.text
    has_exact_spaces = syntax in _MARKS and re.search(r"<pre\b|white-space|xml:space", text, re.IGNORECASE)
    if doubtful(text, syntax) or has_exact_spaces or not (syntax in _KNOWN or syntax in _SCRIPTS):
        return file.text
    return _script_program(text, syntax, types) if syntax in _SCRIPTS else _known_program(text, syntax)


def _number(text: str) -> tuple[str, str]:
    return "number", text


def _lines(text: str) -> list[str] | None:
    """Of YAML, INI and the like. None where a text may go on for several lines: then a # may belong to it."""
    lines = text.split("\n")
    if any(line.count('"') % 2 or line.count("'") % 2 or not _CLEAR_LINE.match(line) or _TEXT_GOES_ON.search(line) for line in lines):
        return None
    return [line for line in lines if not re.match(r"\s*+(?:#\s|#?$)", line)]


def _known_program(text: str, syntax: str) -> list[str]:
    left: list[str] = []
    gap = ""
    for token in tokens(text, syntax):
        if token.kind == "comment":
            gap += "\n" if "\n" in token.text else "/**/"
        elif token.kind in ("space", "newline"):
            gap += token.text
        else:
            if left and syntax not in ("java", "rs"):
                left.append(_meaning(gap, syntax))
            left.append(token.text)
            gap = ""
    return [*left, "\r"] if "\r" in gap.partition("\n")[0] else left


def _meaning(gap: str, syntax: str) -> str:
    """Of the spaces and comments between two tokens: the end of the line and the indent of the next one, or a space."""
    line, line_end, rest = gap.partition("\n")
    if syntax == "go":
        return line_end
    if not line_end:
        spaces = gap.replace("/**/", "")
        return (spaces if syntax in _MARKS else " ") if spaces else gap
    return line[-1:].strip(" \t/") + line_end + rest.rpartition("\n")[2].replace("/**/", "")


def _script_program(text: str, syntax: str, types: bool) -> list[str]:
    code: list[Token] = []
    breaks = set()  # tokens that begin a line
    for token in tokens(text, syntax):
        if token.kind not in ("comment", "space", "newline"):
            code.append(token)
        elif token.kind != "space" and re.search(r"[\n\r\u2028\u2029]", token.text):
            breaks.add(len(code))
    # A line break can end a statement: after return, before ++
    ends = {i for i in breaks if 0 < i < len(code) and (code[i - 1].text in _NO_BREAK_AFTER or code[i].text in _NO_BREAK_BEFORE)}
    left = range(len(code)) if types or syntax not in ("ts", "tsx", "mts", "cts") else without_declarations(code, breaks)
    return [f"\n{code[i].text}" if i in ends else code[i].text for i in left]


def without_declarations(code: list[Token], breaks: set[int]) -> list[int]:
    """Of TypeScript: without whole statements that only the type checker reads. What does not clearly begin and end stays."""
    if any(token.kind == "op" and token.text == "@" for token in code):  # frameworks read the types of decorated classes
        return list(range(len(code)))
    pairs, left, i = brackets(code), list[int](), 0
    while i < len(code):
        end = _end_of_declaration(code, breaks, pairs, i) if not i or code[i - 1].text in (";", "{", "}") else 0
        if end and left and end < len(code) and code[left[-1]].text == "}" and (code[end].kind != "name" or code[end].text in _OPERATORS):
            end = 0  # the next line may go on after `a = {}`, and a declaration between them ends that
        if not end:
            left.append(i)
        i = end or i + 1
    return left


_OPERATORS = ("in", "of", "instanceof", "as", "satisfies")
_AMBIENT = ("const", "let", "var", "function", "class", "abstract", "namespace", "module", "global")
_GOES_ON_AFTER = ("=", "|", "&", "?", ":", "=>", "<", ",", "extends")  # at the end of a line
_GOES_ON_WITH = ("=", "|", "&", "?", ":", ">", ",", "extends")  # at the begin of the next one


def _end_of_declaration(code: list[Token], breaks: set[int], pairs: dict[int, int], i: int) -> int:
    """Behind `interface A {...}`, `type A = ...;`, `import type ...;`, `declare ...`. 0: nothing like that, or its end is not clear."""
    words = [""] * 5
    for at, token in enumerate(code[i:i + 5]):
        if at and i + at in breaks and token.text != "{":
            break
        words[at] = token.text if token.kind in ("name", "op") else '"'
    names = [bool(re.match(r"[^\W\d]|\$", word)) for word in words]
    first = i
    if words[0] in ("import", "export") and words[1] == "type" and (
            words[2] in ("{", "*") or (words[0] == "import" and names[2] and words[2] != "from")):
        at = 1
    else:
        at = int(words[0] == "export")
        ambient = words[at] == "declare"
        at += ambient
        is_alias = words[at] == "type" and names[at + 1] and words[at + 1] not in _OPERATORS and words[at + 2] in ("=", "<")
        is_ambient = ambient and words[at] in _AMBIENT and words[at + 1] != "enum"
        if not (is_alias or is_ambient or (words[at] == "interface" and names[at + 1])):
            return 0
    has_body = words[at] in ("interface", "class", "abstract", "namespace", "module", "global")
    i += at + 1
    while i < len(code) and i - first < 300:  # a limit, so that hostile text does not take the square of the time
        text = code[i].text if code[i].kind in ("name", "op") else ""
        if text == ";":
            return i + 1
        if i in breaks and not (has_body and text == "{") and code[i - 1].text not in _GOES_ON_AFTER and text not in _GOES_ON_WITH:
            return 0
        if text in (")", "]", "}") or (text in ("(", "[", "{") and i not in pairs):
            return 0
        if text == "{" and has_body:
            return pairs[i] + 1 if code[i - 1].kind in ("name", "string") or code[i - 1].text == ">" else 0
        if text in ("(", "[", "{"):
            first += pairs[i] - i  # what is between brackets does not count
            i = pairs[i]
        i += 1
    return 0


def brackets(code: list[Token]) -> dict[int, int]:
    """Where each opening one is closed."""
    pairs: dict[int, int] = {}
    around: list[int] = []
    for i, token in enumerate(code):
        if token.kind == "op" and token.text in ("(", "[", "{"):
            around.append(i)
        elif token.kind == "op" and token.text in (")", "]", "}") and around:
            pairs[around.pop()] = i
    return pairs


_DEPENDENCIES = re.compile(r"[\w-]*dependenc[\w-]*|require(?:s|-dev)?|overrides|resolutions|packagemanager", re.IGNORECASE)


def _manifest(file: _File) -> object:
    """Without the tables of dependencies; None for other files."""
    name = file.path.rpartition("/")[2].lower()
    try:
        if name in ("package.json", "composer.json"):
            return _without_dependencies(json.loads(file.text or ""))
        if name in ("pyproject.toml", "cargo.toml", "pipfile"):
            return _without_dependencies(tomllib.loads(file.text or ""))
    except (ValueError, RecursionError):
        return file.data
    return None


def _without_dependencies(value: Any) -> Any:
    if not isinstance(value, dict):
        return value
    return {key: _without_dependencies(inner) for key, inner in value.items() if not _DEPENDENCIES.fullmatch(key)}


# --- Python, by its own parser -----------------------------------------------------------------------------------------

_Function = ast.FunctionDef | ast.AsyncFunctionDef
# They show docstrings or read annotations while the program runs
_READERS = word_set("fastapi starlette litestar blacksheep robyn ninja flask_restx flask_openapi3 pydantic pydantic_settings pydantic_ai "
                    "typer click cyclopts cappa tyro fire docopt jsonargparse sqlalchemy sqlmodel attr attrs cattr cattrs msgspec "
                    "marshmallow marshmallow_dataclass dacite strawberry graphene injector dependency_injector inject punq lagom wireup "
                    "dishka hydra omegaconf beartype typeguard fastmcp mcp agents langchain langchain_core langgraph llama_index crewai "
                    "autogen instructor dspy smolagents prefect dagster metaflow flytekit airflow discord nextcord hypothesis inspect "
                    "pydoc doctest")
_READING = word_set("__doc__ __annotations__ get_type_hints signature getdoc")


def _tree(file: _File) -> ast.Module | None:
    try:
        with warnings.catch_warnings():  # about "\d" and the like
            warnings.simplefilter("ignore")
            return ast.parse(file.data or b"")
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def _python_program(file: _File, types: bool) -> object:
    tree = _tree(file)
    if not tree:
        return file.text
    documentation = {id(text) for text in _docstrings(tree)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | _Function) and node.body and id(node.body[0]) in documentation:
            del node.body[0]
    program = tree if types or _reads_itself(tree) else _WithoutTypes().visit(tree)
    read = [token.text for token in tokens(file.text or "", "py")  # noqa and the like
            if token.kind == "string" and token.text.startswith("#")]
    return ast.dump(program), read


def _docstrings(tree: ast.Module) -> list[ast.stmt]:
    """Without examples that run as tests. None at all in a file that reads docstrings while the program runs."""
    if _reads_itself(tree):
        return []
    first = [node.body[0] for node in ast.walk(tree) if isinstance(node, ast.Module | ast.ClassDef | _Function) and node.body]
    return [node for node in first if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str) and ">>>" not in node.value.value]


def _reads_itself(tree: ast.Module) -> bool:
    for node in ast.walk(tree):
        match node:
            case ast.Import() if any(alias.name.partition(".")[0] in _READERS for alias in node.names):
                return True
            case ast.ImportFrom(module=str(name)) if name.partition(".")[0] in _READERS:
                return True
            case ast.Name(id=name) | ast.Attribute(attr=name) if name in _READING:
                return True
    return False


def _has_call(annotation: ast.expr | None) -> bool:
    parts = ast.walk(annotation) if annotation else ()
    return any(isinstance(part, ast.Call) or (isinstance(part, ast.Constant) and "(" in str(part.value)) for part in parts)


class _WithoutTypes(ast.NodeTransformer):
    """Without annotations in functions that have no decorator. All others stay: dataclasses and frameworks read them."""

    in_function = False

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.AST:
        return node if node.decorator_list else self.visit_inside(node, False)

    def visit_FunctionDef(self, node: _Function) -> ast.AST:
        if node.decorator_list:
            return node
        node.returns = node.returns if _has_call(node.returns) else None
        for argument in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs, node.args.vararg, node.args.kwarg):
            if argument and not _has_call(argument.annotation):
                argument.annotation = None
        return self.visit_inside(node, True)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_inside(self, node: ast.AST, in_function: bool) -> ast.AST:
        outside, self.in_function = self.in_function, in_function
        self.generic_visit(node)
        self.in_function = outside
        return node

    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AST:
        if self.in_function and not _has_call(node.annotation):
            if node.value:
                return ast.Assign(targets=[node.target], value=node.value, type_comment=None)
            node.annotation = ast.Constant(None)  # `a: int` alone does something: it makes `a` a local name
        return node

    def visit_ImportFrom(self, node: ast.ImportFrom) -> ast.AST | None:
        is_typing = node.level == 0 and node.module in ("typing", "typing_extensions", "collections.abc")
        return None if is_typing and not any(alias.asname or alias.name == "*" for alias in node.names) else node


# --- what happened to the tests ----------------------------------------------------------------------------------------


class _Unit(NamedTuple):
    is_test: bool
    is_frame: bool  # a suite, a class or the file itself: something new in it changes no test
    off: bool
    body: tuple[str, ...]


_NO_FILE = _File("", None, None, "", "", "")
_OFF = re.compile(r"(?:attr|id|arg)='(?:skip|skip[Ii]f|skipUnless|skipTest|xfail|expectedFailure|importorskip)'")
_OFF_ELSEWHERE = re.compile(r"(?:mark)?(?:test)?skip(?:now|f|ped|test)?|ignored?|disabled|pending|xit|xdescribe|fdescribe|fit",
                            re.IGNORECASE)
_SUITES = ("describe", "context", "suite", "fdescribe", "xdescribe")
_CASES = ("it", "test", "specify", "fit", "xit", "xtest", "xspecify")
_SWITCHES = ("skip", "only", "todo", "fixme", "fails", "failing", "skipIf", "runIf")
_VARIANTS = ("each", "for", "concurrent", "sequential", "serial", "parallel", "shuffle", *_SUITES)


def _what_happened(before: _File | None, after: _File | None, diff: gitx.FileDiff, old: dict[str, _Unit] | None,
                   new: dict[str, _Unit] | None, arrived: set[tuple[tuple[str, ...], bool]]) -> Iterator[str]:
    path = (after or before or _NO_FILE).path
    if _STEERS.search(path):
        yield _steered(before.path if before else "", after.path if after else "")
    elif after is None and not any(unit.is_test for unit in (old or {}).values()):
        yield f"removed: {path}"
    elif old is None or new is None:
        if after and _switched_off(after) > _switched_off(before):
            yield f"disabled: {path}"
        elif before and (diff.removed or diff.binary):
            yield f"rewritten: {path}"
    else:
        for name, unit in old.items():
            now, place = new.get(name), f"{path}::{name}" if name else path
            if now is None:
                if before and unit.is_test and (unit.body, _is_found(before)) not in arrived:
                    yield f"removed: {place}"
            elif now.is_test and now.off and not unit.off:
                pass  # disabled, see below
            elif unit.body != now.body and (not unit.is_frame or (diff.removed and Counter(unit.body) - Counter(now.body))):
                yield f"rewritten: {place}"
        for name, now in new.items():
            if now.is_test and now.off and not (name in old and old[name].off):
                yield f"disabled: {path}::{name}"


def _switched_off(file: _File | None) -> int:
    found = tokens(file.text or "", file.syntax) if file and file.language else []
    return sum(token.kind == "name" and bool(_OFF_ELSEWHERE.fullmatch(token.text)) for token in found)


def _units(file: _File | None) -> dict[str, _Unit] | None:
    """Tests, helpers and suites by name, "" for the rest of the file. None: nobody can tell."""
    if file is None:
        return {}
    if file.language in ("javascript", "typescript") and file.text is not None:
        return _script_units([token for token in tokens(file.text, file.syntax) if token.kind not in ("comment", "space", "newline")])
    tree = _tree(file) if file.language == "python" else None
    try:
        return dict(_python_units(tree.body, "", False)) if tree else None
    except RecursionError:
        return None


def _python_units(body: list[ast.stmt], name: str, off: bool) -> Iterator[tuple[str, _Unit]]:
    own = [node for node in body if not isinstance(node, ast.ClassDef | _Function | ast.Import | ast.ImportFrom)]
    dumps = [ast.dump(node) for node in own if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant))]
    marks = [dump for dump in dumps if not dump.startswith("Assign") or "id='pytestmark'" in dump]
    off = off or any("id='__test__'" in dump for dump in dumps) or any(_OFF.search(mark) for mark in marks)
    yield name, _Unit(False, True, off, tuple(dumps))
    for node in body:
        inner = f"{name}::{getattr(node, 'name', '')}".removeprefix("::")
        if isinstance(node, ast.ClassDef):
            yield from _python_units(node.body, inner, off or any(_OFF.search(ast.dump(decorator)) for decorator in node.decorator_list))
        elif isinstance(node, _Function):
            parts = tuple(ast.dump(part) for part in (*node.decorator_list, node.args, *node.body))
            yield inner, _Unit(node.name.startswith("test"), False, off or any(_OFF.search(part) for part in parts), parts)


def _script_units(code: list[Token]) -> dict[str, _Unit]:
    pairs = brackets(code)
    units = {"": _Unit(False, True, False, ())}
    bodies: dict[str, list[str]] = {"": []}
    times = Counter[str]()
    around = [("", len(code), False)]  # name, end, off
    i = 0
    while i < len(code):
        while i > around[-1][1]:
            around.pop()
        name, _, off = around[-1]
        words, start = _call(code, i)
        begin = start
        if start in pairs and not {"each", "for", "skipIf", "runIf"}.isdisjoint(words):  # it.each(table)(name, ...)
            start = pairs[start] + 1
        if not words or start not in pairs or code[start].text != "(":
            bodies[name].append(code[i].text)
            i += 1
            continue
        switched = words[0][0] in "xf" or not set(_SWITCHES).isdisjoint(words)
        is_suite = not set(_SUITES).isdisjoint(words)
        title = code[start + 1]
        if switched and not is_suite and title.kind not in ("string", "template"):  # test.skip() in the test itself
            units[name] = units[name]._replace(off=True)
            around[-1] = (name, around[-1][1], True)
            i = start
            continue
        inner = " > ".join(part for part in (name, title.text.strip("\"'`").removesuffix("${")) if part)[-1000:]
        times[inner] += 1
        inner += f" #{times[inner]}" if times[inner] > 1 else ""
        units[inner] = _Unit(not is_suite, is_suite, off or switched, ())
        bodies[inner] = [token.text for token in code[begin:start]]
        around.append((inner, pairs[start], off or switched))
        i = start + 2
    return {name: unit._replace(body=tuple(bodies[name])) for name, unit in units.items()}


def _call(code: list[Token], i: int) -> tuple[list[str], int]:
    """The words of `it.only` or `test.describe.skip` at i, and what follows them. No words: something else."""
    if code[i].kind != "name" or code[i].text not in (*_SUITES, *_CASES) or (i and code[i - 1].text == "."):
        return [], i
    words, i = [code[i].text], i + 1
    while i + 1 < len(code) and code[i].text == "." and code[i + 1].kind == "name":
        words.append(code[i + 1].text)
        i += 2
    return (words, i) if set(words[1:]) <= {*_SWITCHES, *_VARIANTS} else ([], i)
