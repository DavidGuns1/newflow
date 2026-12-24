"""What the snapshot finds in JavaScript and TypeScript: one sample per framework with its exact entries."""

import gc
import time
from textwrap import dedent

import pytest

from newflow.checks.contract import compare, snapshot, step


def shot(files):
    sources = {path: text if isinstance(text, bytes) else dedent(text).encode() for path, text in files.items()}
    return snapshot(sources.get, sources)


def look(files):
    """Name -> (signature, description)."""
    return {key: (entry.signature, entry.about) for key, entry in shot(files).items()}


def only(kind, files):
    return {key: found for key, found in look(files).items() if key.startswith(kind + " ")}


def test_exports_of_a_module():
    assert look({"src/cart.js": '''
        import { Client } from "./client.js";

        /**
         * The sum.
         * @param items what to add
         */
        export function total(items, tax = 0.2, { rounded = true, ...rest } = {}, ...more) {
          return 1;
        }

        // Sends it
        // eslint-disable-next-line
        export const send = async (to) => {
          await post(to);
        };
        export const LIMIT = 5, NAME = 'shop', _secret = 1;
        export const one = x => x;
        export const client = new Client({ retries: 3 }), odd = a || b;
        export let later, soon;
        export const { on, off: stop, ...others } = client.events;
        export const api = { list(page) {}, load: async (id) => {}, limit: 5 };

        function helper(a) {}  // not above, beside
        const unused = (a) => a;
        class Basket extends Array {
          #secret = 1;
          _size = 0;
          items = [];
          constructor(items = []) { super(); }
          static empty() {}
          async *pages(size) {}
          get total() { return 1; }
          set total(value) {}
          #hidden() {}
          _internal() {}
          onClick = (event) => <b>it's, "one; {event}</b>;
        }
        export { helper as assist, Basket as default };
    '''}) == {
        "js function src/cart.total": ("(items, tax = 0.2, {rounded = true, ...rest} = {}, ...more)", "The sum."),
        "js function src/cart.send": ("async (to)", "Sends it"),
        "js const src/cart.LIMIT": ("", ""),
        "js const src/cart.NAME": ("", ""),
        "js function src/cart.one": ("(x)", ""),
        "js const src/cart.client": ("", ""),
        "js const src/cart.odd": ("", ""),
        "js const src/cart.later": ("", ""),
        "js const src/cart.soon": ("", ""),
        "js const src/cart.on": ("", ""),
        "js const src/cart.stop": ("", ""),
        "js const src/cart.others": ("", ""),
        "js const src/cart.api": ("", ""),
        "js method src/cart.api.list": ("(page)", ""),
        "js method src/cart.api.load": ("async (id)", ""),
        "js function src/cart.assist": ("(a)", ""),
        "js class src/cart": ("default extends Array {items}", ""),
        "js method src/cart.constructor": ("(items = [])", ""),
        "js method src/cart.empty": ("static ()", ""),
        "js method src/cart.pages": ("async * (size)", ""),
        "js method src/cart.total": ("get () | set (value)", ""),
        "js method src/cart.onClick": ("(event)", ""),
    }


