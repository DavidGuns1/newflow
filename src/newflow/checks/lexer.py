"""Source code as tokens, for questions that need no parser: what is a comment, what is a string, where does a call end.

A change inside a comment needs no tests, so a `comment` here is one for sure. A comment that a compiler, a test runner or an analyser
reads is a `string`, and a file with something that this lexer does not claim to understand (`doubt` below) has no comments at all.
Every regular expression consumes what it has looked at, or looks at most at one name ahead: the time grows with the length only.
"""

import io
import re
import tokenize
import warnings
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cache
from typing import NamedTuple

_BEFORE_VALUE = ("return", "typeof", "instanceof", "in", "of", "new", "delete", "void", "throw", "case", "do", "else", "await", "yield",
                 "default")  # words of JavaScript that a value follows: / begins a regular expression there
_Spans = Iterator[tuple[str, int]]  # kind and end of each token; it begins where the one before ended


class Token(NamedTuple):
    kind: str  # name number string template regex op comment space newline
    text: str
    start: int
    line: int  # counted by \n only, like git does


def tokens(text: str, language: str) -> list[Token]:
    """Never raises, and the texts joined are the input. What a broken file leaves open reaches to the end of its line or of the file.

    `language` is a name (python, typescript, rust) or a file extension (py, tsx, rs). An unknown one has no comments, so that nobody who
    compares two versions misses a change. A template with code in it is cut: "`a${", the tokens of the code, "}b`".
    """
    rules = _rules(language)
    if rules.name == "python":
        spans = _python(text)
    elif rules.name == "html":
        spans = _markup(text, language)
    else:
        spans = _scan(text, 0, len(text), rules)
    doubt = doubtful(text, language)
    found = []
    start, line = 0, 1
    for kind, end in spans:
        part = text[start:end]
        found.append(Token("string" if doubt and kind == "comment" else kind, part, start, line))
        start = end
        line += part.count("\n")
    return found


def doubtful(text: str, language: str) -> bool:
    """Is there something in it that this lexer does not claim to understand? Then even the ends of strings may be wrong."""
    doubt = _rules(language).doubt
    return doubt is not None and doubt.search(text) is not None


# --- what differs between languages ------------------------------------------------------------------------------------

_LINE = r"[^\n\r\u2028\u2029]*+"  # a lone \r ends a line for JavaScript, so nothing behind it may pass as a comment
_ALL = r"[\s\S]*+"
_BLOCK = r"/\*[\s\S]*?(?:\*/|\Z)"
_NESTED = r"/\*(?:[^*/]++|\*(?!/)|/(?!\*))*+/\*"
_C = f"//{_LINE}|{_BLOCK}"
_DOUBLE = r'"(?:[^"\\\n\r]++|\\(?:\r\n|[\s\S]))*+"?+'
_SINGLE = r"'(?:[^'\\\n\r]++|\\(?:\r\n|[\s\S]))*+'?+"
_LONG_SINGLE = r"'(?:[^'\\]++|\\[\s\S])*+'?+"
_CHAR = r"'(?:[^'\\\n]|\\[^\n][^'\n]{0,9}+)'"  # and not a lifetime of Rust
_TRIPLE = r'"""(?:[^"\\]++|\\[\s\S]|"(?!""))*+(?:""")?+'
_URL = r"\b(?i:url)\(\s*+[^\"'\s)](?:[^)\\]++|\\[\s\S])*+\)?+"
_NAME = r"[^\W\d]\w*+"
_NUMBER = r"0[xXbBoO][\da-fA-F_]++\w*+|(?:\d[\d_]*+(?:\.(?!\.|[^\W\d_]))?+|\.(?=\d))[\d_]*+(?:[eE][+-]?+\d[\d_]*+)?+\w*+"
_OPS = (r"\.\.\.|\.\.=|===|!==|<=>|\*\*=|<<=|>>=|&&=|\|\|=|\?\?=|->|=>|<-|::|:=|==|!=|<=|>=|=~|!~|&&|\|\||\?\?|\?\.|\+\+|--"
        r"|[-+*/%&|^]=|<<|>>|\*\*|\.\.|[\s\S]")
