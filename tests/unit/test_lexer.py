"""Tokens of source code. Two promises hold for any text: nothing raises, and the texts of all tokens joined are the input."""

import random
import time

import pytest

from newflow.checks.lexer import tokens

KINDS = {"name", "number", "string", "template", "regex", "op", "comment", "space", "newline"}


def of(kind, text, language):
    return [token.text for token in tokens(text, language) if token.kind == kind]


def code(text, language):
    """What is left without comments and spaces; ‹strings, templates and regular expressions› are marked."""
    return " ".join(token.text if token.kind in ("name", "number", "op") else f"‹{token.text}›" for token in tokens(text, language)
                    if token.kind not in ("comment", "space", "newline"))


def check(text, language):
    found = tokens(text, language)
    assert "".join(token.text for token in found) == text
    place, line = 0, 1
    for token in found:
        assert (token.start, token.line) == (place, line)
        assert token.kind in KINDS and token.text
        place += len(token.text)
        line += token.text.count("\n")


# --- comments: what is one, and what only looks like one ---------------------------------------------------------------

COMMENTS = [
    ("shell", "echo\u00a0# no\n# nobody knows", []),
    ("shell", "echo\f# no\n# nobody knows", []),
    ("shell", "x=$((1 <<2))\n# no\n2\n# nobody knows", []),
    ("shell", "let x=1<<y\n# no\ny\n# nobody knows", []),
    ("shell", "x=$((1 + 2)) # yes\ngrep a <<<b # yes", ["# yes", "# yes"]),
    ("html", "</1 <!-- > no -->", []),
    ("html", "<a b\"><!-- no -->\">", []),
    ("html", "<a b='\"' c=d e><!-- yes --></a>", ["<!-- yes -->"]),
    ("svelte", "{a\n<!--b}<p>-->", []),
    ("svelte", "<a {...b} c={d}><!-- yes --></a>", ["<!-- yes -->"]),
    ("vue", "<p>{{ a <!--b }}</p>-->", []),
    ("javascript", "a\n<!-- no\n// nobody knows", []),
    ("javascript", "a\n/* b */ --> no\n// nobody knows", []),
    ("typescript", "// a --> b", ["// a --> b"]),
    ("html", "<script>\na\n--> no\n</script>\n<!-- nobody knows -->", []),
    ("rust", "/* a /* b */ nobody knows */ // no", []),
    ("sql", "select 'a\\' -- nobody knows'", []),
    ("sql", "--------\n-- yes\nselect 1", ["--", "-- yes"]),
    # JavaScript and TypeScript
    ("javascript", 'const u = "http://x.org/a"; // yes', ["// yes"]),
    ("javascript", "const s = '/* no */', t = `// no`; /* yes */", ["/* yes */"]),
    ("javascript", 'const s = "a \\" // no"; // yes', ["// yes"]),
    ("javascript", "const s = 'a \\\n // no'; // yes", ["// yes"]),
    ("javascript", "return /[/*]/.test(s) // yes", ["// yes"]),
    ("javascript", "a = b / c // yes\nd = e / f", ["// yes"]),
    ("javascript", "#!/usr/bin/env node\nrun() // yes", ["// yes"]),
    ("javascript", "// ends at a lone \rcode() // yes", ["// ends at a lone ", "// yes"]),
    ("javascript", "// ends at \u2028code()", ["// ends at "]),
    ("javascript", "a /* over\ntwo lines */ b", ["/* over\ntwo lines */"]),
    ("javascript", "a /* never ends\n b", ["/* never ends\n b"]),
    ("javascript", "x = <p>http://x.org isn't // no {/* yes */} /* no */</p> // yes", ["/* yes */", "// yes"]),
    ("typescript", "let a: string // yes\nlet b = <T,>(x: T) => x // yes", ["// yes", "// yes"]),
    # Python
    ("python", 'x = "# no" # yes\n', ["# yes"]),
    ("python", 'x = """\n# no\n"""  # yes\n', ["# yes"]),
    ("python", "x = f'{a:#x} # no' # yes\n", ["# yes"]),
    ("python", "x = 1 # yes\nx = 'open # no\ny = 1 # nobody knows\n", ["# yes"]),
    # Others, by file extension or by name
    ("go", 'a := "// no" + `// no\n// no` // yes', ["// yes"]),
    ("go", "a := '\"' // yes\nb := '\\'' // yes", ["// yes", "// yes"]),
    ("go", "//go:embed no\n// +build no\n//export no\n//line no.go:1\n// Output: no\n//nolint\n// yes", ["// yes"]),
    ("go", "// nobody knows\n\n// #include <no.h>\nimport \"C\"\n// nobody knows", []),
    ("go", "/*\n#include <no.h>\n*/\nimport (\n\t\"C\"\n)\n", []),
    ("java", "// \\u000a no();\n// nobody knows", []),
    ("java", 'String s = """\n // no "x"\n"""; /* yes */', ["/* yes */"]),
    ("rust", "fn f<'a>(x: &'a str) { let s = \"it's // no\"; } // yes", ["// yes"]),
    ("rs", "/// no\n//! no\n/** no */ /*! no */ /* yes */ 'a' // yes", ["/* yes */", "// yes"]),
    ("rs", 'let s = cr#"a " // no"#; // yes', ["// yes"]),
    ("rs", 'let s = r#"a " // no"#; // yes', ["// yes"]),
    ("shell", "#!/bin/sh\necho $# ${x#y} a#b '# no' \"# no\" \\# no # yes", ["# yes"]),
    ("sh", 'x="$(sed "s/ # no//" f)" # yes', ["# yes"]),
    ("sh", "cat <<EOF # yes\n# no\nEOF\n# yes", ["# yes", "# yes"]),
    ("sh", "cat <<-'A' <<B\n# no\n\tA\n# no\nB\n# yes", ["# yes"]),
    ("sh", "cat <<\\EOF\n# no\n  EOF\n# no\nEOF\n# yes", ["# yes"]),
    ("sh", "cat <<'A B'\n# no\nA\nA B\n# yes\ncat <<!\n# no\n!\n# yes", ["# yes", "# yes"]),
    ("sh", "echo $(x)#; y\n# nobody knows", []),
    ("sh", "cat <(x)#; y\n# nobody knows", []),
    ("sh", "(x)#don't\necho 'a # no'", []),
    ("sh", "echo \\ #; y # yes\na\\\n# no", ["# yes"]),
    ("sh", "echo ${x%% #*} ${x/ # /} \"${x%% #*}\" # yes", ["# yes"]),
    ("sh", "x=\"${a:-\"b # no\"}\"\n# nobody knows", []),
    ("sh", "x=`a # yes`; b # yes", ["# yes", "# yes"]),
    ("sh", "x=\"$(case a in b) echo \"c # no\";; esac)\" # nobody knows", []),
    ("sh", "#SBATCH -n 1\n# shellcheck disable=SC1\n# yes", ["# yes"]),
    ("ruby", "x = %q( # no (a) # no ) # yes\ny = %w[ # no\n # no ] # yes\nz = %( # no ) # yes", ["# yes", "# yes", "# yes"]),
    ("ruby", "x = %r{ # no }x # yes\nx = %w| # no | # yes\ny = %!no # no! # yes\na % b # yes\na%-b # yes", ["# yes"] * 5),
    ("ruby", "x %-1 # nobody knows", []),
    ("ruby", "puts %w[a b] # yes\nx %= 2 # yes\nx /= 2 # yes", ["# yes"] * 3),
    ("ruby", "x %w[\"a]b # nobody knows\"]", []),
    ("ruby", "x %w|a| / # nobody/", []),
    ("ruby", "x = % # no ", []),
    ("ruby", "x ?\"a\":\"b\" # nobody knows", []),
    ("ruby", "x = ?\\\" # nobody knows", []),
    ("ruby", "x = ?\\n # nobody knows", []),
    ("ruby", "y = x ? '#' : 1 # yes", ["# yes"]),
    ("ruby", "def `(a) # nobody knows\nx = `# no`", []),
    ("ruby", "a.size? / 2 # yes\nbegin/ # no/", ["# yes"]),
    ("ruby", "class <<self # yes\n# yes", ["# yes", "# yes"]),
    ("ruby", "x = /a\n# no\n/ # yes\ny = `ls # no` # yes\na / b # yes", ["# yes"] * 3),
    ("ruby", "split /a # no/", []),
    ("ruby", "x = <<eos + <<~\"A B\"\n# no\neos\n# no\n  A B\n# yes\na<<b # yes\nclass << self # yes", ["# yes"] * 3),
    ("ruby", "# frozen_string_literal: true\n# yes\nx = $' # yes\nf()#no\n__END__\n# no", ["# yes", "# yes"]),
    ("ruby", "x = [?\"] # nobody knows", []),
    ("ruby", "x = \"#{a[\"# no\"]} # no\" # yes\ny = /['#]/ # yes", ["# yes", "# yes"]),
    ("rb", "x = <<~SQL\n  # no\nSQL\na << b # yes\n=begin\nyes\n=end\nz", ["# yes", "=begin\nyes\n=end"]),
    ("css", "a { background: url(http://no); content: '/* no */' } /* yes */ // no", ["/* yes */"]),
    ("css", "a { b: URL(http://no/*no*/) url(a\\)/*no*/) } /* yes */ /* autoprefixer: off */", ["/* yes */"]),
    ("scss", "a { background: url(http://no) } // yes", ["// yes"]),
    ("scss", "a { b: \"#{f(\"c // no\")}\" } // yes\n/* #{f()} no */", ["// yes"]),
    ("sql", "select '-- no', 'it''s -- no', \"-- no\" -- yes\n/* yes */", ["-- yes", "/* yes */"]),
    ("sql", "do $x$ begin -- no\n end $x$; select $1 -- yes", ["-- yes"]),
    ("sql", "select 'a\\' -- databases differ\n", []),
    ("sql", "select \"a\\\" -- databases differ\"", []),
    ("sql", "select 5--1\n-- nobody knows", []),
    ("sql", "select 5 - -1\n--\n-- yes\n--", ["--", "-- yes", "--"]),
    ("sql", "--don't\nselect 'a -- no'", []),
    ("sql", "/*!50001 no */ /*M! no */ /*+ no */ /* yes */", ["/* yes */"]),
    ("sql", "/* a /* b */ databases differ */ -- nobody knows", []),
    ("sql", "-- +goose Down\n-- migrate:up\n-- name: a :one\n-- yes", ["-- yes"]),
    ("sql", "--> statement-breakpoint\n-- nobody knows", []),
    ("html", "<a title=\"<b>\">it's</a><!-- yes\n --><b>", ["<!-- yes\n -->"]),
    ("html", "<a title=\"<!-- no -->\"></a>", []),
    ("html", "<!--><b>no</b><!---><i>no</i><!-- yes --!><u>no</u><!---->", ["<!-->", "<!--->", "<!-- yes --!>", "<!---->"]),
    ("html", "<textarea><!-- no --></textarea><TITLE a='>'><!-- no --></TITLE><!-- yes -->", ["<!-- yes -->"]),
    ("html", "<script type='text/template'>// no </script><!-- yes -->", ["<!-- yes -->"]),
    ("html", "<script>a = 1 // yes\n</script><!-- yes -->", ["// yes", "<!-- yes -->"]),
    ("html", "<script>a = '<!--' // no\n</script><!-- no -->", []),
    ("html", "<script><!--\n// no\n</script><p></p><!-- no -->", []),
    ("html", "<!--[if IE]>no<![endif]--><!--#include no --><!-- {% include 'no' %} --><!-- yes -->", ["<!-- yes -->"]),
    ("html", "<a title=it's><!-- nobody knows -->", []),
    ("html", "<b x='> <!-- no -->'><!-- yes -->", ["<!-- yes -->"]),
    ("svg", "<?xml a?><![CDATA[ // no ]]><style>/* no */</style><!-- yes -->", ["<!-- yes -->"]),
    ("svg", "<![CDATA[ <!-- no --> ]]>", []),
    ("vue", "<style lang='scss'>// yes\n</style><template lang='pug'>// no </template><!-- yes -->", ["// yes", "<!-- yes -->"]),
    ("svelte", "<a on:click={() => f('<!-- no -->')}>", []),
    ("html", "<script>let a = '// no' // yes\n</script><style>a{} /* yes */</style>// no", ["// yes", "/* yes */"]),
    ("vue", "<script setup lang=\"ts\">\nlet a = 1 // yes\n</script>\n<template><!-- yes --></template>", ["// yes", "<!-- yes -->"]),
    # Nothing is known about it, so nothing is a comment
    ("kt", "a // maybe", []),
    ("cobol", "* maybe // maybe # maybe /* maybe */", []),
    ("other", "a // maybe", []),
]


