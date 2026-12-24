"""The kind of every change. One git project holds all examples; what needs a history of its own gets a small one."""

import subprocess
import time

import pytest

from newflow import gitx
from newflow.checks.changes import Change, collect
from newflow.config import Config

PNG = b"\x89PNG\r\n\x1a\n\x00\x00"

# path, before, after, language, changed lines of code
CODE = [
    ("src/a1.py", "x = 1\n", "x = 2\n", "python", {1}),
    ("src/a2.py", "a = 9\n", "a = 9\n\n# c\nb = '''\n\nx'''\n", "python", {4, 5, 6}),
    ("src/a3.py", 'x = "# a"\n', 'x = "# b"\n', "python", {1}),
    ("src/a4.py", "import a4  # noqa: F401\n", "import a4\n", "python", {1}),
    ("src/a5.py", '"""Usage: a"""\nprint(__doc__)\n', '"""Usage: b"""\nprint(__doc__)\n', "python", {1}),
    ("src/a6.py", "x = 6\n", "x = (  # a\n", "python", {1}),
    ("src/a7.py", "@dataclass\nclass A7:\n    b: int\n", "@dataclass\nclass A7:\n    b: str\n", "python", {3}),
    ("src/a8.py", "from fastapi import Depends\ndef f(a: int): pass\n", "from fastapi import Depends\ndef f(a: str): pass\n", "python",
     {2}),
    ("src/a9.py", "def f(a: int = 9): pass\n", "def f(a: int = 8): pass\n", "python", {1}),
    ("src/a10.py", "@route\ndef f(a: int): pass\n", "@route\ndef f(a: str): pass\n", "python", {2}),
    ("src/a11.py", "@inject\nclass A11:\n    def f(self, a: int): pass\n", "@inject\nclass A11:\n    def f(self, a: str): pass\n",
     "python", {3}),
    ("src/a12.py", 'def f():\n    """>>> f()\n    1"""\n    return a12\n', 'def f():\n    """>>> f()\n    2"""\n    return a12\n',
     "python", {3}),
    ("src/a13.py", "LIMIT: int = 13\n", "LIMIT: float = 13\n", "python", {1}),
    ("src/a14.py", "def f(a: Annotated[int, Gt(1)]): pass\n", "def f(a: Annotated[int, Gt(2)]): pass\n", "python", {1}),
    ("src/a15.py", "class A15:\n    @property\n    def a(self): pass\n", "class A15:\n    @property\n    def a(self) -> int: pass\n",
     "python", {3}),
    ("src/a16.py", "a16 = 1\n", "from .typing import evil\na16 = 1\n", "python", {1}),
    ("src/a17.py", "a17 = 1\n", "from typing import Any as json\na17 = 1\n", "python", {1}),
    ("src/a18.py", "a18 = 1\n", "from __future__ import annotations\na18 = 1\n", "python", {1}),
    ("src/a19.py", "def f():\n    return a19\n", "def f():\n    a19: int\n    return a19\n", "python", {2}),
    ("security", "#!/bin/sh\necho 1\n\0", "#!/bin/sh\necho 2\n\0", "other", set()),
    ("history", "#!/usr/bin/perl\nprint 1;\n", "#!/usr/bin/perl\nprint 2;\n", "other", {2}),
    ("readme.txt", "#!/bin/sh\necho 1\n", "#!/bin/sh\necho 2\n", "other", {2}),
    ("src/build/run.py", "run = 1\n", "run = 2\n", "python", {1}),
    ("src/ab_test.py", "def share(user): return 1\n", "def share(user): return 2\n", "python", {1}),
    (".hidden/run.py", "hidden = 1\n", "hidden = 2\n", "python", {1}),
    ("web/b1.js", "const url = 'http://a'\n", "const url = 'http://b'\n", "javascript", {1}),
    ("web/b2.js", "function f() { return 2 }\n", "function f() { return\n2 }\n", "javascript", {1, 2}),
    ("web/b3.js", "function f() { return /\\/*a/ }\n", "function f() { return /\\/*b/ }\n", "javascript", {1}),
    ("web/b4.js", "x = `${`// a`}`\n", "x = `${`// b`}`\n", "javascript", {1}),
    ("web/b5.jsx", "const a = <p>don't // a</p>\n", "const a = <p>don't // b</p>\n", "javascript", {1}),
    ("web/b6.ts", "f(a)\n", "// @ts-ignore\nf(a)\n", "typescript", {1}),
    ("web/b7.tsx", "const a: string = b\n", "const a: number = b\n", "typescript", {1}),
    ("web/b8.js", "'<!--'\nf() // a\n", "'<!--'\nf() // b\n", "javascript", {2}),
    ("web/b9.js", "f = (a) => a\n", "f = (a)\n=> a\n", "javascript", {1, 2}),
    ("web/price.test.js", "export const price = 1\n", "export const price = 2\n", "javascript", {1}),
    ("src/config/db.config.ts", "export const port = 1\n", "export const port = 2\n", "typescript", {1}),
    ("web/B8.vue", "<template>\n<p>a</p>\n</template>\n", "<template>\n<p>b</p>\n</template>\n", "other", {2}),
    ("web/B9.svelte", "<p>{a}</p>\n", "<p>{b}</p>\n", "other", {1}),
    ("cmd/c1.go", "package a\n", "//go:build linux\n\npackage a\n", "other", {1}),
    ("cmd/c2.go", "package a\nvar x = f(\n1)\n", "package a\nvar x = f(\n2)\n", "other", {3}),
    ("lib/C3.cs", "// a\nclass C3 {}\n", "// b\nclass C3 {}\n", "other", {1}),
    ("lib/c4.sh", 'echo "$(c4)#a"\n', 'echo "$(c4)#b"\n', "other", {1}),
    ("lib/c6.sh", "cat <<x\n\n\na\nx\n", "cat <<x\n\n\n\na\nx\n", "other", {4}),
    ("lib/c7.bash", "echo 7\r\n", "echo 7\n", "other", {1}),
    ("bin/c5", "#!/bin/sh\necho 1\n", "#!/bin/sh\necho 2\n", "other", {2}),
    ("src/main/java/LoadTest.java", "class LoadTest { int a = 1; }\n", "class LoadTest { int a = 2; }\n", "other", {1}),
    ("lib/SpeedTest.cs", "class SpeedTest { int a = 1; }\n", "class SpeedTest { int a = 2; }\n", "other", {1}),
]
COMMENTS = [
    ("src/d1.py", "x = 1  # one\n", "# two\n\nx = 1\n"),
    ("src/d2.py", 'def f():\n    """A."""\n    return 3\n', 'def f():\n    """B.\n\n    More."""\n    return (3)\n'),
    ("src/d3.py", "d3 = 1\r\ny = '''\r\n'''\r\n", "d3 = 1\ny = '''\n'''\n"),
    ("web/d4.js", "f(4) // a\ng()\n", "/* b */\nf( 4 )\ng()\n"),
    ("web/d5.ts", "const d5 = 1 // a\r\n", "const d5 = 1\n"),
    ("types/d6.d.ts", "declare const d6: 1 // a\n", "declare const d6: 1 // b\n"),
    ("web/D7.vue", "<template>\n<!-- a -->\n<p>7</p>\n</template>\n", "<template>\n<!-- b -->\n<p>7</p>\n</template>\n"),
    ("cmd/d8.go", "package a\n// a\nvar d8 = 1\n", "package a\n\n/* b\n*/\nvar d8 = 1 // c\n"),
    ("lib/D9.java", "class D9 { /* a */ int a; }\n", "class D9 {\n  int a; // b\n}\n"),
    ("lib/e1.rs", "fn e1() {} // a\n", "fn e1() {} // b\n"),
    ("lib/e2.rb", "# a\nputs 2\n", "puts 2 # b\n"),
    ("lib/e3.sh", "echo 3 # a\n", "echo 3\n"),
    ("web/e4.css", "/* a */\n.e4 { color: red }\n", "\n.e4 { color: red } /* b */\n"),
    ("web/e5.html", "<!-- a -->\n<p>5</p>\n", "<!-- b -->\n<p>5</p>\n"),
    ("res/more.xml", "<a>\n  <!-- a -->\n  <b/>\n</a>\n", "<a>\n  <!-- b -->\n  <b/>\n</a>\n"),
    ("db/e6.sql", "select 6; -- a\n", "select 6; -- b\n"),
    ("config/e7.yaml", "# a\ne7: 1\nb: 2\n", "e7: 1\n\n# b\nb: 2\n"),
    ("config/e8.toml", "e8 = 1 # a\n", "# b\ne8 = 1\n"),
    ("config/e9.json", '{"e9": [1, 2]}', '{\n  "e9": [1, 2]\n}\n'),
    ("tests/test_f1.py", "def test_f1(): assert 1  # a\n", "def test_f1(): assert 1  # b\n"),
]
OTHERS = [
    ("src/g1.py", "def f(a):\n    b = a\n    return b\n",
     "from collections.abc import Iterable\n\n\ndef f(a: Iterable[int]) -> object:\n    b: object = a\n    return b\n", "types"),
    ("src/g2.py", "import g2\n",
     "import g2\nfrom typing import Any, cast\n", "types"),
    ("types/g4.d.ts", "declare const g4: 1\n", "declare const g4: 2\n", "types"),
    ("src/g5.pyi", "g5: int\n", "g5: str\n", "types"),
    ("src/g6.py", "g6 = 1\ny = 2\n", "g6 = 1  # only\n", "code"),
    ("src/g7.py", "g7 = 1\ny = 2\nz = 3\n", "g7 = 1\n# no y\nz = 3\n", "deletion"),
    ("web/g8.ts", "g8()\nf()\n", "f()\n", "deletion"),
    ("web/h1.css", ".h1 .b { color: red }\n", ".h1.b { color: red }\n", "style"),
    ("web/h2.scss", "$h2: 1;\n", "$h2: 2;\n", "style"),
    ("web/h3.css", ".h3/* a */.b { a: b }\n", ".h3 .b { a: b }\n", "style"),
    ("web/h4.css", ".h4 { a: b }\n.c { d: e }\n", ".h4 { a: b }\n", "style"),
    ("web/h5.html", "<p>h5 a</p>\n", "<p>h5 b</p>\n", "markup"),
    ("web/h7.html", "<pre>a  h7</pre>\n", "<pre>a h7</pre>\n", "markup"),
    ("web/h6.hbs", "{{h6}}\n", "{{h6}}!\n", "markup"),
    ("config/settings.yaml", "limit: 1\n", "limit: 2\n", "settings"),
    ("config/i1.yaml", "i1: |\n  # a\n  b\n", "i1: |\n  # b\n  b\n", "settings"),
    ("config/i2.yaml", 'i2: "a\n  # a\n  b"\n', 'i2: "a\n  # b\n  b"\n', "settings"),
    ("config/i3.json", '{"i3": 1}', '{"i3": 1.0}', "settings"),
    ("res/strings.xml", "<a>b  c</a>\n", "<a>b c</a>\n", "settings"),
    ("config/i4.toml", "i4 = 1\n", "i4 = 2\n", "settings"),
    ("config/i5.properties", "i5=a\\\n# b\n", "i5=a\\\n# c\n", "settings"),
    ("config/i6.yaml", "i6: a\n  b\n", "i6: a\n\n  b\n", "settings"),
    (".env", "KEY=1\n", "KEY=2\n", "settings"),
    ("src/app/prompts/system.md", "You are i6.\n", "You are not i6.\n", "settings"),
    ("db/j1.sql", "alter table j1 add a int;\n", "alter table j1 add b int;\n", "migration"),
    ("db/schema.prisma", "model A {}\n", "model B {}\n", "migration"),
    ("shop/migrations/0001_initial.py", "j2 = 1\n", "j2 = 2\n", "migration"),
    (".env.example", "KEY=\n", "KEY=\nMORE=\n", "service"),
    (".editorconfig", "root = true\n", "root = false\n", "service"),
    (".gitignore", "a\n", "b\n", "service"),
    (".eslintrc.cjs", "k0()\n", "k9()\n", "service"),
    (".github/workflows/ci.yml", "on: push\n", "on: [push]\n", "service"),
    (".claude/settings.json", '{"a": 1}', '{"a": 2}', "service"),
    (".opencode/plugins/newflow.js", "k1()\n", "k2()\n", "service"),
    (".newflow/config.toml", "language = 'ru'\n", "language = 'en'\n", "service"),
    ("Dockerfile", "FROM a\n", "FROM b\n", "service"),
    ("tsconfig.build.json", '{"strict": true}', '{"strict": false}', "service"),
    ("web/vite.config.ts", "export default 1\n", "export default 2\n", "service"),
    ("app/vite.config.ts", "export default 3\n", "export default 4\n", "service"),
    ("pyproject.toml", "[tool.ruff]\nline-length = 1\n", "[tool.ruff]\nline-length = 2\n", "service"),
    ("package.json", '{"scripts": {"a": "b"}}', '{"scripts": {"a": "c"}}', "service"),
    ("web/package.json", '{"name": "w", "dependencies": {"a": "1"}}', '{"name": "w", "dependencies": {"a": "2"}}', "deps"),
    ("api/pyproject.toml", '[project]\nname = "a"\ndependencies = []\n', '[project]\nname = "a"\ndependencies = ["b"]\n', "deps"),
    ("api/Cargo.toml", '[package]\nname = "c"\n[dependencies]\na = "1"\n', '[package]\nname = "c"\n[dependencies]\na = "2"\n', "deps"),
    ("uv.lock", "version = 1\n", "version = 2\n", "deps"),
    ("requirements-dev.txt", "pytest\n", "pytest>8\n", "deps"),
    ("web/logo.png", PNG + b"1", PNG + b"2", "asset"),
    ("web/icon.svg", "<svg>1</svg>", "<svg>2</svg>", "asset"),
    ("dist/app.js", "l1()\n", "l2()\n", "asset"),
    ("vendor/lib/l3.go", "package l3\n", "package l4\n", "asset"),
    ("web/static/jquery.min.js", "l5()", "l6()", "asset"),
    ("README.md", "a\n", "b\n", "docs"),
    ("docs/m1.rst", "a m1\n", "b m1\n", "docs"),
    ("LICENSE", "MIT a\n", "MIT b\n", "docs"),
    ("src/app/README.md", "app a\n", "app b\n", "docs"),
    ("src/content/posts/m2.md", "post a\n", "post b\n", "docs"),
    ("brain/lessons/m3.md", "lesson a\n", "lesson b\n", "docs"),
    ("docs/measured/m4.json", '{"m4": 1}', '{"m4": 2}', "unknown"),
    ("work/n1.ipynb", '{"cells": []}', '{"cells": [1]}', "unknown"),
    ("work/n2.xyz", "a n2\n", "b n2\n", "unknown"),
    ("work/n3", "a n3\n", "b n3\n", "unknown"),
    ("work/n4.txt", "a n4\n", "b n4\n", "unknown"),
    ("brain/model.py", "n5 = 1\n", "n5 = 2\n", "code"),
    ("tests/test_o1.py", "def test_o1(): assert 1\n", "def test_o1(): assert 2\n", "test"),
    ("tests/helpers/o2.py", "o2 = 1\n", "o2 = 2\n", "test"),
    ("tests/data/o3.json", "[3]", "[4]", "test"),
    ("shop/tests/o4.py", "o4 = 1\n", "o4 = 2\n", "test"),
    ("src/shop/tests/test_o5.py", "def test_o5(): assert 1\n", "def test_o5(): assert 2\n", "test"),
    ("src/shop/tests/o6.py", "o6 = 1\n", "o6 = 2\n", "test"),
    ("src/tests/o6.py", "o6 = 3\n", "o6 = 4\n", "code"),
    ("pages/api/test/q1.ts", "export const q1 = 1;\n", "export const q1 = 2;\n", "code"),
    ("pages/api/vendor/q2.js", "q2(1)\n", "q2(2)\n", "code"),
    ("e2e/pages/q3.ts", "q3(1)\n", "q3(2)\n", "test"),
    ("docs/pages/_meta.json", '{"q4": 1}', '{"q4": 2}', "unknown"),
    ("src/o7_test.py", "def test_o7(): assert 1\n", "def test_o7(): assert 2\n", "test"),
    ("shop/tests.py", "def test_o0(): assert 1\n", "def test_o0(): assert 2\n", "test"),
    ("Shop.Tests/Helper.cs", "class Helper { int a = 1; }\n", "class Helper { int a = 2; }\n", "test"),
    ("conftest.py", "o8 = 1\n", "o8 = 2\n", "test"),
    ("web/__tests__/o9.js", "o9(1)\n", "o9(2)\n", "test"),
    ("web/p1.spec.ts", "it('p1', () => { a() })\n", "it('p1', () => { b() })\n", "test"),
    ("test/p2.js", "p2(1)\n", "p2(2)\n", "test"),
    ("pkg/p3_test.go", "package p3\n", "package p4\n", "test"),
    ("api/src/test/java/P5.java", "class P5 { int a = 1; }\n", "class P5 { int a = 2; }\n", "test"),
    ("api/P6Test.java", "class P6Test { @Test void a() { b(1); } }\n", "class P6Test { @Test void a() { b(2); } }\n", "test"),
    ("web/__snapshots__/p7.snap", "p7 a\n", "p7 b\n", "test"),
]
TYPES = [
    "interface A<T> extends B, C<T> { a: string }", "export interface A\n{\n  a: string\n}", "type A =\n  | 'a'\n  | { b: number };",
    "export type A<T = {}> = (a: T) => void;", "import type { A } from 'a';", "import type A from 'a';", "export type { A } from 'a';",
    "declare const a: string;", "export declare function f(a: string): void;", "declare module 'a' { const b: string; }",
    "declare global { interface Window { a: string } }", "interface A { a: 1 }\ntype B = 1;",
]
NO_TYPES = [
    "type A = string", "type A = string\nevil();", "type A = { a: 1 }\n/evil/.test(a);", "type A = B\n[evil()];", "type\nA = 5;",
    "type in evil();", "import type from 'a';", "import type, { a } from 'a';", "declare const enum A { B = 1 }", "enum A { B }",
    "declare\nevil();", "namespace A { evil() }", "interface A<T = {}> { a: T }", "class A { type = 1; }", "@b class A {}\ntype C = 1;",
    "export type { A } from 'a'\nevil();", "import 'a';", "type A = " + "'a' | " * 400 + "'b';",
]