_JS_OPS = (r">>>=|\.\.\.|===|!==|\*\*=|<<=|>>=|>>>|&&=|\|\|=|\?\?=|=>|==|!=|<=|>=|&&|\|\||\?\?|\?\.(?!\d)|\+\+|--|[-+*/%&|^]=|<<|>>|\*\*"
           r"|[\s\S]")
_TAG = (r"[^\s\"'<>/{}]++(?:\s++|/|[^\s\"'<>=/{}]++|\{[^{}\"'`<>]*+\}"
        r"|=\s*+(?:\"[^\"]*+\"|'[^']*+'|(?=\{)|[^\s\"'<>=`{}]++))*+>")  # behind its <, when everybody sees the same end

# By names and extensions. `rest` begins inside a string with one of `quotes` and ends at its end or at a `hole` with code;
# `read`: comments that this language itself, or a tool for it alone, reads; `doubt`: see above
_LANGUAGES: dict[str, dict[str, str]] = {
    "javascript typescript js jsx mjs cjs ts tsx mts cts": {
        "comments": _C, "strings": rf"\A#!{_LINE}|{_DOUBLE}|{_SINGLE}", "name": r"\#?+(?:[^\W\d]|\$)[\w$]*+", "ops": _JS_OPS,
        "quotes": "`", "rest": r"(?:[^`\\$]++|\\[\s\S]|\$(?!\{))*+(?:(?P<hole>\$\{)|`)?+",
        "doubt": r"<!--|(?:^|[\r\u2028\u2029]|\*/)[^\S\n\r\u2028\u2029]*+-->"},  # comments in scripts, but not in modules
    "go": {"comments": _C, "strings": rf"`[^`]*+`?+|{_DOUBLE}|{_CHAR}",
           "read": r"^//(?:go:|export |line |extern |\s*+\+build|\s*+(?:Unordered )?+output:|\s*+Code generated)|^/\*line ",
           "doubt": "\"C\"|`C`"},  # the comment before this import is C code
    "java": {"comments": _C, "strings": f"{_TRIPLE}|{_DOUBLE}|{_CHAR}", "doubt": r"\\u++00[0-7]"},  # \u000a ends a comment
    "rust rs": {"comments": _C, "strings": rf'[bc]?+r(?P<mark>#*+)"[\s\S]*?(?:"(?P=mark)|\Z)|"(?:[^"\\]++|\\[\s\S])*+"?+|{_CHAR}',
                "read": r"^(?://[/!]|/\*[*!])", "doubt": _NESTED},  # documentation is read: its examples are tests
    "css": {"comments": _BLOCK, "strings": f"{_URL}|{_DOUBLE}|{_SINGLE}"},
    "scss less": {"comments": _C, "strings": _URL, "quotes": "\"'", "read": r"#\{",
                  "rest": r"(?:[^{quote}\\#]++|\\[\s\S]|#(?!\{))*+(?:(?P<hole>#\{)|{quote})?+"},
    "sql": {"comments": rf"--(?=[\s\x00-\x1f]|\Z){_LINE}|{_BLOCK}",
            "strings": r"""'[^']*+'?+|"[^"]*+"?+|`[^`]*+`?+|\$(?P<mark>\w*+)\$[\s\S]*?(?:\$(?P=mark)\$|\Z)""",
            "read": r"^/\*(?:M?!|\+)"  # run by MySQL; hints; marks of migration tools
                    r"|^--\s*+(?:[+@>!:]|[\w-]++\s*+:|(?:liquibase|changeset|rollback|precondition|disable|prisma|no[ -]?transaction))",
            "doubt": rf"\\['\"]|#|(?<!-)--(?!-*+[^\S\n]*+$)(?![\s\x00-\x1f])|{_NESTED}"},  # databases disagree about all of these
    "ruby rb": {"comments": rf"(?<![^\s;])#{_LINE}|^=begin(?=\s|\Z)[\s\S]*?(?:^=end(?=\s|\Z){_LINE}|\Z)",
                "strings": rf"^__END__$[\s\S]*+|\$[^\w\s]|#{_LINE}|{_LONG_SINGLE}", "quotes": '"`', "name": rf"{_NAME}(?:[?!](?!=))?+",
                "rest": r"(?:[^{quote}\\#]++|\\[\s\S]|#(?!\{))*+(?:(?P<hole>#\{)|{quote})?+",
                "ops": rf"<<[~-]?+(?:(?P<mark>[\"'`])[^\"'`\n]++(?P=mark)|[^\W\d]\w*+)|{_OPS}",
                "before": "return break next in do else if unless while until and or not when then elsif begin ensure rescue case module "
                          "class for",
                "doubt": r"(?<!\w)\?[\"'`#/%\\]|(?:\bdef|[:.])\s*+`"},  # ?" is a character, def ` a method
    "shell sh bash zsh": {
        "comments": rf"(?<![^ \t\n;])(?<!\\[\s\S])#{_LINE}",  # at the start of a word only: not in $#, a#b, `\ #`
        "strings": rf"'[^']*+'?+|\$'(?:[^'\\]++|\\[\s\S])*+'?+|\\[\s\S]|\$\{{(?:[^{{}}\"'`\\$]*+\}}|{_ALL})",
        "quotes": '"', "rest": r"(?:[^\"\\$`]++|\\[\s\S]|\$(?![({])|\$\{[^{}\"'`\\$]*+\}|`[^`\"'\\#$]*+`)*+(?:(?P<hole>\$\()|\"|[\s\S]*+)",
        "ops": rf"<<<|<<-?+[ \t]*+(?:[^\s;&|<>()'\"\\]++|\\[^\n]|'[^'\n]*+'|\"[^\"\n]*+\")++|{_OPS}",
        "read": r"^#[^\s#]",  # #SBATCH, #compdef
        "doubt": r"[^\S \t\n]#|[()&|<>]#|\A(?=[\s\S]*?(?<!<)<<(?!<))(?=[\s\S]*?(?:\(\(|\$\[|\blet\b))"},  # 1<<2 is no here-document
    "python py pyw pyi": {
        "strings": rf"(?:\b[rbuftRBUFT]{{1,3}}+)?+(?:{_TRIPLE}|'''(?:[^'\\]++|\\[\s\S]|'(?!''))*+(?:''')?+|{_DOUBLE}|{_SINGLE})"},
    "html htm vue svelte xml svg": {"doubt": rf"</(?![a-zA-Z])|<(?=[a-zA-Z])(?!{_TAG})|[^\s>]\s*+<!--"},  # the last: it may be `a <!--b`
}
_READ_BY_TOOLS = re.compile(
    r"^#!|^///\s*+<|[\w@/-][:=]\s*+(?:ignore|skip|disable|enable|allow|off|on|no)\b"
    r"|\b(?:ignore|disable|suppress)[-_ ]?+(?:next|line|file|all)"
    r"|\bno(?:qa|sec|semgrep|sonar|lint\w*+|cov|inspection)\b|lint\b|\bjshint|\bbiome|\bistanbul|\b[cv]8 ignore|\bcodeql|\blgtm|\bskipcq"
    r"|\bpyre-|\bcoverage(?::| disable| enable| ignore)|\bwebpack|\bturbopack|\bsemgrep|\bgitleaks|\bsnyk|\bshellcheck|\bpyright|\bmypy"
    r"|\bruff|\bflake8|\bbandit|\bcython|\bdistutils|\brubocop|\bcheckstyle|(?:svelte|vue)-|sourceMappingURL|sourceURL|autoprefixer|purgecss"
    r"|noflip|\brtl:|\bfrozen_string_literal|\bwarn_indent|\bshareable_constant|\b(?:type|typed|pragma|(?:en)?coding)\s*+[:=]"
    r"|@(?:ts-|jsx|(?:no)?flow|vite|jest|cc_on|refresh|vue)|[@#]__[a-z_]+__",
    re.IGNORECASE)


