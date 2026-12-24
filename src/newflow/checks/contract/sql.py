"""The tables of a database: SQL files applied in the order of their names, and the models of a Prisma schema."""

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field

from newflow.checks.contract import Entry, unreadable

# An unfinished text or comment goes on to the end of the file, so that nothing is looked through twice
_TEXT = r"'(?:[^']+|'')*+'?"
_ESCAPED = r"'(?:[^'\\]+|''|\\.)*+'?"
STANDARD, MYSQL = (re.compile(rf"""
    (?P<space>\s+ | --[^\n]* | /\*(?:.*?\*/|.*))
  | (?P<name>"[^"]*"? | `[^`]*`? | \[[A-Za-z_][^\]\['\n]*\])
  | (?P<text>[eE]{_ESCAPED} | {text} | (?P<tag>\$\w*\$)(?:.*?(?P=tag)|.*))
  | (?P<word>\w[\w$]*)
  | (?P<sign>[<>=!|:&~]+ | .)
""", re.VERBOSE | re.DOTALL) for text in (_TEXT, _ESCAPED))
DOWN = ("migrate:down", "+goose down")  # dbmate and goose keep the way back in the same file
STARTS = ("not", "null", "default", "primary", "unique", "references", "check", "constraint", "collate", "generated", "comment")
RULES = ("primary", "foreign", "unique", "check", "constraint", "like")
SCHEMAS = ("public", "dbo", "main")  # where a table without a schema lives
CLAUSES = {"not": "not ", "default": "default ", "identity": "generated ", "expression": "generated "}  # after `set` and `drop`
OTHER = ("owner", "enable", "disable", "set", "reset", "validate", "attach", "detach", "inherit", "no", "cluster", "force", "replica",
         "without", "convert", "order", "default", "character", "engine", "algorithm", "lock", "auto_increment", "comment", "row_format")


@dataclass(frozen=True)
class _Token:
    text: str  # names without quotes, other words in lower case
    line: int
    kind: str

    @property
    def word(self) -> str:
        """A keyword, if it is one: a quoted name never is."""
        return "" if self.kind in ("name", "text") else self.text


@dataclass
class _Column:
    clauses: list[str]  # the type, then default, not null and others
    about: str
    where: str


@dataclass
class _Table:
    where: str
    rules: list[str] = field(default_factory=list)
    columns: dict[str, _Column] = field(default_factory=dict)


def entries(files: Mapping[str, bytes]) -> Iterator[tuple[str, Entry]]:
    prisma = any(path.endswith(".prisma") for path in files)
    database = _Database()
    for path in sorted(files, key=lambda path: re.sub(r"\d+", lambda number: number[0].zfill(20), path)):  # V2 before V10
        if path.endswith("down.sql") and path.removesuffix("down.sql") + "up.sql" in files or prisma and path.endswith("/migration.sql"):
            continue  # the way back; what Prisma wrote itself from its schema
        try:
            text = files[path].decode("utf-8-sig")
        except UnicodeDecodeError as error:
            yield unreadable(path, 1, str(error))
            continue
        if path.endswith(".prisma"):
            yield from _prisma(path, text)
        else:
            database.apply(path, text)
    for name, table in database.tables.items():
        yield f"table {name}", Entry("table", ", ".join(sorted(table.rules)), "", table.where)
        for title, column in table.columns.items():
            signature = " ".join(filter(None, [column.clauses[0], *sorted(column.clauses[1:])]))  # their order means nothing
            yield f"table {name}.{title}", Entry("table", signature, column.about, column.where)


