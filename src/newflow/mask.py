"""Secrets become ***. Mask a text before cutting it: half a key is not recognised any more.

In doubt a value is hidden: a lesson with one word too few is better than a password under git. So a value behind a telling name
stays only when the whole of it is one of the forms in _FIXED or _CODE.
Every scan here must stay linear, the texts are logs of any length (see the hostile texts in the tests).
"""

import re

HIDDEN = "***"
COLOUR = re.compile(r"(?:\x1b\[|\x9b)[0-?]*+[ -/]*+[@-~]")  # and every other order to a terminal

_TOKEN = re.compile(r"""
    (?<![A-Za-z0-9]) (?:
        gh[pousr]_\w{20,} | github_pat_\w{20,}                          # GitHub
      | gl[a-z]{2,6}-[\w-]{20,}                                         # GitLab
      | (?:AKIA|ASIA|ABIA|ACCA)[A-Z0-9]{16} (?![A-Za-z0-9])             # AWS
      | sk-(?=[A-Za-z_-]{0,40}\d)[\w-]{20,}                             # OpenAI, Anthropic; CSS classes have no digit
      | [rs]k_(?:live|test)_\w{16,}                                     # Stripe
      | xox[a-z]-[\w-]{10,}                                             # Slack
      | AIza[\w-]{35}                                                   # Google
      | npm_[A-Za-z0-9]{36} | pypi-[\w-]{50,} | hf_[A-Za-z0-9]{30,}
    )
  | (?<!\d) \d{8,10}:[\w-]{35} (?![\w-])                                # Telegram bot
  | (?<![\w-]) eyJ[\w-]{8,}\.[\w-]{8,}(?:\.[\w-]*){0,3}                 # JWT
""", re.VERBOSE | re.ASCII)

_ADDRESS = re.compile(r"""
    (?P<head> :// (?P<host> (?= localhost: | [^\s:/@.\"'<>]*+\. ) )?+ [^\s:/@\"'<>]*+ :
      (?(host) (?! \d{1,5} (?: [/?\#] | ,[^\s\"'<>@/]*+/ ) ) ) )         # a port, or several hosts with their ports
    (?P<rest> [^\s\"'<>]+ )
""", re.VERBOSE)
_SCHEMES = r"(?:api-?key|aws4-hmac-sha256|digest|hawk|hmac(?:-?sha-?\d{1,3})?|negotiate|ntlm|oauth|sharedkey(?:lite)?|signature)"
_ANY_SCHEME = rf"(?:{_SCHEMES}|hmac[\w-]{{0,20}})"
_HEADER = re.compile(rf"""                                              # these take the rest of the line, or of the text in quotes
    (?P<head> (?P<open> ["'] )?+ (?:proxy-)?authorization (?: (?P<shut> (?P=open) ) | ["']? ) \]? (?:\*\*)?
      [ \t]* (?: => | := | [:=] | %3D ) (?:\*\*)? [ \t]* (?P<quote> ["'] )?+ {_ANY_SCHEME} [ \t]+ )
    (?P<value> (?(quote) (?: \\. | (?!(?P=quote))[^\\\r\n] )++
      | (?(shut) [^\r\n]++ | (?(open) (?: \\. | (?!(?P=open))[^\\\r\n] )++ | [^\r\n]++ ) ) ) )
""", re.VERBOSE | re.IGNORECASE)

_RUSSIAN = "|".join(spelling for word in ("пароль", "токен", "секрет")
                    for spelling in (word, r"\\{0,9}".join(rf"\\u{ord(letter):04x}" for letter in word)))      # as JSON writes them
_NAME = rf"""(?:
    pass(?:word|wd|phrase|code) | (?<=[_-])pass | (?-i:(?<=[a-z])Pass) | (?<!\w)pass(?=["']?[ \t]*[:=][ \t]*["'])
  | (?-i:pwd|Pwd|(?<=[_;])PWD|(?<=;\ )PWD)                              # PWD alone is the current folder
  | secret(?:[_-]?key(?:[_-]?base)?)? | (?<!expected\ )(?<!unrecognized\ )token | authorization
  | (?:api|access|account|auth|encryption|private|signing)[ _-]?key | {_RUSSIAN}
  ) (?: [_-]? (?: \d{{1,2}} | confirm(?:ation)? ) )?"""