@dataclass(frozen=True)
class _Rules:
    name: str
    pattern: re.Pattern[str]  # one token; the name of the group is its kind
    rest: dict[str, re.Pattern[str]]  # by quote
    read: re.Pattern[str] | None
    doubt: re.Pattern[str] | None
    before_value: tuple[str, ...]


@cache
def _rules(language: str) -> _Rules:
    names = next((names for names in _LANGUAGES if language in names.split()), "")
    about = _LANGUAGES.get(names, {"strings": f"{_DOUBLE}|{_SINGLE}"})
    quotes = about.get("quotes", "")
    parts = {"comment": about.get("comments"), "string": about.get("strings"), "template": quotes and f"[{quotes}]",
             "newline": r"\r\n|[\n\r\u2028\u2029]", "space": r"[^\S\n\r\u2028\u2029]++|\ufeff", "number": _NUMBER,
             "name": about.get("name", _NAME), "op": about.get("ops", _OPS)}
    return _Rules(names.split(" ")[0], re.compile("|".join(f"(?P<{kind}>{part})" for kind, part in parts.items() if part), re.MULTILINE),
                  {quote: re.compile(about["rest"].replace("{quote}", quote)) for quote in quotes},
                  re.compile(about["read"], re.IGNORECASE) if "read" in about else None,
                  re.compile(about["doubt"], re.MULTILINE) if "doubt" in about else None,
                  tuple(about.get("before", "").split()) or _BEFORE_VALUE)