@pytest.mark.parametrize(("language", "comments"), [
    ("javascript", ["// @ts-ignore", "// @ts-nocheck", "/* webpackIgnore: true */", "/* @vite-ignore */", "/** @jsx h */",
     "// eslint-disable-line",
                    "/* istanbul ignore next */", "/* v8 ignore start */", "// biome-ignore lint: x", '/// <reference types="x" />',
                    "//# sourceMappingURL=x", "/* @__PURE__ */", "/*#__PURE__*/", "// @vitest-environment jsdom",
                    "/** @jest-environment node */",
                    "// @flow", "// nosemgrep", "// gitleaks:allow", "/* node:coverage disable */", "// codeql[js/x]", "// lgtm",
                    "// skipcq: JS-1",
                    "// foo-bar: off", "// suppress all"]),
    ("python", ["#!/usr/bin/env python", "# -*- coding: cp1251 -*-", "# type: ignore", "# type: (int) -> str", "# noqa: E501",
     "# pragma: no cover",
                "# nosec", "# pylint: disable=x", "# mypy: ignore-errors", "# pyright: basic", "# ruff: noqa", "# cython: x=1",
                "# pyre-fixme[1]",
                "# xyz=disable"]),
])
def test_a_comment_that_a_tool_reads_is_none(language, comments):
    text = "".join(f"a = 1 {comment}\n" for comment in comments)
    check(text, language)
    assert (of("comment", text, language), of("string", text, language)) == ([], comments)


