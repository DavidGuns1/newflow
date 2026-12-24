"""What the snapshot finds in Python code: one sample per framework with its exact entries."""

import time
from textwrap import dedent

import pytest

from newflow.checks.contract import compare, snapshot, step


def look(files):
    """Name -> (signature, description)."""
    sources = {path: dedent(text).encode() for path, text in files.items()}
    return {key: (entry.signature, entry.about) for key, entry in snapshot(sources.get, sources).items()}


def only(kind, files):
    return {key: found for key, found in look(files).items() if key.startswith(kind + " ")}


def test_functions_classes_and_methods():
    assert look({"src/shop/cart.py": '''
        import sys
        from abc import ABC

        def total(items: list[int], tax: float = 0.2, *, rounded=True) -> int:
            """The sum.

            With tax.
            """
            return sum(items)

        # Sends it
        async def send(*to, **how): ...

        class Cart(ABC, metaclass=Meta):
            """A cart."""
            limit = 5

            def __init__(self, items=()): ...
            def __repr__(self): ...
            def _load(self): ...
            @property
            def size(self) -> int: ...
            @size.setter
            def size(self, value): ...
            @staticmethod
            def empty(): ...
            class Item: ...

        def _helper(): ...
        class _Hidden:
            def visible(self): ...

        if sys.platform == "win32":
            def alive(pid): ...
        else:
            def alive(pid, group): ...

        def outer():
            def inner(): ...
    '''}) == {
        "python function shop.cart.total": ("(items: list[int], tax: float=0.2, *, rounded=True) -> int", "The sum."),
        "python function shop.cart.send": ("async (*to, **how)", "Sends it"),
        "python class shop.cart.Cart": ("(ABC, metaclass=Meta)", "A cart."),
        "python method shop.cart.Cart.__init__": ("(self, items=())", ""),
        "python method shop.cart.Cart.size": ("property (self) -> int | setter (self, value)", ""),
        "python method shop.cart.Cart.empty": ("staticmethod ()", ""),
        "python class shop.cart.Cart.Item": ("()", ""),
        "python function shop.cart.alive": ("(pid) | (pid, group)", ""),
        "python function shop.cart.outer": ("()", ""),
    }


def test_fields_are_part_of_a_class():
    assert look({"shop/__init__.py": '''
        @dataclass(frozen=True)
        class Order:
            id: int
            total: float = 0
            _cache: dict

        class State(str, Enum):
            NEW = "new"
            PAID = "paid"
    '''}) == {"python class shop.Order": ("() {id: int; total: float = 0}", ""),
              "python class shop.State": ("(str, Enum) {NEW = 'new'; PAID = 'paid'}", "")}


def test_a_module_that_says_what_is_public():
    names = look({"shop.py": '__all__ = ["total", "_odd"]\ndef total(): ...\ndef helper(): ...\ndef _odd(): ...\n'})
    assert set(names) == {"python function shop._odd", "python function shop.total"}


@pytest.mark.parametrize(("new", "changed"), [
    ("def total(items, tax=0.2):\n    return 1", []),
    ("\n\n# better words\ndef total(items, tax = 0.2):\n    'Doc.'\n    return 2", []),
    ("def total(items, tax=0.3): ...", ["python function shop.total"]),
    ("def total(things, tax=0.2): ...", ["python function shop.total"]),
    ("def total(items: list, tax=0.2): ...", ["python function shop.total"]),
    ("async def total(items, tax=0.2): ...", ["python function shop.total"]),
])
def test_what_changes_a_function(new, changed):
    old, now = ({"shop.py": text.encode()} for text in ("def total(items, tax=0.2):\n    return 1", new))
    assert compare(snapshot(old.get, old), snapshot(now.get, now)).changed == changed


def test_where_a_test_has_to_pass():
    files = {"shop.py": dedent('''\
        def total(
            items,
            tax=0.2,
        ):
            """The sum."""
            result = sum(items)
            return result

        def short(): return 1

        class Cart: ...
    ''').encode()}
    where = {key.rpartition(" ")[2]: entry.where for key, entry in snapshot(files.get, files).items()}
    assert where == {"shop.total": "shop.py:6-7", "shop.short": "shop.py:9", "shop.Cart": "shop.py:11"}