_QUOTE = r"(?:\\*[\"'`])"
_HEAD = re.compile(rf"""(?P<name> {_NAME} ) (?:
    (?P<named> {_QUOTE} (?: \](?=[ \t]*[=!]) )? )? (?: \*\* )? [ \t]*   # password=  "password":  env['PASSWORD'] =>  **Password:**
    (?: => | := | [:=](?!=) | %3D | [=!]==?(?=[ \t]*["'`]|[^\s=]) ) (?: \*\*(?=[ \t]) )? (?! [ \t]*\*\*\*@ ) [ \t]*
    (?: (?:bearer|basic|token) [ \t]+ | {_SCHEMES} [ \t]+ (?=[*$%<{{]) )?       # in front of a real value: _SCHEME
  | (?P<value> {_QUOTE}? ,? \s{{0,40}} {_QUOTE}? value {_QUOTE}? [ \t]* [:=] [ \t]* )     # name: PASSWORD, value: ...
  | (?P<gap> [ \t]++(?!--?[a-z](?-i:[a-z-]*)(?:[\s=]|$)) | \\*["'],[ \t]*(?=\\*["']) )      # --password ...   '--password', '...'
)""", re.VERBOSE | re.IGNORECASE)
_FLAG = re.compile(r"(?<![\w-])--?[\w-]*$")
_ENV = re.compile(r"\b(?:ENV|setx|setenv) +[A-Z_]*$")
_ALONE = re.compile(r"[ \t]*(?:[-*][ \t]+|export[ \t]+)?(?:\*\*)?[\w.-]*", re.IGNORECASE)
_OPENING = re.compile(r"[\"'][\w.=:/-]*$")
_PACKAGE = re.compile(r"(?<![\w-])(?:jsonweb|tik)$", re.IGNORECASE)
_ELEMENT = re.compile(rf"(?P<head><[\w:.-]{{0,40}}{_NAME}>)(?P<value>[^<>\n]+)(?=</)", re.VERBOSE | re.IGNORECASE)