def test_the_requirements_inside_of_a_script():
    text = "# yes\n# /// script\n# dependencies = ['no']\n# ///\n# yes\n"
    assert of("comment", text, "python") == ["# yes", "# yes"]


@pytest.mark.parametrize(("language", "text", "expected"), COMMENTS)
def test_comments(language, text, expected):
    check(text, language)
    assert of("comment", text, language) == expected


def test_an_extension_names_a_language_as_well_as_its_name():
    for names in (("python", "py"), ("javascript", "js", "jsx", "mjs", "cjs"), ("typescript", "ts", "tsx"), ("rust", "rs"), ("ruby", "rb"),
                  ("shell", "sh", "bash")):
        found = [tokens("a = '#' # b // c\n", name) for name in names]
        assert all(one == found[0] for one in found)


# --- regular expression or division ------------------------------------------------------------------------------------

@pytest.mark.parametrize(("text", "expected"), [
    ("return /a'b/g.test(x)", ["/a'b/g"]),
    ("x = /[/]\\/\"/u", ["/[/]\\/\"/u"]),
    ("if (x) /a/.test(y)", ["/a/"]),
    ("while (a[0]) /a/.exec(y)", ["/a/"]),
    ("(a) / b / c", []),
    ("a[0] / b / c", []),
    ("a.return / b / c", []),
    ("i++ / 2 / c", []),
    ("f`x` / 2 / c", []),
    ("1 / 2 / c", []),
    ("function f() {}\n/a/.test(x)", ["/a/"]),
    ("x = {a: 1} / 2 / c", []),
    ("[/a/, /b/]", ["/a/", "/b/"]),
    ("x => /a/", ["/a/"]),
    ("!/a/.test(x) && /b/.test(y)", ["/a/", "/b/"]),
    ("a /= 2; b /= 3", []),
    ("x = /=/", ["/=/"]),
    ("x! / 2 / y", []),
    ("a\n!/b/.test(c)", ["/b/"]),
    ("`${/a/}`", ["/a/"]),
    ("x = /never ends\ny = 'a'", ["/never ends"]),
])
def test_a_slash_begins_a_regular_expression_or_divides(text, expected):
    check(text, "typescript")
    assert of("regex", text, "typescript") == expected


