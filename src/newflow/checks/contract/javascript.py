"""The interface of JavaScript and TypeScript: exports, routes and commands, read from the tokens of `checks/lexer.py`.

There is no parser here. `_tree` puts the tokens into their brackets, `_split` cuts them into statements, and those are compared with the
few forms that matter. A bracket or a text without its end makes a file unreadable; what only looks like a part of the interface is a note.
"""

import posixpath
import re
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cache

from newflow.checks import lexer
from newflow.checks.contract import MANUAL, Entry, unreadable, unsure

PACKAGES = {"express": "express", "yargs": "yargs", "yargs/yargs": "yargs",
            "commander": "commander", "@commander-js/extra-typings": "commander"}
# What gives a router or a program, in the words of its package -> whether every call makes a new one
MAKERS = {"express()": True, "express.Router()": True, "commander.Command()": True, "commander.createCommand()": True,
          "commander": False, "commander.program": False, "yargs": False, "yargs()": False}
VERBS = ("get", "post", "put", "patch", "delete", "head", "options", "all")
METHODS = tuple(map(str.upper, VERBS[:-1]))
SILENT = ("public", "private", "protected", "override", "accessor", "declare")  # nobody outside notices them
MODIFIERS = (*SILENT, "static", "readonly", "abstract", "async", "get", "set", "*")
DECLARES = ("function", "class", "interface", "type", "enum", "const", "let", "var", "abstract", "async")
GOES_ON = ("as", "satisfies", "in", "of", "instanceof", "extends", "implements", "is", "from")  # what begins with them is no new statement
ABOUT = ("summary", "describe", "description", "desc")
CLOSER = {"(": ")", "[": "]", "{": "}"}
WHOLE = re.compile(r"//.*|#!.*|/\*[\s\S]*\*/|\"[\s\S]*\"|'[\s\S]*'|[`}][\s\S]*(?:`|\$\{)|/[^/*][\s\S]*/\w*")
TOLD = re.compile(r"(?:@(?:summary|description|desc)\s|(?:summary|description):)\s*(\S.*)")
NO_WORDS = re.compile(r"(?:eslint|prettier|tslint|biome|jshint|istanbul|[cv]8 ignore|todo|fixme|#)|[\W\d_]*$", re.IGNORECASE)
APP = re.compile(r"(?:app|router|server|fastify)$", re.IGNORECASE)
DEEP = 100
MANY = 10_000


@dataclass(slots=True, eq=False)
class _Item:
    """A token, or a bracket with everything in it."""

    kind: str  # as the lexer says, or "group"
    text: str  # of a bracket only its opening sign, of a template the text up to the hole that is `inside`
    line: int
    last: int  # the line where it ends
    about: str = ""  # the comment right above its line
    inside: list["_Item"] = field(default_factory=list)


Row = list[_Item]
Part = tuple[str, str, Entry]  # of an export: its kind, "" or ".method", how it looks from outside
FUNCTION, EMPTY = _Item("name", "function", 0, 0), _Item("string", '""', 0, 0)


@dataclass(eq=False)
class _Node:
    """A router, a program or a command."""

    kind: str  # express, commander or yargs: the method of _Reader that reads its calls
    name: str  # of a program or a command
    where: str
    about: str = ""
    above: list[tuple["_Node", str]] = field(default_factory=list)  # where it hangs, and what stands between the two addresses
    rest: str = ""  # " (routes/orders.js)": this file does not show where the router hangs
    words: list[str] = field(default_factory=list)  # the signature of a command
    rows: list[tuple[str, str, Entry]] = field(default_factory=list)  # before and behind its address
    found: list[tuple[str, str]] | None = None

    def addresses(self) -> list[tuple[str, str]]:
        if self.found is None:
            self.found = []  # a circle ends here
            if sum(len(node.addresses()) for node, _ in self.above) * (len(self.rows) + 1) > MANY:
                raise ValueError(f"a router has more than {MANY} addresses")
            self.found = [(above + piece + self.name, rest) for node, piece in self.above for above, rest in node.addresses()] \
                or [(self.name, self.rest)]
        return self.found


def entries(files: Mapping[str, bytes]) -> Iterator[tuple[str, Entry]]:
    read: list[_Reader] = []
    for path, source in files.items():
        try:
            read.append(_read(path, source))
        except SyntaxError as error:
            yield unreadable(path, error.lineno or 1, error.msg)
        except (ValueError, RecursionError) as error:
            yield unreadable(path, 1, str(error))
    modules, room = {file.module: file.exports for file in reversed(read)}, 10 * MANY
    for file in read:
        yield from file.entries
        for name, parts in file.exports.items():
            yield from file.published(name, parts)
        for name, module, old, where in file.passed:
            base = posixpath.normpath(posixpath.join(posixpath.dirname(file.module), module)) if module[:1] == "." else ""
            there = next((modules[place] for place in (base, base.rpartition(".")[0], f"{base}/index") if place in modules), {})
            if name == "*":
                yield f'js export {file.module}.* from "{module}"', Entry("js", "", "", where)
                room -= len(there)
                if room < 0:
                    yield unreadable(file.path, 1, "exports more names of other files than this script follows")
                    break
                for title, parts in there.items():
                    yield from file.published(title, parts) if title not in ("", "default") else ()
            else:
                parts = there.get(old) or there.get("" if old in ("default", "*") else old) or []
                yield from file.published(name, parts or [("export", "", Entry("js", f'{old} from "{module}"', "", where))])