def git(root, *args, input=None):
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, input=input).stdout.decode().strip()


def write(root, files):
    for path, content in files.items():
        file = root / path
        if content is None:
            file.unlink()
            continue
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(content if isinstance(content, bytes) else content.encode())


def difference(root, before, after):
    if not (root / ".git").exists():
        git(root, "init", "-q", "-b", "main")
        git(root, "config", "core.autocrlf", "false")
    write(root, before)
    old = gitx.work_tree(root)
    write(root, after)
    return collect(root, old, gitx.work_tree(root), Config())


@pytest.fixture(scope="module")
def found(tmp_path_factory):
    rows = [(path, before, after) for path, before, after, *_ in CODE + COMMENTS + OTHERS]
    rows += [(f"web/t{i}.ts", f"g{i}();\nh();\n", f"g{i}();\n{text}\nh();\n") for i, text in enumerate(TYPES + NO_TYPES)]
    rows.append(("web/u.ts", "a = {}\n(b)\n", "a = {}\ninterface U { a: 1 }\n(b)\n"))
    assert len({path for path, *_ in rows}) == len(rows)
    changes = difference(tmp_path_factory.mktemp("kinds"), {path: before for path, before, _ in rows}, {path: after for path, _,
    after in rows})
    return {change.path: change for change in changes}