FASTAPI = '''
    from fastapi import APIRouter, FastAPI
    from shop.models import Order

    PREFIX = "/api"
    app = FastAPI()
    router = APIRouter(prefix="/orders")

    @router.get("/{id}", response_model=Order, tags=["orders"])
    async def get_order(id: int, q: str | None = None) -> Order:
        """One order."""
        return load(id)

    @router.post("", status_code=201, summary="Create an order")
    def create(order: Order): ...

    # Forget the order
    @router.delete("/{id}")
    def delete(id: int): ...

    @app.websocket("/ws")
    async def prices(socket): ...

    app.include_router(router, prefix=f"{PREFIX}/v1")
'''


def test_fastapi():
    assert look({"src/shop/api.py": FASTAPI}) == {
        "http GET /api/v1/orders/{id}": ("(id: int, q: str | None=None) -> Order, response_model=Order", "One order."),
        "http POST /api/v1/orders": ("(order: Order), status_code=201", "Create an order"),
        "http DELETE /api/v1/orders/{id}": ("(id: int)", "Forget the order"),
        "http WEBSOCKET /ws": ("(socket)", ""),
    }


def test_a_removed_route():
    files = [{"src/shop/api.py": dedent(text).encode()} for text in (FASTAPI, FASTAPI.replace('@router.delete("/{id}")', "@cached"))]
    old, new = (snapshot(side.get, side) for side in files)
    assert compare(old, new).removed == ["http DELETE /api/v1/orders/{id}"]


def test_fastapi_routers_in_other_files():
    api = {
        "backend/app/main.py": '''
            from app.api import router
            from app.config import settings
            app = FastAPI()
            app.include_router(router, prefix=settings.API)
            # Sign in and out
            app.include_router(users.get_auth_router(backend), prefix="/auth")
        ''',
        "backend/app/api/__init__.py": '''
            from . import orders
            from .users import router as users_router
            router = APIRouter()
            router.include_router(orders.router, prefix="/orders")
            router.include_router(users_router)
        ''',
        "backend/app/api/orders.py": 'router = APIRouter()\n@router.get("/")\ndef all_orders(): ...',
        "backend/app/api/users.py": 'router = APIRouter(prefix="/users")\n@router.get("/me")\ndef me(): ...',
        "other/app/api/orders.py": 'router = APIRouter()\n@router.get("/")\ndef all_orders(): ...',
    }
    assert only("http", api) == {
        "http GET {settings.API}/orders/": ("()", ""),
        "http GET {settings.API}/users/me": ("()", ""),
        "http ANY /auth/*": ("users.get_auth_router(backend)", "Sign in and out"),
        "http GET /": ("()", ""),
    }


def test_flask():
    assert look({"shop/web.py": '''
        from flask import Blueprint, Flask

        orders = Blueprint("orders", __name__, url_prefix="/orders")

        def create_app():
            app = Flask(__name__)

            @app.get("/health")
            def health():
                return "ok"

            app.register_blueprint(orders)
            app.register_blueprint(orders, url_prefix="/old", name="old")
            app.add_url_rule("/about", view_func=about)
            return app

        @orders.route("/<int:id>", methods=["GET", "DELETE"])
        def order(id):
            """One order."""

        def about():
            """Who we are."""
    '''}) == {
        "http GET /health": ("()", ""),
        "http GET /orders/<int:id>": ("(id)", "One order."),
        "http DELETE /orders/<int:id>": ("(id)", "One order."),
        "http GET /old/<int:id>": ("(id)", "One order."),
        "http DELETE /old/<int:id>": ("(id)", "One order."),
        "http GET /about": ("()", "Who we are."),
        "python function shop.web.create_app": ("()", ""),
        "python function shop.web.about": ("()", "Who we are."),
    }


