"""Which breaks are made in which code, and above all which are not: a break that no test can notice only annoys."""

import ast
import time
from pathlib import Path

import pytest

from newflow.checks import mutants

KIT = Path(mutants.__file__).parents[1]


def every(text):
    return range(1, text.count("\n") + 2)


def breaks(text, language="py", lines=None):
    """All that chance may choose, as (line, old, new)."""
    return {(one.line, one.old, one.new) for seed in range(12) for one in mutants.make(text, language, lines or every(text), seed)}


def changes(text, language="py"):
    return {(old, new) for _, old, new in breaks(text, language)}


# --- Python ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("code", "expected"), [
    ("x = a < b", {("<", "<="), ("<", ">=")}),
    ("x = a >= b", {(">=", ">"), (">=", "<")}),
    ("x = a == b", {("==", "!=")}),
    ("x = a != b", {("!=", "==")}),
    ("x = a is b", {("is", "is not")}),
    ("x = a is  not b", {("is  not", "is")}),
    ("x = a in b", {("in", "not in")}),
    ("x = a not in b", {("not in", "in")}),
    ("x = a < b == c", {("<", "<="), ("<", ">="), ("==", "!=")}),
    ("x = a and b", {("and", "or")}),
    ("x = (a) or (b)", {("or", "and")}),
    ("x = not a", {("not ", "")}),
    ("x = not(a)", {("not", "")}),
    ("x = a + b", {("+", "-")}),
    ("x = (a - b) * c", {("-", "+"), ("*", "/")}),
    ("x = a // b % c", {("//", "*"), ("%", "*")}),
    ("x = -a", {("-", "+")}),
    ("x += a", {("+=", "-=")}),
    ("x = 7", {("7", "8")}),
    ("x = 0.5", {("0.5", "1.5")}),
    ("x = 300 + 12.5", {("300", "0"), ("12.5", "0.0"), ("+", "-")}),  # nobody tests 301, but does anybody look at it?
    ("x = True", {("True", "False")}),
    ("x = 'a' 'b'", {("'a' 'b'", '""')}),
    ("x = ''", {("''", '"mutant"')}),
    ("x = b'a'", {("b'a'", 'b""')}),
    ("x = f'{a + 1}!'", {("f'{a + 1}!'", '""')}),
    ("def f(a):\n    return g(a)", {("g(a)", "None")}),
    ("save(a)", {("save(a)", "pass")}),
    ("async def f(a):\n    await save(a)", {("await save(a)", "pass")}),
])
def test_what_is_broken_in_python(code, expected):
    assert changes(code) == expected


@pytest.mark.parametrize("code", [
    "import a.b as c\nfrom . import d",
    '"""Text."""\nclass A:\n    """Text."""\n\n    def f(self):\n        """Text."""',
    "x: dict[str, 'A | B'] | None",
    "def f(a: 'A' = None, *b: int | str) -> 'A':\n    ...",
    "print(f'{a + 1}', end='')",
    "logger.info('a %s', 1 + 1)",
    "self._log.debug('a')\nlogging.getLogger('a').warning('b')\nLOG = logging.getLogger('a')",
    "log('a')",
    "sys.stderr.write('a')",
    "raise ValueError('a' + f'{b}')\nraise NotFound('a')\nc = ValueError('b')",
    "assert a < b and not c, 'text'",
    "__all__ = ['a', 'b']",
    "if __name__ == '__main__':\n    main(1)",
    "parser = make(help='a', description='b')",
    "@dataclass(frozen=True)\nclass A:\n    b = run(c, timeout=5)",
    "super().__init__()\nfile.close()\ntime.sleep(a)",
    "def f():\n    return",
    "def f():\n    return None",
    "x = [a] * b",
    "match a:\n    case -1 | 2 - 3j:\n        ...",
    "def f():\n    return[a]",
])
def test_what_no_test_can_notice_is_left_alone(code):
    assert changes(code) == set()


