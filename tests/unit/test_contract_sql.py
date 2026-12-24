"""Tables from SQL files, applied in their order, and from a Prisma schema."""

import time
from textwrap import dedent

import pytest

from newflow.checks.contract import compare, snapshot


def look(files):
    """Name without `table ` -> signature."""
    sources = {path: dedent(text).encode() for path, text in files.items()}
    return {key.removeprefix("table "): entry.signature for key, entry in snapshot(sources.get, sources).items()}


ORDERS = "create table orders (id int primary key, total numeric(10, 2) not null default 0);"


def test_create_table():
    assert look({"db/1.sql": '''
        -- create table commented (id int);
        /* create table commented (id int); */
        CREATE TABLE IF NOT EXISTS public.orders (
            id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, -- the number; of the order
            "Total" numeric(10, 2) DEFAULT 0 NOT NULL,
            state text NOT NULL DEFAULT 'new, or; paid' CHECK (state IN ('new', 'paid')),
            key text,
            customer_id int REFERENCES customers (id) ON DELETE CASCADE,
            CONSTRAINT one UNIQUE (id, "Total"),
            FOREIGN KEY (customer_id) REFERENCES customers (id)
        );
        create temporary table draft (id int);
        create table billing.bills (id int);
        create index orders_state on orders (state);
        insert into orders values (1, 'create table fake (id int);');
    '''}) == {
        "orders": "constraint one unique (id, Total), foreign key (customer_id) references customers (id)",
        "orders.id": "bigint generated always as identity primary key",
        "orders.Total": "numeric (10, 2) default 0 not null",
        "orders.state": "text check (state in ('new', 'paid')) default 'new, or; paid' not null",
        "orders.key": "text",
        "orders.customer_id": "int references customers (id) on delete cascade",
        "billing.bills": "",
        "billing.bills.id": "int",
    }


@pytest.mark.parametrize(("change", "after"), [
    ("alter table orders add column note text", {"note": "text"}),
    ("ALTER TABLE ONLY public.orders ADD note text, ADD COLUMN IF NOT EXISTS paid bool DEFAULT false",
     {"note": "text", "paid": "bool default false"}),
    ("alter table orders add (note text, paid bool)", {"note": "text", "paid": "bool"}),
    ("alter table orders drop column total", {"total": None}),
    ("alter table if exists orders drop total cascade", {"total": None}),
    ("alter table orders drop column if exists missing", {}),
    ("alter table orders rename column total to amount", {"total": None, "amount": "numeric (10, 2) default 0 not null"}),
    ("alter table orders rename total to amount", {"total": None, "amount": "numeric (10, 2) default 0 not null"}),
    ("alter table orders alter column total type bigint using total::bigint", {"total": "bigint default 0 not null"}),
    ("alter table orders alter total set data type bigint, alter total drop default", {"total": "bigint not null"}),
    ("alter table orders alter column total drop not null", {"total": "numeric (10, 2) default 0"}),
    ("alter table orders alter column id set not null, alter id set default nextval('s')",
     {"id": "int default nextval ('s') not null primary key"}),
    ("alter table `orders` modify column `total` decimal(12,2) null", {"total": "decimal (12, 2) null"}),
    ("alter table orders change total amount int not null", {"total": None, "amount": "int not null"}),
    ("alter table orders add constraint positive check (total > 0)", {"": "constraint positive check (total > 0)"}),
    ("alter table orders add constraint a unique (id); alter table orders drop constraint a", {}),
    ("alter table orders enable row level security", {}),
    ("alter table orders add note text, algorithm=inplace, lock=none", {"note": "text"}),
    ("alter table orders add note text, owner to shop, enable row level security", {"note": "text"}),
    ("alter table [orders] add note text, paid bit not null", {"note": "text", "paid": "bit not null"}),
    ("alter table orders drop column id, total", {"id": None, "total": None}),
    ("alter table orders alter id add generated always as identity", {"id": "int generated always as identity primary key"}),
    ("alter table orders alter id add generated always as identity; alter table orders alter id drop identity if exists", {}),
    ("alter table orders alter id restart with 5, alter total set statistics 9, alter total reset (n_distinct)", {}),
    ("alter table [orders] alter column total bigint not null", {"total": "bigint not null"}),
    ("alter table orders alter total type text collate \"C\"", {"total": "text collate C default 0 not null"}),
    ("select 1; drop table if exists other, orders cascade", {"": None, "id": None, "total": None}),
])
def test_later_files_change_the_table(change, after):
    expected = {"orders": "", "orders.id": "int primary key", "orders.total": "numeric (10, 2) default 0 not null"}
    for column, signature in after.items():
        expected[f"orders.{column}".rstrip(".")] = signature
    assert look({"db/001.sql": ORDERS, "db/002.sql": change}) == {name: text for name, text in expected.items() if text is not None}