def test_django_addresses():
    assert only("http", {
        "config/urls.py": '''
            from django.contrib import admin
            from django.urls import include, path

            extra = [path("terms/", views.terms)]
            urlpatterns = [
                # Administration
                path("admin/", admin.site.urls),
                path("orders/", include(("shop.orders.urls", "shop"), namespace="orders")),
                path("auth/", include("rest_framework.urls")),
                path("legal/", include(extra)),
            ]
            if settings.DEBUG:
                urlpatterns += [path("debug/", debug)]
        ''',
        "shop/orders/urls.py": '''
            from . import views
            from .views import OrderList
            urlpatterns = [
                path("", OrderList.as_view(), name="list"),
                path("<int:pk>/", views.detail),
                re_path(r"^(?P<year>[0-9]{4})/$", login_required(views.year)),
            ]
        ''',
        "shop/orders/views.py": '''
            class OrderList(ListView):
                """All orders."""
            def detail(request, pk, lang="en"):
                """One order."""
                return 1
            def year(request, year): ...
        ''',
    }) == {
        "http ANY /admin/": ("", "Administration"),
        "http ANY /auth/*": ("include('rest_framework.urls')", ""),
        "http ANY /legal/terms/": ("", ""),
        "http ANY /debug/": ("", ""),
        "http ANY /orders/": ("(ListView)", "All orders."),
        "http ANY /orders/<int:pk>/": ("(request, pk, lang='en')", "One order."),
        "http ANY /orders/(?P<year>[0-9]{4})/": ("(request, year)", ""),
    }


def test_argparse():
    assert only("cli", {"shop/tool.py": '''
        """Shop tools."""
        import argparse

        def add_import(commands):
            load = commands.add_parser("import", aliases=["in"])
            load.add_argument("files", nargs="+", help="What to read")

        def main():
            common = argparse.ArgumentParser(add_help=False)
            common.add_argument("--verbose", "-v", action="store_true", help="Say more")
            parser = argparse.ArgumentParser(prog="shop", parents=[common])
            commands = parser.add_subparsers(dest="command")
            export = commands.add_parser("export", help="Write all orders")
            export.add_argument("path", type=Path)
            how = export.add_mutually_exclusive_group()
            how.add_argument("--format", choices=["csv", "json"], default="csv", help="Output format")
            for name in NAMES:
                commands.add_parser(name).add_argument("-x")
            add_import(commands)
    '''}) == {
        "cli shop": ("", "Shop tools."),
        "cli shop --verbose": ("-v, action='store_true'", "Say more"),
        "cli shop export": ("<path type=Path>", "Write all orders"),
        "cli shop export --format": ("choices=['csv', 'json'], default='csv'", "Output format"),
        "cli shop import": ("aliases=['in'] <files nargs='+'>", ""),
        "cli shop {name}": ("", ""),
        "cli shop {name} -x": ("", ""),
    }


def test_a_parser_that_comes_from_another_file():
    """The commands of NEWFLOW itself look like this."""
    assert only("cli", {"kit/commands/done.py": '''
        """Run the checks."""

        def add_arguments(parser):
            parser.add_argument("--wait", action="store_true", help="Only wait")
    '''}) == {"cli done": ("", "Run the checks."), "cli done --wait": ("action='store_true'", "Only wait")}


CLICK = '''
    import click

    @click.group()
    @click.option("--verbose/--quiet", default=False, help="Say more")
    def cli(verbose):
        """Shop tools."""

    @cli.command()
    @click.argument("path", type=click.Path(exists=True))
    @click.option("-f", "--format", "fmt", default="csv", help="Output format")
    def export_all(path, fmt):
        """Write all orders."""

    @cli.group()
    def db(): ...

    @db.command("migrate")
    def migrate_db(): ...

    @click.command(help="Remove old orders")
    @click.option("--days", type=int, required=True)
    def clean(days): ...

    cli.add_command(clean)
'''


def test_click_with_the_name_from_pyproject():
    assert look({"src/shop/cli.py": CLICK, "pyproject.toml": '[project.scripts]\nstore = "shop.cli:cli"\n'}) == {
        "cli store": ("", "Shop tools."),
        "cli store --verbose": ("--verbose/--quiet, default=False", "Say more"),
        "cli store export-all": ("<path type=click.Path(exists=True)>", "Write all orders."),
        "cli store export-all --format": ("-f, default='csv'", "Output format"),
        "cli store db": ("", ""),
        "cli store db migrate": ("", ""),
        "cli store clean": ("", "Remove old orders"),
        "cli store clean --days": ("type=int, required=True", ""),
    }