_QUOTED = re.compile(r"""
    [rbuf]{0,2} (?P<triple> \"{3} | '{3} ) (?P<long> (?: \\[\s\S] | (?!(?P=triple))[^\\] ){0,2000}+ ) (?P=triple)
  | [rbuf]{0,2} (?P<quote> \"{3} | '{3} | ["'] | `(?!\s) ) (?P<plain> (?: \\[\s\S] | (?!(?P=quote))[^\\\r\n] )* ) (?P<closed> (?P=quote) )?
  | (?P<escaped> \\+["'`] ) (?P<nested> (?: (?!(?<!\\)(?P=escaped))[^\r\n] )* ) (?P<shut> (?P=escaped) )?      # JSON inside JSON
""", re.VERBOSE | re.IGNORECASE)
_INSIDE = {quote: re.compile(rf"(?:\\.|[^\\{quote}\r\n]){{0,300}}(?={quote})") for quote in "\"'"}      # "--password=hunter two"
_CLOSERS = r",;&|)\]}>»"
_ITEM = rf"(?:{_QUOTE})?[\w$][\w .$-]{{0,40}}(?:{_QUOTE})?[ \t]*(?:=>|[:=])"     # the next setting: &state=  ;Timeout=  ,"user":
_OUTER = rf"(?: [.!?*]{{0,2}}(?:\s|\Z) | [{_CLOSERS}:] )"                      # stands behind the closing quote of a text around the value
_WORD = rf"""                                                           # one more piece of a value without quotes; none: the value is over
    [^\s\\"'`{_CLOSERS}<(\[{{]++
  | [{_CLOSERS}]++ (?! [.!?:]?(?:\s|\Z) | {_QUOTE}{_OUTER} )
  | [(\[{{] [^\r\n]*                                                    # an expression: nobody knows where it ends
  | < (?!/) (?: [^\s<>]*> )?
  | (?P<quote> ["'`] ) (?!{_OUTER}) (?: (?: \\. | (?!(?P=quote))[^\\\r\n] )* (?P=quote) )?
  | (?<=["'`]) (?P<next> ["'`] ) (?: (?!(?P=next))[^\r\n] )* (?P=next) (?=\s|\Z|["'`])         # 'it'"'"'s'
  | \\++ (?: ["'`](?!{_OUTER}) | (?!["'`]) )
"""
_PIECE = re.compile(rf"(?! [{_CLOSERS}]++ {_ITEM} ) (?: {_WORD} )", re.VERBOSE)
_SHELL_PIECE = re.compile(_WORD, re.VERBOSE)
_ANY = re.compile(rf"[{_CLOSERS}]++|\S")
_COLON = re.compile(r":(?:\s|\Z)")
_GROUPS = re.compile(r"\w{4}(?: \w{4}){2,9}(?!\w)")                     # how Google shows a password for an app: abcd efgh ijkl mnop
_LINE = re.compile(r"[^\r\n]*[^\s]")
_SCHEME = re.compile(rf"{_ANY_SCHEME}[ \t]+", re.IGNORECASE)            # X-Api-Key: ApiKey abc123
_LINE_END = re.compile(rf"[ \t]*[,;)\]}}]*(?:[ \t]*\r?$|[ \t]+(?:\#|//)|[ \t]*{_ITEM})", re.MULTILINE)
_WORD_END = re.compile(r"[,;)\]}]*(?:\s|\Z)")
_OPERATOR = re.compile(r"""                                             # more of the same: password: str | None = "..."   x || "..."
    (?: [ \t]*\|[ \t]*[\w.\[\]]{1,60} ){0,9} [ \t]*=(?![=>])[ \t]*
  | [ \t]* (?: \|\|? | \?\?? | \+ | : | or\b | if\b[^"'`\r\n]{1,80}?\belse\b ) [ \t]* (?=[rbuf]{0,2}["'`])
""", re.VERBOSE | re.IGNORECASE)

_WORDS = """
    none|null|nil|undefined|true|false|str|string|bytes|int|number|any|bool|boolean|object|optional|required|missing|invalid|expired|empty
    |secretstr
    |the|and|are|but|can|did|does|for|from|has|had|have|how|its|may|must|not|only|should|than|that|then|there|these|they|this|was|were|what
    |when|where|which|while|who|will|with|without|you|your|для|без|при|или|что|как|это|был|была|было|были|нет|если|когда|где|уже|только|его
"""
_VARIABLE = r"(?-i:[A-Z]+(?!\w)|[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)"          # $UMMER2024 is none
_FIXED = re.compile(rf"""
    (?: (?:bearer|basic|token|{_SCHEMES})\  )? (?:
        \*\*\*(?:\\[rn])* | \.{{3}}                                       # hidden already, left out
      | \$\{{\{{[^{{}}"'`\n]*\}}\}} | \$\{{(?:{_VARIABLE}|[a-z_.]+)\}}         # ${{{{ secrets.TOKEN }}}}, ${{TOKEN}}
      | \$(?:env:)?{_VARIABLE} | %{_VARIABLE}% | %\([a-z_]+\)s            # $TOKEN, $env:TOKEN, %TOKEN%, %(token)s
      | <(?:[^\W\d]|[ .-]){{1,60}}> | \{{\{{?\ ?[a-z_.]+(?:![rsa])?\ ?\}}\}}? )    # <your token>, {{token}}, {{{{ token }}}}
  | (?:{_WORDS})(?!\w)
""", re.VERBOSE | re.IGNORECASE)
_STRING = rf"""["'](?:\*+|(?-i:[A-Z_]{{1,12}})|[\w.-]{{0,40}}{_NAME})?["']"""     # the name of a setting; any other text may be the secret
_ARGUMENT = rf"(?:\w+\ ?=\ ?)?(?:[a-z_][\w.]*|\d{{1,3}}|{_STRING})"
_ARGUMENTS = rf"(?:{_ARGUMENT}(?:,\ ?{_ARGUMENT})*)?"
_CODE = re.compile(rf"""
    (?: (?:await|new)\  )? [a-z_$][\w$]*(?:\.[\w$]+)*                    # get_token(), os.environ["X"], data.json()["token"]
    (?: (?: \({_ARGUMENTS}\) | \[(?:{_ARGUMENTS}|["'][a-z_-]{{1,40}}["'])\] ) (?:\.\w+)* )+
  | (?: (?:self|this)\. | [a-z_][\w.]*\.(?=(?-i:[A-Z_]+)(?!\w)) ) [a-z_]*{_NAME}(?!\w)          # self.token, settings.API_KEY
""", re.VERBOSE | re.IGNORECASE)
_SEVERAL = re.compile(r"\w,[ \t]*\w*$")                                  # user, password = "me", "..."
_COMMA = re.compile(r"[ \t]*,[ \t]*(?=[rbuf]{0,2}[\"'])", re.IGNORECASE)
_VERSION = re.compile(r"[~^]?\d+(?:\.\d+){1,3}(?![\w.])")
_FINDING = re.compile(r"[./\\][^\s:]*:(?=[a-z0-9]+-)[a-z0-9-]+:$")         # src/app.py:private-key:378, as .gitleaksignore needs it
_LINE_NUMBER = re.compile(r"\d{1,6}(?![\w-])")

