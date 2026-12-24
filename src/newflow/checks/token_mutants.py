"""Breaks for the languages without a parser of ours, found among the tokens of the lexer.

The rules expect code as formatters write it and leave out what they are not sure about. What still does not parse is not counted later.
"""

import re
from collections.abc import Iterator

from newflow.checks.changes import brackets, without_declarations, word_set
from newflow.checks.lexer import Token, doubtful, tokens

Place = tuple[int, str, tuple[str, ...]]  # where in the text, what stands there, what may stand there instead
BREAKS = {
    "<": ("<=", ">="), "<=": ("<", ">"), ">": (">=", "<="), ">=": (">", "<"),
    "==": ("!=",), "!=": ("==",), "===": ("!==",), "!==": ("===",), "is": ("is not",), "is not": ("is",), "in": ("not in",),
    "not in": ("in",), "and": ("or",), "or": ("and",), "&&": ("||",), "||": ("&&",),
    "+": ("-",), "-": ("+",), "*": ("/",), "/": ("*",), "//": ("*",), "%": ("*",), "**": ("*",), "<<": (">>",), ">>": ("<<",), "&": ("|",),
    "|": ("&",), "^": ("&",), "+=": ("-=",), "-=": ("+=",), "*=": ("/=",), "/=": ("*=",), "//=": ("*=",), "%=": ("*=",), "**=": ("*=",),
    "<<=": (">>=",), ">>=": ("<<=",), "&=": ("|=",), "|=": ("&=",), "^=": ("&=",), "++": ("--",), "--": ("++",),
}
_LOG = re.compile(r"_*+(?:log(?:s|ger|ging)?|console|warnings|std(?:out|err))", re.IGNORECASE)  # what a message is given to
_PRINT = re.compile(r"_*+(?:e?print(?:ln|f)?|fprint(?:ln|f)?|pprint|print_exc|puts|s?echo|writeline|nslog|cast|TypeVar|ParamSpec|NewType)",
                    re.IGNORECASE)  # and four that only the type checker of Python reads
ERROR = re.compile(r"\w*(?:Error|Exception)f?")  # its texts are for people
QUIET = ("close", "flush", "sleep")  # without them everything still seems to work

_TYPED = ("ts", "tsx", "mts", "cts", "typescript", "vue", "svelte")
SCRIPTS = (*_TYPED, "js", "jsx", "mjs", "cjs", "javascript")
_CLEAR = (*SCRIPTS, "go", "java", "rs", "rb")  # the lexer knows their comments
LANGUAGES = frozenset(_CLEAR) | word_set("kt kts scala groovy cs php swift dart c h cc cpp cxx hh hpp hxx m mm")
_SINGLE = (*SCRIPTS, "rb", "php", "dart", "groovy")  # elsewhere 'a' is a character
_KEYWORDS = word_set("if else elif elsif unless while until for foreach do switch case match when with catch return throw yield await "
                     "async function fn func def new delete void typeof instanceof sizeof in of is as not and or import export from "
                     "require default extends super assert using lock synchronized guard")  # no value ends with one
_LOADS = ("import", "from", "require", "require_relative", "require_once", "include", "include_once")
_CONSTANTS = ("true", "false", "null", "undefined", "[]", "{}")
_NUMBER = re.compile(r"(\d[\d_]*+)(?![xXbBoO])(.*)")
_SCRIPT = re.compile(r"<script\b[^<>]*+>[\s\S]*?(?:</script|\Z)", re.IGNORECASE)


def is_log(names: list[str], alone: bool) -> bool:
    """Of `self.log.info(...)`, by its names. `alone`: it is a whole statement; as a value `log(a)` is a logarithm."""
    return bool(_PRINT.fullmatch(names[-1])) or any(_LOG.fullmatch(name) for name in (names if alone else names[:-1]))


def is_prose(text: str) -> bool:
    """A sentence for people, or a list of CSS classes: no good test compares the words. And what is that long is data."""
    return len(text) > 1000 or len(re.sub(r"\{[^{}]*+\}", "", text).split()) > 2  # without the code in it


def other_number(value: int) -> int:
    """Nobody has a test for 301 seconds instead of 300. But does anybody look at that number at all?"""
    return value + 1 if value < 10 else 0


def places(text: str, language: str) -> Iterator[Place]:
    if language in LANGUAGES:
        yield from _File(text, language).places()