def test_click_in_two_files():
    found = only("cli", {"shop/cli.py": CLICK, "shop/extra.py": "from shop.cli import cli\n@cli.command()\ndef purge(): ..."})
    assert "cli shop purge" in found
    assert "cli shop clean" in found


def test_typer():
    assert look({"shop/cli.py": '''
        from typing import Annotated
        import typer

        app = typer.Typer(help="Shop tools.")
        users = typer.Typer()
        app.add_typer(users, name="users")

        @app.callback()
        def common(verbose: bool = False): ...

        @app.command()
        def export(ctx: typer.Context, path: Path, format: str = "csv",
                   dry_run: bool = typer.Option(False, "--dry-run", "-n", help="Only show")):
            """Write all orders."""

        @users.command("add")
        def add_user(name: str, role: Annotated[str, typer.Option(help="What they may do")] = "guest"): ...
    '''}) == {
        "cli shop": ("", "Shop tools."),
        "cli shop --verbose": ("bool = False", ""),
        "cli shop export": ("<path: Path>", "Write all orders."),
        "cli shop export --format": ("str = 'csv'", ""),
        "cli shop export --dry-run": ("-n, bool = False", "Only show"),
        "cli shop users": ("", ""),
        "cli shop users add": ("<name: str>", ""),
        "cli shop users add --role": ("str = 'guest'", "What they may do"),
    }


@pytest.mark.parametrize("text", [
    'app = typer.Typer()\n@app.command()\ndef main(name: str, count: int = 1):\n    """Say hello."""',
    'def main(name: str, count: int = 1):\n    """Say hello."""\ntyper.run(main)',
])
def test_a_single_typer_command_has_no_name_of_its_own(text):
    assert look({"greet.py": "import typer\n" + text}) == {"cli greet": ("<name: str>", "Say hello."), "cli greet --count": ("int = 1", "")}


def test_sqlalchemy():
    assert look({"shop/models.py": '''
        class Order(Base):
            """An order."""
            __tablename__ = "orders"
            __table_args__ = (UniqueConstraint("a", "b"),)
            id: Mapped[int] = mapped_column(primary_key=True)
            note: Mapped[str | None]
            total = Column("sum", Numeric(10, 2), default=0, comment="With tax")
            items: Mapped[list["Item"]] = relationship(back_populates="order")

        class OrderItem(db.Model):
            id = db.Column(db.Integer, primary_key=True)

        archive = Table("archive", metadata, Column("id", Integer), Index("x", "id"))
    '''}) == {
        "table orders": ("(UniqueConstraint('a', 'b'),)", "An order."),
        "table orders.id": ("Mapped[int] primary_key=True", ""),
        "table orders.note": ("Mapped[str | None]", ""),
        "table orders.sum": ("Numeric(10, 2), default=0", "With tax"),
        "table order_item": ("", ""),
        "table order_item.id": ("db.Integer, primary_key=True", ""),
        "table archive": ("Index('x', 'id')", ""),
        "table archive.id": ("Integer", ""),
        "python class shop.models.Order": ("(Base)", "An order."),
        "python class shop.models.OrderItem": ("(db.Model)", ""),
    }


def test_django_models():
    assert only("table", {"shop/orders/models/__init__.py": '''
        class Order(models.Model):
            total = models.DecimalField(max_digits=10, decimal_places=2, help_text="With tax")
            customer = models.ForeignKey("Customer", on_delete=models.CASCADE)
            objects = models.Manager()

        class Customer(models.Model):
            name = models.CharField(max_length=50)
            class Meta:
                db_table = "clients"
    ''', "shop/orders/migrations/0001_initial.py": "class Migration:\n    def up(self): ..."}) == {
        "table orders_order": ("", ""),
        "table orders_order.total": ("DecimalField(max_digits=10, decimal_places=2)", "With tax"),
        "table orders_order.customer": ("ForeignKey('Customer', on_delete=models.CASCADE)", ""),
        "table clients": ("", ""),
        "table clients.name": ("CharField(max_length=50)", ""),
    }