_KEY_MARK = re.compile(r"-----(BEGIN|END) [A-Z0-9 ]{0,30}PRIVATE KEY(?: BLOCK)?-----")
_KEY_GAP = r"(?:[\s>|]|\\[rnt]|E[ ]{2,8})*"                             # line ends, also written as \n; marks of a quotation and of pytest
_KEY_HEADER = r"(?:\r?\n|\\r\\n|\\n)[ \t>|]*(?:E[ ]{2,8})?[A-Za-z][A-Za-z-]{1,30}:[^\r\n\\]{0,200}"
_CUT_KEY = re.compile(rf"(?:{_KEY_HEADER}){{0,10}}(?:{_KEY_GAP}[A-Za-z0-9+/=]{{16,}})+")


# In a sentence of a person or of an AI. A program does not talk like that, and code would lose too much
_HARMLESS = r"""(?:
    sha-?(?:1|2|3|224|256|384|512) | md5 | blake[23][bs]? | argon2(?:id?|d)? | pbkdf2 | rsa-?\d{4} | [ehr]s(?:256|384|512)
  | aes-?(?:128|192|256)(?:-?[cg][bc][cm])? | utf-?(?:8|16|32)(?:[bl]e)? | base(?:32|58|64)(?:url)?
  | oauth2? | http/?[123] | ipv[46] | python3? | v?\d+(?:\.\d+)+
  | \d{1,6}(?:[.,]\d+)?(?:ms|s|m|h|d|kb|mb|gb|px|x|th|мс|с|сек|мин|ч|дн|кб|мб|гб|й|я|е|го)                    # a time, a size
  | \d{4}-\d\d-\d\d(?:t[\d:.+z-]+)? | \d\d?[.:]\d\d(?:[.:]\d{2,4})?                                            # a day, an hour
  | e\d{3,6} | (?:err|ts|cs)-?\d{3,6} | cve-\d{4}-\d{4,7}                                                      # an error
  | [ldh]-\d{8}-\d{4}(?:-\d+)? | \#\d+ | test_[a-z]{3,}\w* | https?://\S+                                  # a note, a ticket, a test
  | (?:[\w.@-]+/)*[\w-]+(?:\.(?:test|spec|config))?\.(?:pyi?|[cm]?[jt]sx?|json|toml|ya?ml|md|txt|css|html?|sql|sh|ps1|go|rs|java|kt|cs
    |php|rb|ini|cfg|csv|log)(?::\d+)*                                                                       # a file
  )"""
