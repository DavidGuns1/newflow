"""The interface of Python code, read with `ast`: functions, classes, tables, routes and commands.

Every file is read on its own into `_Facts`. A router, a group of commands or a list of Django addresses often continues in
another file, so their entries wait as `_Placed` until `_Project` knows what includes what.
"""

import ast
import re
import sys
import tomllib
import warnings
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from functools import cache
from importlib.util import decode_source

from newflow.checks.contract import Entry, unreadable
from newflow.errors import NewflowError

Function = ast.FunctionDef | ast.AsyncFunctionDef
METHODS = ("get", "post", "put", "patch", "delete", "head", "options", "trace")
ROUTERS = ("FastAPI", "APIRouter", "Flask", "Blueprint")
WEB = ("fastapi", "starlette", "flask", "quart")
CLICK = ("click", "rich_click", "typer")
MARKS = ("property", "cached_property", "setter", "staticmethod", "classmethod")
RESPONSE = ("response_model", "response_class", "status_code", "defaults")
ABOUT = ("help", "description", "summary", "short_help", "help_text", "verbose_name", "comment", "doc")
SILENT = {*ABOUT, "metavar", "callback", "dest", "show_default", "parents", "prog", "add_help"}  # nobody outside notices them
TOOL_NOTE = re.compile(r"(noqa|type: ?ignore|pragma|pylint|mypy|ruff|fmt|isort|todo|fixme)\b", re.IGNORECASE)
JOINS = ("include_router", "register_blueprint", "mount", "add_url_rule", "add_api_route", "add_typer", "add_command", "run", "Table")
MANY = 10_000


@dataclass(frozen=True)
class _Placed:
    """An entry whose name contains the address of its router, group or list."""

    before: str  # "http GET "
    place: str  # the router
    after: str  # "/{id}"
    entry: Entry
    view: str = ""  # what answers there and may describe it; when that is a place itself, its own entries say more


@dataclass
class _Facts:
    module: str
    imports: dict[str, str] = field(default_factory=dict)
    entries: list[tuple[str, Entry]] = field(default_factory=list)
    placed: list[_Placed] = field(default_factory=list)
    own: dict[str, str] = field(default_factory=dict)  # router -> its prefix, program or group -> the name it has in the code
    commands: set[str] = field(default_factory=set)  # the programs and groups among them
    typers: dict[str, bool] = field(default_factory=dict)  # those made by Typer, and whether they have a callback
    click: bool = False  # it imports click or typer
    # child, parent, what stands between them, whether that replaces the prefix or name the child gave itself
    mounts: list[tuple[str, str, str, bool]] = field(default_factory=list)


def entries(files: Mapping[str, bytes]) -> Iterator[tuple[str, Entry]]:
    read: list[_Facts] = []
    scripts: dict[str, str] = {}
    for path, source in files.items():
        try:
            if path.endswith(".toml"):
                scripts |= _scripts(path, source)
            else:
                read.append(_read(path, source))
        except SyntaxError as error:
            version = f"Python {sys.version_info[0]}.{sys.version_info[1]}"
            yield unreadable(path, error.lineno or 1, f"{error.msg} (says {version}; for newer syntax install NEWFLOW with a newer Python)")
        except (ValueError, RecursionError, MemoryError) as error:
            yield unreadable(path, 1, str(error) or type(error).__name__)
    yield from _Project(read, scripts).entries()


@cache  # most files are the same in the old and the new tree
def _read(path: str, source: bytes) -> _Facts:
    return _Reader(path, source).facts


def _scripts(path: str, source: bytes) -> dict[str, str]:
    """Function -> name of the program, from pyproject.toml."""
    data = tomllib.loads(source.decode("utf-8-sig"))
    found: dict[str, str] = {}
    for table in (data.get("project"), data.get("tool", {}).get("poetry") if isinstance(data.get("tool"), dict) else None):
        scripts = table.get("scripts") if isinstance(table, dict) else None
        for name, target in scripts.items() if isinstance(scripts, dict) else ():
            if isinstance(target, str):
                found[_join(_module(path).rpartition(".")[0], target.partition("[")[0].strip().replace(":", "."))] = name
    return found