def test_look_alikes_are_no_interface():
    assert look({"shop/scrape.py": '''
        import argparse

        options = webdriver.ChromeOptions()
        options.add_argument("--headless")
        session.mount("https://", adapter)

        @bot.command()
        async def ping(ctx): ...

        @app.command("/hello")
        def hello(ack): ...

        @mock.patch("shop.cart.total")
        def patched(total): ...

        @cache.get(KEY)
        def cached(): ...
    '''}) == {"python function shop.scrape.ping": ("async (ctx)", ""), "python function shop.scrape.hello": ("(ack)", ""),
              "python function shop.scrape.patched": ("(total)", ""), "python function shop.scrape.cached": ("()", "")}


def test_a_telegram_bot_and_other_libraries_with_the_same_words():
    assert look({"bot.py": '''
        from aiogram import Dispatcher, Router
        from rich.table import Column, Table

        router = Router()
        dp = Dispatcher()
        dp.include_router(router)
        files.mount("/data", disk)
        table = Table("Name", "Sum", Column("Tax"))

        @bot.group()
        async def shop(ctx): ...

        @shop.command()
        async def pay(ctx): ...
    '''}) == {"python function bot.shop": ("async (ctx)", ""), "python function bot.pay": ("async (ctx)", "")}


def test_nothing_is_not_a_name_or_a_prefix():
    assert look({"api.py": '''
        router = APIRouter(prefix=None)
        app = FastAPI()
        app.include_router(router, prefix=None)
        @router.get("/x", summary=None)
        def x(): ...
    '''}) == {"http GET /x": ("()", "")}


def test_django_fields_of_other_packages():
    assert only("table", {"shop/models.py": '''
        class Order(models.Model):
            tags = ArrayField(models.CharField(max_length=5))

        class Form(forms.Form):
            tags = forms.CharField()
    '''}) == {"table shop_order": ("", ""), "table shop_order.tags": ("ArrayField(models.CharField(max_length=5))", "")}


def test_typer_beside_click_and_with_callbacks():
    assert only("cli", {"shop.py": '''
        import click
        import typer
        app = typer.Typer()
        users = typer.Typer()
        app.add_typer(users)

        @users.callback()
        def common():
            """People."""

        @users.command()
        def add(name: str): ...
    '''}) == {"cli shop": ("", ""), "cli shop users": ("", "People."), "cli shop users add": ("<name: str>", "")}


def test_typer_options_among_other_marks():
    assert only("cli", {"shop.py": '''
        import typer
        def main(count: Annotated[int, Field(gt=1), typer.Option("--number", help="How many")] = 2,
                 where: Annotated[str, typer.Argument()] = "."): ...
        typer.run(main)
    '''}) == {"cli shop": ("<where: str = '.'>", ""), "cli shop --number": ("int = 2", "How many")}


def test_a_parser_passed_to_a_helper_under_a_short_name():
    assert only("cli", {"shop.py": '''
        """Tools."""
        from argparse import ArgumentParser
        def common(p):
            # Say more
            p.add_argument("--verbose")
        def main():
            p = ArgumentParser()
            common(p)
    '''}) == {"cli shop": ("", "Tools."), "cli shop --verbose": ("", "Say more")}


def test_click_by_its_plain_names():
    assert only("cli", {"shop.py": '''
        from click import command, pass_context
        @command()
        @pass_context
        def clean(ctx): ...
    '''}) == {"cli shop": ("", "")}


def test_a_language_the_kit_does_not_know():
    files = {"main.go": b"package main"}
    assert step(snapshot(files.get, files), snapshot(files.get, files)).notes[0].startswith("found: nothing")
    files[".newflow/contract/manual.toml"] = b'"http GET /orders" = { signature = "()", about = "All orders" }'
    assert step({}, snapshot(files.get, files)).notes[0] == "found: 1 http"


@pytest.mark.parametrize("above", ["# noqa: S101", "# type: ignore", "# ----------", "# TODO later", "x = 1  # not above, beside", ""])
def test_what_is_no_description(above):
    assert look({"api.py": f'from flask import Flask\n{above}\n@app.get("/")\ndef f(): ...\n'})["http GET /"] == ("()", "")