def test_types_are_kept_as_text():
    assert look({"src/order.ts": '''
        /** An order. */
        export interface Order<T = string> extends Base, Other<T> {
          id: number;
          /** With tax */
          total?: Money
          lines: Array<{ sku: string; count: number }>;
          pay(how: "card" | "cash"): Promise<void>;
        }
        export type State =
          | "new"
          | "paid";
        export type Maybe<T> = T extends string ? { a: T } : (x: T) => null
        export enum Size { Small = 1, Large }
        export declare const enum Flag { On }
        interface Hidden { a: string }

        export function price(order: Order, currency: "eur" | "usd" = "eur"): Promise<Map<string, number>> { return load(order); }
        export function parse(text: string): Order;
        export function parse(text: number): { a: number };
        export function parse(text: any): any { return text; }
        export const load = async <T,>(id: T, { deep }: { deep?: boolean } = {}): Promise<Order | null> => null;
        export const config: Config = { a: 1 };
        export const handler: Handler<Event> = async (event) => {};

        @Injectable()
        export abstract class Store<T> extends Base<{ a: T }> implements Reader, Writer<T> {
          readonly name: string = "x";
          private cache = new Map<string, number>();
          protected inner: string;
          count?: number
          static defaults: Options;
          @Input() label!: string;
          static { init(); }
          constructor(private readonly db: Db, public size = 5) { super(); }
          abstract find(id: number): T | undefined;
          save(item: T): void {}
        }
        export default Store;
    '''}) == {
        "js interface src/order.Order": (
            '<T = string> extends Base, Other<T> {id: number, total?: Money, lines: Array<{sku: string, count: number}>, '
            'pay(how: "card" | "cash"): Promise<void>}', "An order."),
        "js type src/order.State": ('"new" | "paid"', ""),
        "js type src/order.Maybe": ("<T> = T extends string? {a: T}: (x: T) => null", ""),
        "js enum src/order.Size": ("{Small = 1, Large}", ""),
        "js enum src/order.Flag": ("{On}", ""),
        "js function src/order.price": ('(order: Order, currency: "eur" | "usd" = "eur"): Promise<Map<string, number>>', ""),
        "js function src/order.parse": ("(text: string): Order | (text: number): {a: number} | (text: any): any", ""),
        "js function src/order.load": ("async <T>(id: T, {deep}: {deep?: boolean} = {}): Promise<Order | null>", ""),
        "js const src/order.config": (": Config", ""),
        "js function src/order.handler": (": Handler<Event> = async (event)", ""),
        "js class src/order.Store": ("abstract <T> extends Base<{a: T}> implements Reader, Writer<T> "
                                     "{readonly name: string, count?: number, static defaults: Options, label!: string}", ""),
        "js method src/order.Store.constructor": ("(private readonly db: Db, public size = 5)", ""),
        "js method src/order.Store.find": ("abstract (id: number): T | undefined", ""),
        "js method src/order.Store.save": ("(item: T): void", ""),
        "js class src/order": ("default abstract <T> extends Base<{a: T}> implements Reader, Writer<T> "
                               "{readonly name: string, count?: number, static defaults: Options, label!: string}", ""),
        "js method src/order.constructor": ("(private readonly db: Db, public size = 5)", ""),
        "js method src/order.find": ("abstract (id: number): T | undefined", ""),
        "js method src/order.save": ("(item: T): void", ""),
    }


def test_commonjs():
    assert look({"shop/cart.js": '''
        const { helper: assist } = require("./helper");
        const other = require("./other");

        /** The sum */
        function total(items) {}

        module.exports = {
          total,
          sum: total,
          assist,
          other,
          missing: require("./missing"),
          "odd-name": 1,
          // Reads it
          parse(text) {},
          load: async (id) => {},
          get size() { return 1; },
          ...require("./more"),
        };
        module.exports.extra = function (a, b) {};
        exports.plain = class Plain { go(x) {} };
    ''', "shop/helper.js": "exports.helper = function (a) {};", "shop/other.js": "module.exports = (x) => x;",
        "shop/more/index.js": "exports.first = () => {}; exports.second = 2;"}) == {
        "js function shop/cart.total": ("(items)", "The sum"),
        "js function shop/cart.sum": ("(items)", "The sum"),
        "js function shop/cart.assist": ("(a)", ""),
        "js function shop/cart.other": ("(x)", ""),
        "js export shop/cart.missing": ('* from "./missing"', ""),
        "js const shop/cart.odd-name": ("", ""),
        "js function shop/cart.parse": ("(text)", "Reads it"),
        "js function shop/cart.load": ("async (id)", ""),
        "js function shop/cart.size": ("get ()", ""),
        'js export shop/cart.* from "./more"': ("", ""),
        "js function shop/cart.first": ("()", ""),
        "js const shop/cart.second": ("", ""),
        "js function shop/cart.extra": ("(a, b)", ""),
        "js class shop/cart.plain": ("", ""),
        "js method shop/cart.plain.go": ("(x)", ""),
        "js function shop/helper.helper": ("(a)", ""),
        "js function shop/other": ("(x)", ""),
        "js function shop/more/index.first": ("()", ""),
        "js const shop/more/index.second": ("", ""),
    }


def test_exports_of_other_files_one_level_deep():
    found = look({"src/index.ts": '''
        import { inner as mine } from "./deep/inner";
        export * from "./cart";
        export { total as sum, gone } from "./cart.js";
        export * as money from "./money";
        export type { Money } from "./money";
        export * from "lodash";
        export { default as Basket } from "./cart";
        export { mine };
    ''', "src/cart.ts": '''
        /** The sum. */
        export function total(a: number): number {}
        export default class { add(x) {} }
        export * from "./deep/inner";
    ''', "src/deep/inner.ts": "export const inner = () => {};"})
    assert {key: value for key, value in found.items() if " src/index" in key} == {
        "js function src/index.total": ("(a: number): number", "The sum."),
        "js function src/index.sum": ("(a: number): number", "The sum."),
        "js export src/index.gone": ('gone from "./cart.js"', ""),
        "js export src/index.money": ('* from "./money"', ""),
        "js export src/index.Money": ('Money from "./money"', ""),
        'js export src/index.* from "lodash"': ("", ""),
        'js export src/index.* from "./cart"': ("", ""),
        "js class src/index.Basket": ("", ""),
        "js method src/index.Basket.add": ("(x)", ""),
        "js function src/index.mine": ("()", ""),
    }