@cache  # most files are the same in the old and the new tree
def _read(path: str, source: bytes) -> "_Reader":
    return _Reader(path, source.decode("utf-8-sig"))


def _next_js(module: str) -> tuple[str, tuple[str, ...]]:
    """The address that Next.js gives to a file, and the exports that answer there."""
    _, pages, inner = f"/{module}".partition("/pages/api/")
    if pages:
        return _tidy(f"api/{inner}".removesuffix("/index")), ("", "default")
    inner = f"/{module}".partition("/src/app/")[2] or f"/{module}".partition("/app/")[2]
    *folders, name = inner.split("/")
    if name != "route" or any(folder[:1] == "_" for folder in folders):
        return "", ()
    return _tidy("/".join(folder for folder in folders if folder[:1] not in ("(", "@"))), METHODS


def _tidy(address: str) -> str:
    return "/" + "/".join(part for part in address.split("/") if part)


# --- tokens in their brackets, statements, texts ---------------------------------------------------------------------------------------


def _broken(line: int, reason: str) -> SyntaxError:
    return SyntaxError(reason, ("", line, None, None))


def _tree(text: str, language: str) -> Row:
    quiet = lexer.doubtful(text, language)  # nobody knows what is a comment
    levels: list[tuple[_Item, list[int]]] = [(_Item("group", "", 1, 1), [])]  # the open brackets, and in each the places of every open <
    comment, below = "", 0  # the last comment, and the line behind it
    about, line = "", 0  # what stands above the last line of code, and that line
    for token in lexer.tokens(text, language):
        kind, sign, last = token.kind, token.text, token.line + token.text.count("\n")
        if kind in ("space", "newline"):
            continue
        group, angles = levels[-1]
        remark = kind == "comment" or kind == "string" and sign[:2] in ("//", "/*", "#!")
        before = group.inside[-1] if group.inside else EMPTY
        quoted = kind == "string" and sign[0] in "\"'" and before.kind != "end" and before.text != "{"  # and no <b>'tis</b>
        if (remark or quoted or kind in ("template", "regex")) and not WHOLE.fullmatch(sign):
            raise _broken(token.line, f"{sign[:20]} has no end")
        if remark:
            if token.line > line:  # not beside code
                words, comment = "" if quiet else _words(sign), comment if token.line <= below else ""
                comment, below = (words or comment) if sign[1] == "*" else (comment or words), last + 1
            continue
        if token.line > line:
            about, comment = comment if token.line <= below and sign[0] not in ")]}" else "", ""
            if sign in DECLARES or sign in ("export", "import", "return"):
                angles.clear()
        line = last
        if kind in ("op", "template") and sign[0] in ")]}":
            if CLOSER.get(group.text[-1:]) != sign[0]:
                raise _broken(token.line, f"{sign[0]} closes nothing")
            group.last = token.line
            levels.pop()
            outer = levels[-1][0].inside
            if [item.text for item in outer[-2:]] == ["require", "("] and len(group.inside) == 1 and group.inside[0].kind == "string":
                outer.pop()
                outer[-1].text = f'require("{group.inside[0].text[1:-1]}")'  # from now on the name of a module
            if kind == "op":
                continue
        item = _Item(kind, sign, token.line, last, about)
        levels[-1][0].inside.append(item)
        if kind in ("op", "template") and sign[-1] in CLOSER:
            item.kind = "group" if kind == "op" else kind
            levels.append((item, []))
            if len(levels) > DEEP:
                raise _broken(token.line, "the brackets are nested too deep")
        elif kind == "op" and sign in ("<", "</"):
            angles.append(len(group.inside))
        elif kind == "op" and sign in (">", "/>", ">>", ">>>") and angles:
            item.kind = "end"  # of a list of types or a tag <b>; behind it a text of the page may stand, and a statement may end
            between = group.inside[angles[-sign.count(">"):][0]:] if len(angles) <= sign.count(">") else []
            del angles[-sign.count(">"):]
            for inner in between if all(inner.text != ":" for inner in between) else ():  # {a: b < 1, c: d > 2}
                inner.kind = "comma" if inner.text == "," else inner.kind  # Map<string, number>: it separates no values
        elif kind == "op" and sign == ";":
            angles.clear()
    if len(levels) > 1:
        raise _broken(levels[-1][0].line, f"{levels[-1][0].text[-1:]} is never closed")
    return levels[0][0].inside


def _words(comment: str) -> str:
    """Of a comment: its summary, else its first line. Notes for tools and the tags of JSDoc are no words."""
    rows = [row.strip(" \t\r*/") for row in comment.split("\n")]
    if told := next(filter(None, map(TOLD.match, rows)), None):
        return told[1].strip("\"'")
    first = next((row for row in rows if row[:1] == "@" or not NO_WORDS.match(row)), "")
    return "" if first[:1] == "@" else first