def _module(path: str) -> str:
    """`src/shop/cart.py` is shop.cart. Written from the top of the repository, so two services never share a name."""
    *folders, name = path.rpartition(".")[0].split("/")
    return _join(*(folder for folder in folders if folder != "src"), "" if name == "__init__" else name)


def _join(*parts: str) -> str:
    return ".".join(part for part in parts if part)


def _program(module: str) -> str:
    """How a program is called that pyproject.toml does not name: `shop/cli.py` and `shop/__main__.py` are shop."""
    parts = module.split(".")
    while len(parts) > 1 and parts[-1] in ("__main__", "main", "cli", "app", "commands"):
        parts.pop()
    return parts[-1]


class _Project:
    """All files together: what a name of one file means in another, and under which addresses a router answers."""

    def __init__(self, read: list[_Facts], scripts: dict[str, str]) -> None:
        self.read = read
        self.modules = {facts.module: facts for facts in read}
        self.own: dict[str, str] = {}
        self.mounts: dict[str, list[tuple[str, str, bool]]] = defaultdict(list)
        self.known: dict[str, list[str]] = {}
        for facts in read:
            self.own |= facts.own
            for child, parent, piece, instead in facts.mounts:
                self.mounts[self.find(child, facts.module)].append((self.find(parent, facts.module), piece, instead))
        typers = {place: called for facts in read for place, called in facts.typers.items()}
        inside = defaultdict(list)
        for child, above in self.mounts.items():
            for parent, _, _ in above:
                inside[parent].append(child)
        names = {self.find(target, ""): name for target, name in scripts.items()}
        names |= {place.rpartition(".")[0]: name for place, name in reversed(names.items())}
        for facts in read:
            programs = facts.commands - self.mounts.keys()
            for place in facts.commands:
                name = facts.own[place] or (_dashed(place) if ":" not in place else _program(facts.module))
                if place in programs:
                    only = names.get(facts.module) or facts.own[place] or _program(facts.module)
                    name = names.get(place) or (only if len(programs) == 1 else name)
                self.own[place] = name
            for app in programs:
                if typers.get(app) is False and len(inside[app]) == 1 and inside[app][0] not in typers:
                    self.mounts[inside[app][0]] = [(app, "", True)]  # Typer runs a single command without its name
            for _, parent, piece, _ in facts.mounts if facts.click else ():
                if piece[:1] == " ":
                    self.own.setdefault(self.find(parent, facts.module), _program(facts.module))

    def find(self, name: str, importer: str) -> str:
        """The place that a name means, written from the top of the repository. An import may start at any folder above its file."""
        for _ in range(10):  # a package may pass on what it imported itself
            folders = importer.split(".")
            for count in range(len(folders), -1, -1):
                above = _join(*folders[:count])
                full = _join(above, name)
                module = full
                while module and module not in self.modules:
                    module = module.rpartition(".")[0]
                if len(module) > len(above):
                    break
            else:
                return name
            head, dot, rest = full[len(module) + 1:].partition(".")
            if head not in self.modules[module].imports:
                return full
            name, importer = self.modules[module].imports[head] + dot + rest, module
        return name

    def addresses(self, place: str) -> list[str]:
        if place not in self.known:
            self.known[place] = []  # a circle ends here
            own = self.own.get(place, "")
            found = [above + piece + ("" if instead else own) for parent, piece, instead in self.mounts.get(place, ())
                     for above in self.addresses(parent)]
            if len(found) > MANY:
                raise NewflowError(f"{place} has more than {MANY} addresses", "its routers include each other too often")
            self.known[place] = found or [own]
        return self.known[place]

    def entries(self) -> Iterator[tuple[str, Entry]]:
        views: dict[str, Entry] = {}
        for facts in self.read:
            yield from facts.entries
            views |= {key.split(" ", 2)[2]: entry for key, entry in facts.entries if entry.kind == "python"}
        for facts in self.read:
            for placed in facts.placed:
                place, entry = self.find(placed.place, facts.module), placed.entry
                view = self.find(placed.view, facts.module) if placed.view else ""
                if view in self.own:
                    continue
                if seen := views.get(view):
                    entry = Entry(entry.kind, entry.signature or seen.signature, entry.about or seen.about, seen.where)
                for address in self.addresses(place):
                    if placed.before != "cli " or address and address[0] != " ":  # else the group is none: a Discord bot has commands too
                        yield placed.before + address + placed.after, entry