@pytest.mark.parametrize(("new", "changed"), [
    ("export function total(items: Item[], tax = 'low'): { a: number; b: string } { return 2 }", False),
    ('/** Better. */\nexport function total(\n  items: Item[],  // all\n  tax = "low",\n): {\n  a: number\n  b: string,\n} {\n}', False),
    ("export const total = (items: Item[], tax = 'low'): { a: number, b: string } => ({ a: 1, b: '' })", False),
    ('export function total(items: Item[], tax = "high"): { a: number; b: string } {}', True),
    ('export function total(things: Item[], tax = "low"): { a: number; b: string } {}', True),
    ('export function total(items: Item, tax = "low"): { a: number; b: string } {}', True),
    ('export function total(items: Item[], tax = "low"): { a: number; b?: string } {}', True),
    ('export async function total(items: Item[], tax = "low"): { a: number; b: string } {}', True),
])
def test_what_changes_a_function(new, changed):
    old = 'export function total(items: Item[], tax = "low"): { a: number; b: string } { return 1; }'
    diff = compare(shot({"shop.ts": old}), shot({"shop.ts": new}))
    assert (diff.changed, diff.added, diff.removed) == (["js function shop.total"] if changed else [], [], [])


def test_where_a_test_has_to_pass():
    where = {key.rpartition(" ")[2]: entry.where for key, entry in shot({"shop.js": '''\
        export function total(
          items,
        ) {
          const result = sum(items);
          return result;
        }
        export const short = () => 1;
        export const page = () => (
          <b>
            text
          </b>
        );
        export const app = express();
    '''}).items()}
    assert where == {"shop.total": "shop.js:4-5", "shop.short": "shop.js:7", "shop.page": "shop.js:9-11", "shop.app": "shop.js:13"}


EXPRESS = '''
    const express = require("express");
    const { auth } = require("./auth");
    const orders = require("./orders");

    const app = express();
    const router = express.Router();
    const PREFIX = "/api";

    app.set("port", 3000);
    app.get("env");
    app.use(express.json());

    // Front page
    app.get("/", (req, res) => res.send("hi"));

    /** One order */
    router.get("/:id", auth, async (req, res) => {
      res.json(await load(req.params.id));
    });
    router.route("/")
      .get(list)
      // A new order
      .post(auth, validate(schema), create);
    router.all(["/a", `/b/${name}`], any);

    app.use(`${PREFIX}/orders`, router);
    // Pictures
    app.use("/static", express.static("public"));
    // Customers
    app.use(PREFIX + "/customers", auth, orders);
    app.use(errors);

    /**
     * @swagger
     * /orders:
     *   get:
     *     summary: Lists them
     */
    function list(req, res) {
      res.json([]);
    }
'''


def test_express():
    found = shot({"api.js": EXPRESS})
    assert {key: (entry.signature, entry.about) for key, entry in found.items()} == {
        "http GET /": ("", "Front page"),
        "http GET /api/orders/:id": ("auth", "One order"),
        "http GET /api/orders": ("", "Lists them"),
        "http POST /api/orders": ("auth, validate(schema)", "A new order"),
        "http ANY /api/orders/a": ("any", ""),
        "http ANY /api/orders/b/{name}": ("any", ""),
        "http ANY /static/*": ('express.static("public")', "Pictures"),
        "http ANY /api/customers/*": ("auth, orders", "Customers"),
        "http ANY /*": ("express.json() | errors", ""),
    }
    assert found["http GET /api/orders/:id"].where == "api.js:19-19"
    assert found["http GET /api/orders"].where == "api.js:41-41"


def test_a_removed_route_and_a_route_that_needs_no_login_any_more():
    now = EXPRESS.replace('router.get("/:id", auth, ', 'router.get("/:id", ').replace('app.get("/", ', 'app.get("/home", ')
    diff = compare(shot({"api.js": EXPRESS}), shot({"api.js": now}))
    assert (diff.added, diff.changed, diff.removed) == (["http GET /home"], ["http GET /api/orders/:id"], ["http GET /"])


PROTECTED = '''
    import express from "express";
    // The shop
    const app = express();
    const admin = express.Router();
    app.use(requireAuth);
    app.all("*", isKnown);
    app.use(limit, admin);
    app.use("/admin", isAdmin, admin);
    app.use("/open", admin);
    // Writes down who asks
    admin.use((req, res, next) => {
      next();
    });
    admin.get("/users", list);
'''