class _Database:
    def __init__(self) -> None:
        self.tables: dict[str, _Table] = {}
        self.path = ""

    def apply(self, path: str, text: str) -> None:
        self.path = path
        statement: list[_Token] = []
        depth = 0
        for token in _tokens(text):
            depth += (token.word == "(") - (token.word == ")")
            if token.word == ";" or token.word == "go" and depth <= 0:  # SQL Server ends its statements with GO
                self.statement(_Row(statement))
                statement, depth = [], 0
            else:
                statement.append(token)
        self.statement(_Row(statement))

    def statement(self, row: "_Row") -> None:
        if row.take("create"):
            while row.take("or", "replace") or row.take("global") or row.take("local") or row.take("unlogged") or row.take("foreign"):
                pass
            if row.take("table"):
                self.create(row)
        elif row.take("alter", "table"):
            row.take("if", "exists")
            row.take("only")
            name = row.name()
            verb = ""
            for action in _split(row.rest()):
                verb = self.alter(name, action, verb)
        elif row.take("drop", "table"):
            row.take("if", "exists")
            for table in _split(row.rest()):
                self.tables.pop(table.name(), None)
        elif row.take("rename", "table"):
            for pair in _split(row.rest()):
                self.rename(pair.name(), pair.name() if pair.take("to") else "")

    def rename(self, old: str, new: str) -> None:
        if new and old in self.tables:
            self.tables[new] = self.tables.pop(old)

    def create(self, row: "_Row") -> None:
        careful = row.take("if", "not", "exists")
        line = row.line
        name = row.name()
        if not name or careful and name in self.tables:
            return
        table = self.tables[name] = _Table(f"{self.path}:{line}")
        if row.word != "(":
            table.rules = [_shown(row.rest())]  # as select ..., partition of ...
            return
        for element in _split(row.inner()):
            self.element(table, element)

    def element(self, table: _Table, row: "_Row") -> None:
        """One part of `create table (...)`, or what follows `add`."""
        if row.is_rule():
            table.rules.append(_shown(row.rest()))
        elif row.left:
            first = row.next()
            table.columns[first.text] = self.column(row.rest(), first.line)

    def column(self, definition: list[_Token], line: int) -> _Column:
        clauses = _clauses(definition)
        about = next((clause.removeprefix("comment ").strip("'") for clause in clauses[1:] if clause.startswith("comment ")), "")
        return _Column([clauses[0], *(clause for clause in clauses[1:] if not clause.startswith("comment "))], about, f"{self.path}:{line}")

    def alter(self, name: str, row: "_Row", before: str) -> str:
        """One action. SQL Server writes the verb only once: `add a int, b int`, `drop column a, b`.

        What is not understood becomes a rule of the table, word for word: one change too many is better than one that nobody sees.
        """
        told = _shown(row.tokens)
        verb = next((verb for verb in ("add", "drop", "alter", "rename", "modify", "change") if row.take(verb)), "")
        if not name or not row.left or not verb and row.word in OTHER:
            return ""
        table = self.tables.setdefault(name, _Table(f"{self.path}:{row.line}"))  # it may be made elsewhere
        if not verb and before not in ("add", "drop"):
            table.rules.append(told)
            return ""
        verb = verb or before
        if verb == "rename" and row.take("to"):
            schema, dot, _ = name.rpartition(".")
            new = row.name()
            self.rename(name, new if "." in new else schema + dot + new)
            return verb
        if verb == "drop" and row.left > 1 and row.word in ("constraint", "primary", "foreign", "index", "key"):
            noise, index = ("constraint", "foreign", "index", "key", "if", "exists"), row.word in ("index", "key")
            gone = next((token.text for token in row.rest() if token.word not in noise), "")  # the name of the rule, or "primary"
            rules = [rule for rule in table.rules if gone not in rule.partition("(")[0].split()]
            table.rules = rules if index or len(rules) < len(table.rules) else [*rules, told]
            return ""
        named = row.take("column")
        if row.take("if", "not", "exists") and row.text in table.columns or not row.left:
            return verb
        careful = row.take("if", "exists")
        if verb == "add":
            for element in _split(row.inner()) if row.word == "(" else [row]:
                self.element(table, element)
            return verb
        column = table.columns.get(row.text) if named or not row.is_rule() else None
        line, title = row.line, row.next().text
        if not column:
            table.rules += [] if careful else [told]
        elif verb == "drop":
            del table.columns[title]
        elif verb == "rename":
            if row.take("to") and row.left:
                table.columns[row.next().text] = table.columns.pop(title)
        elif verb == "alter":
            table.columns[title] = self.altered(column, row, line)
        else:  # modify, change
            del table.columns[title]
            title = row.next().text if verb == "change" and row.left else title
            table.columns[title] = self.column(row.rest(), line)
        return verb

    def altered(self, column: _Column, row: "_Row", line: int) -> _Column:
        """The rest of `alter column <name>`."""
        kind, *clauses = column.clauses
        if row.take("type") or row.take("set", "data", "type"):
            definition = row.rest()
            end = next((number for number, token in enumerate(definition) if token.word == "using"), len(definition))
            kind, *more = _clauses(definition[:end])
            clauses = [clause for clause in clauses if not clause.startswith("collate ")] + more
        elif row.take("add"):
            clauses.append(_shown(row.rest()))
        elif row.word in ("set", "drop"):
            verb = row.next().word
            if row.word not in CLAUSES:
                return column
            clauses = [clause for clause in clauses if not clause.startswith(CLAUSES[row.word]) and clause != "null"]
            clauses += [_shown(row.rest())] if verb == "set" else []
        elif row.word in ("reset", "restart"):
            return column
        else:  # SQL Server repeats the whole definition
            kind, *clauses = _clauses(row.rest())
        return _Column([kind, *clauses], column.about, f"{self.path}:{line}")