class _Reader:
    """Everything that one file says."""

    def __init__(self, path: str, source: bytes) -> None:
        text = decode_source(source)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # they are about the code of others
            tree = ast.parse(text)
        self.path, self.lines = path, text.split("\n")
        self.facts = _Facts(_module(path))
        self.docstring = _first_line(ast.get_docstring(tree))
        self.comments: dict[int, str] = {}
        self.texts: dict[str, str] = {}
        self.lists: dict[str, ast.List] = {}
        self.taken: set[ast.AST] = set()  # functions that answer a route or a command
        self.visits = 0
        nodes = list(ast.walk(tree))
        functions = [node for node in nodes if isinstance(node, Function)]
        calls = [node for node in nodes if isinstance(node, ast.Call)]
        self.functions = {node.name: node for node in functions}
        self.inside = {line for node in functions if node.body[0].lineno > node.lineno
                       for line in range(_body(node)[0].lineno, (node.end_lineno or 0) + 1)}
        for node in nodes:
            if isinstance(node, ast.Import | ast.ImportFrom):
                self.facts.imports.update(self.imported(node))
        self.packages = {name.partition(".")[0] for name in self.facts.imports.values()}
        self.facts.click = not self.packages.isdisjoint(CLICK)
        for statement in tree.body:
            if isinstance(statement, ast.Assign) and isinstance(statement.targets[0], ast.Name):
                self.constant(statement.targets[0].id, statement.value)
        for node in nodes:
            if isinstance(node, ast.Assign | ast.AnnAssign) and isinstance(node.value, ast.Call):
                self.made(_join(self.facts.module, ast.unparse(_targets(node)[0])), node.value)
        for node in functions:
            for decorator in node.decorator_list:
                if self.decorated(node, decorator):
                    self.taken.add(node)
        for call in calls:
            self.called(call)
        if any(_last(call.func) in ("ArgumentParser", "add_parser", "add_argument") for call in calls):
            self.argparse(nodes)
        for node in nodes:
            if isinstance(node, ast.Assign | ast.AugAssign | ast.AnnAssign) and node.value and _last(_targets(node)[0]) == "urlpatterns":
                self.facts.own[_join(self.facts.module, "urlpatterns")] = "/"
                self.urls(node.value, "")
        if not {"migrations", "alembic"}.intersection(path.split("/")):
            self.define(tree, self.facts.module)

    # What names and texts mean

    def imported(self, node: ast.Import | ast.ImportFrom) -> Iterable[tuple[str, str]]:
        if isinstance(node, ast.Import):
            return [(name.asname or name.name.partition(".")[0], name.name if name.asname else name.name.partition(".")[0])
                    for name in node.names]
        package = self.facts.module.split(".")
        if not self.path.endswith("__init__.py"):
            package.pop()
        above = package[:max(0, len(package) - node.level + 1)] if node.level else []
        return [(name.asname or name.name, _join(*above, node.module or "", name.name)) for name in node.names]

    def constant(self, name: str, value: ast.expr) -> None:
        if isinstance(value, ast.List):
            self.lists[name] = value
        elif isinstance(value, ast.Constant | ast.JoinedStr | ast.BinOp) and len(text := self.text(value)) < 500:
            self.texts[name] = text

    def text(self, node: ast.expr | None) -> str:
        """A text as far as this file knows it. The rest stands in braces, as in an f-string."""
        if node is None:
            return ""
        if isinstance(node, ast.Constant):
            return "" if node.value is None else str(node.value)
        if isinstance(node, ast.JoinedStr):
            return "".join(self.text(value) for value in node.values)
        if isinstance(node, ast.FormattedValue):
            return self.text(node.value)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return self.text(node.left) + self.text(node.right)
        if isinstance(node, ast.Name) and node.id in self.texts:
            return self.texts[node.id]
        return self.docstring if isinstance(node, ast.Name) and node.id == "__doc__" else f"{{{ast.unparse(node)}}}"

    def name(self, node: ast.expr | None) -> str:
        """The full name of what stands there, "" when it is no name."""
        if not isinstance(node, ast.Name | ast.Attribute):
            return ""
        head, dot, rest = ast.unparse(node).partition(".")
        return self.facts.imports.get(head, _join(self.facts.module, head)) + dot + rest

    def where(self, node: ast.stmt | ast.expr) -> str:
        """The body of a function, or a call in it: a test has to go there. Everything else runs on import."""
        first = _body(node)[0] if isinstance(node, Function) else node
        used = first.lineno in self.inside
        return f"{self.path}:{first.lineno}-{node.end_lineno}" if used else f"{self.path}:{node.lineno}"

    def about(self, node: ast.stmt | ast.expr, *calls: ast.Call) -> str:
        """Help text, docstring or the comment above."""
        for call in calls:
            if text := _first_line(self.text(_argument(call, -1, *ABOUT))):
                return text
        lines = [node.lineno]
        if isinstance(node, Function | ast.ClassDef):
            if text := _first_line(ast.get_docstring(node)):
                return text
            lines = [decorator.lineno for decorator in node.decorator_list[:1]] + lines
        return next(filter(None, map(self.comment, lines)), "")

    def comment(self, line: int) -> str:
        """The first line of the comment that ends right above a line."""
        if line not in self.comments:
            text, number = "", line - 2
            while number >= 0 and (row := self.lines[number].strip()).startswith("#"):
                words = row.strip("# \t")
                if any(letter.isalpha() for letter in words) and not TOOL_NOTE.match(words):
                    text = words
                number -= 1
            self.comments[line] = text
        return self.comments[line]

    # Functions, classes and tables

    def define(self, owner: ast.Module | ast.ClassDef, name: str) -> None:
        public = _public(owner)
        for node in _statements(owner):
            if not isinstance(node, Function | ast.ClassDef) or node in self.taken:
                continue
            if node.name not in public if public is not None else node.name[0] == "_" and node.name not in ("__init__", "__call__"):
                continue
            full = _join(name, node.name)
            if isinstance(node, ast.ClassDef):
                signature = f"({', '.join([*map(ast.unparse, node.bases), *_words(node.keywords)])})"
                if not self.table(node) and (fields := _fields(node)):
                    signature += f" {{{'; '.join(fields)}}}"
                self.add(f"python class {full}", signature, node)
                self.define(node, full)
            else:
                marks = [mark for decorator in node.decorator_list if (mark := _last(decorator)) in MARKS]
                marks += ["async"] if isinstance(node, ast.AsyncFunctionDef) else []
                kind = "function" if isinstance(owner, ast.Module) else "method"
                self.add(f"python {kind} {full}", " ".join([*marks, _signature(node)]), node)

    def add(self, key: str, signature: str, node: ast.stmt | ast.expr, *calls: ast.Call) -> None:
        self.facts.entries.append((key, Entry(key.partition(" ")[0], signature, self.about(node, *calls), self.where(node))))

    def table(self, node: ast.ClassDef) -> bool:
        """An SQLAlchemy or Django model. False: this class is something else."""
        name, rules = "", ""
        django = any(isinstance(row, ast.Assign) and isinstance(row.value, ast.Call) and ast.unparse(row.value.func).startswith("models.")
                     for row in node.body) or "models.Model" in map(ast.unparse, node.bases)
        columns: list[tuple[str, str, ast.stmt, ast.Call | None]] = []
        for statement in node.body:
            if isinstance(statement, ast.ClassDef) and statement.name == "Meta":
                name = next((self.text(row.value) for row in statement.body
                             if isinstance(row, ast.Assign) and _last(row.targets[0]) == "db_table"), name)
            if not isinstance(statement, ast.Assign | ast.AnnAssign) or not isinstance(target := _targets(statement)[0], ast.Name):
                continue
            value, hint = statement.value, statement.annotation if isinstance(statement, ast.AnnAssign) else None
            call = value if isinstance(value, ast.Call) else None
            made = _last(call.func) if call else ""
            if target.id == "__tablename__":
                name = self.text(value)
            elif target.id == "__table_args__" and value:
                rules = ast.unparse(value)
            elif call and made in ("Column", "mapped_column"):
                columns.append((*self.column(call, target.id, hint), statement, call))
            elif call and django and made.endswith(("Field", "ForeignKey")):
                columns.append((target.id, f"{made}({_shown(call)})", statement, call))
            elif hint and not value and isinstance(hint, ast.Subscript) and _last(hint.value) == "Mapped":
                columns.append((target.id, ast.unparse(hint), statement, None))
        if not columns:
            return False
        if not name:
            app = self.facts.module.partition(".models")[0].rpartition(".")[2]
            name = f"{app}_{node.name.lower()}" if django else re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", node.name).lower()
        self.add(f"table {name}", rules, node)
        for column, signature, statement, call in columns:
            self.add(f"table {name}.{column}", signature, statement, *[call] if call else [])
        return True

    def column(self, call: ast.Call, name: str, hint: ast.expr | None) -> tuple[str, str]:
        named = bool(call.args) and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str)
        shown = _shown(call, 1 if named else 0)
        return self.text(call.args[0]) if named else name, " ".join(filter(None, [ast.unparse(hint) if hint else "", shown]))

    # Routes and commands

    def made(self, place: str, call: ast.Call) -> None:
        """`router = APIRouter(prefix="/orders")`, `app = typer.Typer()`"""
        maker = _last(call.func)
        if maker in ROUTERS:
            self.facts.own[place] = self.text(_argument(call, -1, "prefix", "url_prefix"))
        elif maker == "Typer":
            self.group(place, self.text(_argument(call, -1, "name")))
            self.facts.typers[place] = False
            self.placed("cli ", place, "", "", call, self.about(call, call) or self.docstring)

    def group(self, place: str, name: str) -> None:
        self.facts.own[place] = name
        self.facts.commands.add(place)

    def placed(self, before: str, place: str, after: str, signature: str, node: ast.stmt | ast.expr, about: str, view: str = "") -> None:
        entry = Entry(before.partition(" ")[0], signature, about, self.where(node))
        self.facts.placed.append(_Placed(before, place, after, entry, view))

    def decorated(self, node: Function, decorator: ast.expr) -> bool:
        call = decorator if isinstance(decorator, ast.Call) else ast.Call(decorator, [], [])
        verb = _last(call.func)
        if verb in ("command", "group", "callback"):
            return self.command(node, call, self.name(call.func).rpartition(".")[0], verb)
        if verb in (*METHODS, "route", "api_route", "websocket") and isinstance(call.func, ast.Attribute):
            return self.route(node, call, self.name(call.func.value), verb)
        return False

    def route(self, node: Function, call: ast.Call, router: str, verb: str) -> bool:
        address = _argument(call, 0, "path", "rule")
        path = self.text(address)
        if not address or path and path[0] != "/" and not (path[0] == "{" and router in self.facts.own):
            return False  # @mock.patch("shop.cart.total")
        words = [word for word in call.keywords if word.arg in RESPONSE]
        signature = ", ".join([_signature(node), *_words(words)])
        for method in [verb.upper()] if verb in (*METHODS, "websocket") else _methods(call):
            self.placed(f"http {method} ", router, path, signature, node, self.about(node, call))
        return True

    def command(self, node: Function, call: ast.Call, group: str, verb: str) -> bool:
        place, name = _join(self.facts.module, node.name), self.text(_argument(call, 0, "name"))
        known = group in self.facts.commands or self.facts.click  # else another file may know the group, or it is a Discord bot
        about = self.about(node, call)
        if verb == "callback":
            if group not in self.facts.typers:
                return False
            self.facts.typers[group] = True
            place = group
        elif group in CLICK:
            self.group(place, name)
            about = about or self.docstring
        else:
            self.facts.mounts.append((place, group, f" {name or _dashed(node.name)}", True))
            if verb == "group" and known:
                self.group(place, name)
        self.parameters(place, node, about, typed=group in self.facts.typers or self.packages.isdisjoint(("click", "rich_click")))
        return known

    def parameters(self, place: str, node: Function, about: str, typed: bool) -> None:
        """Click says them with decorators, Typer with the parameters of the function."""
        given = [(*self.argument(call), self.about(call, call)) for call in node.decorator_list
                 if isinstance(call, ast.Call) and _last(call.func) in ("option", "argument")]
        if typed and not given:
            given = list(self.typer(node))
        self.placed("cli ", place, "", " ".join(signature for option, signature, _ in given if not option), node, about)
        for option, signature, words in given:
            if option:
                self.placed("cli ", place, f" {option}", signature, node, words)

    def argument(self, call: ast.Call) -> tuple[str, str]:
        """An option by its long name and the rest; a positional argument without a name, as <path type=int>."""
        names = [self.text(value) for value in call.args]
        options = [name for name in names if name[:1] == "-"]
        rest = _words(word for word in call.keywords if word.arg not in SILENT)
        if not options:
            return "", f"<{' '.join(filter(None, [names[0] if names else '...', ', '.join(rest)]))}>"
        main = next((name for name in options if name[:2] == "--"), options[0])
        return main.partition("/")[0].strip(), ", ".join([name for name in options if name != main or "/" in name] + rest)

    def typer(self, node: Function) -> Iterator[tuple[str, str, str]]:
        arguments = [*node.args.posonlyargs, *node.args.args]
        defaults = [None] * (len(arguments) - len(node.args.defaults)) + node.args.defaults + node.args.kw_defaults
        for argument, default in zip([*arguments, *node.args.kwonlyargs], defaults, strict=True):
            hint = argument.annotation
            marks: list[ast.expr | None] = [default]
            if isinstance(hint, ast.Subscript) and _last(hint.value) == "Annotated" and isinstance(hint.slice, ast.Tuple):
                marks = [*hint.slice.elts[1:]]
                hint = hint.slice.elts[0]
            if hint and _last(hint) == "Context":
                continue
            call = next((mark for mark in marks if isinstance(mark, ast.Call) and _last(mark.func) in ("Option", "Argument")), None)
            if call and call is default:  # name: str = typer.Option("x", "--name")
                default = _argument(call, 0, "default")
                default = None if isinstance(default, ast.Constant) and default.value is ... else default
            names = [name for value in (call.args if call else []) if (name := self.text(value))[:1] == "-"]
            kind = ast.unparse(hint) if hint else ""
            if _last(call.func) == "Argument" if call else default is None:
                yield "", f"<{argument.arg}{': ' if kind else ''}{kind}{f' = {ast.unparse(default)}' if default else ''}>", ""
                continue
            main = next((name for name in names if name[:2] == "--"), names[0] if names else f"--{_dashed(argument.arg)}")
            shown = [name for name in names if name != main or "/" in name] + [f"{kind}{f' = {ast.unparse(default)}' if default else ''}"]
            about = _first_line(self.text(_argument(call, -1, *ABOUT))) if call else self.comment(argument.lineno)
            yield main.partition("/")[0].strip(), ", ".join(shown), about

    def called(self, call: ast.Call) -> None:
        """Calls that join routers and groups, and tables that are no classes."""
        verb = _last(call.func)
        if verb not in JOINS:
            return
        owner = self.name(call.func.value) if isinstance(call.func, ast.Attribute) else ""
        if verb in ("include_router", "register_blueprint", "mount") and owner:
            web = owner in self.facts.own or not self.packages.isdisjoint(WEB)  # a Telegram bot includes routers too
            path, child = _argument(call, 0, "path"), _argument(call, 1, "app")
            if verb != "mount":
                path, child = _argument(call, -1, "prefix", "url_prefix"), _argument(call, 0, "router", "blueprint")
            elif not web or not self.text(path).startswith("/"):
                return
            self.facts.mounts.append((self.name(child) or "?", owner, self.text(path), verb != "include_router" and path is not None))
            if web:
                self.placed("http ANY ", owner, f"{self.text(path)}/*", ast.unparse(child) if child else "", call, self.about(call),
                            view=self.name(child))
        elif verb in ("add_url_rule", "add_api_route") and owner:
            handler = _argument(call, 2, "view_func") if verb == "add_url_rule" else _argument(call, 1, "endpoint")
            for method in _methods(call):
                self.placed(f"http {method} ", owner, self.text(_argument(call, 0, "rule", "path")), "", call, self.about(call),
                            view=self.view(handler))
        elif verb in ("add_typer", "add_command") and owner:
            name = self.text(_argument(call, 1 if verb == "add_command" else -1, "name"))
            self.facts.mounts.append((self.name(_argument(call, 0, "cmd", "typer_instance")), owner, f" {name}", bool(name)))
        elif verb == "run" and self.name(call.func) == "typer.run" and call.args and (node := self.functions.get(_last(call.args[0]))):
            place = _join(self.facts.module, node.name)
            self.group(place, "")
            self.taken.add(node)
            self.parameters(place, node, self.about(node) or self.docstring, typed=True)
        elif verb == "Table" and len(call.args) > 2 and isinstance(call.args[1], ast.Name | ast.Attribute):  # its MetaData
            name, rules = self.text(call.args[0]), []
            for column in call.args[2:]:
                if isinstance(column, ast.Call) and _last(column.func) == "Column":
                    title, signature = self.column(column, "", None)
                    self.add(f"table {name}.{title}", signature, column, column)
                else:
                    rules.append(ast.unparse(column))
            self.add(f"table {name}", ", ".join(rules), call)

    def argparse(self, nodes: list[ast.AST]) -> None:
        """Follow the parsers from variable to variable, in the order of the text."""
        steps = sorted((node for node in nodes if isinstance(node, ast.Call | ast.Assign | ast.AnnAssign)),
                       key=lambda node: (node.end_lineno or 0, node.end_col_offset or 0, isinstance(node, ast.stmt)))
        passed = {node.arg for node in nodes if isinstance(node, ast.arg)} if "argparse" in self.packages else set()
        makers = [node for node in steps if isinstance(node, ast.Call) and _last(node.func) == "ArgumentParser"]
        places = {id(call): f"{self.facts.module}:{number}" for number, call in enumerate(makers)}
        shared = {id(call) for call in makers  # parsers that others take over with `parents`
                  if isinstance(value := _argument(call, -1, "add_help"), ast.Constant) and value.value is False}
        main = next((place for call, place in places.items() if call not in shared), f"{self.facts.module}:main")
        known: dict[int | str, str] = {}  # call or variable -> command
        positional: dict[str, list[str]] = defaultdict(list)
        commands: dict[str, tuple[ast.Call, str]] = {}
        for node in steps:
            if not isinstance(node, ast.Call):
                if id(node.value) in known:
                    known |= {ast.unparse(target): known[id(node.value)] for target in _targets(node)}
                continue
            verb = _last(node.func)
            if verb == "ArgumentParser":
                place = places[id(node)]
                if id(node) not in shared:
                    self.group(place, self.text(_argument(node, 0, "prog")))
                    commands[place] = (node, self.about(node, node) or self.docstring)
            elif verb in ("add_subparsers", "add_parser", "add_argument", "add_argument_group", "add_mutually_exclusive_group") \
                    and isinstance(node.func, ast.Attribute):
                owner = ast.unparse(node.func.value)
                place = known.get(id(node.func.value)) or known.get(owner, "")
                if not place:
                    if verb != "add_parser" and "parser" not in owner.lower() and owner not in passed:
                        continue  # options.add_argument("--headless") of Selenium
                    place = main
                    if not makers and main not in commands:
                        self.group(main, "")
                        commands[main] = (node, self.docstring)
                if verb == "add_parser":
                    name = self.text(_argument(node, 0, "name"))
                    self.facts.mounts.append((f"{place} {name}", place, f" {name}", True))
                    place = f"{place} {name}"
                    commands[place] = (node, self.about(node, node))
                    positional[place] += _words(word for word in node.keywords if word.arg == "aliases")
                elif verb == "add_argument":
                    option, signature = self.argument(node)
                    if option:
                        self.placed("cli ", place, f" {option}", signature, node, self.about(node, node))
                    else:
                        positional[place].append(signature)
            else:
                continue
            known[id(node)] = place
            above = _argument(node, -1, "parents")
            for parent in above.elts if isinstance(above, ast.List | ast.Tuple) else ():
                if common := known.get(ast.unparse(parent)):
                    self.facts.mounts.append((common, place, "", True))
        for place, (node, about) in commands.items():
            self.placed("cli ", place, "", " ".join(positional[place]), node, about)

    def urls(self, node: ast.AST, prefix: str) -> None:
        """The addresses in `urlpatterns`."""
        self.visits += 1
        if self.visits > 10 * MANY:
            raise ValueError("urlpatterns holds itself, or has too many addresses")
        if isinstance(node, ast.Name) and node.id in self.lists:
            self.urls(self.lists[node.id], prefix)
        elif not isinstance(node, ast.Call) or _last(node.func) not in ("path", "re_path", "url"):
            for part in ast.iter_child_nodes(node):
                self.urls(part, prefix)
        else:
            place = _join(self.facts.module, "urlpatterns")
            route = prefix + self.text(_argument(node, 0, "route", "regex")).removeprefix("^").removesuffix("$")
            view = _argument(node, 1, "view")
            if not isinstance(view, ast.Call) or _last(view.func) != "include":
                self.placed("http ANY ", place, route, "", node, self.about(node), view=self.view(view))
                return
            target = _argument(view, 0, "arg")
            if isinstance(target, ast.Tuple) and target.elts:
                target = target.elts[0]
            if isinstance(target, ast.List) or isinstance(target, ast.Name) and target.id in self.lists:
                self.urls(target, route)
                return
            other = _join(self.text(target) if isinstance(target, ast.Constant) else self.name(target), "urlpatterns")
            self.facts.mounts.append((other, place, route, True))
            self.placed("http ANY ", place, f"{route}*", ast.unparse(view), node, self.about(node), view=other)

    def view(self, node: ast.expr | None) -> str:
        """`views.order` in views.order, login_required(views.order) and views.Order.as_view()"""
        while isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute) and node.func.attr == "as_view":
                node = node.func.value
            else:
                node = node.args[-1] if node.args else None
        return self.name(node)