@pytest.mark.parametrize(("path", "language", "lines"), [(path, language, lines) for path, _, _, language, lines in CODE])
def test_code(found, path, language, lines):
    assert found[path] == Change(path, None, "M", "code", language, frozenset(lines))


@pytest.mark.parametrize("path", [path for path, *_ in COMMENTS])
def test_only_comments_and_spaces(found, path):
    assert (found[path].kind, found[path].lines) == ("comments", frozenset())


@pytest.mark.parametrize(("path", "kind"), [(path, kind) for path, _, _, kind in OTHERS])
def test_kinds(found, path, kind):
    assert found[path].kind == kind


@pytest.mark.parametrize("text", TYPES + NO_TYPES)
def test_only_whole_declarations_are_types_of_typescript(found, text):
    assert found[f"web/t{(TYPES + NO_TYPES).index(text)}.ts"].kind == ("types" if text in TYPES else "code")


def test_a_declaration_can_end_a_statement(found):
    assert found["web/u.ts"].kind == "code"


def seen(root, before, after):
    return [(change.path, change.old_path, change.status, change.kind, sorted(change.lines)) for change in difference(root, before, after)]


def test_a_file_that_only_moved(tmp_path):
    """Whoever imports it may look for it at the old place, so the tests that are there have to run."""
    files = [("a.py", "c.py", "moved", "x = 1\ny = 2\n"), ("src/test_tools.py", "src/tools.py", "moved", "def tool(): return 3\n"),
             ("a.css", "b.css", "moved", ".a {}\n"), ("tests/test_a.py", "tests/unit/test_a.py", "test", "def test_a(): pass\n"),
             ("logo.png", "icon.png", "asset", b"\x89PNG\0"), ("notes.md", "docs/notes.md", "docs", "Hello\n")]
    after = {**{old: None for old, *_ in files}, **{new: text for _, new, _, text in files}}
    assert seen(tmp_path, {old: text for old, _, _, text in files}, after) == sorted(
        (new, old, "R", kind, []) for old, new, kind, _ in files)


