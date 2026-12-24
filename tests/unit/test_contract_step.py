"""What a changed interface has to bring along: a description, a contract test, and a word about what is gone."""

import time

import pytest

from newflow.checks.contract import Diff, Entry, compare, snapshot, step
from newflow.checks.report import Step

ORDER = "http GET /orders/{id}"
TOTAL = "python function shop.cart.total"


def route(signature="(id: int)", about="One order", where="src/shop/api.py:14-18"):
    return Entry("http", signature, about, where)


def function(signature="(items)", where="src/shop/cart.py:4-9"):
    return Entry("python", signature, "", where)


def test_only_the_signature_counts_as_a_change():
    old = {ORDER: route(), TOTAL: function(), "cli shop old": Entry("cli", "", "", "a.py:1")}
    moved = {ORDER: route(about="Better words", where="src/new.py:1-2"), TOTAL: function(where="src/shop/cart.py:40-45"),
             "cli shop old": Entry("cli", "", "", "a.py:9")}
    assert compare(old, moved) == Diff([], [], [], [])
    new = {ORDER: route("(id: str)"), TOTAL: function(), "table orders.total": Entry("table", "integer", "", "1.sql:1")}
    assert compare(old, new) == Diff(added=["table orders.total"], changed=[ORDER], removed=["cli shop old"], undescribed=[])


def test_routes_and_commands_need_a_description_other_entries_do_not():
    new = {"http POST /orders": route(about=""), "cli shop export --format": Entry("cli", "", "", "a.py:3"), TOTAL: function(),
           "http GET /": route()}
    assert compare({}, new).undescribed == ["cli shop export --format", "http POST /orders"]
    assert compare({ORDER: route()}, {ORDER: route("()", about="")}).undescribed == [ORDER]
    assert compare({ORDER: route(about="")}, {ORDER: route(about="")}).undescribed == [], "old and unchanged"


def test_an_unchanged_interface_passes_without_contract_tests():
    same = {ORDER: route(), TOTAL: function(), "python class shop.cart.Cart": function("()")}
    result = step(same, same)
    assert (result.name, result.ok, result.failures) == ("contract", True, [])
    assert result.notes == ["found: 1 http, 2 python"]
    assert result.facts["found"] == {"http": 1, "python": 2}


def test_an_empty_snapshot_does_not_look_like_a_success():
    result = step({}, {})
    assert result.ok
    assert result.facts["found"] == {}
    assert result.notes[0].startswith("found: nothing")
    assert ".newflow/contract/manual.toml" in result.notes[0]


def test_settings_of_a_tool_are_no_interface_of_the_project():
    """The report of a project in Python counted three entries in JavaScript: the plugin that the kit itself had brought."""
    files = dict.fromkeys((".opencode/plugins/newflow.js", ".storybook/main.js", "src/a.js"), b"export const a = 1\n")
    assert {entry.where.partition(":")[0] for entry in snapshot(files.get, files).values()} == {"src/a.js"}


def test_a_new_route_without_a_description_is_named_with_the_places_for_it():
    result = step({}, {"http POST /orders": route(about="")})
    assert not result.ok
    [failure] = result.failures
    for words in ("http POST /orders", "src/shop/api.py:14-18", ".newflow/contract/manual.toml", '"http POST /orders" = "'):
        assert words in failure
    assert step({}, {"http POST /orders": route()}).ok


def test_a_change_needs_a_contract_test_that_runs_it():
    old, new = {TOTAL: function()}, {TOTAL: function("(items, tax=0.2)")}
    [failure] = step(old, new).failures
    for words in (TOTAL, "src/shop/cart.py:4-9", "(items)", "(items, tax=0.2)"):
        assert words in failure
    assert step(old, new, executed={"src/shop/cart.py": {1, 2, 9}}).ok
    assert not step(old, new, executed={"src/shop/cart.py": {1, 2, 3, 10}, "src/shop/other.py": {5}}).ok


def test_a_declaration_runs_on_import_and_proves_nothing():
    old, new = ({"table orders.total": Entry("table", kind, "", "src/models.py:7")} for kind in ("Integer", "Numeric"))
    assert not step(old, new, executed={"src/models.py": {6, 7, 8}}).ok
    assert step(old, new, tests=["assert columns('orders') == ['id', 'total']"]).ok