def _last(node: ast.expr) -> str:
    """`Column` in Column and in db.Column."""
    return node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""


def _targets(node: ast.Assign | ast.AnnAssign | ast.AugAssign) -> list[ast.expr]:
    return node.targets if isinstance(node, ast.Assign) else [node.target]


def _argument(call: ast.Call, position: int, *names: str) -> ast.expr | None:
    """By name, else by position; -1 is for those that are only given by name."""
    named = next((word.value for word in call.keywords if word.arg in names), None)
    return named or (call.args[position] if 0 <= position < len(call.args) else None)


def _words(keywords: Iterable[ast.keyword]) -> list[str]:
    return [f"{word.arg}={ast.unparse(word.value)}" if word.arg else f"**{ast.unparse(word.value)}" for word in keywords]


def _shown(call: ast.Call, first: int = 0) -> str:
    return ", ".join([*map(ast.unparse, call.args[first:]), *_words(word for word in call.keywords if word.arg not in SILENT)])


def _methods(call: ast.Call) -> list[str]:
    """Of a route: GET, unless `methods` says something else. ANY when only the running program knows."""
    given = _argument(call, -1, "methods")
    if given is None:
        return ["GET"]
    names = [name.value for name in getattr(given, "elts", []) if isinstance(name, ast.Constant) and isinstance(name.value, str)]
    return [name.upper() for name in names] or ["ANY"]