def test_a_rename_with_changes(tmp_path):
    text = "".join(f"x{i} = {i}\n" for i in range(9))
    assert seen(tmp_path, {"a.py": text}, {"a.py": None, "b.py": text + "y = 1\n"}) == [("b.py", "a.py", "R", "code", [10])]


def test_a_rename_that_makes_code_of_a_text_or_a_test(tmp_path):
    text = "def test_a():\n    assert 1  # one\n"
    assert seen(tmp_path, {"notes.md": "x = 1\ny = 2\n", "tests/test_a.py": text},
                {"notes.md": None, "app.py": "x = 1\ny = 2\n", "tests/test_a.py": None, "src/a.py": text}) == [
        ("app.py", None, "A", "code", [1, 2]), ("notes.md", None, "D", "docs", []), ("src/a.py", None, "A", "code", [1, 2]),
        ("tests/test_a.py", None, "D", "test", [])]


def test_new_and_deleted_files(tmp_path):
    before = {"a.py": "x = 1\n", "b.css": ".a {}\n", "tests/test_c.py": "def test_c(): pass\n", "d.md": "d\n", "e.bin": b"\0"}
    after = {**dict.fromkeys(before), "f/__init__.py": "", "f/g.py": "# g\n\ny = 2\n", "h.rb": "# only\n"}
    assert seen(tmp_path, before, after) == [
        ("a.py", None, "D", "deletion", []), ("b.css", None, "D", "deletion", []), ("d.md", None, "D", "docs", []),
        ("e.bin", None, "D", "unknown", []), ("f/__init__.py", None, "A", "comments", []), ("f/g.py", None, "A", "code", [3]),
        ("h.rb", None, "A", "comments", []), ("tests/test_c.py", None, "D", "test", [])]


