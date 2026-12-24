"""The error of a note is looked up in the output of a command, as it was measured for the design."""

import random
import sqlite3
import time

import measured
import pytest

from newflow.brain import errors

NOISE = "\n".join(f"[{i:02}] step {i} ok, src/module_{i}/index.ts compiled in {i * 13} ms, GET /api/items/{i} 200" for i in range(40))


@pytest.fixture(scope="module")
def script():
    return measured.script("error_signature.py", until="# Cost with a big vault")


@pytest.fixture
def db():
    with sqlite3.connect(":memory:") as db:
        for statement in errors.TABLES:
            db.execute(statement)
        yield db
    db.close()


def record(db, *texts):
    for number, text in enumerate(texts, 1):
        errors.add(db, number, text)


def found(db, output, same_file=()):
    return sorted(errors.find(db, output, same_file))


@pytest.mark.parametrize(("text", "words"), [
    ("connect ECONNREFUSED 127.0.0.1:5432", ["connect", "econnrefused"]),
    ("413 Request Entity Too Large", ["413", "request", "entity", "too", "large"]),
    ("error[E0277]: the trait bound is not satisfied", ["error", "e0277", "the", "trait", "bound", "is", "not", "satisfied"]),
    ("KeyError at 0x7ffe12 after 1200 ms", ["keyerror", "at", "0x7ffe12", "after", "ms"]),
    ("Ошибка: файл не найден", ["ошибка", "файл", "не", "найден"]),
    ("can't open the file", ["can", "open", "the", "file"]),
    ("", []), ("42: 17", []), ("╰─▶ × ❯", []),
])
def test_words_of_a_text(text, words):
    assert [word for word, _ in errors.read(text)] == words


@pytest.mark.parametrize(("text", "names"), [
    ("cannot open 'config'", ["config"]),
    ("cannot open src/pages/Cart.tsx:24:18", ["cart.tsx"]),
    (r"cannot open C:\Program Files\shop\run.ps1.", ["program", "run.ps1"]),
    ("cannot open unix:///var/run/shop.sock.", ["shop.sock"]),
    ("cannot open \\\"order_items\\\"", ["order_items"]),
    ("cannot open userId", ["userid"]),
    ("cannot open shop-lib-1.8.0", ["shop-lib-1.8.0"]),
    ("cannot open report.json", ["report.json"]), ("cannot open index.js:4:2", ["index.js"]),
    ("cannot open ‘config’ or `cart'", ["config", "cart"]),
    ("cannot open \udcffcart_\x00id", ["cart_id"]),
    ("cannot open shop@1.2.0", []), ("cannot open the store", []),
])
def test_names_change_from_case_to_case(text, names):
    assert [word for word, kind in errors.read(text) if kind == "name"] == names


@pytest.mark.parametrize(("text", "words"), [
    ("shop.db.errors.UniqueKeyError", [(".uniquekey", "class")]), ("UniqueKey", [(".uniquekey", "class")]),
    ("bot.error.Conflict", [(".conflict", "class")]), ("KeyError", [("keyerror", "word")]), ("Conflict", [("conflict", "word")]),
])
def test_of_a_full_name_only_the_last_part_tells_something(text, words):
    assert list(errors.read(text)) == words


def test_the_measured_failures(db, script):
    """Every right note, no wrong one, also with 320 notes about everyday errors, where one right note stays silent."""
    wrapped = "{0}\n{1}\n{0}".format
    signed = {note["n"]: note["error"] for note in script["notes"] if note["error"]}
    for number, error in signed.items():
        errors.add(db, number, error)
    right = [found(db, wrapped(script["NOISE"], question["q"])) for question in script["related"]]
    assert right == [[question["n"]] for question in script["related"]]
    unrelated = [wrapped(script["NOISE"], text) for text in script["UNRELATED"]]
    assert len(unrelated) == 30
    assert not any(found(db, output) for output in unrelated)

    for number, error in enumerate(script["COMMON"] * 40, 1000):
        errors.add(db, number, error)
    right = [question["n"] in found(db, wrapped(script["NOISE"], question["q"])) for question in script["related"]]
    assert (sum(right), len(right)) == (9, 10)
    assert not any(found(db, output) for output in unrelated)