class _Row:
    """The tokens of a statement or of a part of it, read from left to right."""

    def __init__(self, tokens: list[_Token]) -> None:
        self.tokens, self.at = tokens, 0

    @property
    def left(self) -> int:
        return len(self.tokens) - self.at

    @property
    def text(self) -> str:
        return self.tokens[self.at].text if self.left else ""

    @property
    def word(self) -> str:
        return self.tokens[self.at].word if self.left else ""

    @property
    def line(self) -> int:
        return self.tokens[self.at].line if self.left else 1

    def take(self, *words: str) -> bool:
        """Step over these words, when they come next."""
        if tuple(token.word for token in self.tokens[self.at:self.at + len(words)]) != words:
            return False
        self.at += len(words)
        return True

    def next(self) -> _Token:
        self.at += 1
        return self.tokens[self.at - 1]

    def rest(self) -> list[_Token]:
        rest, self.at = self.tokens[self.at:], len(self.tokens)
        return rest

    def name(self) -> str:
        parts = [self.next().text] if self.left else []
        while self.take("."):
            parts += [self.next().text] if self.left else []
        return ".".join(parts[1:] if len(parts) > 1 and parts[0] in SCHEMAS else parts)

    def inner(self) -> list[_Token]:
        """What stands between this parenthesis and its partner."""
        depth, first = 0, self.at + 1
        while self.left:
            token = self.next()
            depth += (token.word == "(") - (token.word == ")")
            if depth == 0:
                return self.tokens[first:self.at - 1]
        return self.tokens[first:]

    def is_rule(self) -> bool:
        """A rule of the table, not a column. `key` and `index` are good names for a column too: `key varchar(20)`."""
        ahead = self.tokens[self.at:self.at + 5]
        words = [token.word for token in ahead]
        if words and words[0] in ("key", "index", "fulltext", "spatial") and "(" in words[1:-1]:
            opening = words.index("(")
            inner = ahead[opening + 1]
            named = inner.kind == "name" or inner.kind == "word" and not inner.text[0].isdigit()
            return named and opening < (4 if words[0] in ("fulltext", "spatial") else 3)
        return bool(words) and (words[0] in RULES or words[:2] in (["exclude", "using"], ["exclude", "("], ["period", "for"]))


def _tokens(text: str) -> Iterator[_Token]:
    line = 1
    for match in (MYSQL if "`" in text else STANDARD).finditer(text):
        kind, value = match.lastgroup or "", match[0]
        if kind == "tag":  # the last group that closed; the text is around it
            kind = "text"
        if kind == "space":
            if value.startswith("--") and value[2:].strip().lower().startswith(DOWN):
                return
        elif kind == "name":
            yield _Token(value.strip('"`[]'), line, kind)
        else:
            yield _Token(value if kind == "text" else value.lower(), line, kind)
        line += value.count("\n")


def _split(tokens: list[_Token]) -> Iterator[_Row]:
    """The parts between commas."""
    depth = 0
    part: list[_Token] = []
    for token in tokens:
        depth += (token.word == "(") - (token.word == ")")
        if token.word == "," and depth <= 0:
            yield _Row(part)
            part = []
        else:
            part.append(token)
    yield _Row(part)


def _clauses(tokens: list[_Token]) -> list[str]:
    """The type, then every demand on the column by itself: `bigint`, `default 0`, `not null`."""
    parts: list[list[_Token]] = [[]]
    depth, before = 0, ""
    for token in tokens:
        part = parts[-1]
        glued = before in ("default", "not", "set") or part and (
            part[0].word == "generated" and token.word == "default" or part[0].word == "constraint" and len(part) < 3)
        if depth <= 0 and token.word in STARTS and not glued:
            parts.append([])
        parts[-1].append(token)
        depth += (token.word == "(") - (token.word == ")")
        before = token.word
    return [_shown(part) for part in parts]


def _shown(tokens: list[_Token]) -> str:
    shown: list[str] = []
    for token in tokens:
        if shown and shown[-1] not in ("(", ".", "[") and token.word not in (",", ")", ".", "]"):
            shown.append(" ")
        shown.append(token.text)
    return "".join(shown)


def _prisma(path: str, text: str) -> Iterator[tuple[str, Entry]]:
    name, rules = "", list[str]()
    columns: list[tuple[str, Entry]] = []
    line = 0
    for number, row in enumerate(text.split("\n"), 1):
        row = "".join(part for part in re.findall(r'"(?:[^"\\]+|\\.)*+"?|//.*|[^"/]+|/', row) if part[:2] != "//").strip()
        if not name:
            if opening := re.match(r"model\s+(\w+)\s*\{", row):
                name, line = opening[1], number
        elif row.startswith("}"):
            yield f"table {name}", Entry("table", ", ".join(rules), "", f"{path}:{line}")
            yield from ((f"table {name}.{title}", entry) for title, entry in columns)
            name, rules, columns = "", [], []
        elif row:
            title, _, rest = row.partition(" ")
            stored = re.search(r'@map\((?:name: *)?"([^"]*)"\)', row)
            if row.startswith("@@map") and stored:
                name = stored[1]
            elif row.startswith("@@"):
                rules.append(row)
            else:
                signature = " ".join((rest.replace(stored[0], "") if stored else rest).split())
                columns.append((stored[1] if stored else title, Entry("table", signature, "", f"{path}:{number}")))