# --- the scanner -------------------------------------------------------------------------------------------------------

_REGEX = re.compile(r"/(?:[^\\/\[\n\r\u2028\u2029]++|\\[^\n\r\u2028\u2029]"
                    r"|\[(?:[^\\\]\n\r\u2028\u2029]++|\\[^\n\r\u2028\u2029])*+\]?+)*+/?+[\w$]*+")
_RUBY_REGEX = re.compile(r"/(?:[^\\/#]++|\\[\s\S]|#\{[^{}\n]*+\}|#)*+/?+\w*+")
_RUBY_LITERAL = re.compile(r"/(?!=|\s)|%(?!=)[qQwWiIrxs]?+([!-/:-@\[-`{-~])")
_PLAIN_LIST = re.compile(r"%[a-zA-Z]?+[(\[{][\w ,.:;+*()\[\]{}|!&^-]*+")  # the same strings and comments follow, literal or not
_CLOSER = {"(": ")", "[": "]", "{": "}", "<": ">"}
_OPENER = {")": "(", "]": "[", "}": "{"}


def _scan(text: str, pos: int, end: int, rules: _Rules) -> _Spans:
    # What surrounds this place: brackets, quotes of strings with a hole, parts of an element (see _element).
    # "(if": a statement follows its end; "{=": it is a value, not a block
    around: list[str] = []
    waiting: list[str] = []  # here-documents that begin after this line
    jsx = rules.name == "javascript"
    closed = set(_CLOSING_TAG.findall(text, pos, end)) if jsx else set()
    value = False  # the last token ended a value: now / divides and < compares
    broken = False  # a line break came after it
    ticked = False  # between the backticks of a shell, where a comment ends at the second one
    last = ""
    while pos < end:
        inside = around[-1] if around else ""
        if inside in _ELEMENT and (found := _element(text, pos, end, around)):
            kind, stop = found
            value, last = text[stop - 1] == ">", text[pos:stop]
            yield kind, stop
            pos = stop
            continue
        match = rules.pattern.match(text, pos, end)
        assert match and match.lastgroup
        kind, stop, part = match.lastgroup, match.end(), match.group()
        if kind == "comment":
            if ticked and "`" in part:
                stop = text.index("`", pos)
            broken = broken or "\n" in part
            yield "string" if _READ_BY_TOOLS.search(part) or (rules.read and rules.read.search(part)) else kind, stop
            pos = stop
            continue
        if kind in ("space", "newline"):
            yield kind, stop
            pos = stop
            if kind == "newline":
                broken = True
                for mark in waiting:
                    stop = _end_of_document(text, pos, end, mark, "\t" if rules.name == "shell" else "\t ")
                    if stop > pos:
                        yield "string", stop
                    pos = stop
                waiting.clear()
            continue
        quote = part if kind == "template" else ""
        glued = pos > 0 and not text[pos - 1].isspace()
        if kind == "name":
            value = part not in rules.before_value or last in (".", "?.")
            if part == "case" and rules.name == "shell" and '"' in around:  # its patterns close brackets that nobody opened
                kind, stop = "string", end
            elif last in (".", "?."):
                part = ""  # not the word that it looks like
        elif kind != "op":
            value = True
        elif part[0] == "/" and jsx and not value:
            slash = _REGEX.match(text, pos, end)
            assert slash
            kind, stop, value = "regex", slash.end(), True
        elif rules.name == "ruby" and part[0] in "/%" and (literal := _ruby_literal(text, pos, end, value, glued)):
            (kind, stop), value = literal, True
        elif part in ("(", "[", "{"):
            if part == "(" and last in ("if", "while", "for", "with"):
                part = "(if"
            elif part == "{" and not value and last not in ("", ";", "{", "}", ")", "=>", "else", "do"):
                part = "{="
            around.append(part)
            value = False
        elif part in _OPENER:
            value = True
            if inside in rules.rest and part == (")" if rules.name == "shell" else "}"):
                quote = around.pop()
            elif inside[:1] == _OPENER[part]:
                value = around.pop() not in ("{", "(if")
        elif part not in ("++", "--") and not (part == "!" and value and not broken):  # these keep what was before them
            if part == "<" and not value and jsx and _is_element(text, pos, end, closed):
                around.append("tag")
            elif part == "`":
                ticked = not ticked
            elif part.startswith("<<") and part not in ("<<", "<<=", "<<<"):
                if rules.name == "ruby" and (last == "class" or (value and glued)):
                    part, stop = "<<", pos + 2
                else:
                    waiting.append(part)
            value = False
        if quote:
            string = rules.rest[quote].match(text, stop, end)
            assert string
            stop = string.end()
            kind = "template" if string.lastgroup or kind == "op" or quote == "`" else "string"
            value = not string.lastgroup
            if string.lastgroup:
                around.append(quote)
        yield kind, stop
        pos, last, broken = stop, part, False