def _split(items: Row, signs: str, lines: bool = False) -> list[Row]:
    """The parts between these signs. `lines`: also where something new begins without a semicolon."""
    rows: list[Row] = [[]]
    for item in items:
        if item.kind == "op" and item.text in signs:
            rows.append([])
            continue
        if lines and rows[-1] and _begins(rows[-1], item):
            rows.append([])
        rows[-1].append(item)
    return rows if rows[-1] else rows[:-1]


def _begins(row: Row, item: _Item) -> bool:
    before = row[-1]
    word = item.kind in ("name", "number") or item.kind == "string" and item.text[0] in "\"'" or item.text == "@"
    body = before.text == "{" and row[-2:][0].text != "=" and (not before.inside or before.inside[0].text != "...")  # no <a b={c} {...d} e>
    if body and item.line > before.last:
        return word or item.text in ("[", "(", "*")
    ended = before.kind not in ("op", "comma") or before.text in ("++", "--", "!")
    return word and item.text not in GOES_ON and (body or ended and item.line > before.last)


def _statements(items: Row) -> Iterator[tuple[list[Row], Row]]:
    """The statements of a file, or the members of a class, each with the decorators before it."""
    marks: list[Row] = []
    for row in _split(items, ";", lines=True):
        place = 0
        while place + 1 < len(row) and row[place].text == "@":
            last = place + 2
            while last < len(row) and "." in (row[last].text, row[last - 1].text):
                last += 1
            last += last < len(row) and row[last].text == "("
            marks.append(row[place + 1:last])
            place = last
        if place < len(row):
            yield marks, row[place:]
            marks = []


def _shown(row: Row) -> str:
    """One line that does not depend on how the code is formatted."""
    out, before = "", EMPTY
    for item in row:
        text = item.text
        if text in ("|", "&") and (not out or before.text in ("=", ":")):
            continue  # in front of the first part of a union
        if item.kind == "string" and text[0] == "'" and {'"', "\\"}.isdisjoint(text):
            text = f'"{text[1:-1]}"'
        tight = not out or text in (".", "?.", ",", ":", "?", "!", "<", ">", ">>", ">>>") or before.text in (".", "?.", "...", "@", "<") \
            or text[0] == "}" or text in ("(", "[") and before.kind != "op"
        out += text if tight else f" {text}"
        if item.kind in ("group", "template"):
            out += ", ".join(map(_shown, _split(item.inside, ";,", lines=text == "{"))) + CLOSER.get(text, "")
        before = item
    return out.replace(",>", ">")


def _value(row: Row) -> str:
    """Of a function only how it is called: its body is no part of the interface."""
    function = _function(row)
    return function[0] if function else _shown(row)


def _opening(row: Row, place: int) -> int:
    """The place of the ( that follows here, maybe behind a <list of types>. The end of the row when there is none."""
    far = place + (50 if place < len(row) and row[place].text == "<" else 1)
    return next((spot for spot in range(place, min(far, len(row))) if row[spot].text == "("), len(row))


def _function(row: Row) -> tuple[str, Row] | None:
    """How a function is called, and its body. None when these tokens are something else."""
    words = [item.text for item in row]
    if "function" in words[:4]:
        begin = words.index("function") + 1
        told = words[:begin - 1] + ["*"] * (words[begin] == "*")
        begin += words[begin] == "*"
        begin += row[begin].kind == "name"
        body = row[-1:] if words[-1] == "{" and row[-2].kind != "op" else []
        return " ".join([*told, _shown(row[begin:len(row) - len(body)])]), body
    start = int(words[:1] == ["async"] and words[1:2] != ["=>"])
    place = start if words[start + 1:start + 2] == ["=>"] else _opening(row, start)
    if words[place + 1:place + 2] not in (["=>"], [":"]) or "=>" not in words:
        return None
    arrow = words.index("=>", place)
    shown = _shown(row[start:arrow])
    return "async " * start + (shown if shown[0] in "(<" else f"({shown})"), row[arrow + 1:]


def _body(row: Row) -> Row:
    """Of the function that stands here, or that is given to a call: `wrap(async (req, res) => ...)`."""
    parts = [row, *(_split(row[-1].inside, ",") if row and row[-1].text == "(" else [])]
    return next((function[1] for function in map(_function, parts) if function), [])


def _names(group: _Item) -> Iterator[tuple[str, str]]:
    """New and old names in `{a, b as c, type D}`, `{a, b: c, d = 5}` and `[a, b]`."""
    for row in _split(group.inside, ","):
        words = [item.text for item in row]
        row = row[:words.index("=") if "=" in words else len(row)]
        row = row[words[:1] == ["..."] or words[:1] == ["type"] and words[1:2] not in ([], ["as"], [":"]):]
        if row and row[-1].kind == "group":
            yield from _names(row[-1])
        elif row:
            yield _name(row[-1]), _name(row[0])