def test_seven_words_of_ten_must_stand_close_together(db):
    record(db, "alpha beta gamma delta epsilon zeta eta theta iota kappa")
    assert found(db, "so: alpha beta gamma, delta epsilon zeta, eta") == [1]
    assert found(db, "so: alpha beta gamma, delta epsilon zeta") == []
    assert found(db, "alpha beta gamma delta " + "other words " * 10 + "epsilon zeta eta theta iota kappa") == []


def test_no_match_is_lost_by_looking_only_at_the_rare_words(db):
    """The index holds a few words of every error. It must give the same answer as a look at every error."""
    chance = random.Random(7)
    vocabulary = [first + second for first in ("order", "cart", "login", "price", "photo") for second in ("ab", "cd", "ef", "gh", "kl")]
    recorded = [chance.sample(vocabulary, chance.randint(2, 9)) for _ in range(300)]
    record(db, *map(" ".join, recorded))
    hits = 0
    for _ in range(60):
        output = " ".join(chance.choices(vocabulary, k=40))
        where = errors.places(output)
        slow = [number for number, words in enumerate(recorded, 1) if errors.share(words, 2 * len(words) + errors.SPARE, where) >= 0.7]
        assert found(db, output, range(1, 301)) == slow
        hits += len(slow)
    assert hits > 300


# --- what a repeated failure has in common with the first one


@pytest.mark.parametrize(("recorded", "later"), [
    ("error: cannot write to src/pages/Cart.tsx: Disk quota exceeded",
     "error: cannot write to packages/ui/lib/icons/generated/Arrow.d.ts: Disk quota exceeded"),
    ("Cannot reach the worker at tcp:///srv/run/queue.sock. Has the queue been started?",
     "Cannot reach the worker at tcp://10.2.3.4:7000/. Has the queue been started?"),
    ("Column 'price' cannot be converted to 'Money'", "Column 'birthday' cannot be converted to 'LocalDate'"),
    ("shop.core.errors.WorkerCrashed: heartbeat lost", "queue.runtime.WorkerCrashedError: heartbeat lost"),
    ("warning C4996: 'strcpy': This function may be unsafe", "util.cpp(12): warning C4996: 'sprintf': This function may be unsafe"),
], ids=["path", "address", "quoted", "full name", "code"])
def test_what_changes_from_case_to_case_does_not_matter(db, recorded, later):
    record(db, recorded)
    assert found(db, f"{NOISE}\n{later}\n{NOISE}") == [1]


@pytest.mark.parametrize("recorded", [
    "RangeError: Maximum call stack size exceeded\n    at walk (src/tree/walk.ts:12:9)\n    at Array.forEach (<anonymous>)",
    'Traceback (most recent call last):\n  File "shop/cart.py", line 8, in total\n    price = rates[currency] * amount\n'
    "RangeError: Maximum call stack size exceeded",
    "RangeError: Maximum call stack size exceeded\nLINE 4: SELECT price FROM cart",
    "RangeError: Maximum call stack size exceeded\nnpm ERR! A complete log of this run can be found in: /home/a/.npm/_logs/1.log",
])
def test_the_line_that_says_what_happened_is_enough(db, recorded):
    record(db, recorded)
    assert found(db, f"{NOISE}\nRangeError: Maximum call stack size exceeded\n    at visit (lib/graph.js:3:1)") == [1]
    others = [
        "TypeError: tree is not iterable\n    at walk (src/tree/walk.ts:12:9)\n    at Array.forEach (<anonymous>)",
        'Traceback (most recent call last):\n  File "shop/cart.py", line 8, in total\n    price = rates[currency] * amount\n'
        "ZeroDivisionError: division by zero",
        "ERROR:  permission denied for table cart\nLINE 4: SELECT price FROM cart",
        "npm error Missing script: \"lint\"\nnpm error A complete log of this run can be found in: /home/b/.npm/_logs/2.log",
    ]
    assert not any(found(db, output) for output in others)