def test_in_a_project_without_commits_everything_is_new(tmp_path):
    difference(tmp_path, {"a.py": "x = 1\n"}, {})
    assert collect(tmp_path, "", gitx.work_tree(tmp_path), Config()) == [Change("a.py", None, "A", "code", "python", frozenset({1}))]


def test_other_line_ends_do_not_change_every_line(tmp_path):
    before = "a = 1\r\nb = 2\r\nb = 2\r\n# c\r\n"
    assert seen(tmp_path, {"a.py": before, "b.cs": "a\r\nb\r\n", "c.py": "a = 1\r\nb = 2\r\n"},
                {"a.py": "a = 1\nb = 2\nb = 2\nb = 2\n# d\n", "b.cs": "a\nb\n", "c.py": "b = 2\na = 1\n"}) == [
        ("a.py", None, "M", "code", [4]), ("b.cs", None, "M", "code", [1, 2]), ("c.py", None, "M", "code", [1, 2])]


def test_code_that_git_calls_binary(tmp_path):
    change, = difference(tmp_path, {".gitattributes": "*.py -diff\n", "a.py": "x = 1\n"}, {"a.py": "x = 1\n\ny = 2\n"})
    assert change.kind == "code"
    assert 3 in change.lines
    assert seen(tmp_path, {"b.py": b"x = 1\n"}, {"b.py": b"x = 1\0\n"}) == [("b.py", None, "M", "code", [])]