def _properties(group: _Item) -> Iterator[tuple[str, Row, Row]]:
    """Of an object: every name, the whole property, and its value."""
    for row in filter(None, _split(group.inside, ",")):
        if row[0].text == "..." or len(row) > 1 and row[1].text == ":":
            yield _name(row[0]), row, row[1 if row[0].text == "..." else 2:]
        else:
            place = next((place for place, item in enumerate(row) if item.text in ("(", "<")), 1) - 1
            yield _name(row[place]), row, [*row[:place], FUNCTION, *row[place + 1:]] if row[place + 1:] else row


def _name(item: _Item) -> str:
    return item.text[1:-1] if item.kind == "string" else _shown([item])


# --- what a file says ------------------------------------------------------------------------------------------------------------------


class _Reader:
    """One file. At the end `entries`, `exports` and `passed` tell what it offers."""

    def __init__(self, path: str, text: str) -> None:
        self.path, self.module, self.line = path, path.rpartition(".")[0], 1
        page = "/pages/" in f"/{path}" and path.endswith("x")  # Next.js answers with .js and .ts; this is a page about the API
        self.route, self.answers = ("", ()) if page else _next_js(self.module)
        self.entries: list[tuple[str, Entry]] = []
        self.exports: dict[str, list[Part]] = defaultdict(list)  # "" is the whole module, "default" the default export
        self.passed: list[tuple[str, str, str, str]] = []  # of other files: name, file, name there, place here; "*" is everything
        self.shared: dict[tuple[str, str], _Item] = {}  # what is exported: its name outside, its name here
        self.declared: dict[str, list[Part]] = defaultdict(list)
        self.imports: dict[str, tuple[str, str]] = {}  # name -> file or package, name there
        self.texts: dict[str, str] = {}
        self.nodes: dict[str, _Node | None] = {}  # variable -> router, program or command
        self.made: list[_Node] = []
        self.notes: dict[str, tuple[str, Entry]] = {}
        try:
            items = _tree(text, path.rpartition(".")[2])
            for marks, row in _statements(items):
                self.line = row[0].line
                self.statement(row, marks)
            self.modern = bool(self.shared or self.passed)  # it exports with `export`
            self.calls(items)
            self.finish()
        except LookupError as error:
            raise _broken(self.line, "the code ends where more has to follow") from error

    def published(self, name: str, parts: list[Part]) -> Iterator[tuple[str, Entry]]:
        place = "" if name in ("", "default") else f".{name}"
        for kind, inner, entry in parts if name[:1] != "_" else ():  # a private name, also when it is exported
            if name in self.answers and not inner:
                yield f"http {name if place else 'ANY'} {self.route}", replace(entry, kind="http")
            else:
                mark = "default " if name == "default" and not inner else ""  # `require` does not find it
                yield f"js {kind} {self.module}{place}{inner}", replace(entry, signature=f"{mark}{entry.signature}".strip())

    def part(self, kind: str, signature: str, item: _Item, body: Row | None = None, inner: str = "", marks: Sequence[Row] = ()) -> Part:
        return kind, inner, Entry("js", signature, marks and marks[0][0].about or item.about, self.where(item, body))

    def where(self, item: _Item, body: Row | None = None) -> str:
        """The lines inside of a body run only when somebody calls it. Everything else runs on import."""
        if body and body[0].inside and body[0].line < body[0].inside[0].line < body[0].last:
            return f"{self.path}:{body[0].inside[0].line}-{body[0].last - 1}"
        return f"{self.path}:{item.line}"

    def unsure(self, item: _Item, name: str, reason: str) -> None:
        self.notes.setdefault(name, unsure(self.path, item.line, name, f"{reason}. If it belongs to the interface, list it in {MANUAL}"))

    def source(self, name: str) -> tuple[str, str]:
        """Where a name comes from: a file or package, and its name there. "*" is the whole module."""
        return (name[9:-2], "*") if name.startswith("require(") else self.imports.get(name, ("", ""))

    def address(self, row: Row) -> str:
        """A text as far as this file knows it. The rest stands in braces."""
        out = ""
        for part in filter(None, _split(row, "+")):
            if all(item.kind in ("string", "template") for item in part):
                out += "".join(item.text[1:-2] + self.address(item.inside) if item.text[-1] == "{" else item.text[1:-1] for item in part)
            else:
                out += self.texts.get(_shown(part), f"{{{_shown(part)}}}")
        return out

    def paths(self, row: Row) -> list[str]:
        """The addresses in "/a", in ["/a", "/b"] and in {path: "/a"}."""
        if row and row[0].text == "{":
            row = next((value for name, _, value in _properties(row[0]) if name == "path"), [])
        return [self.address(part) for part in _split(row[0].inside, ",")] if row and row[0].text == "[" else [self.address(row)]

    # Imports, exports, declarations

    def statement(self, row: Row, marks: list[Row]) -> None:
        words = [item.text for item in row]
        source = next((_name(item) for item in reversed(row) if item.kind == "string"), "")
        if words[0] == "import" and words[2:3] != ["="]:
            name = "*" if "*" in words else "default"
            for item in row[1:]:
                if item.text == "{":
                    self.imports |= {new: (source, old) for new, old in _names(item)}
                elif item.kind == "name" and item.text not in ("from", "as", "type"):
                    self.imports[item.text] = (source, name)
                elif item.kind == "string":
                    break
            return
        if words[0] != "export":
            self.declare(row, marks)
            return
        rest = row[2 if words[1:2] == ["type"] and words[2:3] in (["{"], ["*"]) else 1:]
        first = rest[0].text
        if first in ("*", "{"):
            if first == "*" and not source:
                raise _broken(row[0].line, "export * names no file")
            for new, old in _names(rest[0]) if first == "{" else [(_name(rest[2]) if rest[1].text == "as" else "*", "*")]:
                if source:
                    self.passed.append((new, source, old, self.where(row[0])))
                else:
                    self.shared[new, old] = row[0]
        elif first in ("default", "="):  # `export = a` is module.exports
            if names := self.declare(rest[1:], marks):
                self.shared[first.strip("="), names[0]] = row[0]
            else:
                self.give(first.strip("="), rest[1:], row[0])
        elif names := self.declare(rest, marks):
            self.shared |= {(name, name): row[0] for name in names}
        elif {"namespace", "module", "as", "@"}.isdisjoint(words[1:3]):
            raise _broken(row[0].line, f"{' '.join(words[:3])[:60]} is not understood")
        else:
            self.unsure(row[0], "exports", f"this script does not read {' '.join(words[:4])[:60]}")

    def declare(self, row: Row, marks: list[Row]) -> list[str]:
        """Remember what a statement declares. Returns the names."""
        words, place = [item.text for item in row], 0
        while words[place] in ("declare", "abstract", "async", "const") and words[place + 1:place + 2] and words[place + 1] in DECLARES:
            place += 1
        word, name = words[place], [*words[place + 1:place + 2], ""][0]
        if word == "function":
            name = words[place + 1 + (name == "*")]
            signature, body = _function(row[words[0] == "declare":]) or ("", [])
            self.declared[name].append(self.part(word, signature, row[0], body, marks=marks))
        elif word == "class":
            self.declared[name] += self.class_(row, marks)
        elif word in ("interface", "type", "enum") and len(row) > place + 2 and row[place + 1].kind == "name":
            self.declared[name].append(self.part(word, _shown(row[place + 2:]).removeprefix("= "), row[0], marks=marks))
        elif word in ("const", "let", "var", "import"):
            return [name for part in _split(row[place + 1:], ",") for name in self.variable(part, row[0])]
        else:
            return []
        return [name]

    def variable(self, part: Row, first: _Item) -> list[str]:
        """The names in `a: Type = value` and in `{a, b: c} = value`."""
        equals = next((place for place, item in enumerate(part) if item.text == "="), len(part))
        value, item = part[equals + 1:], first if part[0].line == first.line else part[0]
        module, old = self.source(value[0].text) if len(value) == 1 or len(value) == 3 and value[1].text == "." else ("", "")
        names = dict(_names(part[0])) if part[0].kind == "group" else {part[0].text: ""}
        for name, inner in names.items():
            if module:
                self.imports[name] = module, inner or (value[2].text if len(value) == 3 else old)
            else:
                self.declared[name] = [self.part("const", "", item)] if inner else self.value(value, item, _shown(part[1:equals]))
        if value and all(item.kind in ("string", "template") for item in value) and len(text := self.address(value)) < 500:
            self.texts[part[0].text] = text
        return list(names)

    def give(self, name: str, value: Row, item: _Item) -> None:
        """A value is exported under this name."""
        here = value[0].text if len(value) == 1 and value[0].kind == "name" else f"{name} "
        if here == f"{name} ":
            self.declared[here] = self.value(value, item)
        self.shared[name, here] = item

    def value(self, row: Row, item: _Item, hint: str = "") -> list[Part]:
        """Of a function how it is called, of a class or an object also its methods, of all others the declared type."""
        if row and row[0].text == "class":
            return self.class_(row, [])
        if function := _function(row):
            return [self.part("function", f"{hint} = {function[0]}" if hint else function[0], item, function[1])]
        if self.answers and row and row[-1].text == "(":  # withAuth(handler): who may call the route
            hint = f"{_shown(row[:-1])}({', '.join(map(_value, _split(row[-1].inside, ',')))})"
        found = [self.part("const", hint, item)]
        for name, whole, inner in _properties(row[0]) if row and row[0].text == "{" else ():
            if function := _function(inner):
                found.append(self.part("method", function[0], whole[0], function[1], f".{name}"))
        return found

    def class_(self, row: Row, marks: list[Row]) -> list[Part]:
        words = [item.text for item in row]
        begin = words.index("class") + 1
        begin += row[begin].kind == "name" and words[begin] not in ("extends", "implements")
        if words[-1] != "{":
            raise _broken(row[0].line, f"{' '.join(words[:begin])} has no body")
        nest = self.source("Controller")[0] == "@nestjs/common" and any(mark[0].text == "Controller" for mark in marks)
        fields, found = [], []
        for mine, member in _statements(row[-1].inside):
            place = 0
            while place + 1 < len(member) and member[place].text in MODIFIERS and (
                    member[place + 1].kind in ("name", "string", "number") or member[place + 1].text in ("[", "{", "*")):
                place += 1
            told, member = member[:place], member[place:]
            if member[0].kind == "op":
                raise _broken(member[0].line, f"{' '.join(words[:begin])} has a member that begins with {member[0].text}")
            title, kept = _name(member[0]), [item for item in told if item.text not in SILENT]
            equals = next((place for place, item in enumerate(member) if item.text == "="), len(member))
            method = len(member) > 1 and member[1].text in ("(", "<")
            function = _function([*kept, FUNCTION, *member[1:]] if method else member[equals + 1:])
            if method and function and nest and self.nest(marks, mine, function, member[0]) or member[0].text == "{":  # static { ... }
                continue
            if title[:1] in ("#", "_") or any(item.text in ("private", "protected") for item in told):
                continue
            if function:
                found.append(self.part("method", function[0], (told or member)[0], function[1], f".{title}", mine))
            else:
                fields.append(_shown([*kept, *member[:equals]]))
        signature = ["abstract"] * ("abstract" in words[:begin]) + [_shown(row[begin:-1])] + [f"{{{', '.join(fields)}}}"] * bool(fields)
        return [self.part("class", " ".join(filter(None, signature)), row[0], marks=marks), *found]

    def nest(self, above: list[Row], marks: list[Row], function: tuple[str, Row], item: _Item) -> bool:
        """A method of a NestJS controller. False when it answers no address."""
        given = {mark[0].text: next(iter(_split(mark[-1].inside, ",")), []) for mark in above + marks}  # what each decorator gets first
        verbs = [mark[0].text for mark in marks if mark[0].text in map(str.capitalize, VERBS)]
        guards = [f"@{_shown(mark)}" for mark in above + marks
                  if mark[0].text not in (*verbs, "Controller") and self.source(mark[0].text)[0] != "@nestjs/swagger"]
        operation = given.get("ApiOperation") or [EMPTY]
        told = next((self.address(value) for name, _, value in _properties(operation[0]) if name in ABOUT), "")
        about = told or (marks[0][0].about if marks else "") or item.about
        entry = Entry("http", " ".join([*guards, function[0]]), about, self.where(item, function[1]))
        self.entries += [(f"http {'ANY' if verb == 'All' else verb.upper()} {_tidy(f'{prefix}/{path}')}", entry)
                         for verb in verbs for prefix in self.paths(given["Controller"]) for path in self.paths(given[verb])]
        return bool(verbs)

    # What may stand anywhere: `module.exports`, routers and programs

    def calls(self, items: Row) -> None:
        for row in _split(items, ";,", lines=True):
            for place, item in enumerate(row):
                self.line = item.line
                if item.kind == "name":
                    if place and row[place - 1].text in (".", "?.") and row[max(place - 2, 0)].text != "this":
                        self.doubt(row, place)
                    elif item.text == "exports" or [part.text for part in row[place:place + 3]] == ["module", ".", "exports"]:
                        self.common(row, place)
                    else:
                        self.root(row, place)
                if item.inside:
                    self.calls(item.inside)

    def common(self, row: Row, place: int) -> None:
        """`module.exports = ...` and `exports.total = ...`"""
        item, place = row[place], place + 2 * (row[place].text == "module")
        words = [part.text for part in row[place + 1:place + 4]]
        name = words[1] if words[:1] == ["."] and words[2:] == ["="] else ""
        begin = place + (4 if name else 2)
        chained = [part.text for part in row[begin:begin + 6] if part.text in ("exports", "=")][:2] == ["exports", "="]
        if not name and words[:1] != ["="] and words[:1] != ["["] and (words or len(row) != 3):
            return  # it is only read
        if self.modern or not name and words[:1] != ["="] or place > 20 and len(row) > begin + 200 and not chained:
            # exports[name] = ..., Object.assign(module.exports, ...), and what would take long to read
            self.unsure(item, "exports", "something is exported here whose name only the running program knows")
        elif name or row[begin].text != "{" and not chained:
            self.give(name, row[begin:] if not chained else [], item)
        elif not chained:
            for title, whole, inner in _properties(row[begin]):
                module = self.source(inner[0].text)[0] if len(inner) == 1 else ""
                if title != "...":
                    self.give(title, inner, whole[0])
                elif module:
                    self.passed.append(("*", module, "*", self.where(whole[0])))
                else:
                    self.unsure(whole[0], "exports", f"{_shown(whole)[:60]} exports names that this file does not show")

    def known(self, row: Row, place: int) -> tuple[str, int]:
        """What stands here in the words of its package, and its last token: `Router()` is "express.Router()"."""
        module, name = self.source(row[place].text)
        value = PACKAGES.get(module, "")
        value += f".{name}" if value and name not in ("*", "default") else ""
        while value and place + 1 < len(row):
            call = row[place + 1].text == "("
            longer = f"{value}()" if call else value + "".join(item.text for item in row[place + 1:place + 3])
            if not any(maker.startswith(longer) for maker in MAKERS):
                break
            value, place = longer, place + 2 - call
        return value, place

    def root(self, row: Row, start: int) -> None:
        """A name that may be a router or a program: follow the calls behind it, and remember the variable that gets the result."""
        item, place, node = row[start], start, self.nodes.get(row[start].text)
        if not node:
            value, place = self.known(row, start)
            if value not in MAKERS or value[-1] != ")" and (place + 1 == len(row) or row[place + 1].text != "."):
                self.doubt(row, start)
                return
            kind = re.split(r"\W", value)[0]
            node = None if MAKERS[value] else self.nodes.get(f"{kind} ")  # the one program of its package
            if not node:
                name = next(iter(_split(row[place].inside, ",")), []) if value.startswith("commander.") else []
                node = self.node(kind, self.address(name), item, about=item.about)
                node.rest = f" ({self.path})" if value == "express.Router()" else ""
                self.nodes |= {} if MAKERS[value] else {f"{kind} ": node}
        elif node.kind == "express" and start + 1 < len(row) and row[start + 1].text == "[":
            self.unsure(item, item.text, f"{item.text}[...] may add routes whose method only the running program knows")
        while place + 3 < len(row) and row[place + 1].text in (".", "?."):
            verb, place = row[place + 2], _opening(row, place + 3)
            if place == len(row):
                break
            node = getattr(self, node.kind)(node, verb, [part for part in _split(row[place].inside, ",") if part], verb.about or item.about)
        before = [part.text for part in row[max(start - 30, 0):start] if part.text != "new"]
        if before[-1:] == ["="]:
            self.nodes[before[before.index(":") - 1 if ":" in before else -2]] = node

    def doubt(self, row: Row, place: int) -> None:
        """A note about what looks like a route or a command of something that this file does not show."""
        name, *words = [item.text for item in row[place:place + 6]]
        args = _split(row[place + 3].inside, ",") if words[:1] == ["."] and words[2:3] == ["("] and words[1] in (*VERBS, "command") else []
        if not args or not args[0] or args[0][0].kind not in ("string", "template"):
            return
        address = self.address(args[0])[:60]
        command = words[4:5] in (["description"], ["option"], ["argument"], ["action"], ["alias"])
        route = address[:1] == "/" and len(args) > 1 and (APP.search(name) or any(map(_function, args[1:])))
        if command if words[1] == "command" else route:
            self.unsure(row[place], name, f'this file does not show what {name} is; {name}.{words[1]}("{address}", ...) may serve others')

    def node(self, kind: str, name: str, item: _Item, above: Sequence[tuple[_Node, str]] = (), about: str = "") -> _Node:
        self.made.append(_Node(kind, name, self.where(item), about, list(above)))
        return self.made[-1]

    def inner(self, row: Row) -> list[_Node]:
        """Read these tokens now, and never again. Returns what was made there."""
        count = len(self.made)
        self.calls(row)
        for item in row:
            item.kind, item.inside = "done", []
        return self.made[count:]

    def express(self, node: _Node, verb: _Item, args: list[Row], about: str) -> _Node:
        word = verb.text
        if word == "route" and args:
            return self.node("express", "route", verb, [(node, path) for path in self.paths(args[0])], about)
        if word not in (*VERBS, "use") or not args:
            return node
        known = [self.nodes.get(row[-1].text) if len(row) == 1 or row[0].text == "this" else None for row in args]
        first = args[0][0].inside[0] if args[0][0].text == "[" and args[0][0].inside else args[0][0]
        bare = node.name == "route" or word == "use" and first.kind not in ("string", "template", "regex") and first.text not in self.texts
        if bare:
            if any(known[1:]) and not known[0] and args[0][-1].text != "(":
                self.unsure(verb, _shown(args[0])[:60], f"{_shown(args[0])[:60]} may be the address of a router")
            args, known = [[EMPTY], *args], [None, *known]
        paths, handlers = self.paths(args[0]), args[1:]
        if word == "use":
            for router in filter(None, known):
                router.above += [(node, path) for path in paths]
            paths = [f"{path}/*" for path in paths]
            handlers = [row for row, router in zip(handlers, known[1:], strict=True) if not router]
        if not handlers:
            return node  # app.get("env"), app.use(router)
        if node.name == "route":
            about = about or node.about
        method, where = "ANY" if word in ("all", "use") else word.upper(), self.where(verb, _body(handlers[-1]))
        if len(handlers[-1]) == 1 and handlers[-1][0].text in self.declared:
            handler = self.declared[handlers[-1][0].text][0][2]
            about, where = about or handler.about, handler.where
        signature = ", ".join(map(_value, handlers if method == "ANY" else handlers[:-1]))  # behind ANY the last one is often a guard, too
        node.rows += [(f"http {method} ", path, Entry("http", signature, about, where)) for path in paths]
        return node

    def commander(self, node: _Node, verb: _Item, args: list[Row], about: str) -> _Node:
        text, more = ["" if _function(arg) else self.address(arg) for arg in [*args, [], []][:2]]
        match verb.text:
            case "command" if args:
                name, _, rest = text.partition(" ")
                program = len(args) > 1 and args[1][0].kind in ("string", "template")  # commander starts another file for it
                child = self.node("commander", name, verb, [(node, " ")], more if program else about)
                child.words.append(rest)
                return node if program else child
            case "addCommand" if args:
                known = self.nodes.get(args[0][0].text) if len(args[0]) == 1 else next(iter(self.inner(args[0])), None)
                if known:
                    known.above.append((node, " "))
                else:
                    self.unsure(verb, "addCommand", "addCommand adds a command that this file does not show")
            case "addOption" | "addArgument":
                self.unsure(verb, verb.text, f"this script does not read {verb.text}")
            case "name" if args:
                node.name = text
            case "description" | "summary" if args:
                node.about = text
            case "argument" | "arguments" | "alias":
                node.words.append(f"alias {text}" if verb.text == "alias" else text)
            case "action" if args:
                node.where = self.where(verb, _body(args[0]))
            case "option" | "requiredOption" if text:
                flags = text.replace(",", " ").replace("|", " ").split()
                main = next((flag for flag in flags if flag[:2] == "--"), flags[0])
                told = [flag for flag in flags if flag != main] + [f"= {', '.join(map(_value, args[2:]))}"] * (len(args) > 2)
                self.option(node, main, " ".join(told + ["required"] * (verb.text == "requiredOption")), more or about, verb)
        return node

    def yargs(self, node: _Node, verb: _Item, args: list[Row], about: str) -> _Node:
        first = args[0] if args else []
        given = {name: value for name, _, value in _properties(first[0])} if first and first[0].text == "{" else {}
        match verb.text:
            case "command":
                given = given or dict(zip(("command", "describe", "builder", "handler"), args, strict=False))
                names = self.paths(given.get("command", []))
                if names[:1] == [] or names[0][:1] in ("", "{"):
                    self.unsure(verb, "yargs", "command(...) adds a command that this file does not show")
                    return node
                name, _, rest = names[0].partition(" ")
                child = node if name in ("$0", "*") else self.node("yargs", name, verb, [(node, " ")])
                child.words += [rest, *names[1:]]
                child.about = child.about or next((self.address(value) for word, value in given.items() if word in ABOUT), about)
                child.where = self.where(verb, _body(given.get("handler", [])))
                self.builder(child, given.get("builder", []))
            case "option" | "options" | "positional":
                for name, value in (given or {self.address(first): args[1] if len(args) > 1 else []}).items():
                    self.flag(node, "" if verb.text == "positional" else "-" if len(name) == 1 else "--", name, value, verb)
            case "boolean" | "string" | "number" | "array" | "count":
                for name in self.paths(first):
                    self.option(node, f"--{name}", verb.text, about, verb)
            case "scriptName":
                node.name = self.address(first)
            case "usage" if first:
                node.about = node.about or self.address(first)
            case "commandDir":
                self.unsure(verb, "yargs", "the commands stand in the files of a folder")
        return node

    def builder(self, node: _Node, row: Row) -> None:
        """The options of a yargs command: an object, or a function that gets the command."""
        if row and row[0].text == "{":
            for name, _, value in _properties(row[0]):
                self.flag(node, "--", name, value, row[0])
        elif function := _function(row):
            head = row[0] if row[1].text == "=>" else row[_opening(row, 1 + (row[1].kind == "name"))]
            name = (head.inside or [head])[0].text
            outside, self.nodes[name] = self.nodes.get(name), node
            self.inner(function[1])
            self.nodes[name] = outside

    def flag(self, node: _Node, dashes: str, name: str, value: Row, item: _Item) -> None:
        rows = list(_properties(value[0])) if value and value[0].text == "{" else []
        about = next((self.address(inner) for title, _, inner in rows if title in ABOUT), item.about)
        self.option(node, dashes + name, ", ".join(_shown(whole) for title, whole, _ in rows if title not in ABOUT), about, item)

    def option(self, node: _Node, name: str, signature: str, about: str, item: _Item) -> None:
        node.rows.append(("cli ", f" {name}", Entry("cli", signature, about, self.where(item))))

    def finish(self) -> None:
        for (name, here), item in self.shared.items():
            if here not in self.declared and self.source(here)[0]:
                self.passed.append((name, *self.source(here), self.where(item)))
                continue
            for kind, inner, entry in self.declared.get(here) or [self.part("const", "", item)]:
                self.exports[name].append((kind, inner, entry if inner else replace(entry, about=entry.about or item.about)))
        for node in self.made:
            node.name = "" if node.kind == "express" else node.name or ("" if node.above else self.module.rpartition("/")[2])
        for node in self.made:
            own = [("cli ", "", Entry("cli", " ".join(filter(None, node.words)), node.about, node.where))] if node.kind != "express" else []
            for address, rest in node.addresses() if own or node.rows else ():
                for before, after, entry in own + node.rows:
                    self.entries.append((before + (address + after if own else _tidy(address + after)) + rest, entry))
            if len(self.entries) > MANY:
                raise ValueError(f"more than {MANY} routes and commands")
        self.entries += self.notes.values()