# --- exact tokens ------------------------------------------------------------------------------------------------------

def test_every_kind():
    text = "a1 = .5 + '' + `` + /b/ // c\n"
    assert [(token.kind, token.text) for token in tokens(text, "javascript") if token.kind != "space"] == [
        ("name", "a1"), ("op", "="), ("number", ".5"), ("op", "+"), ("string", "''"), ("op", "+"), ("template", "``"), ("op", "+"),
        ("regex", "/b/"), ("comment", "// c"), ("newline", "\n")]


@pytest.mark.parametrize(("language", "text", "expected"), [
    ("javascript", "a?.b??c?.5:1", "a ?. b ?? c ? .5 : 1"),
    ("javascript", "x>=1_0.5e-3&&!y--", "x >= 1_0.5e-3 && ! y --"),
    ("javascript", "this.#a=$b_1", "this . #a = $b_1"),
    ("javascript", "0xE+1 1..x 10n", "0xE + 1 1 . . x 10n"),
    ("javascript", "`a${b?`c${d}`:'}'}e`", "‹`a${› b ? ‹`c${› d ‹}`› : ‹'}'› ‹}e`›"),
    ("javascript", "`${{a:1}}\\`$`", "‹`${› { a : 1 } ‹}\\`$`›"),
    ("python", "x=rb'a'+f\"{b['c']}\"**1.5e3", "x = ‹rb'a'› + ‹f\"{b['c']}\"› ** 1.5e3"),
    ("go", "x:=a.b(0x1F)<-1.5", "x := a . b ( 0x1F ) <- 1.5"),
    ("rust", "for i in 0..10{a::b->'x'}", "for i in 0 .. 10 { a :: b -> ‹'x'› }"),
    ("java", "if(цена!=1.5f)return \"да\";", "if ( цена != 1.5f ) return ‹\"да\"› ;"),
])
def test_exact_tokens(language, text, expected):
    check(text, language)
    assert code(text, language) == expected