def _end_of_document(text: str, pos: int, end: int, mark: str, indent: str) -> int:
    """Behind the line that repeats the word of <<WORD, <<-WORD, <<'A WORD'."""
    word = re.sub(r"^<<[~-]?[ \t]*|[\"'`\\]", "", mark)
    while pos < end:
        start, pos = pos, text.find("\n", pos, end) + 1 or end
        line = text[start:pos].rstrip("\r\n")
        if word == (line.lstrip(indent) if mark[2] in "~-" else line):
            break
    return pos


def _ruby_literal(text: str, pos: int, end: int, value: bool, glued: bool) -> tuple[str, int] | None:
    """/a/ and %w[a b]. After a value and a space it may also be a division: when that matters, all the rest is a string."""
    match = _RUBY_LITERAL.match(text, pos, end)
    if value and (glued or not match):
        return None
    if text[pos] == "/" and not value:
        regex = _RUBY_REGEX.match(text, pos, end)
        assert regex
        return "regex", regex.end()
    if text[pos] == "/" or not match:
        return "string", end
    opener, closer = match[1], _CLOSER.get(match[1], match[1])
    depth = 1
    for mark in re.compile(rf"\\[\s\S]|{re.escape(closer)}|{re.escape(opener)}").finditer(text, match.end(), end):
        if mark.group() in (opener, closer):
            depth += 1 if mark.group() != closer else -1
            if not depth:
                return "string", end if value and not _PLAIN_LIST.fullmatch(text, pos, mark.end()) else mark.end()
    return "string", end