def test_middleware_belongs_to_the_interface_also_without_an_address():
    assert only("http", {"api.js": PROTECTED}) == {
        "http ANY /*": ("requireAuth | isKnown | limit | (req, res, next)", "Writes down who asks"),  # and not "The shop"
        "http ANY /admin/*": ("isAdmin | (req, res, next)", "Writes down who asks"),
        "http ANY /open/*": ("(req, res, next)", "Writes down who asks"),
        "http GET /users": ("", ""), "http GET /admin/users": ("", ""), "http GET /open/users": ("", "")}


@pytest.mark.parametrize(("path", "code", "gone", "changed"), [
    ("api.js", PROTECTED, "app.use(requireAuth);", "http ANY /*"), ("api.js", PROTECTED, 'app.all("*", isKnown);', "http ANY /*"),
    ("api.js", PROTECTED, "limit, ", "http ANY /*"), ("api.js", PROTECTED, "isAdmin, ", "http ANY /admin/*"),
    ("app/orders/route.ts", "export const GET = withAuth(list);", "withAuth", "http GET /orders"),
    ("app/orders/route.ts", 'export const GET = allow("admin")(async (req) => {});', '("admin")', "http GET /orders"),
    ("pages/api/orders.js", "module.exports = withAuth(orders, { role: 'admin' });", ", { role: 'admin' }", "http ANY /api/orders"),
    ("a.controller.ts", 'import { Controller, Get } from "@nestjs/common";\n@ApiKeyGuard() @Controller("a") class A { @Get() all() {} }',
     "@ApiKeyGuard()", "http GET /a")])
def test_a_protection_that_disappears_changes_the_interface(path, code, gone, changed):
    assert code.count(gone) == 1
    diff = compare(shot({path: code}), shot({path: code.replace(gone, "")}))
    assert (diff.added, diff.changed, diff.removed) == ([], [changed], [])


def test_express_in_classes_and_parameters():
    assert only("http", {"src/server.ts": '''
        import express, { type Express, Router } from "express";
        import type { Application } from "express-serve-static-core";
        const plain: Application = express();
        // Plain
        plain.get("/plain", ok);
        export class Server {
          private app: express.Application = express();
          readonly router = Router();
          constructor() {
            // Is it alive
            this.app.get("/health", (req, res) => { res.send("ok"); });
            this.app.use("/v1", this.router);
            // Prices
            this.router.get<Params>("/prices", asyncHandler(async (req, res) => {
              res.json(1);
            }));
          }
        }
        export function routes(app: Express) {
          // Old prices
          app.get("/old", prices);
        }
    '''}) == {"http GET /plain": ("", "Plain"), "http GET /health": ("", "Is it alive"), "http GET /v1/prices": ("", "Prices"),
              "http GET /old": ("", "Old prices")}


def test_a_router_that_hangs_in_another_file_says_so():
    router = 'import { Router } from "express";\nconst router = Router();\n// {0}\nrouter.get("/:id", one);\nexport default router;'
    files = {f"routes/{name}.js": router.replace("{0}", name) for name in ("orders", "users")}
    assert only("http", files) == {"http GET /:id (routes/orders.js)": ("", "orders"), "http GET /:id (routes/users.js)": ("", "users")}


def test_next_js():
    assert look({
        "src/app/(shop)/orders/[id]/route.ts": '''
            import { NextResponse } from "next/server";
            export const dynamic = "force-dynamic";
            /** One order */
            export async function GET(request: Request, { params }: Props) {
              return NextResponse.json({});
            }
            // Removes it
            export const DELETE = withAuth(remove);
            export function helper() {}
        ''',
        "apps/web/app/api/auth/[...all]/route.js": '// Login\nexport const { GET, POST } = handlers;',
        "app/route.ts": 'export { GET } from "./(shop)/front";',
        "app/(shop)/front.ts": "/** Front page */\nexport function GET() {}",
        "app/_private/route.ts": "export function GET() {}",
        "pages/api/orders/index.ts": '''
            // All orders
            export default async function handler(req: Req, res: Res<Order[]>) {}
            export const config = { api: {} };
        ''',
        "pages/api/hello.js": "/** Says hello */\nconst hello = (req, res) => {};\nmodule.exports = hello;",
        "src/pages/api/about.jsx": "export default function About() { return <p>API</p>; }",
        "pages/orders.tsx": "export default function Orders() { return <p/>; }",
    }) == {
        "js const src/app/(shop)/orders/[id]/route.dynamic": ("", ""),
        "http GET /orders/[id]": ("async (request: Request, {params}: Props)", "One order"),
        "http DELETE /orders/[id]": ("withAuth(remove)", "Removes it"),
        "js function src/app/(shop)/orders/[id]/route.helper": ("()", ""),
        "http GET /api/auth/[...all]": ("", "Login"),
        "http POST /api/auth/[...all]": ("", "Login"),
        "http GET /": ("()", "Front page"),
        "js function app/(shop)/front.GET": ("()", "Front page"),
        "js function app/_private/route.GET": ("()", ""),
        "http ANY /api/orders": ("async (req: Req, res: Res<Order[]>)", "All orders"),
        "js const pages/api/orders/index.config": ("", ""),
        "http ANY /api/hello": ("(req, res)", "Says hello"),
        "js function src/pages/api/about": ("default ()", ""),
        "js function pages/orders": ("default ()", ""),
    }