_GAP = r"(?: [ \t]{1,9} | [ \t]{0,9}\r?\n[ \t>]{0,9} )"                   # a sentence may go on in the next line
_WORDS = rf"""[*_`"']{{0,3}} (?: {_GAP} (?: [^\s:=|] | :(?=\S) ){{1,40}} ){{0,6}}?"""
_PHRASES = [re.compile(rf"""  # for user2: X   of user2 is X   X does not fit. In this order, because X may stand behind another name
    (?P<head> (?<!\w) (?: парол(?:ь|я|ю|е|ем|и|ей|ям|ями|ях) | password s? | passphrase | passcode ) (?!\w) {between} [(\[]{{0,2}} )
    (?: (?P<quote> ["'`] ) (?! {_HARMLESS} (?P=quote) ) (?=[^\r\n"'`]{{0,98}}\d) [^\r\n"'`]{{5,99}} (?= (?P=quote) )
      | (?P<angle> « ) (?! {_HARMLESS} » ) (?=[^\r\n»]{{0,98}}\d) [^\r\n»]{{5,99}} (?= » )
      | (?! ["'`«]* {_HARMLESS} [.,;:)\]}}»"'`]* (?!\S) ) (?=\S{{0,60}}\d) \S{{5,}} (?<! [.,;:)\]}}»"'] ) )
""", re.VERBOSE | re.IGNORECASE) for between in (
    rf"""{_WORDS} [ \t]{{0,9}} [:=|] [*_]{{0,3}} (?: ["'`] [*_]{{0,3}} (?=\s) )? {_GAP}?""",
    rf"""{_WORDS} {_GAP} (?: [—–→-] | [=-]> | is | are | was | be | to | from | now | equals
        | это | был | была | будет | теперь | на | с ) {_GAP}""",
    r"[ \t]{1,9}")]


def prose(text: str) -> str:
    """For what people and AIs write down, and what goes into git with it: also the password is hunter2."""
    text = mask(text)
    for phrase in _PHRASES * 2:  # from X to Y
        text = phrase.sub(lambda found: f"{found['head']}{found['quote'] or found['angle'] or ''}{HIDDEN}", text)
    return text


def mask(text: str) -> str:
    if COLOUR.search(text):  # its last letter hides where a key begins; without it a word may stand there; and `grep` colours half a key
        text = _TOKEN.sub(HIDDEN, COLOUR.sub("\x1b", text)).replace("\x1b", "")
    text = _TOKEN.sub(HIDDEN, _without_private_keys(text))
    text = _HEADER.sub(_element, _ELEMENT.sub(_element, _ADDRESS.sub(_address, text)))
    return _without_named_secrets(text)


def end(text: str, limit: int) -> str:
    """The last characters of what a program said, for a message. What stands before them is looked at too: a key may begin there."""
    return mask(text[-limit - 20_000:].strip())[-limit:]


def _address(found: re.Match[str]) -> str:
    password, _, place = found["rest"].rpartition("@")  # the last one: it may be a part of the password too
    return f"{found['head']}{HIDDEN}@{place}" if password else found[0]


def _element(found: re.Match[str]) -> str:
    return found[0] if _FIXED.fullmatch(found["value"]) else found["head"] + HIDDEN


def _without_named_secrets(text: str) -> str:
    parts, done, at = [], 0, 0
    while head := _HEAD.search(text, at):
        at = head.end()
        place = _Place(text, head)
        more: re.Match[str] | None = head if place.has_value else None
        while more:
            start, end, at = place.secret(more.end())
            if end - start > 2:
                parts += [text[done:start], HIDDEN]
                done = end
            more = _OPERATOR.match(text, at) or (_COMMA.match(text, at) if place.several else None)
    return "".join([*parts, text[done:]])