class _File:
    def __init__(self, text: str, language: str) -> None:
        self.text = text
        self.language = language
        self.code = [token for token in tokens(text, language) if token.kind not in ("comment", "space", "newline")]
        ends = [0, *(token.start + len(token.text) for token in self.code)]
        self.breaks = {i for i, token in enumerate(self.code) if not i or "\n" in text[ends[i]:token.start]}  # tokens that begin a line
        self.pairs = brackets(self.code)
        self.first = {token.line: token.text for token in reversed(self.code)}  # of each line
        self.templates = self._templates()
        self.words: set[int] = set()  # texts that only people read
        self.skipped = self._comments() | self._types() | self._calls()

    def _templates(self) -> dict[int, int]:
        """First and last token of every `a ${b} c`."""
        found, around = {}, []
        for i, token in enumerate(self.code):
            if self.language in SCRIPTS and token.kind == "template" and token.text[0] != token.text[-1]:
                if token.text[0] == "`":
                    around.append(i)
                elif token.text[-1] == "`" and around:
                    found[around.pop()] = i
        return found

    # --- what is left alone

    def _comments(self) -> set[int]:
        """Where a comment may be: the lexer does not claim to know. And in a page everything but its scripts."""
        lines, inside = set(), False
        if self.language not in _CLEAR or doubtful(self.text, self.language):
            for number, line in enumerate(self.text.split("\n"), 1):
                if inside or re.search(r"//|/\*|\*/|#", line) or line.lstrip().startswith("*"):
                    lines.add(number)
                inside = line.rfind("/*") > line.rfind("*/") or (inside and "*/" not in line)
        skipped = {i for i, token in enumerate(self.code) if token.line in lines}
        if self.language in ("vue", "svelte"):
            scripts, last, end = set[int](), 1, 0
            for match in _SCRIPT.finditer(self.text):
                first = last + self.text.count("\n", end, match.start())
                last, end = first + match[0].count("\n"), match.end()
                scripts.update(range(first, last + 1))
            skipped |= {i for i, token in enumerate(self.code) if token.line not in scripts}
        return skipped

    def _types(self) -> set[int]:
        if self.language not in _TYPED:
            return set()
        code = [token._replace(text=";") if token.text == "@" else token for token in self.code]  # a decorator does not matter here
        return set(range(len(code))).difference(without_declarations(code, self.breaks))

    def _calls(self) -> set[int]:
        """Log and print calls, macros of Rust, the list of imports of Go. Fills `words` on the way."""
        skipped: set[int] = set()
        for i, token in enumerate(self.code[:-1]):
            macro = self.language == "rs" and self._op(i + 1, "!")
            end = self.pairs.get(i + 1 + macro)
            if token.kind != "name" or end is None or i in skipped or i in self.words:
                continue
            start, names = i, [token.text]
            while self._op(start - 1, ".", "?.", "::", "->") and self._kind(start - 2) == "name":
                start -= 2
                names.append(self.code[start].text)
            names.reverse()
            if macro or is_log(names, alone=self._is_statement(start, end + 1)) or (token.text == "import" and self.language == "go"):
                skipped.update(range(start, end + 1))
            elif ERROR.fullmatch(token.text) or names[0] == "errors":
                self.words.update(range(i, end + 1))
        return skipped

    # --- questions about tokens; one that does not exist has no kind

    def _kind(self, i: int) -> str:
        return self.code[i].kind if 0 <= i < len(self.code) else ""

    def _op(self, i: int, *texts: str) -> bool:
        return self._kind(i) == "op" and self.code[i].text in texts

    def _is_value(self, i: int) -> bool:
        """Does a value end here? Then an operator behind it stands between two of them."""
        kind = self._kind(i)
        if kind in ("string", "template"):
            return self.code[i].text[-1] in "\"'`"
        if kind == "name":
            return self.code[i].text not in _KEYWORDS
        return kind in ("number", "regex") or self._op(i, ")") or (self._op(i, "]") and not self._op(i - 1, "["))  # []T is a type

    def _spaces(self, i: int) -> tuple[bool, bool]:
        token = self.code[i]
        end = token.start + len(token.text)
        return self.text[token.start - 1:token.start].isspace(), self.text[end:end + 1].isspace()

    def _goes_on(self, i: int) -> bool:
        """Does the statement go on in the line that begins here?"""
        return (self._kind(i - 1) == "op" and not self._op(i - 1, ")", "]", "}", "++", "--", ";")) or (
            self._kind(i) == "op" and not self._op(i, ")", "]", "}", "++", "--", ";", "!", "@"))

    def _is_statement(self, start: int, end: int) -> bool:
        """Does code[start:end] begin a line and end a statement?"""
        begins = start in self.breaks and (self._kind(start - 1) != "op" or self._op(start - 1, ";", "{", "}", ")"))
        return begins and (self._op(end, ";", "}") or end == len(self.code) or (end in self.breaks and not self._goes_on(end)))

    # --- what is broken

    def places(self) -> Iterator[Place]:
        for i, token in enumerate(self.code):
            if i not in self.skipped:
                if token.kind == "op":
                    yield from self._operator(i, token)
                elif token.kind == "number" and not self._beside(i, "|", "."):
                    yield from self._number(token)
                elif token.kind in ("string", "template"):
                    yield from self._string(i, token)
                elif token.text in ("true", "false") and not self._op(i - 1, "."):
                    yield token.start, token.text, ("false" if token.text == "true" else "true",)
                elif token.kind == "name":
                    yield from self._statement(i, token)

    def _operator(self, i: int, token: Token) -> Iterator[Place]:
        before, after = self._spaces(i)
        old, first = token.text, self.first[token.line]
        value = self._is_value(i - 1)
        if old in ("++", "--"):
            breaks = first != "for"  # a loop that does not end costs the whole time limit
        elif old == "!":
            breaks = not value and not self._op(i - 1, "!")
        elif old == "-" and not value:
            breaks = not after and self.language != "rs"
        elif old in ("<", ">"):  # else brackets around types, and tags
            breaks = value and before and after and first != "class"
        elif old in ("|", "&", "^", "<<", ">>", "<<=", ">>=", "&=", "|=", "^=", "//", "**"):  # types, references, output of C++
            breaks = False
        else:
            is_text = {self._kind(i - 1), self._kind(i + 1)} & {"string", "template"} and old in ("+", "+=")
            breaks = value and before == after and not is_text
        if breaks and (news := BREAKS.get(old, ("",) if old == "!" else ())):
            yield token.start, old, news

    def _beside(self, i: int, *texts: str) -> bool:
        return self._op(i - 1, *texts) or self._op(i + 1, *texts)

    def _number(self, token: Token) -> Iterator[Place]:
        match = _NUMBER.fullmatch(token.text)
        if match and len(token.text) < 20:
            yield token.start, token.text, (f"{other_number(int(match[1].replace('_', '')))}{match[2]}",)

    def _string(self, i: int, token: Token) -> Iterator[Place]:
        old, quote = token.text, token.text[0]
        end = self.templates.get(i, i)
        old = self._between(i, end + 1)
        quotes = '"' + "'" * (self.language in _SINGLE) + "`" * (self.language in SCRIPTS or self.language == "go")
        if len(old) < 2 or quote not in quotes or old[-1] != quote or is_prose(old) or i in self.words or self._is_known_by_name(i, end):
            return
        yield token.start, old, (quote * 2 if len(old) > 2 else f"{quote}mutant{quote}",)

    def _is_known_by_name(self, i: int, end: int) -> bool:
        """Names of modules, literal types, attributes of tags, "use strict", templates with a tag, pieces of a text in three quotes."""
        before = self.code[i - 1] if i else Token("", "", 0, 0)
        glued = i > 0 and before.start + len(before.text) == self.code[i].start
        call = self._op(i - 1, "(") and self._kind(i - 2) == "name" and self.code[i - 2].text in _LOADS
        return (call or before.text in _LOADS or bool(_PRINT.fullmatch(before.text)) or self._op(i - 1, "|") or self._op(end + 1, "|")
                or (glued and (before.text == "=" or before.kind in ("name", "string")))
                or (end + 1 < len(self.code) and self.code[end + 1].kind == "string" and not self._spaces(end)[1])
                or bool(re.fullmatch(r"[\"']use \w+[\"']", self.code[i].text)))

    def _statement(self, i: int, token: Token) -> Iterator[Place]:
        """A returned value, and a call whose value nobody takes."""
        if token.text == "return" and self.language in SCRIPTS and not self._op(i - 1, "."):
            end = i + 1
            while end < len(self.code) and not self._op(end, ";", ")", "]", "}") and self.code[end].text != "return" and (
                    end not in self.breaks or self._goes_on(end)):
                end = self.pairs.get(end, end) + 1
            old = self._between(i + 1, end)
            constant = end == i + 2 and self._kind(i + 1) in ("number", "string")
            if old and not constant and old not in _CONSTANTS:
                yield self.code[i + 1].start, old, ("undefined",)
        elif i in self.breaks:
            end = i + (token.text == "await")
            name = ""
            while self._kind(end) == "name" and self.code[end].text not in _KEYWORDS:
                name = self.code[end].text
                end += 1
                while self._op(end, "(", "["):
                    end = self.pairs.get(end, len(self.code)) + 1
                if not self._op(end, ".", "?.", "::", "->"):
                    break
                end += 1
            if name and name not in QUIET and self._op(end - 1, ")") and self._is_statement(i, end) and (
                    self._op(end, ";") or self.language not in ("rs", "java", "cs", "php", "dart", "c", "h", "cc", "cpp")):
                yield token.start, self._between(i, end), ("void 0" if self.language in SCRIPTS else "",)

    def _between(self, start: int, end: int) -> str:
        """The text of code[start:end]."""
        if start >= end or end > len(self.code):
            return ""
        last = self.code[end - 1]
        return self.text[self.code[start].start:last.start + len(last.text)]