@pytest.mark.parametrize(("recorded", "other"), [
    ('cannot open a channel to the broker "localhost" (127.0.0.1), port 5672: Connection refused',
     'cannot open a channel to the broker "queue" (10.0.0.4), port 5672: login was refused'),
    ("tls: failed to verify certificate: x509: certificate signed by unknown authority",
     "tls: failed to verify certificate: x509: certificate has expired or is not yet valid"),
    ("OrmClientKnownRequestError: Unique constraint failed on the fields: (`email`)",
     "OrmClientKnownRequestError: Foreign key constraint failed on the field: `cart_id`"),
])
def test_the_part_after_the_last_colon_is_the_cause(db, recorded, other):
    record(db, recorded)
    assert found(db, other) == []
    assert found(db, recorded) == [1]


def test_a_number_of_http_must_be_the_same(db):
    record(db, "HTTP 409 Conflict: the cart was changed by another tab")
    assert found(db, "HTTP 409 Conflict: the cart was changed by another tab") == [1]
    assert found(db, "HTTP 412 Conflict: the cart was changed by another tab") == []


def test_who_reports_a_short_message_matters(db):
    record(db, "shop.errors.CartLockedError: write conflict")
    assert found(db, "CartLockedError: write conflict in cart 17") == [1]
    assert found(db, "docs/guide.md: write conflict, merge it by hand") == []


def test_another_program_may_leave_out_the_code(db):
    record(db, "Error: EDQUOT: disk quota exceeded, write", "npm ERR! code EDQUOT")
    assert found(db, "OSError: [Errno 122] Disk quota exceeded") == [1]
    assert found(db, "npm error code EDQUOT") == [2]


@pytest.mark.parametrize(("recorded", "same", "other"), [
    ("KeyError: 'SHOP_TOKEN'", "KeyError: 'SHOP_TOKEN'", "KeyError: 'user'"),
    ("FileNotFoundError: [Errno 2] No such file or directory: 'data/prices.csv'",
     "FileNotFoundError: [Errno 2] No such file or directory: '/srv/shop/prices.csv'",
     "error: Failed to spawn: `ruff`\n  No such file or directory"),
    ("SyntaxError: Unexpected token 'export'", "SyntaxError: Unexpected token 'export'", "Module parse failed: Unexpected token (12:4)"),
    ("Error: EACCES: permission denied, open '/etc/shop/keys.pem'", "Error: EACCES: permission denied, open '/etc/shop/keys.pem'",
     "Error: EACCES: permission denied, open '/var/log/app.log'"),
])
def test_when_the_message_tells_nothing_the_name_must_be_the_same(db, recorded, same, other):
    record(db, recorded)
    assert found(db, f"{NOISE}\n{same}") == [1]
    assert found(db, f"{NOISE}\n{other}") == []


def test_the_same_name_is_no_everyday_error(db):
    """When the name is the point, notes about other names do not count."""
    record(db, *(f"KeyError: '{name}'" for name in ("price", "user", "SHOP_TOKEN", "id", "mail")))
    assert found(db, "KeyError: 'SHOP_TOKEN'") == [3]


def test_the_note_with_the_same_name_comes_first(db):
    record(db, "ModuleNotFoundError: No module named 'pandas'", "ModuleNotFoundError: No module named 'shop'")
    shares = errors.find(db, "ModuleNotFoundError: No module named 'shop'")
    assert sorted(shares) == [1, 2]
    assert shares[2] > shares[1]


def test_the_same_program_that_ended_with_an_error_proves_nothing(db):
    record(db, "error: script 'deploy' exited with code 1")
    assert found(db, "error: script 'deploy' exited with code 1") == []
    assert found(db, "error: script 'deploy' exited with code 1", {1}) == [1]