def test_a_text_is_neither_divided_nor_subtracted():
    assert changes("x = 'a' + b + c\ny = '%s' % a if a else None") == {("'a'", '""'), ("'%s'", '""')}
    assert changes("x = 'a' + b;\ny = a + `b`;", "js") == {("'a'", "''"), ("`b`", "``")}


def test_the_number_in_an_error_is_no_text():
    assert changes("raise HTTPException(404, 'no such order')") == {("404", "0")}


def test_a_logarithm_is_no_log():
    assert changes("x = math.log(a + b)\ny = log(a * b)") == {("+", "-"), ("*", "/")}


def test_sentences_are_for_people():
    assert changes("x = 'no such order'\ny = f'{a} of {b} files'\nz = 'two words'") == {("'two words'", '""')}
    assert changes("x = 'no such order';\ny = `${a} of ${b} files`;\nz = 'two words';", "js") == {("'two words'", "''")}


def test_an_answer_that_is_a_constant_is_broken_once():
    assert changes("def f():\n    return False") == {("False", "True")}
    assert changes("def f():\n    return []") == set()
    assert changes("function f() {\n  return 5;\n}", "js") == {("5", "6")}


@pytest.mark.parametrize(("code", "expected"), [
    ("имя = 'Жук' + a if a < 5 else 'ё'", {(1, "<", "<="), (1, "<", ">="), (1, "5", "6"), (1, "'Жук'", '""'), (1, "'ё'", '""')}),
    ("\ufeffx = 1\r\ny = a < 2\r\n", {(1, "1", "2"), (2, "<", "<="), (2, "<", ">="), (2, "2", "3")}),
    ("x = 1\ry = 2\nz = 3", {(1, "1", "2"), (1, "2", "3"), (2, "3", "4")}),  # git counts only \n
    ("x = '\u2028\x0c'; y = 2\nz = 3", {(1, "'\u2028\x0c'", '""'), (1, "2", "3"), (2, "3", "4")}),
    ("x = (a  # + 1 and\n     + b)", {(2, "+", "-")}),
])
def test_places_are_found_by_characters_and_lines_like_git(code, expected):
    assert breaks(code) == expected


def test_only_the_asked_lines_are_broken():
    code = "a = 1\nb = 2\nc = 3\n"
    assert breaks(code, lines={2}) == {(2, "2", "3")}
    assert mutants.make(code, "py", set(), 1) == []


def test_a_break_changes_its_place_and_nothing_else():
    [one] = mutants.make("a = 1\nb = 2  # two\n", "py", {2}, 0)
    assert (one.line, one.old, one.new, one.text) == (2, "2", "3", "a = 1\nb = 3  # two\n")


def test_chance_decides_the_order_and_the_seed_repeats_it():
    code = "".join(f"x{number} = a < {number}\n" for number in range(20))
    first = mutants.make(code, "py", every(code), 1)
    assert first == mutants.make(code, "py", every(code), 1)
    assert first != mutants.make(code, "py", every(code), 2)
    assert [one.line for one in first] != sorted(one.line for one in first)
    assert len({(one.line, one.start) for one in first}) == len(first) == 40  # one break at every place


@pytest.mark.parametrize("name", ["config.py", "gitx.py", "checks/lexer.py", "checks/changes.py", "brain/search.py", "cli.py"])
def test_every_break_of_a_real_file_is_a_program_that_differs(name):
    text = (KIT / name).read_text(encoding="utf-8")
    found = mutants.make(text, "py", every(text), 3)
    assert len(found) > 60
    original = ast.dump(ast.parse(text))
    for one in found[:60]:
        assert text[one.start:one.start + len(one.old)] == one.old
        assert ast.dump(ast.parse(one.text)) != original, (one.line, one.old, one.new)