# --- elements: <a b="c">text {code}</a> --------------------------------------------------------------------------------

_ELEMENT = ("tag", "text", "end", "types")  # <a ...>, between the tags, </a>, <a<...>
_CLOSING_TAG = re.compile(r"</\s*+([\w$.:-]*+)")
_OPENING_TAG = re.compile(r"<((?!const\s|\w+\s+extends\s)[^\W\d][\w$.:-]*+|(?=>))\s*+(/>|[\w${])?+")
_ATTRIBUTE = re.compile(r"""\"[^"]*+"?+|'[^']*+'?+""")  # without escapes
# Spaces beside a line break mean nothing in the text of an element, all others do
_ELEMENT_TEXT = re.compile(r"(?P<newline>\r\n|[\n\r])|(?P<space>(?<=[\n\r])[^\S\n\r]++|[^\S\n\r]++(?=[\n\r]))"
                           r"|(?P<string>(?:[^\s{<]++|[^\S\n\r]++(?![\n\r]))++)")


def _is_element(text: str, pos: int, end: int, closed: set[str]) -> bool:
    """Or `<T>(x: T) => x`, or `<T>x`. An element without attributes has an end tag somewhere."""
    match = _OPENING_TAG.match(text, pos, end)
    return bool(match and (match[2] or match[1] in closed))


def _element(text: str, pos: int, end: int, around: list[str]) -> tuple[str, int] | None:
    """The next token of an element; None when it looks like it would anywhere else."""
    inside, char = around[-1], text[pos]
    if inside == "text" and char not in "{<":
        match = _ELEMENT_TEXT.match(text, pos, end)
        assert match and match.lastgroup
        return match.lastgroup, match.end()
    if inside == "text" and text.startswith("</", pos, end):
        around[-1] = "end"
        return "op", pos + 2
    if inside == "text":
        around.append("tag" if char == "<" else "{=")
    elif char in "\"'":
        string = _ATTRIBUTE.match(text, pos, end)
        assert string
        return "string", string.end()
    elif text.startswith("/>", pos, end):
        around.pop()
        return "op", pos + 2
    elif char == ">" and inside == "tag":
        around[-1] = "text"
    elif char == ">":
        around.pop()
    elif char == "<":
        around.append("types")
    else:
        return None
    return "op", pos + 1


# --- Python ------------------------------------------------------------------------------------------------------------

_FROM_PYTHON = {"COMMENT": "comment", "NAME": "name", "NUMBER": "number", "STRING": "string", "OP": "op"}


def _python(text: str) -> _Spans:
    """By Python itself. Where it gives up the file is broken, and nothing is a comment any more."""
    first = int(text.startswith("\ufeff"))
    starts = [first]
    lines = io.StringIO(text[first:]).readlines()
    for line in lines:
        starts.append(starts[-1] + len(line))
    if max(map(len, lines), default=0) > 10_000:  # there `tokenize` of Python 3.12 needs the square of the time
        lines = []
    spans: list[tuple[str, int, int]] = []
    formatted: list[int] = []  # where the f-strings around this place begin; before Python 3.12 one is a plain STRING
    in_script = False  # between `# /// script` and `# ///`: what the program needs
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            for found in tokenize.generate_tokens(iter(lines).__next__):
                name = tokenize.tok_name[found.type]
                if name == "ERRORTOKEN":
                    break
                start, end = (starts[row - 1] + column if row <= len(starts) else len(text) for row, column in (found.start, found.end))
                kind = _FROM_PYTHON.get(name, "")
                if name in ("FSTRING_START", "TSTRING_START"):
                    formatted.append(start)
                elif name in ("FSTRING_END", "TSTRING_END"):
                    start = formatted.pop()
                    kind = "template"
                elif kind == "comment":
                    edge = found.string.startswith("# ///")
                    kind = "string" if edge or in_script or _READ_BY_TOOLS.search(found.string) else "comment"
                    in_script = in_script != edge
                elif kind == "string" and re.match("[a-zA-Z]*[fFtT]", found.string):
                    kind = "template"
                if kind and not formatted:
                    spans.append((kind, start, end))
    except (tokenize.TokenError, SyntaxError, ValueError, SystemError):  # the last one comes from the tokenizer itself
        pass
    done = 0
    for kind, start, end in spans:
        if start > done:
            yield from _scan(text, done, start, _rules("python"))
        yield kind, end
        done = end
    yield from _scan(text, done, len(text), _rules("python"))