@pytest.mark.parametrize(("key", "test", "named"), [
    (TOTAL, "from shop.cart import total\nassert total([1]) == 1", True),
    (TOTAL, "import shop\nassert shop.total([1]) == 1", True),
    (TOTAL, "total = 5", False),
    (TOTAL, "from shop.cart import totals", False),
    ("python method shop.cart.Cart.__init__", "from shop.cart import Cart\nCart([])", True),
    ("python method shop.cart.Cart.add", "Cart().add(1)", True),
    ("python function shop.корзина.итог", "from shop.корзина import итог", True),
    (ORDER, "client.get('/orders/5')", True),
    (ORDER, 'client.get(f"/orders/{order.id}?full=1")', True),
    (ORDER, "requests.get('http://localhost:8000/api/orders/5/')", True),
    (ORDER, "fetch(`${base}/orders/${id}`, {method: 'GET'})", True),
    (ORDER, "const answer = await fetch(`${base}/orders/5`);", True),
    (ORDER, "json.load(urlopen('http://localhost:8000/orders/5'))", True),
    ("http POST /orders", "await fetch('/orders')", False),
    (ORDER, "client.delete('/orders/5')", False),
    (ORDER, "client.get('/orders')", False),
    (ORDER, "client.get('/orders/5/items')", False),
    ("http ANY /orders/<int:pk>/", "self.client.post('/orders/7/')", True),
    ("http GET /", 'client.get("/")', True),
    ("http GET /", "client.get('/orders') / 2", False),
    ("http GET /health (services/b/app.py)", "client.get('/health')", True),
    ("cli shop export --format", "main(['export', '--format=csv'])", True),
    ("cli shop export --format", "main(['export'])", False),
    ("cli shop dry-run", "run('shop', 'dry-run')", True),
    ("cli shop", "subprocess.run(['shop'])", True),
    ("table orders.total", "select total from orders", True),
    ("table billing.orders.total", "select total from orders", True),
    ("table orders.total", "select sum from orders", False),
    ("queue order.paid", "assert sent == ['order.paid']", True),
])
def test_what_it_means_to_name_an_entry(key, test, named):
    kind = key.split()[0]
    old, new = ({key: Entry(kind, signature, "words", "a.py:1")} for signature in ("(a)", "(b)"))
    assert step(old, new, tests=["import unrelated", test]).ok is named


def test_words_from_two_tests_do_not_add_up():
    old, new = ({"table orders.total": Entry("table", kind, "", "1.sql:7")} for kind in ("int", "numeric"))
    assert not step(old, new, tests=["select id from orders", "total = 1"]).ok


def test_what_is_gone_is_shown_and_does_not_fail():
    result = step({ORDER: route(), TOTAL: function()}, {TOTAL: function()})
    assert result.ok
    assert result.facts["removed"] == [ORDER]
    assert f"removed: {ORDER} (id: int)" in result.notes


def test_a_file_that_cannot_be_read_any_more_is_a_failure_an_old_one_is_a_note():
    good, bad = {"src/a.py": b"def f(): pass\n"}, {"src/a.py": b"def f(:\n"}
    before, after = (snapshot(files.get, files) for files in (good, bad))
    result = step(before, after)
    assert not result.ok
    assert result.failures[0].startswith("src/a.py:1: cannot be read")
    known = step(after, after)
    assert known.ok
    assert any(note.startswith("src/a.py:1: cannot be read") for note in known.notes)
    assert known.notes[0].startswith("found: nothing")
    assert step(after, before).ok


def test_the_facts_survive_the_report():
    result = step({ORDER: route(), TOTAL: function()}, {ORDER: route("()"), "http GET /": route()})
    assert Step.from_json(result.to_json()) == result
    assert {name: result.facts[name] for name in ("added", "changed", "removed")} == {
        "added": ["http GET /"], "changed": [ORDER], "removed": [TOTAL]}


@pytest.mark.parametrize("piece", ["/", "/a", "a", "-", "--a", "/{x}", " ", "\\"])
def test_naming_stays_quick_on_hostile_tests(piece):
    old, new = ({f"http GET {'/{a}' * 200}": route(signature), TOTAL: function(signature)} for signature in ("(a)", "(b)"))
    begun = time.process_time()  # of this process alone: the machine may be busy
    step(old, new, tests=[piece * (1_000_000 // len(piece))])
    assert time.process_time() - begun < 30