def test_text_in_an_old_encoding(tmp_path):
    before = {"a.js": b"f('\xe8') // \xe8\n", "b.js": b"g() // \xe8\n"}
    assert seen(tmp_path, before, {"a.js": b"f('\xe9') // \xe8\n", "b.js": b"g() // \xe9\n"}) == [
        ("a.js", None, "M", "code", [1]), ("b.js", None, "M", "comments", [])]


def test_links_and_a_project_in_the_project(tmp_path):
    difference(tmp_path, {"a.py": "x = 1\n"}, {})
    one, two = (git(tmp_path, "hash-object", "-w", "--stdin", input=target) for target in (b"one.py", b"two.py"))
    trees = [git(tmp_path, "mktree", "--missing", input=entries.encode()) for entries in (
        f"120000 blob {one}\ta.py\n120000 blob {one}\tlink\n160000 commit {'1' * 40}\tsub\n",
        f"120000 blob {two}\ta.py\n120000 blob {two}\tlink\n160000 commit {'2' * 40}\tsub\n")]
    expected = [("a.py", "code", set()), ("link", "unknown", set()), ("sub", "deps", set())]
    for old, new in ((gitx.work_tree(tmp_path), trees[0]), trees):
        assert [(change.path, change.kind, set(change.lines)) for change in collect(tmp_path, old, new, Config())] == expected


def python(module="", value="1", mark="", one="pass"):
    return f"""import pytest
{module}
def value():
    return {value}


{mark}
class TestA:
    def test_one(self):
        {one}
        assert value() == 1

    def test_two(self):
        assert value() == 2


def test_three():
    assert value() == 3
"""


def script(describe="describe", before="{}", it="it", b="1"):
    return f"""import {{ a }} from 'a'
{describe}('a', () => {{
  beforeEach(() => {before})
  {it}('b', async () => {{ expect(a()).toBe({b}) }})
  test(`c`, () => {{ expect(a()).toBe(2) }})
}})
"""