def test_an_error_of_more_than_three_notes_needs_the_file(db):
    """The names in it do not make it another error."""
    record(db, *(f"KeyError: 'user_{name}' while loading the page" for name in ("id", "mail", "name")))
    assert found(db, "KeyError: 'user_id' while loading the page") == [1, 2, 3]
    errors.add(db, 4, "KeyError: 'order_id' while loading the page")
    assert found(db, "KeyError: 'user_id' while loading the page") == []
    assert found(db, "KeyError: 'user_id' while loading the page", {2, 9}) == [2]


@pytest.mark.parametrize("recorded", [
    "npm ERR! code ELIFECYCLE", "error Command failed with exit code 1.", "Expected: 1200\nReceived: 1190", "AssertionError: assert 3 == 4",
    "FAILED tests/test_cart.py::test_total - AssertionError: assert 3 == 4", "Traceback (most recent call last):", "TypeError",
    "exit code 1",
])
def test_words_that_every_failure_prints_need_the_file(db, recorded):
    record(db, recorded)
    outputs = [
        "FAILED tests/test_login.py::test_name - AssertionError: assert 'a' == 'b'\n1 failed, 3 passed",
        "npm ERR! code ELIFECYCLE\nnpm ERR! errno 1\nnpm ERR! shop@1.0.0 test: `vitest`\nnpm ERR! Exit status 1",
        "FAIL src/user.test.ts\n  Expected: 5\n  Received: 6\nerror Command failed with exit code 1.",
        "Traceback (most recent call last):\n  File \"bot.py\", line 3, in <module>\nTypeError: exit code 1",
    ]
    assert not any(found(db, output) for output in outputs)
    assert found(db, recorded + "\n" + NOISE, {1}) == [1]


def test_only_the_end_of_a_long_output_is_read(db):
    record(db, "database is locked by another process")
    line = "database is locked by another process\n"
    assert found(db, line + "ok\n" * 290) == [1]
    assert found(db, line + "ok\n" * 310) == []
    assert found(db, line + "x" * 1_000_000) == []


def test_colours_do_not_hide_an_error(db):
    record(db, "TypeError: Cannot read properties of undefined")
    coloured = "\x1b[31m\x1b[1mTypeError\x1b[22m: \x1b[39mCannot \x1b[38:5:9mread\x1b[0m\x1b[?25l \x1b[1mproperties\x1b[0m of undefined"
    assert found(db, coloured) == [1]


def test_a_recorded_log_does_not_fill_the_index(db):
    record(db, "\n".join(f"alpha{'x' * number} beta gamma" for number in range(1000)), "alpha beta gamma " * 10_000)
    assert db.execute("SELECT count(*) FROM errors").fetchone()[0] <= 21
    assert max(len(words) for words, in db.execute("SELECT words FROM errors")) < 2000


def test_a_note_without_words_in_its_error_is_not_indexed(db):
    record(db, "", "1: 2", "'./a.b'")
    assert db.execute("SELECT count(*) FROM anchors").fetchone() == (0,)
    assert found(db, "") == []


@pytest.mark.parametrize("piece", [
    "1", "1.", "'a.", "'....", "0x", ":1", "\x1b[1", "\x1b[", "a_", "A_", "error ", "'./a b", "4", "\r", "Aa", "A", "a-", "E1", "/a", " ",
    " |", "\n ",
    "webpack ", "exit ", "for more information", "run with --a", "failed at the ", "emitted error event on a", "@1",
])
def test_hostile_text_takes_time_in_proportion_to_its_length(db, piece):
    """Four times the text takes four times as long, and not sixteen times. No number of seconds would be right on every computer."""
    record(db, "error a_a_ failed", "error error error error error", "webpack exit alpha Aa")
    took = []
    for length in (50_000, 200_000):
        text = piece * (length // len(piece))
        started = time.process_time()
        found(db, text)
        errors.add(db, 9, text)
        errors.add(db, 10, f"alpha {text}: beta")
        took.append(time.process_time() - started)
    assert took[1] < 9 * took[0] + 0.5, took