def test_tests_and_foreign_code_are_no_interface():
    paths = ("tests/helpers.py", "shop/tests/api.py", "test_shop.py", "shop/cart_test.py", "conftest.py", "shop/tests.py",
             "node_modules/x/a.py", ".venv/lib/a.py", "docs/conf.py")
    assert look(dict.fromkeys(paths, "def f(): ...")) == {}


def test_two_programs_of_one_repository_keep_their_own_routes():
    health = '@app.get("/health")\ndef health({}):\n    """Fine."""'
    assert look({"a/app.py": health.format(""), "b/app.py": health.format("deep=False"), "c/app.py": health.format("")}) == {
        "http GET /health": ("()", "Fine."),
        "http GET /health (b/app.py)": ("(deep=False)", "Fine."),
        "http GET /health (c/app.py)": ("()", "Fine."),
    }


def test_the_list_of_the_ai():
    manual = """
        "http GET /" = "Front page"
        "http GET /told" = { about = "ignored", signature = "()" }
        "queue order.paid" = { signature = "id, total", about = "Sent after the payment" }
        "http GET /gone" = "Once it was here"
        "http" = "no address"
        "http GET /odd" = { signatur = "()" }
    """
    code = 'from flask import Flask\n@app.get("/")\ndef f(): ...\n@app.get("/told")\ndef g(x):\n    """In code."""'
    files = {"api.py": code.encode(), ".newflow/contract/manual.toml": dedent(manual).encode()}
    found = snapshot(files.get, files)
    assert (found["http GET /"].signature, found["http GET /"].about) == ("()", "Front page")
    assert (found["http GET /told"].signature, found["http GET /told"].about) == ("(x)", "In code.")
    assert (found["queue order.paid"].kind, found["queue order.paid"].signature) == ("queue", "id, total")
    problems = {key: entry.about for key, entry in found.items() if entry.kind == "unreadable"}
    assert len(problems) == 3
    assert "is not in the code" in problems["unreadable .newflow/contract/manual.toml http GET /gone"]
    [gone] = [failure for failure in step({}, found).failures if "/gone" in failure]
    assert gone.startswith(".newflow/contract/manual.toml: 'http GET /gone' is not in the code: remove the line")


FLASK = 'from flask import Flask\n@app.get("{}")\ndef f(**names): ...\n'


@pytest.mark.parametrize("told", ["{id}", "<int:id>", ":id", "[id]"])
@pytest.mark.parametrize(("path", "code", "name"), [
    ("web.py", FLASK.format("/carts/<int:number>/lines"), "http GET /carts/<int:number>/lines"),
    ("web.py", 'from fastapi import FastAPI\n@app.get("/carts/{number}/lines/")\ndef f(number): ...', "http GET /carts/{number}/lines/"),
    ("web.js", 'const app = require("express")();\napp.get("/carts/:number/lines", (a, b) => b.end());', "http GET /carts/:number/lines"),
    ("app/carts/[number]/lines/route.ts", "export function GET() {}", "http GET /carts/[number]/lines"),
    ("app/carts/[[...number]]/lines/route.ts", "export function GET() {}", "http GET /carts/[[...number]]/lines"),
])
def test_a_description_finds_its_route_in_whatever_way_the_parameter_is_written(path, code, name, told):
    for value in ('"The lines"', '{ about = "The lines", signature = "(id)" }'):
        files = {path: code.encode(), ".newflow/contract/manual.toml": f'"http GET /carts/{told}/lines" = {value}'.encode()}
        found = snapshot(files.get, files)
        assert {key: entry.about for key, entry in found.items() if entry.kind not in ("python", "js")} == {name: "The lines"}
        assert "(id)" not in found[name].signature, "the code is the better witness"