def _signature(node: Function) -> str:
    return f"({ast.unparse(node.args)})" + (f" -> {ast.unparse(node.returns)}" if node.returns else "")


def _fields(node: ast.ClassDef) -> list[str]:
    """What callers see of the data: the fields of a dataclass or a pydantic model, the members of an enum."""
    enum = any(_last(base).endswith(("Enum", "Flag", "Choices")) for base in node.bases)
    return [ast.unparse(row) for row in node.body
            if isinstance(row, ast.AnnAssign) and not _last(row.target).startswith("_")
            or enum and isinstance(row, ast.Assign) and not _last(row.targets[0]).startswith("_")]


def _body(node: Function) -> list[ast.stmt]:
    return node.body[1:] if len(node.body) > 1 and ast.get_docstring(node, clean=False) is not None else node.body


def _public(owner: ast.Module | ast.ClassDef) -> list[str] | None:
    """What `__all__` lists, None when there is no such list."""
    for node in owner.body if isinstance(owner, ast.Module) else ():
        if isinstance(node, ast.Assign) and _last(node.targets[0]) == "__all__" and isinstance(node.value, ast.List | ast.Tuple):
            names = [name.value for name in node.value.elts if isinstance(name, ast.Constant) and isinstance(name.value, str)]
            return names if len(names) == len(node.value.elts) else None
    return None


def _statements(node: ast.AST) -> Iterator[ast.stmt]:
    """Also those under `if` and `try`, but not those inside of functions and classes."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.stmt):
            yield child
        if not isinstance(child, ast.expr | Function | ast.ClassDef):
            yield from _statements(child)


def _first_line(text: str | None) -> str:
    return (text or "").strip().partition("\n")[0].strip()


def _dashed(name: str) -> str:
    return name.rpartition(".")[2].lower().replace("_", "-")