NEST = '''
    import { Controller, Get, Post, Param, Body, UseGuards } from "@nestjs/common";
    import { ApiOperation, ApiTags } from "@nestjs/swagger";
    import { ApiKeyGuard } from "./guards";

    @ApiTags("orders")
    @UseGuards(AuthGuard)
    @Controller("orders")
    export class OrdersController {
      constructor(private readonly orders: OrdersService) {}

      /** One order */
      @Get(":id")
      findOne(@Param("id") id: string): Promise<Order> {
        return this.orders.one(id);
      }

      @Post()
      @HttpCode(204)
      @ApiOperation({ summary: "A new order", description: "Long" })
      async create(@Body() order: CreateOrder) {}

      @Get(["", "all"])
      // Every order
      list() {}

      total(a: number) {}
    }

    @Controller({ path: ["health", "alive"], version: "1" })
    export class HealthController {
      @ApiKeyGuard() @All() any() {}
    }
'''


def test_nest_js():
    found = shot({"src/orders.controller.ts": NEST})
    assert {key: (entry.signature, entry.about) for key, entry in found.items()} == {
        "js class src/orders.controller.OrdersController": ("", ""),
        "js method src/orders.controller.OrdersController.constructor": ("(private readonly orders: OrdersService)", ""),
        "js method src/orders.controller.OrdersController.total": ("(a: number)", ""),
        "http GET /orders/:id": ('@UseGuards(AuthGuard) (@Param("id") id: string): Promise<Order>', "One order"),
        "http POST /orders": ("@UseGuards(AuthGuard) @HttpCode(204) async (@Body() order: CreateOrder)", "A new order"),
        "http GET /orders": ("@UseGuards(AuthGuard) ()", "Every order"),
        "http GET /orders/all": ("@UseGuards(AuthGuard) ()", "Every order"),
        "js class src/orders.controller.HealthController": ("", ""),
        "http ANY /health": ("@ApiKeyGuard() ()", ""),
        "http ANY /alive": ("@ApiKeyGuard() ()", ""),
    }
    assert found["http GET /orders/:id"].where == "src/orders.controller.ts:15-15"


def test_commander():
    assert only("cli", {"bin/tool.js": '''
        #!/usr/bin/env node
        import { Command, Option } from "commander";
        const program = new Command();
        program.name("shop").description("Shop tools").version("1.0.0").option("-v, --verbose", "Say more");

        program
          .command("export <file> [parts...]")
          .alias("x")
          .description("Export orders")
          .option("-f, --format <type>", "Format of the file", "csv")
          .requiredOption("--since <date>", "First day")
          .addOption(new Option("--secret", "Hidden one").hideHelp())
          .action(async (file, parts, options) => {
            await run(file);
          });

        // Users
        const users = program.command("users");
        users.command("add").argument("<name>", "who").description("Adds one");
        program.command("serve", "Starts the server").command("stop", "Stops it");
        program.addCommand(new Command("clean").description("Cleans up"));
        program.parse();
    '''}) == {
        "cli shop": ("", "Shop tools"),
        "cli shop --verbose": ("-v", "Say more"),
        "cli shop export": ("<file> [parts...] alias x", "Export orders"),
        "cli shop export --format": ('-f <type> = "csv"', "Format of the file"),
        "cli shop export --since": ("<date> required", "First day"),
        "cli shop users": ("", "Users"),
        "cli shop users add": ("<name>", "Adds one"),
        "cli shop serve": ("", "Starts the server"),
        "cli shop stop": ("", "Stops it"),
        "cli shop clean": ("", "Cleans up"),
    }


@pytest.mark.parametrize("begin", [
    'const program = require("commander");', 'const { program } = require("commander");', 'import { program } from "commander";',
    'import * as commander from "commander";\nconst program = new commander.Command();',
    'const program = require("commander").createCommand();'])
def test_the_ways_to_get_a_program_of_commander(begin):
    found = only("cli", {"tool.js": f'{begin}\nprogram.command("add <x>").description("Adds");\nprogram.parse();'})
    assert found == {"cli tool": ("", ""), "cli tool add": ("<x>", "Adds")}