# --- by tokens -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("code", "expected"), [
    ("x = a < b;", {("<", "<="), ("<", ">=")}),
    ("x = a === b;", {("===", "!==")}),
    ("x = a != b;", {("!=", "==")}),
    ("x = a && (b) || c;", {("&&", "||"), ("||", "&&")}),
    ("x = !a;", {("!", "")}),
    ("if (!a.b(c)) d = e;", {("!", "")}),
    ("x = a + b;", {("+", "-")}),
    ("x = (a - b)*c;", {("-", "+"), ("*", "/")}),
    ("x = a[b] % c;", {("%", "*")}),
    ("x = -a;", {("-", "+")}),
    ("x += a;", {("+=", "-=")}),
    ("i++;", {("++", "--")}),
    ("x = 7;", {("7", "8")}),
    ("x = 0.5;", {("0.5", "1.5")}),
    ("x = 1_0n + 12.5;", {("1_0n", "0n"), ("12.5", "0.5"), ("+", "-")}),
    ("x = true;", {("true", "false")}),
    ("x = 'a';", {("'a'", "''")}),
    ('x = "";', {('""', '"mutant"')}),
    ("x = `a`;", {("`a`", "``")}),
    ("x = `a${b}c${`d`}e`;", {("`a${b}c${`d`}e`", "``"), ("`d`", "``")}),
    ("function f(a) {\n  return g(a);\n}", {("g(a)", "undefined")}),
    ("function f(a) {\n  return g(a)\n}", {("g(a)", "undefined")}),
    ("const f = () => {\n  return (\n    <A b='c'>it's {d}</A>\n  );\n};", {("(\n    <A b='c'>it's {d}</A>\n  )", "undefined")}),
    ("a.b(c);", {("a.b(c)", "void 0")}),
    ("if (a)\n  await b.c[d](e)\nf = g", {("await b.c[d](e)", "void 0")}),
    ("use(() => {\n  a = b;\n}, []);", {("use(() => {\n  a = b;\n}, [])", "void 0")}),
])
@pytest.mark.parametrize("language", ["js", "tsx"])
def test_what_is_broken_in_javascript(code, language, expected):
    assert changes(code, language) == expected


@pytest.mark.parametrize("code", [
    "import a, {b} from 'c';\nimport * as d from 'e';\nexport * from 'f';\nimport 'g';",
    "const a = require('b');\nconst c = await import('d');",
    "'use strict';\n// a === b\n/* a && b */\n// @ts-ignore 5",
    "console.log('a', 1 + 1, () => { return b && c; });",
    "logger.info(\n  'a',\n  1 + 1,\n);\nthis.log.warn(`a ${1 + b}`);",
    "throw new Error(`a ${b}`);",
    "throw new HttpError('a');",
    "x = <A b='c' d=\"e\" f>a &amp; b > 1 it's</A>;",
    "function f() {\n  return;\n}\nfunction g() {\n  return null;\n}",
    "function f(a) {\n}\nclass A {\n  b(c) {\n  }\n}",
    "super(a);\nserver.close();",
    "x = a ?? b?.c;",
    "for (;; i++) {\n}",
    "f = (a)\nif (b) {\n  throw c\n}",
    "x = [\n  a(b),\n  c(d)\n];\nfunction f() {\n  return\n  a\n}",
])
def test_what_no_test_of_javascript_can_notice_is_left_alone(code):
    assert changes(code, "jsx") == set()


@pytest.mark.parametrize("code", [
    "type A = 'a' | 'b' | 5;",
    "interface A {\n  b: true;\n  c: 'd';\n}",
    "export type A<B> = B extends 'c' ? 1 : 2;",
    "let a: Array<string>, b: Map<A, B> = c<D>(d), e = f!, g = h as 'i' | 'j';",
    "function f(a: 'b' | 'c', d: number | 1): 'e' | 2 {\n}",
])
def test_types_of_typescript_do_not_run(code):
    assert changes(f"@D()\nclass E {{\n}}\n{code}", "ts") == set()
    assert changes(code, "ts") == set()