@pytest.mark.parametrize(("path", "before", "after", "expected"), [
    ("tests/test_a.py", python(), python() + "\n\ndef test_four():\n    pass\n", []),
    ("tests/test_a.py", python(), python(one="return"), ["rewritten: tests/test_a.py::TestA::test_one"]),
    ("tests/test_a.py", python(), python(value="2"), ["rewritten: tests/test_a.py::value"]),
    ("tests/test_a.py", python(), python(one="pytest.skip('later')"), ["disabled: tests/test_a.py::TestA::test_one"]),
    ("tests/test_a.py", python(), python(mark="@pytest.mark.skip"),
     ["disabled: tests/test_a.py::TestA::test_one", "disabled: tests/test_a.py::TestA::test_two"]),
    ("tests/test_a.py", python(mark="@pytest.mark.xfail"), python(mark="@pytest.mark.xfail", one="x = 1"),
     ["rewritten: tests/test_a.py::TestA::test_one"]),
    ("tests/test_a.py", python(), python(module="pytestmark = [pytest.mark.skipif(True, reason='')]"),
     [f"disabled: tests/test_a.py::{name}" for name in ("TestA::test_one", "TestA::test_two", "test_three")]),
    ("tests/test_a.py", python(), python().replace("test_three", "check_three"), ["removed: tests/test_a.py::test_three"]),
    ("tests/test_a.py", python(), python().replace("test_three", "test_3"), []),
    ("tests/test_a.py", python(module="ROWS = [1, 2]"), python(module="ROWS = [1]"), ["rewritten: tests/test_a.py"]),
    ("tests/test_a.py", python(module="ROWS = [\n1,\n2]"), python(module="ROWS = [\n1,\n3,\n2]"), []),
    ("tests/test_a.py", python(), None, [f"removed: tests/test_a.py::{name}" for name in ("TestA::test_one", "TestA::test_two",
     "test_three")]),
    ("tests/test_a.py", python(), "def test_(:", ["rewritten: tests/test_a.py"]),
    ("tests/test_b.py", None, "@unittest.skip\ndef test_b(): pass\n", ["disabled: tests/test_b.py::test_b"]),
    ("conftest.py", "def a(): pass\n", "def a(): pass  # b\n", ["rewritten: conftest.py"]),
    ("tests/conftest.py", None, "collect_ignore = ['a']\n", ["added: tests/conftest.py"]),
    ("pytest.ini", "[pytest]\n", "[pytest]\naddopts = -k a\n", ["rewritten: pytest.ini"]),
    ("web/vitest.config.e2e.ts", "export default 1\n", "export default 2\n", ["rewritten: web/vitest.config.e2e.ts"]),
    ("tests/conftest.py", "import a\n", None, ["removed: tests/conftest.py"]),
    (".pytest.ini", "[pytest]\n", "[pytest]\naddopts = -k a\n", ["rewritten: .pytest.ini"]),
    ("web/vite.config.ts", "export default 1\n", "export default 2\n", ["rewritten: web/vite.config.ts"]),
    ("pyproject.toml", "[tool.pytest.ini_options]\na = 1\n", "[tool.pytest.ini_options]\na = 2\n",
     ["rewritten: pyproject.toml::tool.pytest"]),
    ("pyproject.toml", "[project]\nname = 'a'\n[tool.pytest]\na = 1\n", "[project]\nname = 'b'\n[tool.pytest]\na = 1\n", []),
    ("pyproject.toml", "[project]\nname = 'a'\n", "[project]\nname = 'a'\n[tool.pytest]\na = 1\n", ["added: pyproject.toml::tool.pytest"]),
    ("tox.ini", "[tox]\n[pytest]\naddopts =\n    -q\n", "[tox]\n[pytest]\naddopts =\n    -q\n    -k a\n", ["rewritten: tox.ini::pytest"]),
    ("tox.ini", "[tox]\na = 1\n[pytest]\na = 1\n", "[tox]\na = 2\n[pytest]\n# why\na = 1\n", []),
    ("setup.cfg", "[a]\nb = 1\n[tool:pytest]\na = 1\n", "[a]\nb = 1\n", ["removed: setup.cfg::tool:pytest"]),
    ("tox.ini", "[pytest]\na = 1\n", None, ["removed: tox.ini::pytest"]),
    ("package.json", '{"jest": {}}', '{"jest": {"testPathIgnorePatterns": ["a"]}}', ["added: package.json::jest"]),
    ("package.json", '{"name": "a"}', '{"name": "b"}', []),
    ("package.json", '{"name": "a"}', '{"name": "a"', ["added: package.json::jest"]),
    ("web/a.test.ts", script(), script(b="2"), ["rewritten: web/a.test.ts::a > b"]),
    ("web/a.test.ts", script(), script(before="{ a = 1 }").replace("'a'\n", "'b'\n", 1), ["rewritten: web/a.test.ts"]),
    ("web/a.test.ts", script(before="{ a = 1 }"), script(before="{ a = 2 }"), ["rewritten: web/a.test.ts::a"]),
    ("web/a.test.ts", script(), script(it="it.only"), ["disabled: web/a.test.ts::a > b"]),
    ("web/a.test.ts", script(), script(it="xit"), ["disabled: web/a.test.ts::a > b"]),
    ("web/a.test.ts", script(), script(b="test.skip()"), ["disabled: web/a.test.ts::a > b"]),
    ("web/a.test.ts", script(it="it.each([1, 2])"), script(it="it.each([1])"), ["rewritten: web/a.test.ts::a > b"]),
    ("web/a.test.ts", script(), script(describe="describe.skip"), ["disabled: web/a.test.ts::a > b", "disabled: web/a.test.ts::a > c"]),
    ("web/a.test.ts", script(), script().replace("  test(`c`, () => { expect(a()).toBe(2) })\n", ""), ["removed: web/a.test.ts::a > c"]),
    ("web/a.test.ts", script(), None, ["removed: web/a.test.ts::a > b", "removed: web/a.test.ts::a > c"]),
    ("a_test.go", "package a\nfunc TestA(t *testing.T) { f(1) }\n", "package a\nfunc TestA(t *testing.T) { f(2) }\n",
     ["rewritten: a_test.go"]),
    ("a_test.go", "package a\nfunc TestA(t *testing.T) {\nf() }\n", "package a\nfunc TestA(t *testing.T) {\nt.Skip()\nf() }\n",
     ["disabled: a_test.go"]),
    ("a_test.go", "package a\n", "package a\nfunc TestA(t *testing.T) {}\n", []),
    ("tests/data.json", "[1]", "[2]", ["rewritten: tests/data.json"]),
])
def test_what_happened_to_the_tests(tmp_path, path, before, after, expected):
    files = {"tests/test_other.py": "def test_other(): pass\n"}
    changes = difference(tmp_path, files | ({path: before} if before else {}), {path: after})
    assert [name for change in changes for name in change.tests] == expected