def test_a_program_that_comes_from_another_file():
    found = look({"src/users.ts": '''
        import type { Command } from "commander";
        export function register(program: Command) {
          program.command("users").description("People").option("--all", "Everybody");
        }
    '''})
    assert set(found) == {"js function src/users.register", "unsure src/users.ts program"}


def test_yargs():
    assert only("cli", {"tool.mjs": '''
        import yargs from "yargs";
        import { hideBin } from "yargs/helpers";

        yargs(hideBin(process.argv))
          .scriptName("shop")
          .usage("Shop tools")
          .command("serve [port]", "Starts the server", (yargs) => {
            return yargs
              .positional("port", { describe: "Where", default: 5000 })
              .option("host", { type: "string", describe: "Name" });
          }, (argv) => {
            start(argv.port);
          })
          .command({
            command: ["export <file>", "x"],
            describe: "Exports orders",
            builder: { format: { alias: "f", default: "csv", description: "Format of the file" } },
            handler,
          })
          .command("$0", "Shop tools", () => {})
          .option("verbose", { alias: "v", type: "boolean", description: "Say more" })
          .options({ quiet: { desc: "Say less" } })
          .boolean("fast")
          .demandCommand(1)
          .parse();
    '''}) == {
        "cli shop": ("", "Shop tools"),
        "cli shop serve": ("[port]", "Starts the server"),
        "cli shop serve port": ("default: 5000", "Where"),
        "cli shop serve --host": ('type: "string"', "Name"),
        "cli shop export": ("<file> x", "Exports orders"),
        "cli shop export --format": ('alias: "f", default: "csv"', "Format of the file"),
        "cli shop --verbose": ('alias: "v", type: "boolean"', "Say more"),
        "cli shop --quiet": ("", "Say less"),
        "cli shop --fast": ("boolean", ""),
    }


def test_look_alikes_are_no_interface():
    assert look({"src/client.js": '''
        import axios from "axios";
        import { Client } from "discord.js";
        import { Controller, Get } from "routing-controllers";
        import { api } from "./api";
        const client = new Client();
        axios.get("/orders", { params });
        api.post("/orders", order);
        this.http.post("/orders", order);
        cache.get("/orders");
        client.command("ping <x>");
        bot.command("start", (ctx) => ctx.reply("hi"));
        $.get("/orders", params);

        @Controller("orders")
        class Orders { @Get("/x") one() {} }
    '''}) == {}


def test_what_only_looks_like_a_route_or_a_command_is_a_note():
    files = {"routes/orders.js": '''
        module.exports = (app, cli) => {
          app.get("/orders", orders.list);
          app.post("/orders", orders.create);
          cli.command("export <file>").description("Exports").action(run);
        };
    ''', "koa.js": 'const router = new Router();\nrouter.get("/x", async (ctx) => {});',
        "express.js": 'import express from "express";\nconst app = express();\nfor (const verb of verbs) app[verb]("/x", h);',
        "dynamic.js": "Object.assign(module.exports, load());", "names.js": "for (const name of names) exports[name] = load(name);",
        "spread.js": "module.exports = { ...load() };",
        "yargs.js": 'require("yargs").command(require("./serve")).commandDir("cmds").argv;',
        "ping.js": "const fastify = Fastify();\nfastify.get('/ping', ping);",
        "names.ts": "f();\nexport namespace Names { export const a = 1; }"}
    notes = {key: entry for key, entry in shot(files).items() if entry.kind == "unreadable"}
    assert {key: entry.where for key, entry in notes.items()} == {
        "unsure routes/orders.js app": "routes/orders.js:3", "unsure routes/orders.js cli": "routes/orders.js:5",
        "unsure koa.js router": "koa.js:2", "unsure express.js app": "express.js:3", "unsure dynamic.js exports": "dynamic.js:1",
        "unsure names.js exports": "names.js:1", "unsure spread.js exports": "spread.js:1", "unsure yargs.js yargs": "yargs.js:1",
        "unsure ping.js fastify": "ping.js:2", "unsure names.ts exports": "names.ts:2"}
    result = step({}, {key: entry for key, entry in shot(files).items() if entry.kind != "cli"})
    assert result.ok, "it holds nobody"
    assert any(note.startswith("routes/orders.js:3: ") and 'app.get("/orders"' in note and "manual.toml" in note for note in result.notes)