@pytest.mark.parametrize(("language", "code", "expected"), [
    ("go", 'if a < 5 && !b {\n\tsave(a)\n}\nimport (\n\t"fmt"\n\t"os"\n)\nfmt.Println("a")\nx := []*T{*p, \'a\'}\nreturn errors.New("a")',
     {("<", "<="), ("<", ">="), ("5", "6"), ("&&", "||"), ("!", ""), ("save(a)", "")}),
    ("go", 'import "C"\nx = a == b // c\ny = a != b', {("!=", "==")}),  # the comment before that import is a program in C
    ("java", 'List<String> a = b;\n@Override\nint f(int c) {\n  this.g(c);\n  return c * 2;\n}\nthrow new IllegalStateException("a");',
     {("this.g(c)", ""), ("*", "/"), ("2", "3")}),
    ("rs", "fn f<'a>(b: &'a str) -> i32 {\n    println!(\"a {}\", 1 + 1);\n    e = format!(\"a\", 1 % 1);\n    c.push(b);\n"
           "    if *b == -1 { 'x' } else { d * 1 }\n    g(b)\n}",
     {("c.push(b)", ""), ("==", "!="), ("1", "2"), ("*", "/")}),
    ("rb", "class A < B\n  # a == b\n  x = a == :b && true\nend", {("==", "!="), ("&&", "||"), ("true", "false")}),
    ("kt", 'x = a && b // c || d\ny = a == b\n/* a\n a != b\n*/\nif (a !in b) c()\nz = d * 2\n * a >= b\ns = """a"""',
     {("==", "!="), ("*", "/"), ("2", "3")}),
    ("php", '# a == 1\nif ($a == 1) {\n  $this->b($a);\n}\necho "a";', {("==", "!="), ("1", "2")}),
    ("cpp", "T&& a = b;\nstd::cout << 1;\n#define A 5\nT *c = d * e;\nchar f = 'g';", {("*", "/"), ("1", "2")}),
    ("vue", "<template>\n  <a b='c' :d=\"e == 1\">1 == 1</a>\n</template>\n<script setup>\nx = a == 1;\n</script>\n"
            "<style>\na { b: 10px; }\n</style>", {("==", "!="), ("1", "2")}),
])
def test_other_languages(language, code, expected):
    assert changes(code, language) == expected


@pytest.mark.parametrize(("language", "text"), [
    ("js", "`${"), ("js", "return a "), ("js", "a."), ("js", "print("), ("js", "Error("), ("tsx", "<a b='c'>"), ("ts", "type a = "),
    ("vue", "<script>\n</script>\n"), ("vue", "<script "), ("kt", "/* "), ("kt", "*/ /*\n"), ("rs", "a!("), ("go", "import ("),
    ("py", "x = a + b\n"), ("py", "a.b().c()\n"), ("py", "'ё' < a; "),
])
def test_the_time_grows_with_the_length_only(language, text):
    def seconds(count):  # of the processor: the clock on the wall says how busy the computer is
        source = text * count
        began = time.process_time()
        mutants.make(source, language, every(source), 0)
        return time.process_time() - began

    count = 1000
    while (short := seconds(count)) < 0.06:  # Windows counts in steps of 0.016
        count *= 2
    assert min(seconds(count * 4), seconds(count * 4)) < short * 10  # 4 times is good; who looks at everything at every place needs 16


def test_a_long_sum_is_read_quickly_enough():
    text = "x = " + " + ".join(["a"] * 900) + "\n"
    assert len(mutants.make(text, "py", {1}, 0)) == 899


@pytest.mark.parametrize(("text", "language"), [("def f(:\n  x = 1", "py"), ("x = 1\0", "py"), ("x == 1", "lua"), ("x == 1", "other")])
def test_what_cannot_be_read_is_not_broken(text, language):
    assert mutants.make(text, language, {1, 2}, 0) == []