# --- HTML and its relatives --------------------------------------------------------------------------------------------

_BETWEEN_TAGS = re.compile(r"(?P<newline>\r\n|[\n\r])|(?P<space>[^\S\n\r]++)|(?P<comment><!--(?:-?>|[\s\S]*?(?:--!?>|\Z)))"
                           r"|(?P<name></?+[^\W\d_][\w:.-]*+)|(?P<op><(?![!?]))"
                           r"|(?P<string><!\[CDATA\[[\s\S]*?(?:\]\]>|\Z)|<\?[\s\S]*?(?:\?>|\Z)|<![^>]*+>?+|[^<\s]++)")
_IN_TAG = re.compile(r"(?P<newline>\r\n|[\n\r])|(?P<space>[^\S\n\r]++)|(?P<string>\"[^\"]*+\"?+|'[^']*+'?+|\{[^{}\"'`<>]*+\}"
                     r"|(?<==)[^\s\"'>{][^\s>]*+)|(?P<name>[^\s\"'<>=/{]++)|(?P<op>[\s\S])")
_READ_BY_PAGES = re.compile(r"^<!--(?:\[|#|esi|<!|\s*+/?ko\b)|\{[{%#]|<[%?]|[$#]\{", re.IGNORECASE)  # IE, servers, templates of pages
_ABOUT_CONTENT = re.compile(r"""(?<![\w-])(?:type|lang)\s*+=\s*+["']?+([\w/+.-]*+)""", re.IGNORECASE)
_RAW = ("<script", "<style", "<textarea", "<title", "<xmp", "<iframe", "<noembed", "<noframes", "<noscript", "<plaintext")
_SCRIPTS = ("module", "text/javascript", "application/javascript", "text/babel", "js", "jsx", "ts", "tsx")
_STYLES = {"": "css", "text/css": "css", "css": "css", "postcss": "css", "scss": "scss", "less": "scss"}


def _markup(text: str, language: str) -> _Spans:
    pos, end = 0, len(text)
    tag, begin = "", 0
    while pos < end:
        match = (_IN_TAG if tag else _BETWEEN_TAGS).match(text, pos, end)
        assert match and match.lastgroup
        kind, pos, part = match.lastgroup, match.end(), match.group()
        read = kind == "comment" and (_READ_BY_TOOLS.search(part) or _READ_BY_PAGES.search(part))
        yield "string" if read else kind, pos
        if not tag and kind == "name":
            tag, begin = part.lower(), match.start()
        elif tag and part == ">":
            content = _content(tag, _ABOUT_CONTENT.findall(text, begin, pos), language)
            tag, name = "", tag[1:]
            if content:
                close = re.compile(rf"</{name}(?=[\s/>]|\Z)", re.IGNORECASE).search(text, pos, end)
                stop = close.start() if close else end
                doubt = _rules("javascript").doubt
                if content == "javascript" and doubt and doubt.search(text, pos, stop):  # and </script> does not always end it
                    content, stop = "string", end
                if content == "string" and stop > pos:
                    yield "string", stop
                elif content != "string":
                    yield from _scan(text, pos, stop, _rules(content))
                pos = stop


def _content(tag: str, about: list[str], language: str) -> str:
    """What lies between this tag and its end tag: a language, "string", or "" for more tags."""
    if tag not in _RAW:
        return "string" if tag == "<template" and about else ""
    if language in ("xml", "svg"):
        return "string"
    if tag == "<script" and all(name.lower() in _SCRIPTS for name in about):
        return "javascript"
    return _STYLES.get("".join(about).lower(), "string") if tag == "<style" else "string"