@pytest.mark.parametrize(("code", "line", "reason"), [
    ("\nexport function total(items {\n}", 2, "("),
    ("export const a = [1, 2;\n", 1, "["),
    ("f();\n}\n", 2, "}"),
    ("const a = (1];", 1, "]"),
    ('\nconst a = "abc;\nexport const b = 1;', 2, "no end"),
    ("const a = `abc\nexport const b = 1;", 1, "no end"),
    ("f();\n/* for ever\nexport const b = 1;", 2, "no end"),
    ("const a = /ab[/;\nexport const b = 1;", 1, "no end"),
    ("\n\nexport functio total(a) {}", 3, "export"),
    ("export class Cart { + }", 1, "Cart"),
    ("f();\nexport * ;", 2, "names no file"),
    ("f();\nexport default", 2, "more has to follow"),
    ("[" * 5000 + "]" * 5000, 1, "deep"),
    ("const a = '\xff';".encode("latin-1"), 1, "utf-8"),
])
def test_broken_code_is_named(code, line, reason):
    found = shot({"src/broken.ts": code, "src/good.ts": "export const good = 1;"})
    assert set(found) == {"unreadable src/broken.ts", "js const src/good.good"}
    entry = found["unreadable src/broken.ts"]
    assert (entry.where, reason in entry.about) == (f"src/broken.ts:{line}", True), entry
    assert not step(shot({"src/broken.ts": "", "src/good.ts": "export const good = 1;"}), found).ok
    assert step(found, found).ok, "it was like that before"


def test_a_file_whose_comments_are_doubtful_keeps_its_exports():
    code = '// The sum\nexport function total(a) {}\nconst mark = "<!--";'
    assert look({"shop.js": code}) == {"js function shop.total": ("(a)", "")}


def test_code_without_semicolons_and_with_other_line_ends():
    code = "export const a = 1\r\nexport const b = (x) => {\r\n  go()\r\n}\r\nexport class C {\r\n  size = 5\r\n  go = () => 1\r\n" \
           "  ['x'] = 2\r\n}\r\n/** Сумма */\r\nexport function итог(x) {}\r\n"
    assert look({"src/мой магазин/корзина.mjs": "\ufeff".encode() + code.encode()}) == {
        "js const src/мой магазин/корзина.a": ("", ""), "js function src/мой магазин/корзина.b": ("(x)", ""),
        "js class src/мой магазин/корзина.C": ("{size}", ""), "js method src/мой магазин/корзина.C.go": ("()", ""),
        "js function src/мой магазин/корзина.итог": ("(x)", "Сумма")}


@pytest.mark.parametrize("end", [
    "let first = {} as Map<string, Array<number>>", "let first = found.get(1)!", "const first = <b a={1}>it's</b>", "const first = <b />",
    "let first = one++", "type first = Record<\n  string,\n  any\n>", "function first() {}",
    "class first { get() {}\n  ['at']() {}\n  *all() {}\n  from() {} }"])
def test_every_way_to_end_a_statement_without_a_semicolon(end):
    found = look({"a.tsx": f"export {end}\nexport const second = 1\n// Third\nexport const third = [1, 2] as const\nexport let last"})
    names = {name.rpartition(".")[2] for name in found}
    assert names == {"first", "second", "third", "last"} | ({"get", '["at"]', "all", "from"} if "class" in end else set())


def test_what_compilers_write():
    names = [f"n{number}" for number in range(60)]
    chain = "".join(f"exports.{name} = " for name in names)
    found = look({"a.js": f"{chain}void 0;\nexports.n5 = function (a) {{}};\nmodule.exports.default = exports.n5;",
                  "b.js": "exports.default = 1;\nmodule.exports = exports.default;", "c.js": "module.exports = exports = { one() {} };",
                  "bundle.mjs": "const x = wrap((exports, module) => { module.exports = { inner() {} }; });\nexport const y = x();"})
    assert {key for key in found if " a." in key} == {f"js const a.{name}" for name in names} - {"js const a.n5"} | {"js function a.n5"}
    assert found["js function a.n5"] == ("(a)", "")
    assert {key for key in found if " a." not in key} == {
        "js const a", "js const b", "js function c.one", "js const bundle.y", "unsure bundle.mjs exports"}


@pytest.mark.parametrize(("path", "key"), [
    ("app/docs/route.ts", "http GET /docs"),
    ("src/app/api/test/route.js", "http GET /api/test"),
    ("apps/shop/app/build/[id]/route.tsx", "http GET /build/[id]"),
    ("pages/api/examples/list.ts", "http ANY /api/examples/list"),
    ("src/pages/api/vendor/[id].js", "http ANY /api/vendor/[id]"),
    ("tests/app/orders/route.ts", None),
    ("docs/pages/api/orders.ts", None),
    ("node_modules/shop/app/route.js", None),
    ("app/docs/route.test.ts", None),
    ("app/docs/cart.ts", None),
])
def test_a_folder_of_next_js_is_a_part_of_the_address(path, key):
    """Whatever its name means elsewhere."""
    code = "/** Says it */\nexport default function list() {}" if "pages/api/" in path else "/** Says it */\nexport function GET() {}"
    assert [*look({path: code})] == ([key] if key else [])