@pytest.mark.parametrize(("text", "expected"), [
    ("x = <p>Don't stop</p>", "x = < p > ‹Don't stop› </ p >"),
    ("(<>{a} {b}</>)", "( < > { a } ‹ › { b } </ > )"),
    ("return <a.B c='it\\' d={x / 2} {...e} />", "return < a . B c = ‹'it\\'› d = { x / 2 } { ... e } />"),
    ("a && <i><b/> 'x</i> / 2", "a && < i > < b /> ‹ 'x› </ i > / 2"),
    ("a = <F<T> b='1'>it's</F>", "a = < F < T > b = ‹'1'› > ‹it's› </ F >"),
    # not JSX
    ("a < b && c > d", "a < b && c > d"),
    ("x = <T,>(y: T) => 'a'", "x = < T , > ( y : T ) => ‹'a'›"),
    ("x = <T extends A>(y) => 'a'", "x = < T extends A > ( y ) => ‹'a'›"),
    ("x = <T>(y) => 'a'", "x = < T > ( y ) => ‹'a'›"),
    ("x = <Foo>y / 2", "x = < Foo > y / 2"),
])
def test_elements_in_code(text, expected):
    check(text, "typescript")
    assert code(text, "typescript") == expected


def test_only_spaces_at_a_line_break_are_spaces_in_the_text_of_an_element():
    text = "x = <p>\n    Hello  world  \n    <b> bold </b>\n</p>"
    check(text, "javascript")
    assert of("string", text, "javascript") == ["Hello  world", " bold "]


def test_lines_are_counted_like_git_does():
    text = "a\x0cb\rc\u2028d\r\ne\n"  # for Python's splitlines these are five lines
    for language in ("javascript", "python", "go", "html"):
        check(text, language)
        assert next(token.line for token in tokens(text, language) if "e" in token.text) == 2


# --- any text at all ---------------------------------------------------------------------------------------------------

LANGUAGES = ["python", "javascript", "typescript", "go", "java", "rust", "ruby", "shell", "css", "scss", "sql", "html", "vue", "svelte",
             "other"]