def test_files_are_applied_in_the_order_of_their_numbers():
    files = {"m/V1__init.sql": ORDERS, "m/V2__a.sql": "alter table orders add a int", "m/V10__a.sql": "alter table orders drop a"}
    assert "orders.a" not in look(files)


def test_a_table_that_is_built_anew_as_sqlite_needs_it():
    assert look({"1.sql": ORDERS, "2.sql": """
        create table orders_new (id integer);
        insert into orders_new select id from orders;
        drop table orders;
        alter table orders_new rename to orders;
    """}) == {"orders": "", "orders.id": "integer"}


@pytest.mark.parametrize("files", [
    {"1.up.sql": ORDERS, "1.down.sql": "drop table orders;"},
    {"1/up.sql": ORDERS, "1/down.sql": "drop table orders;"},
    {"1.sql": f"-- migrate:up\n{ORDERS}\n-- migrate:down\ndrop table orders;"},
    {"1.sql": f"-- +goose Up\n{ORDERS}\n-- +goose Down\ndrop table orders;"},
])
def test_the_way_back_is_not_applied(files):
    assert look(files) == {"orders": "", "orders.id": "int primary key", "orders.total": "numeric (10, 2) default 0 not null"}


def test_text_that_looks_like_sql():
    assert look({"1.sql": """
        create function f() returns void as $body$ begin; create table inner_one (id int); end $body$ language plpgsql;
        create table `it's` (a text default 'it''s; fine', b text comment 'A; "note"');
        create table [dbo].[Order Lines] ([Line No] int, tags text[]);
        create table copy as select 1;
    """}) == {"it's": "", "it's.a": "text default 'it''s; fine'", "it's.b": "text", "Order Lines": "", "Order Lines.Line No": "int",
              "Order Lines.tags": "text []", "copy": "as select 1"}


def test_sql_server_separates_with_go():
    assert look({"1.sql": """
        CREATE TABLE [dbo].[a] ([id] INT NOT NULL)
        GO
        CREATE TABLE b (go int)
        go
        ALTER TABLE a ADD x INT, y INT
    """}) == {"a": "", "a.id": "int not null", "a.x": "int", "a.y": "int", "b": "", "b.go": "int"}


@pytest.mark.parametrize("name", ["new", "billing.new"])  # Postgres takes only the first, MySQL both
def test_a_renamed_table_stays_in_its_schema(name):
    sql = f"create table billing.old (id int); alter table billing.old rename to {name};"
    assert list(look({"1.sql": sql})) == ["billing.new", "billing.new.id"]


@pytest.mark.parametrize("action", [
    "with check add constraint fk foreign key (id) references b (id)", "modify (id bigint)", "rename b", "partition by hash (id)",
    "alter column gone type bigint", "drop column gone", "drop constraint a_id_fkey", "alter constraint fk deferrable"])
def test_what_is_not_understood_counts_as_a_change_of_the_table(action):
    sql = f"create table a (id int references b); alter table a {action}"
    assert look({"1.sql": sql}) == {"a": action, "a.id": "int references b"}


def test_what_nobody_relies_on_is_no_change():
    actions = ["owner to me", "enable row level security", "drop column if exists gone", "drop index i", "engine=innodb"]
    sql = "create table a (id int);" + "".join(f"alter table a {action};" for action in actions)
    assert look({"1.sql": sql}) == {"a": "", "a.id": "int"}


def test_a_table_that_is_made_elsewhere():
    assert look({"1.sql": "alter table users add age int; alter table logs owner to me"}) == {"users": "", "users.age": "int"}