def test_tests_types_and_foreign_code_are_no_interface():
    paths = ("src/__tests__/a.js", "src/a.test.ts", "src/a.spec.tsx", "types/a.d.ts", "node_modules/x/a.js", "lib/x.min.js", "dist/a.js")
    assert look(dict.fromkeys(paths, "export const a = 1;")) == {}


ORDINARY = '''
/** Order number {0} */
export async function order{0}(id: string, options: { deep?: boolean; limit: number } = { limit: 5 }): Promise<Array<Order>> {
  const found = await db.query(`select * from orders where id = ${id} and n < ${options.limit}`);
  return found.map((row) => ({ ...row, total: row.price * row.count / 100 })).filter(Boolean);
}
// Route {0}
app.get("/orders{0}/:id", auth, async (req, res) => {
  res.json(await order{0}(req.params.id, { limit: 10 }));
});
'''


def test_a_file_of_a_megabyte():
    count = 1_000_000 // len(ORDINARY) + 1
    code = 'import express from "express";\nconst app = express();\n' + "".join(ORDINARY.replace("{0}", str(each)) for each in range(count))
    assert len(code) >= 1_000_000
    begun = time.process_time()  # of this process alone: the machine may be busy
    found = look({"api.ts": code})
    assert time.process_time() - begun < 30
    assert len(found) == 2 * count


PIECES = ["a${", "<", "<a ", "</a>", "<a>", "({[", "{", "@a ", "=>", "a => ", "(a): b => ", "class A { ", "class A {}\n", "static ",
          "export default ", "export * from 'a'; ", "export {a as b}; ", "export const a = 1, ", "export const {a: ",
          "export function f(a) {} ", "type A = B | ", "import ", "import a from 'a'; ", "exports.a = ", "exports.a = b + ",
          "module.exports = {a, ", "// a\nexport let b;\n", "app.get('/a', ", "app.get('/a', b);", "app.use('/a', app);",
          "x.get('/a', () => ", "program.command('a')", "program.command('a').option('-b', 'c');",
          "yargs.command('a', 'b', (yargs) => yargs", "require('a')", "a\n", "a = "]
FRAMEWORKS = 'import express from "express"; import { program } from "commander"; import yargs from "yargs"; const app = express();\n'


@pytest.fixture
def no_garbage_collector():
    """Its work grows faster than the code that is read, and would be counted as ours."""
    gc.disable()
    yield
    gc.enable()


@pytest.mark.usefixtures("no_garbage_collector")
@pytest.mark.parametrize("piece", PIECES)
def test_hostile_code_takes_no_more_than_its_share_of_time(piece):
    """Four times as much code takes about four times as long. Work that grows with the square of it takes sixteen times as long."""
    pairs, tries = {"(": ")", "{": "}", "[": "]"}, []
    closed = piece * 90 + "".join(pairs[char] for char in reversed(piece) if char in pairs) * 90 + ";\n"
    for attempt in range(3):  # a busy machine spoils one of them, but not all
        took = []
        for size in (25_000, 100_000):
            folder = f"{attempt}/{size}"  # a new one: files that were read are remembered
            begun = time.process_time()
            look({f"{folder}/open.tsx": FRAMEWORKS + piece * (size // len(piece)),
                  f"{folder}/closed.tsx": FRAMEWORKS + closed * (size // len(closed) + 1)})
            took.append(time.process_time() - begun)
        if took[1] < max(0.5, 7 * took[0]):
            return
        tries.append(took)
    pytest.fail(f"seconds for the code and for four times as much: {tries}")


@pytest.mark.parametrize("piece", ["/* ", "`${ ", "({[", "<a>"])
def test_half_a_megabyte_of_things_that_never_end(piece):
    begun = time.process_time()
    look({"a.tsx": FRAMEWORKS + piece * (500_000 // len(piece))})
    assert time.process_time() - begun < 30


def test_routers_that_multiply_are_named():
    lines = [f"const r{number} = express.Router();" for number in range(61)]
    lines += [f"r{number}.use('/{side}', r{number + 1});" for number in range(60) for side in "ab"]
    code = "\n".join(['import express from "express";', *lines, "r60.get('/x', h);"])
    assert "addresses" in look({"api.js": code})["unreadable api.js"][1]
    assert len(only("http", {"api.js": code.replace("r60.get", "r3.get")})) == 8
    circle = "const a = express.Router(), b = express.Router();\na.use('/b', b); b.use('/a', a); a.get('/x', h);"
    assert "unreadable api.js" not in look({"api.js": 'import express from "express";\n' + circle})