def test_a_description_does_not_go_to_another_route():
    routes = ("/carts/<int:number>", "/carts/<name>", "/orders/<id>/lines", "/orders/<id>/all", "/files/<name>.xml", "/bills")
    told = ("/carts/{id}", "/orders/{id}", "/orders/{id}/{part}", "/orders/all/lines", "/files/{name}.json", "/{bills}")
    manual = "".join(f'"http GET {name}" = "Wrong"\n' for name in told) + '"http POST /bills" = "Wrong"\n"http GET /carts/<name>" = "Right"'
    files = {f"{number}.py": FLASK.format(name).encode() for number, name in enumerate(routes)}
    files[".newflow/contract/manual.toml"] = manual.encode()
    found = snapshot(files.get, files)
    assert {key: entry.about for key, entry in found.items() if entry.kind == "http"} == {
        f"http GET {name}": "Right" if name == "/carts/<name>" else "" for name in routes}
    assert len([key for key, entry in found.items() if entry.kind == "unreadable"]) == len(told) + 1


@pytest.mark.parametrize(("content", "reason"), [
    (b"def f(:\n", "invalid syntax"),
    (b"x = 1\0\n", "null bytes"),
    (b"\n\nx = '\xff'\n", "utf-8"),
    (b"# coding: nonsense\n", "nonsense"),
    (b"x = " + b"-" * 200_000 + b"1\n", ""),
    (b"x = " + b"+".join([b"a.b"] * 20_000) + b"\ndef f(y=" + b"+".join([b"1"] * 20_000) + b"): ...\n", ""),
])
def test_a_file_that_python_cannot_read_is_named(content, reason):
    files = {"src/broken.py": content, "src/good.py": b"def f(): ...\n"}
    found = snapshot(files.get, files)
    assert reason in found["unreadable src/broken.py"].about
    assert found["unreadable src/broken.py"].about
    assert "python function good.f" in found


def test_encodings_that_python_knows():
    code = 'def итог(x="ё"):\n    """Сумма."""\n'
    for content in (code.encode("utf-8-sig"), ("# -*- coding: cp1251 -*-\n" + code).encode("cp1251"), code.replace("\n", "\r\n").encode()):
        files = {"src/корзина.py": content}
        [(key, entry)] = snapshot(files.get, files).items()
        assert (key, entry.signature, entry.about) == ("python function корзина.итог", "(x='ё')", "Сумма.")


def _chain(count):
    """Every router is included twice in the one before: 2 ** count addresses."""
    lines = [f"r{number} = APIRouter()" for number in range(count + 1)]
    lines += [f"r{n}.include_router(r{n + 1}, prefix='/{side}')" for n in range(count) for side in "ab"]
    return "\n".join([*lines, f"@r{count}.get('/x')\ndef x(): ..."])


HOSTILE = {
    "comments above one line": "# word\n" * 100_000 + "; ".join(["p.add_argument('--x')"] * 5_000),
    "comments": ("# word\n" * 50 + "@app.get('/x')\ndef f(): ...\n") * 1_500,
    "routers in a circle": "a = APIRouter(prefix='/a')\nb = APIRouter()\na.include_router(b)\nb.include_router(a)\n"
                           "@a.get('/x')\ndef f(): ...",
    "a list that holds itself": "urlpatterns = [path('x/', include(urlpatterns)), path('y/', include(urlpatterns))]",
    "lists that double": "a0 = []\n" + "\n".join(f"a{n + 1} = [path('x', include(a{n})), path('y', include(a{n}))]" for n in range(60))
                         + "\nurlpatterns = a60",
    "texts that double": "A0 = 'x'\n" + "\n".join(f"A{n + 1} = A{n} + A{n}" for n in range(60)) + "\n@app.get('/' + A60)\ndef f(): ...",
    "the same name": "def f(a): ...\n" * 20_000,
}


@pytest.mark.parametrize("name", HOSTILE)
def test_hostile_code_does_not_take_long(name):
    begun = time.process_time()  # of this process alone: the machine may be busy
    look({"api.py": "import argparse\nfrom fastapi import APIRouter\n" + HOSTILE[name]})
    assert time.process_time() - begun < 30


def test_routers_that_multiply_are_an_error_with_words():
    with pytest.raises(Exception, match="addresses"):
        look({"api.py": _chain(60)})
    assert len(look({"api.py": _chain(3)})) == 8