def test_mysql():
    assert look({"1.sql": r"""
        CREATE TABLE `users` (
          `id` int unsigned NOT NULL AUTO_INCREMENT COMMENT 'It\'s; the "id"',
          `key` varchar(20),
          PRIMARY KEY (`id`),
          KEY `by_key` (`key`),
          UNIQUE KEY (`key`)
        ) ENGINE=InnoDB;
        create table next (id int);
    """}) == {"users": "key by_key (key), primary key (id), unique key (key)", "users.id": "int unsigned not null auto_increment",
              "users.key": "varchar (20)", "next": "", "next.id": "int"}


def test_a_changed_type_is_a_changed_entry():
    old = {"1.sql": ORDERS.encode()}
    new = {**old, "2.sql": b"alter table orders alter column total type bigint; alter table orders drop column id"}
    diff = compare(snapshot(old.get, old), snapshot(new.get, new))
    assert (diff.added, diff.changed, diff.removed) == ([], ["table orders.total"], ["table orders.id"])


def test_prisma():
    assert look({"prisma/schema.prisma": '''
        datasource db { provider = "postgresql" }
        /// A customer
        model Customer {
          id     Int     @id @default(autoincrement())
          email  String? @unique @map("e-mail") // not a comment: "x"
          site   String  @default("http://x // y")
          orders Order[]
          @@index([email, site])
          @@map("customers")
        }
        // model Old { id Int }
        model Order {
          id Int @id
        }
        enum State {
          NEW
        }
    ''', "prisma/migrations/1_init/migration.sql": "create table customers (id int);"}) == {
        "customers": "@@index([email, site])",
        "customers.id": "Int @id @default(autoincrement())",
        "customers.e-mail": "String? @unique",
        "customers.site": 'String @default("http://x // y")',
        "customers.orders": "Order[]",
        "Order": "",
        "Order.id": "Int @id",
    }


def test_a_table_known_from_sql_and_from_a_model_keeps_the_name_for_sql():
    model = "class Order(Base):\n    __tablename__ = 'orders'\n    id = Column(Integer)\n"
    before, after = {"db/1.sql": ORDERS.encode()}, {"db/1.sql": ORDERS.encode(), "app/models.py": model.encode()}
    diff = compare(snapshot(before.get, before), snapshot(after.get, after))
    assert diff.changed == diff.removed == []
    assert "table orders.id (app/models.py)" in diff.added


def test_where_a_column_stands():
    files = {"db/1.sql": b"create table a (\n  id int,\n  b int\n);\n", "db/2.sql": b"\nalter table a alter b type text;"}
    assert {key: entry.where for key, entry in snapshot(files.get, files).items()} == {
        "table a": "db/1.sql:1", "table a.id": "db/1.sql:2", "table a.b": "db/2.sql:2"}


def test_a_file_that_is_no_text_is_named():
    files = {"1.sql": ORDERS.encode("utf-16"), "2.sql": "\ufeff".encode() + ORDERS.encode()}
    found = snapshot(files.get, files)
    assert "utf-8" in found["unreadable 1.sql"].about
    assert "table orders.id" in found


PIECES = ["'", '"', "`", "[", "[a", "$", "$a$", "/*", "*/", "-", "--", "(", ")", ",", ";", "\\", " ", "\n", "a ", "1.", "''\\'", "`'\\'",
          "create table ", "create table a (", "alter table a add b int;", "create table a (b int);", "\0", "ы"]
HOSTILE = {piece: piece * (200_000 // len(piece)) for piece in PIECES} | {
    "comments without an end": "/* " * 170_000,  # each could be looked for up to the end of the file
    "texts without an end": "".join(f"$a{number}$ " for number in range(60_000))}


@pytest.mark.parametrize("case", HOSTILE)
@pytest.mark.parametrize("name", ["1.sql", "schema.prisma"])
def test_hostile_files_do_not_take_long(name, case):
    start = "create table a (x int); " if name == "1.sql" else "model A {\n x "
    begun = time.process_time()  # of this process alone: the machine may be busy
    look({name: start + HOSTILE[case]})
    assert time.process_time() - begun < 30