def test_the_first_tests_change_no_older_ones(tmp_path):
    """A real model wrote the first program of an empty project, and the report called its new conftest.py rewritten."""
    first = {"pyproject.toml": "[tool.pytest.ini_options]\na = 1\n", "tests/conftest.py": "import a\n",
             "tests/test_a.py": "import pytest\ndef test_a(): pass\n@pytest.mark.skip\ndef test_b(): pass\n"}
    older = {".claude/agents/newflow-specialist.md": "a\n", "pyproject.toml": "[project]\nname = 'a'\n", "src/latest.py": "a = 1\n"}
    changes = difference(tmp_path, older, first)
    assert [change.tests for change in changes] == [(), (), ("disabled: tests/test_a.py::test_b",)]


@pytest.mark.parametrize(("older", "text"), [
    ("tests/check_a.py", "a = 1\n"), ("web/src/__tests__/a.js", "a()\n"), ("spec/a.py", "a = 1\n"), ("src/AppTest.java", "class A {}\n"),
    ("web/vite.config.ts", "export default 1\n"), ("pyproject.toml", "[tool.pytest.ini_options]\npython_files = 'check_*.py'\n"),
])
def test_a_new_file_may_turn_off_tests_that_have_names_of_their_own(tmp_path, older, text):
    changes = difference(tmp_path, {older: text}, {"conftest.py": "collect_ignore = ['a']\n"})
    assert [change.tests for change in changes] == [("added: conftest.py",)]


def test_a_test_that_moved_is_still_there(tmp_path):
    moved = "def test_moved():\n    assert 1 == 1\n"
    changes = difference(tmp_path, {"tests/test_a.py": moved + "\n\ndef test_a(): pass\n", "tests/test_b.py": "def test_b(): pass\n"},
                         {"tests/test_a.py": "def test_a(): pass\n", "tests/test_b.py": "def test_b(): pass\n\n\n" + moved})
    assert [change.tests for change in changes] == [(), ()]


def test_a_test_that_no_runner_finds_any_more_is_removed(tmp_path):
    text = "def test_a():\n    assert 1\n"
    before = {"tests/test_a.py": text, "tests/conftest.py": "x = 1\ny = 2\n", "tests/test_b.py": "def test_b(): pass\n",
              "vitest.config.ts": "export default 3\n"}
    after = {**dict.fromkeys(before), "tests/a.py": text, "tests/unit/conftest.py": before["tests/conftest.py"],
             "tests/unit/test_b.py": before["tests/test_b.py"], "old.config.ts": before["vitest.config.ts"]}
    assert [name for change in difference(tmp_path, before, after) for name in change.tests] == [
        "removed: tests/test_a.py::test_a", "rewritten: tests/unit/conftest.py", "removed: vitest.config.ts"]


@pytest.mark.parametrize(("new", "said"), [("tox.old.ini", "removed: tox.ini::pytest"), ("old/tox.ini", "rewritten: old/tox.ini::pytest")])
def test_settings_of_tests_that_moved_away(tmp_path, new, said):
    text, package = "[tox]\na = 1\nb = 2\nc = 3\n[pytest]\naddopts = -q\n", '{"name": "a", "version": "1"}\n'
    changes = difference(tmp_path, {"tox.ini": text, "a/package.json": package},
                         {"tox.ini": None, new: text, "a/package.json": None, "b/package.json": package})
    assert [name for change in changes for name in change.tests] == [said]


def test_a_test_in_code_is_no_test_change(tmp_path):
    assert [change.tests for change in difference(tmp_path, {"src/a.py": "def test_a(): pass\n"}, {"src/a.py": None})] == [()]


@pytest.mark.parametrize(("path", "piece"), [
    ("tests/a.ts", "it('a',1);"), ("tests/a.ts", "describe('a',"), ("tests/a.ts", "it.each("), ("tests/a.ts", "it.each(1)"),
    ("web/a.ts", "type A={}"), ("web/a.ts", "{type A="), ("web/a.ts", "declare let a:"), ("config/a.yaml", "a: | "), ("web/a.html",
     "<!-- a "),
])
def test_the_time_grows_with_the_length_only(tmp_path, path, piece):
    """Four times the text takes four times as long, and not sixteen times. No number of seconds would be right on every computer."""
    took = []
    for length in (25_000, 100_000):
        root, text = tmp_path / str(length), piece * (length // len(piece))
        root.mkdir()
        began = time.process_time()
        change, = difference(root, {path: text}, {path: text + "\nb = 1;\n"})
        took.append(time.process_time() - began)
        assert change.kind != "comments"
    assert took[1] < 9 * took[0] + 0.5, took