class _Place:
    """What stands around a name: does a value follow, and where does it end?"""

    def __init__(self, text: str, head: re.Match[str]) -> None:
        start, at = head.span()
        line_start = text.rfind("\n", max(0, start - 80), start) + 1
        before = text[max(line_start, start - 80):start]
        word = before[before.rfind(" ") + 1:]
        name, gap = head["name"], head["gap"]
        flag = bool(_FLAG.search(word))
        plain = not (gap or head["named"] or head["value"])
        alone = plain and (line_start > 0 or start <= 80) and bool(_ALONE.fullmatch(before))
        phrase = name[:3].lower() in ("pas", "pwd", "sec", "пар", "сек")
        opening = _OPENING.search(word) if plain else None
        self.text = text
        self.name = re.split(r"\W", word)[-1] + name
        self.forms = (_FIXED, _CODE, *[_VERSION] * bool(_PACKAGE.search(word)), *[_LINE_NUMBER] * bool(_FINDING.search(word + head[0])))
        self.several = head[0].rstrip().endswith("=") and bool(_SEVERAL.search(before))
        self.inside = _INSIDE[opening[0][0]] if opening else None
        self.line = alone and phrase and text[at - 1] in " \t"      # `password: correct horse`; a token has no spaces
        self.word = alone and not self.line                         # `PASSWORD=a,b=c npm test`
        self.piece = _SHELL_PIECE if self.word or flag else _PIECE
        if not gap or flag:
            self.has_value = True
        elif "," in gap:
            self.has_value = name[:4].isupper()                     # setenv("TOKEN", "...")
        else:                                                       # Dockerfile: ENV TOKEN ..., SQL: PASSWORD '...'
            self.has_value = bool(_ENV.search(before)) or name[:4].lower() == "pass" and text[at:at + 1] in ("'", '"')

    def secret(self, at: int) -> tuple[int, int, int]:
        """Start and end of what has to be hidden (equal: nothing), and the end of the value."""
        text = self.text
        inside, self.inside = self.inside, None
        if inside and (found := inside.match(text, at)):
            if found.end() == at and _SHELL_PIECE.match(text, at + 1):  # 'password='"hunter2"
                return self.secret(at + 1)
            return self._unless_harmless(*found.span(), found.end())
        quoted = _QUOTED.match(text, at)
        closed = quoted and (quoted["triple"] or quoted["closed"] or quoted["shut"])
        if quoted and not (closed and _PIECE.match(text, quoted.end()) and not _COLON.match(text, quoted.end())):
            part = "long" if quoted["triple"] else "plain" if quoted["quote"] else "nested"
            return self._unless_harmless(*quoted.span(part), quoted.end())
        ends = [found.end() for form in self.forms if (found := form.match(text, at))]
        if text.startswith(self.name, at):  # connect(api_key=api_key)
            ends.append(at + len(self.name))
        for end in filter(self._is_over, ends):
            return end, end, end
        rest = quoted or (_LINE if self.line else _GROUPS).match(text, at) or _SCHEME.match(text, at)
        end = rest.end() if rest else at
        while piece := self.piece.match(text, end) or self.word and _ANY.match(text, end):
            end = piece.end()
        return at, end, end

    def _unless_harmless(self, start: int, end: int, after: int) -> tuple[int, int, int]:
        harmless = any(form.fullmatch(self.text, start, end) for form in self.forms if form is not _CODE)
        return end if harmless else start, end, after

    def _is_over(self, end: int) -> bool:
        """Nothing of the value is left behind the harmless form."""
        if self.line:
            return bool(_LINE_END.match(self.text, end) or _OPERATOR.match(self.text, end))
        return bool(_WORD_END.match(self.text, end)) if self.word else not self.piece.match(self.text, end)


def _without_private_keys(text: str) -> str:
    marks = list(_KEY_MARK.finditer(text))
    parts, at = [], 0
    for number, mark in enumerate(marks):
        if mark[1] == "END":
            continue
        end = mark.end()
        if number + 1 < len(marks) and marks[number + 1][1] == "END":
            end = marks[number + 1].end()
        elif cut := _CUT_KEY.match(text, end):  # the output was cut inside the key
            end = cut.end()
        if end > mark.end():
            parts += [text[at:mark.start()], HIDDEN]
            at = end
    return "".join([*parts, text[at:]])