PIECES = ["%w[", "%(", "%", "`", "--", "/*!", "<![CDATA[", "<textarea>", "<style lang='scss'>", "__END__", "case", "/* /*", "'", '"', "`",
          "${", "#{", "$(", "}", ")", "(", "{", "[", "]", "/", "//", "/*", "*/", "#", "--", "<!--", "-->", "<", ">", "</",
                                                            "/>", "<a",
          "<a>", "</a>", "<script>", "</script>", "\\", "\n", "\r", "\r\n", " ", "\t", "\x00", "\ufeff", "\ud83d", "'''", '"""', "r#\"",
          "R\"x(", "$x$",
          "<<A", "\nA\n", "=begin", "?>", "<?php", "f'", "f\"{", "!", "=", "return", "if (", "x", "1", ".", "1e", "0x", "я", "\u2028",
          "@\"", "\nclass A:\n  "]


@pytest.mark.parametrize("language", LANGUAGES)
def test_no_text_breaks_it(language):
    chance = random.Random(language)
    for _ in range(300):
        check("".join(chance.choices(PIECES, k=chance.randrange(1, 40))), language)
    check("", language)


def test_a_file_that_ends_anywhere():
    whole = "".join(text + "\n" for language, text, _ in COMMENTS if language in ("javascript", "typescript"))
    for end in range(0, len(whole), 3):
        check(whole[:end], "typescript")
    for language in ("python", "ruby", "shell", "sql", "html"):
        text = "\n".join(text for name, text, _ in COMMENTS if name == language)
        for end in range(len(text)):
            check(text[:end], language)


HOSTILE = [*PIECES, "</1", "<a b=\"", "\n-->", "((", "<<", "?\"", "a-", "/[", "=/[", "/*/", "`${", "`${`", "\\\"", "\"\\", "(/", "<a ",
           "<a b=", "<a>{", "</a", "=<a", "=<a>", "=<a <", "'\\",
                              "u8R\"", "$a",
           "<<", "<<A ", "<<A\n", "<script", "<script><", "<!-", "<a '", "f'{", "a" * 50, " " * 50 + "x", "x" + " " * 50 + "\n",
           ">" + " " * 50, "1" * 50,
           "1_", ".1", "#" * 50, "r" + "#" * 50, "url(", "x\\\n", "*", "=\nbegin", "!!", "++", "?", "[(", "}{", "\n\n", "\n#", "'a", "\"\n"]


def slow(language, pieces, prefix=""):
    """Pieces that, repeated, take longer than a rule needs that never looks at the rest of the file twice."""
    found = []
    for piece in pieces:
        text = prefix + piece * (30_000 // len(piece))
        before = time.process_time()
        tokens(text, language)
        if time.process_time() - before > 1:  # normal are 0.03 s
            found.append(piece)
    return found


@pytest.mark.parametrize("language", ["typescript", "python", "ruby", "sql", "html"])
def test_the_time_grows_with_the_length_only(language):
    assert slow(language, ["/[", "=/[", "/*/", "`${", "\\\"", "<a ", "</a", "=<a", "$a", "<<A ", "<script", "<!-", "'\'", "#{\"", "$x$",
                                     "=begin\n"]) == []


@pytest.mark.perf
@pytest.mark.parametrize("language", LANGUAGES)
def test_the_time_grows_with_the_length_only_for_every_rule(language):
    assert slow(language, HOSTILE) + slow(language, HOSTILE, "x = <a>") == []


@pytest.mark.perf
@pytest.mark.parametrize("language", ["javascript", "typescript", "python", "css", "go", "html"])
def test_a_minified_megabyte(language):
    line = "function a(b,c){return b>c?/x[/]/g.test(b)&&`${b}-${c}`:{d:\"it's\",e:[1.5,!0,b/c]}};" if language != "python" else \
        "a=lambda b,c:(b>c and f'{b}-{c}'or{'d':\"it's\",'e':[1.5,not 0,b/c]});"
    text = line * (1_000_000 // len(line))
    before = time.process_time()
    found = tokens(text, language)
    assert time.process_time() - before < 5
    assert "".join(token.text for token in found) == text
