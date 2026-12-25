"""Secrets become ***, everything a lesson needs stays readable."""

import json
import random
import time

import pytest

from newflow.mask import end, mask, prose

# Put together from pieces: a whole key in this file would stop our own push check and the one of GitHub.
MIX = "aB3dE6gH9jK2mN5pQ8sT1vW4yZ7"
KEY_LINE = "MIIEowIBAAKCAQEA" + MIX + MIX[:21] + "\n"
PRIVATE_KEY = "-----BEGIN RSA " + "PRIVATE KEY-----\n" + KEY_LINE * 4 + "ab12==\n-----END RSA " + "PRIVATE KEY-----"
TELEGRAM = "1234567890" + ":AA" + MIX + "abc_-9"
GITHUB = "ghp_" + MIX + "012345678"
JWT = "eyJ" + "hbGciOiJIUzI1NiJ9" + ".eyJ" + "zdWIiOiIxMjM0NTY3ODkwIn0" + ".dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"
KEYS = {
    "GitHub": GITHUB,
    "GitHub, fine-grained": "github_pat_" + "11ABCDEFG0" + MIX + "_" + MIX + MIX,
    "GitLab": "glpat-" + MIX[:20],
    "AWS": "AKIA" + "IOSFODNN7Q3R5T9V",
    "OpenAI": "sk-" + "proj-" + MIX + "_" + MIX + "-" + MIX,
    "OpenAI, old": "sk-" + MIX + MIX[:21],
    "Anthropic": "sk-" + "ant-api03-" + MIX + "-" + MIX + "AA",
    "Stripe": "sk_" + "live_" + MIX,
    "Slack": "xoxb" + "-123456789012-" + MIX,
    "Google": "AIza" + "Sy" + MIX + "abcdef",
    "npm": "npm_" + MIX + "012345678",
    "PyPI": "pypi-" + "AgEIcHlwaS5vcmc" + MIX + "_" + MIX,
    "Hugging Face": "hf_" + MIX + "abcdefg",
    "Telegram bot": TELEGRAM,
    "JWT": JWT,
    "private key": PRIVATE_KEY,
}
PLACES = [("", ""), ("remote rejected ", " (expired)"), ("см. «", "», затем"), ("x=", "&y=1"), ("'", "',"), ("line\n", "\nline")]


@pytest.mark.parametrize("secret", KEYS.values(), ids=KEYS.keys())
def test_known_keys_are_hidden_wherever_they_stand(secret):
    for before, after in PLACES:
        assert mask(before + secret + after) == before + "***" + after


@pytest.mark.parametrize("colour", ["\x1b[32m", "\x1b[0;1;33m", "\x1b[?25l", "\x1b[38:5:9m", "\x9b31m", "\x1b[01;31m\x1b[K"])
def test_a_colour_does_not_hide_a_key(colour):
    assert mask(f"it is {colour}{GITHUB}\x1b[0m, password={colour}hunter2\x1b[0m") == "it is ***, password=***"
    assert mask(f"red{colour}{GITHUB}\x1b[0m") == "red***"
    assert mask(f"grep: {colour}ghp\x1b[m{GITHUB[3:]}") == "grep: ***"


@pytest.mark.parametrize("secret", [GITHUB, PRIVATE_KEY, "password=" + MIX], ids=["token", "private key", "named"])
def test_the_end_of_an_output_shows_no_half_of_a_key(secret):
    """Cut first, a key loses the beginning by which it is known."""
    said = "line\n" * 20_000 + f"{secret} is refused\n"
    for limit in range(12, 12 + len(secret)):
        assert MIX[-6:] not in end(said, limit)
    assert end(said, 14) == "*** is refused"
    assert end("  all is well \n", 300) == "all is well"


def test_a_bot_token_inside_a_web_address():
    assert mask(f"GET https://api.telegram.org/bot{TELEGRAM}/getMe 401") == "GET https://api.telegram.org/bot***/getMe 401"


@pytest.mark.parametrize(("text", "expected"), [
    ("password=hunter2", "password=***"),
    ("password=correcthorse", "password=***"),
    ("PASSWORD = 'my long, (strange) pass'", "PASSWORD = '***'"),
    ('{"password": "pa ss\'word", "user": "me"}', '{"password": "***", "user": "me"}'),
    ('{\\"password\\": \\"hunter2\\", \\"a\\": 1}', '{\\"password\\": \\"***\\", \\"a\\": 1}'),
    ("DB_PASSWORD=hunter2 npm test", "DB_PASSWORD=*** npm test"),
    ("db:\n  password: hunter2\n  port: 5432", "db:\n  password: ***\n  port: 5432"),
    ("  password: correcthorse\n", "  password: ***\n"),
    ("- API_KEY=" + MIX, "- API_KEY=***"),
    ("environment:\n  - DB_PASSWORD=a;b&c(d\n", "environment:\n  - DB_PASSWORD=***\n"),
    ("DB_PASSWORD=a;b&c(d", "DB_PASSWORD=***"),
    ("SSH_PASSPHRASE='abc'", "SSH_PASSPHRASE='***'"),
    ("apiKey: '" + MIX + "',", "apiKey: '***',"),
    ("X-Api-Key: " + MIX, "X-Api-Key: ***"),
    ("your API key: 8f7d6e5c4b (test)", "your API key: *** (test)"),
    ("aws_secret_access_key = " + "wJalrXUtnFEMI/K7MDENG+" + MIX, "aws_secret_access_key = ***"),  # in pieces, or gitleaks finds a key here
    ("export JWT_SECRET=abc123def", "export JWT_SECRET=***"),
    ("SECRET_KEY = 'django-insecure-x1'", "SECRET_KEY = '***'"),
    ("const token: string = \"abc123def\";", "const token: string = \"***\";"),
    ("password: str = 'hunter2'", "password: str = '***'"),
    ("Server=db;User=sa;Password=hunter2;Timeout=5", "Server=db;User=sa;Password=***;Timeout=5"),
    ("Server=db;Uid=sa;Pwd=hunter2;", "Server=db;Uid=sa;Pwd=***;"),
    ("GET /cb?access_token=abc123&state=9", "GET /cb?access_token=***&state=9"),
    ("//registry.npmjs.org/:_authToken=abc-123-def", "//registry.npmjs.org/:_authToken=***"),
    ("vercel deploy --token abc123def", "vercel deploy --token ***"),
    ("mysql --password=hunter2 -u root", "mysql --password=*** -u root"),
    ("Authorization: Bearer abc123.def-456_ghi", "Authorization: Bearer ***"),
    ("-H 'authorization: basic dXNlcjpwYXNzd29yZA=='", "-H 'authorization: basic ***'"),
    ("пароль: Qwerty123", "пароль: ***"),
    ("вот пароль=йцукен и логин", "вот пароль=*** и логин"),
    ("password=\"cut off in the middle", "password=\"***"),
])
def test_a_value_after_a_telling_name_is_hidden(text, expected):
    assert mask(text) == expected


@pytest.mark.parametrize(("text", "expected"), [
    ('mysql --password "hunter two" -u root', 'mysql --password "***" -u root'),
    ("psql --password hunter -h db", "psql --password *** -h db"),
    ("Connect-Db -Password hunter -Port 5", "Connect-Db -Password *** -Port 5"),
    ("curl --db-pass hunter", "curl --db-pass ***"),
    ("ENV DB_PASSWORD hunter", "ENV DB_PASSWORD ***"),
    ("Command '['mysql', '--password', 'hunter two']' returned 1", "Command '['mysql', '--password', '***']' returned 1"),
    ("user: me, password: hunter, host: x", "user: me, password: ***, host: x"),
    ("CREATE ROLE app LOGIN PASSWORD 'hunter'", "CREATE ROLE app LOGIN PASSWORD '***'"),
    ("Причина: неверный пароль: раскладка была русской", "Причина: неверный пароль: *** была русской"),  # one word too many
    ("config/app.yml:password:123456", "config/app.yml:password:***"),  # no rule of gitleaks: they have names of several words
    ("config/app.yml:api-key: 123456", "config/app.yml:api-key: ***"), ("a:db-password:123456", "a:db-password:***"),
    ("config/app.yml:api-key:123456-abc", "config/app.yml:api-key:***"),
    ("DB_PASSWORD=secret", "DB_PASSWORD=***"), ('password = "password"', 'password = "***"'),  # bad ones, and so in use everywhere
])
def test_neither_quotes_nor_digits_are_needed(text, expected):
    assert mask(text) == expected


@pytest.mark.parametrize(("text", "expected"), [
    ('password = "ab\\"cdefgh"', 'password = "***"'),
    ("connect(password='it\\'s me', user='x')", "connect(password='***', user='x')"),
    ('password="ends with a backslash\\\\", user="x"', 'password="***", user="x"'),
    ('{\\"password\\": \\"ab\\\\\\"cd\\", \\"a\\": 1}', '{\\"password\\": \\"***\\", \\"a\\": 1}'),
    ("password = \"\"\"hunter \"two\" three\"\"\"", "password = \"\"\"***\"\"\""),
    ("--password='ab'\"cd ef\"gh next", "--password=*** next"),
    ("--password 'it'\"'\"'; me' next", "--password *** next"),  # how Python quotes it's
    ("tool --password -n53lBq next", "tool --password *** next"),
    ("docker run -e \"DB_PASSWORD=hunter two\" -p 80:80", "docker run -e \"DB_PASSWORD=***\" -p 80:80"),
    ("['tool', '--token=hunter two', '-v']", "['tool', '--token=***', '-v']"),
    ("DB_PASSWORD=a&PO:iI+,x=1 npm test", "DB_PASSWORD=*** npm test"),
    ("tool --password=a,b=c next", "tool --password=*** next"),
    (json.dumps({"пароль": "hunter two", "a": 1}), json.dumps({"пароль": "***", "a": 1})),
    ("password: correct horse battery staple\r\nport: 1", "password: ***\r\nport: 1"),
    ("SMTP_PASSWORD=abcd efgh ijkl mnop", "SMTP_PASSWORD=***"),  # how Google shows a password for an app
    ("the TOTP secret: JBSW Y3DP EHPK 3PXP expired", "the TOTP secret: *** expired"),
    ("secret: keyboard cat", "secret: ***"),
    ("DB_PASSWORD=$X;Yj:z next", "DB_PASSWORD=*** next"),
    ("DB_PASSWORD=ab,cd;ef&gh|ij npm test", "DB_PASSWORD=*** npm test"),
    ("connect(password=ab)cd, x=1)", "connect(password=***, x=1)"),
    ("password=DOMAIN\\hunter next", "password=*** next"),
    ("password=ab<cd>ef next", "password=*** next"),
])
def test_the_whole_value_is_hidden(text, expected):
    assert mask(text) == expected


@pytest.mark.parametrize("value", [
    "12.05.1990", "2024.12!", "$ecret99", "$UMMER2024", "%UMMER24%", "<abc", "<hunter2>", "$DB_PASSWORD!x",
    "${DB_PASSWORD:-hunter2}", "${{ x }}y", "%abc", "%DB%x",
    "***x9", "None!x9", "nonesuch", "string1", "correct.horse.battery", "my.secret", "this.is.my.password", "get_token()x9", "get_token(",
    "Summer(2024)", "abc(def)!", "_4.()", "f()#hunter", "decrypt('hunter')", "x[hunter", "{hunter2", "(hunter2", ")hunter2",
    "#hunter2", "@hunter2", "&hunter2",
    "'", '"', "-hunter2", "\\hunter2", "|hunter2", ",hunter2", "*hunter2",
])
def test_a_value_that_only_begins_like_a_harmless_one_is_hidden(value):
    if len(value) > 1:
        assert mask(f"password={value}") == "password=***"
        assert mask(f"DB_PASSWORD={value} npm test").startswith("DB_PASSWORD=***")
        assert "hunter" not in mask(f"  password: {value}\n")
    assert mask(f'password="{value}abc"').startswith("password=")
    assert "abc" not in mask(f'password="{value}abc"')


@pytest.mark.parametrize("name", ["dbpassword", "token", "authtoken", "API_KEY", "mytiktoken"])
def test_a_date_is_a_version_only_behind_the_name_of_a_package(name):
    assert mask(f"{name}=12.05.1990") == f"{name}=***"
    assert mask(f'"{name}": "12.05.1990"') == f'"{name}": "***"'


@pytest.mark.parametrize(("text", "expected"), [
    ('password: str | None = "hunter two"', 'password: str | None = "***"'),
    ('def f(password: Optional[str] = "hunter two"):', 'def f(password: Optional[str] = "***"):'),
    ('String token = cond ? "hunter" : "hunter two";', 'String token = *** ? "***" : "***";'),
    ('secret = process.env.SECRET || "hunter two"', 'secret = process.env.SECRET || "***"'),
    ('password = "hunter" + "two"', 'password = "***" + "***"'),
    ('self.password = password = "hunter"', 'self.password = password = "***"'),
    ('password = os.environ.get("DB_PASSWORD", "hunter two")', "password = ***"),
    ('os.environ["DB_PASSWORD"] = "hunter two"', 'os.environ["DB_PASSWORD"] = "***"'),
    ('monkeypatch.setenv("DB_PASSWORD", "hunter two")', 'monkeypatch.setenv("DB_PASSWORD", "***")'),
    ('assert user.password == "hunter two"', 'assert user.password == "***"'),
    ('password = SecretStr("hunter two")', "password = ***"),
    ('user, password = "me", "hunter two"', 'user, password = "me", "***"'),
    ('password=b"hunter two"', 'password=b"***"'),
    ("if password==hunter:", "if password==***"),
])
def test_a_secret_inside_code_is_hidden(text, expected):
    assert mask(text) == expected


@pytest.mark.parametrize(("text", "expected"), [
    ("SMTP_PASS=hunter", "SMTP_PASS=***"),
    ("auth: { user: 'me', pass: 'hunter' }", "auth: { user: 'me', pass: '***' }"),
    ("db.createUser({user: 'me', pwd: 'hunter'})", "db.createUser({user: 'me', pwd: '***'})"),
    ('{"password1": "hunter", "password2": "hunter"}', '{"password1": "***", "password2": "***"}'),
    ("**Password:** hunter", "**Password:** ***"),
    ("Authorization: abc123def", "Authorization: ***"),
    ("Authorization: ApiKey abc123def", "Authorization: ApiKey ***"),
    ("Authorization: Negotiate YIIabc123def==\nnext", "Authorization: Negotiate ***\nnext"),
    ('Proxy-Authorization: Digest username="me", response="6629fae49393a05397"', "Proxy-Authorization: Digest ***"),
    ("Authorization: AWS4-HMAC-SHA256 Credential=AKID/20150830, Signature=5d672d79c15b1316", "Authorization: AWS4-HMAC-SHA256 ***"),
    ("curl -H 'Authorization: Digest username=\"me\", response=\"66\"' https://x.test", "curl -H 'Authorization: Digest ***' https://x.test"),
    ('{"Authorization": "ApiKey abc123def", "Accept": "*/*"}', '{"Authorization": "ApiKey ***", "Accept": "*/*"}'),
    ('"Authorization": Digest username="me", response="66f0a1"', '"Authorization": Digest ***'),
    ("'Authorization': Digest username='me', response='66f0a1'", "'Authorization': Digest ***"),
    ("Authorization: HMAC-SHA256 Credential=abc, Signature=def", "Authorization: HMAC-SHA256 ***"),
    ("Authorization: HMAC_SHA256 abc def", "Authorization: ***"),
    ("**Authorization:** Digest username=me, response=66f0a1", "**Authorization:** Digest ***"),
    ("Authorization => Digest username=me, response=66f0a1", "Authorization => Digest ***"),
    ("headers['Authorization'] = Digest username=me, response=66f0a1", "headers['Authorization'] = Digest ***"),
    ("X-Api-Key: ApiKey abc123def", "X-Api-Key: ***"),
    ("DB_PASSWORD=hmacS3cretValue npm test", "DB_PASSWORD=*** test"),                 # the word behind a scheme may be the secret
    ("DB_PASSWORD=digest npm test", "DB_PASSWORD=*** test"),
    ("Server=db;UID=sa;PWD=hunter2;", "Server=db;UID=sa;PWD=***;"),
    ("Server=db; UID=sa; PWD=hunter2", "Server=db; UID=sa; PWD=***"),
    ("mysql 'password='\"hunter2\"", "mysql 'password='\"***\""),
    ('"password="hunter2 -v', '"password="*** -v'),
    ('PASSWORD = """line one\nline two"""\nx = 1', 'PASSWORD = """***"""\nx = 1'),
    ("SECRET = '''\nline one\n'''", "SECRET = '''***'''"),
    ("env:\n  - name: DB_PASSWORD\n    value: hunter\n", "env:\n  - name: DB_PASSWORD\n    value: ***\n"),
    ('<add key="Password" value="hunter" />', '<add key="Password" value="***" />'),
    ("<password>hunter two</password>", "<password>***</password>"),
])
def test_other_spellings_of_name_and_value(text, expected):
    assert mask(text) == expected


@pytest.mark.parametrize(("text", "expected"), [
    ("postgres://user:pass@host", "postgres://user:***@host"),
    ("DATABASE_URL=postgresql://app:p%40ss@db.example.com:5432/shop?ssl=1",
     "DATABASE_URL=postgresql://app:***@db.example.com:5432/shop?ssl=1"),
    ("https://oauth2:abc123@gitlab.com/a/b.git", "https://oauth2:***@gitlab.com/a/b.git"),
    ("redis://:hunter2@localhost:6379/0", "redis://:***@localhost:6379/0"),
    ("mongodb+srv://me:p@ss@cluster0.example.net/x", "mongodb+srv://me:***@cluster0.example.net/x"),
    ("mongodb://me:C2y6/R+ob0N==@localhost:10255/x", "mongodb://me:***@localhost:10255/x"),  # the keys of Azure have slashes
    ("https://x-access-token:abc@github.com/a/b.git", "https://x-access-token:***@github.com/a/b.git"),
    ("redis://:12345@localhost:6379", "redis://:***@localhost:6379"),
    ("postgres://me:1234,abc@db.test/x", "postgres://me:***@db.test/x"),
    ("postgres://me:1?a#b@db.test/x", "postgres://me:***@db.test/x"),
    ("postgres://me:12/ab@db.test/x", "postgres://me:***@db.test/x"),
])
def test_a_password_in_an_address_is_hidden(text, expected):
    assert mask(text) == expected


def test_a_private_key_is_hidden_as_a_block():
    assert mask(f"cat id_rsa\n{PRIVATE_KEY}\ndone") == "cat id_rsa\n***\ndone"
    assert mask(PRIVATE_KEY.replace("\n", "\r\n") + "\r\nnext") == "***\r\nnext"
    google = json.dumps({"type": "service_account", "private_key": PRIVATE_KEY + "\n", "id": 5})
    assert json.loads(mask(google)) == {"type": "service_account", "private_key": "***\n", "id": 5}


    assert mask(PRIVATE_KEY.replace("RSA", "PGP").replace("KEY-----", "KEY BLOCK-----")) == "***"


CUT = PRIVATE_KEY[:180]


def test_a_private_key_without_its_end_is_hidden_too():
    assert mask(f"{CUT}\nerror: the output was cut") == "***\nerror: the output was cut"
    assert mask(f"{CUT} ") == "*** "
    assert mask(json.dumps(CUT)) == '"***"'


HEADERS = "Proc-Type: 4,ENCRYPTED\nDEK-Info: AES-128-CBC,2AF25325A9B318F344B8391AFD767D6D\n\n"
CUT_WITH_HEADERS = CUT.replace("-----\n", "-----\n" + HEADERS)


@pytest.mark.parametrize("change", [
    str, json.dumps, lambda key: key.replace("\n", "\r\n"), lambda key: key.replace("\n", "\n    "), lambda key: key.replace("\n", "\n> "),
    lambda key: key.replace("Proc-Type: 4,ENCRYPTED", "Version: GnuPG v2\nComment: my key"),
], ids=["plain", "json", "crlf", "indented", "quoted", "pgp"])
def test_a_private_key_with_header_lines_and_without_its_end(change):
    hidden = mask(f"cat key\n{change(CUT_WITH_HEADERS)}\nerror: the output was cut")
    assert hidden.replace('"', "") == "cat key\n***\nerror: the output was cut"


@pytest.mark.parametrize("first", [PRIVATE_KEY, CUT, CUT_WITH_HEADERS], ids=["whole", "cut", "cut, with headers"])
def test_two_keys_do_not_swallow_the_text_between_them(first):
    assert mask(f"{first}\nbetween\n{PRIVATE_KEY}\nafter") == "***\nbetween\n***\nafter"


ORDINARY = [
    "commit 9fceb02d0ae598e95dc970b74767f19372d61af8 (HEAD -> main)",
    "da39a3ee5e6b4b0d3255bfef95601890afd80709  src/app.py",
    "id 3f2504e0-4f89-11d3-9a0c-0305e82c3301",
    "sha256:9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    "integrity sha512-z4PhNX7vuL3xVChQ1m2AB9Yg5AULVxXcg/SpIdNs6c5H0NE8XYXysP+DGNKHfuwvY7kxvUdBeoGlODJ6+SfaPg==",
    "SyntaxError: Unexpected token '<', \"<!DOCTYPE \"... is not valid JSON",
    "SyntaxError: Unexpected token: punc (}) at line 3",
    "SyntaxError: Unexpected token: newline",
    "SyntaxError: Unexpected token: 'export'",
    "at token=7, next token: ';'",
    "sqlite3.OperationalError: unrecognized token: \"123abc\"",
    "Property 'password' is missing in type '{ email: string; }'",
    "TypeError: login() got an unexpected keyword argument 'password'",
    "def login(user: str, password: str, token: str | None = None) -> None:",
    "login(user=user, password=password)",
    "password = request.form['password']",
    "token = get_token()",
    "token = await fetchToken()",
    "token=sha256(body)",
    "client = OpenAI(api_key=settings.OPENAI_API_KEY)",
    "interface Login {\n  email: string\n  password: string\n}",
    "const token = process.env.API_TOKEN;",
    "secret = os.environ[\"SECRET\"]",
    "if token == expected:",
    "tiktoken==0.8.0",
    "\"jsonwebtoken\": \"^9.0.2\", \"tiktoken\": \"1.0\"",
    "jsonwebtoken: 9.0.2",
    "password=$DB_PASSWORD",
    "password=${{ secrets.DB_PASSWORD }}",
    "api_key: <your key here>",
    "password: null, token: undefined",
    "token=None",
    "password=",
    "password: \"\"",
    "Cause: wrong password: the config had a space at the end",
    "max_tokens=4096, token_type: bearer, tokenizer = fast",
    "use --token to pass it, or --password when asked",
    "PWD=/home/me/project OLDPWD=/home/me",
    "http://localhost:3000/@vite/client and http://localhost:8080",
    "http://127.0.0.1:3000/@id/x https://api.example.com:8443/users/me@example.com?x=1",
    "mongodb://db1.test:27017,db2.test:27017/shop?user=me@example.com",
    "Authorization: Digest $AUTH\nAuthorization: ApiKey <your key>",
    "git@github.com:me/repo.git and ssh://git@github.com/me/repo.git",
    "mailto:me@example.com, 12:30 me@example.com",
    ".sk-folding-cube-container-wrapper { top: 0 }",
    "disk-usage-of-the-whole-computer-2024 task-force-of-twenty-people-1",
    "-----BEGIN CERTIFICATE-----\nMIIDdzCCAl+gAwIBAgIEAgAAuTANBgkqhkiG9w0BAQUFADBaMQsw\n-----END CERTIFICATE-----",
    "the file must start with -----BEGIN " + "PRIVATE KEY----- and end with a newline",
    "2026-12-24 12:30:45 build 1234567890:done",
    "layer 1234567890:da39a3ee5e6b4b0d3255bfef95601890afd80709",
    "event 1766570000000:da39a3ee5e6b4b0d3255bfef95601890afd",
    "REGION=ASIAPACIFICREGIONALOFFICE",
    "-----END " + "PRIVATE KEY-----\nda39a3ee5e6b4b0d3255bfef95601890afd80709",
    "Ran 128 tests in 3.2s: src/token.py, src/secret/key.ts",
    "Мой проект — обычный текст, ёлки и «кавычки»",
    "headers = {\"Authorization\": f\"Bearer {token}\"}",
    "curl -H \"Authorization: Bearer $GITHUB_TOKEN\" -H 'X-Api-Key: ${key}'",
    "GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}",
    "Connect-Db -Password $env:DB_PASSWORD; set TOKEN=%TOKEN%",
    "- token: from the header, not from the cookie",
    "input[type=password]:focus, input[type=\"password\"]:focus { top: 0 }",
    "User(name='x', password=SecretStr('**********'), age=5)",
    "PGPASSWORD=$PG_PASS_2 psql --password $AUTH0_SECRET -h db",
    "password: \"{{ vault_password }}\"",
    "UPDATE users SET password=%(password)s WHERE id=%(id)s",
    "  password: z.string().min(8),",
    "SECRET_KEY = secrets.token_hex(32)",
    "token = self.client.post(url, data).json()[\"access\"][\"token\"]",
    "password = os.getenv(\"DB_PASSWORD\")  # from the vault",
    "password: string;  // hashed",
    "self.token = token",
    "mysql --password -u root",
    "The flag --password is ignored, --token was removed",
    "A false alarm: write gitleaks:allow into that line, or tests/unit/test_mask.py:private-key:378 into .gitleaksignore",
    "3f2504e04f8911d39a0c0305e82c33013f2504e0:src\\app.py:generic-api-key:1042",
    "fields = [\"name\", \"password\", \"email\"]",
    "if (token === \"\") return",
    "elif token == \")\":",
    "connect(client_secret=client_secret, _token=_token, timeout=5)",
    "login(user=..., password=...)",
    "-----BEGIN " + "PRIVATE KEY-----\nerror: the file ends here",
    "",
]


@pytest.mark.parametrize("text", ORDINARY, ids=lambda text: ascii(text[:40]))
def test_ordinary_text_stays(text):
    assert mask(text) == text


@pytest.mark.parametrize(("text", "expected"), [
    ("Вписать пароль от базы: lena1987 и перезапустить", "Вписать пароль от базы: *** и перезапустить"),
    ("Пароль lena1987 не подходит", "Пароль *** не подходит"),
    ("пароль от почты отдела продаж — Qwerty123", "пароль от почты отдела продаж — ***"),
    ("паролем для входа был «лена1987»", "паролем для входа был «***»"),
    ("the password for the database is hunter2, ask Lena", "the password for the database is ***, ask Lena"),
    ("DB password (hunter2) stands in the code", "DB password (***) stands in the code"),
    ("- password of the admin = 1hunter!\n- done", "- password of the admin = ***\n- done"),
    ("the password is V3rySecret99.", "the password is ***."),
    ("the password is 123abc", "the password is ***"),
    ("the password for the db is aB3/xY9+kLm2", "the password for the db is ***"),
    ("password for the db -> p(a)ss\"w0rd, then", "password for the db -> ***, then"),
    ("пароль от базы: lena,1987;x", "пароль от базы: ***"),
    ('пароль от базы это "моя собака 1987", запомни', 'пароль от базы это "***", запомни'),
    ("Новый пароль от базы:\n> lena1987\nи всё", "Новый пароль от базы:\n> ***\nи всё"),
    ("the password\nof the db is\r\nlena1987", "the password\nof the db is\r\n***"),
    ("password password lena1987", "password password ***"),
    ("Пароль lena1987 не подходит: app2.py", "Пароль *** не подходит: app2.py"),
    ("пароль от сервера 192.168.0.1: lena1987", "пароль от сервера 192.168.0.1: ***"),
    ("password for user2 is hunter2 and this is test_login2", "password for user2 is *** and this is test_login2"),
    ("password for https://a.test/x1 is hunter2", "password for https:*** is ***"),
    ("**Пароль от базы:** lena1987", "**Пароль от базы:** ***"),
    ("- **пароль** — `lena1987`", "- **пароль** — `***`"),
    ("| Пароль от базы | lena1987 |", "| Пароль от базы | *** |"),
    ("change the password from lena1987 to petya1987", "change the password from *** to ***"),
    ("the password from 2026-12-25 is hunter2", "the password from 2026-12-25 is ***"),
    ("password changed from v1.2.3 to hunter2 in app2.py", "password changed from v1.2.3 to *** in app2.py"),
    ('password for the db="hunter2 correct horse"', 'password for the db="***"'),
    ('"Password for the db:" hunter2, `password of user2:` hunter3', '"Password for the db:" ***, `password of user2:` ***'),
    ("the password is Test_1234, then Python3!", "the password is ***, then Python3!"),
    ("password for the db: Python3!", "password for the db: ***"),
    ("The password changed. Now it is hunter2.", "The password changed. Now it is ***."),
    ("password rotated; new: hunter2", "password rotated; new: ***"),
    ("the password for the old production database is hunter2", "the password for the old production database is ***"),
    ("новый пароль будет lena1987, password should be hunter2", "новый пароль будет ***, password should be ***"),
    ("пароль на сервер2: lena1987", "пароль на ***: ***"),
    ("пароль поменяли на 19871987", "пароль поменяли на ***"),
    ("пароль от почты: 19871987", "пароль от почты: ***"),
    ("пароли: lena1987", "пароли: ***"),
    (f"password=hunter2 and the password is {MIX}", "password=*** and the password is ***"),
])
def test_a_password_in_a_sentence_is_hidden(text, expected):
    """As people say it to an AI, and as the AI writes it down for the next one: under git."""
    assert prose(text) == expected == prose(expected)


@pytest.mark.parametrize("text", [
    "the password is wrong", "пароль от базы: спросить у владельца", "пароль от базы: L-20261224-1012", "passwords become argon2id",
    "the password hash is sha256, later argon2id", "пароль от 1 до 8 знаков", "password check: tests/unit/test_login2.py:12",
    "the password reset: app2.py", "password test_login2 fails", "the password is 8 characters long", "пароль — в base64",
    "password takes 100ms", "пароль проверяется в login2: он там", "the page for the password of user2 is slow",
    "the password form is in web/login2.test.tsx:40", "the password docs: https://a.test/x1", "Password reset\n2fa_code is separate",
    "the password lives for 30 min, see `v1.2.3`", "the password hash is argon2id.", "the password check fails. Error: E12345",
    "password is 'v1.2.3', (sha256)", "паролем был «sha256»", "пароль для входа: `test_login2`;",
    "password reset, see: #12345", 'the password is "wrong", and 500 comes back', "the last change of the password was 2026-12-25",
])
def test_a_sentence_about_passwords_stays(text):
    assert prose(text) == text


@pytest.mark.parametrize("piece", ["password ", "password is ", "password = ", "пароль от ", "password=", "password a1", "password (",
                                   "is ", "password\t \t", "password: 1", "a1", "password\n", "password is \n", "password '",
                                   "password: «a1", "password a1.", "password a\n:", "password a b1 ", "password a:b "], ids=ascii)
def test_a_hostile_sentence_takes_time_in_proportion_to_its_length(piece):
    began = time.perf_counter()
    prose(piece * (100_000 // len(piece)))
    assert time.perf_counter() - began < 20


def test_masking_twice_changes_nothing():
    text = f"password=hunter2 {GITHUB} postgres://u:p1@h {JWT}\n{PRIVATE_KEY}\nAuthorization: Bearer {MIX}"
    assert mask(mask(text)) == mask(text)


WORDS = ["password", "DB_PASSWORD", "token", "api key", "--token", "-password", "Authorization", "пароль", "bearer", "value", "None",
    "str", "the",
         "hunter", "$X", "${X}", "<x>", "***", "f(x)", "a.b", "x[1]", "://", "@", "-----BEGIN " + "PRIVATE KEY-----",
         "-----END PRIVATE KEY-----", MIX]
MARKS = [" ", " ", "\n", "\r\n", "=", ": ", ":", " = ", "==", "=>", ",", ", ", ";", "&", "|", " | ", " || ", "+", "?", "(", ")", "[",
    "]", "{", "}", "<", ">",
         '"', "'", "`", '\\"', "\\", "\\n", ".", "!", "#", "**", "/", "»"]


def test_masking_twice_changes_nothing_in_any_mixture():
    chance = random.Random(1)
    for _ in range(20_000):
        text = "".join(chance.choice(chance.choice((WORDS, MARKS))) for _ in range(chance.randint(2, 14)))
        assert mask(mask(text)) == mask(text), ascii(text)


BEGIN, END = "-----BEGIN PRIVATE KEY-----", "-----END PRIVATE KEY-----"


@pytest.mark.parametrize("piece", [
    "a", "1", " ", "\n", "\\n", "=", ":", "-", "a.", "://", "://a:", "a:b@", "eyJ", "eyJa-", "eyJabcdefgh.", "sk-", "sk-a", "ghp_",
    "1234567890:", "password", "password=", "password: ", "password=\"", "password='a", "password \t", "password:a.", "token: string",
    "--token ", "--token a", "authorization: bearer ", "--password=x ", "token \"", "token', '", "password=\\\"", "password=\"\\\n",
    "<token>a", "\\\\\\\"token = ",
    "-----BEGIN ", BEGIN, BEGIN + "\n", BEGIN + "\nMIIEowIBAAKCAQEA\n", BEGIN + " ", BEGIN + "\na: b\n", END,
], ids=ascii)
def test_hostile_text_takes_time_in_proportion_to_its_length(piece):
    """A linear scan needs some hundredths of a second here, one that starts over at every character minutes."""
    quick(piece * (100_000 // len(piece)))


@pytest.mark.parametrize("piece", [
    ")", "(", "a)", "),", ",", ",a", ";a ", "\"", "\"a", "'", "\\", "\\\"", "\\\"a", "<", "<a", "a.", "A.", "a(", "a(a, ", "a[a]",
    "a()", "$", "${", "${a.", "{{ ",
    " = ", "value: ", BEGIN + "value: ", "%A", "*", "***", "|a", " | a", " = a", "a = ", "+\"a\"", " if a", "\r", "\t", "  ", "=",
    "a-", "aaaa ", "»",
], ids=ascii)
@pytest.mark.parametrize("head", ["password=", "password: ", "x password:", "password=\"", "password=\"a(", "'password = ",
    "f(password: ", "--password ", "://a:", BEGIN + "\n"], ids=ascii)
def test_a_hostile_value_takes_time_in_proportion_to_its_length(head, piece):
    for tail in ("", "x!"):
        quick(head + piece * (100_000 // len(piece)) + tail)


def seconds(text: str) -> float:
    started = time.process_time()
    mask(text)
    return time.process_time() - started


def quick(text: str) -> None:
    """On an old or a busy computer every text takes longer. There an ordinary one of this length is the measure."""
    assert seconds(text) < 0.5 or seconds(text) < 30 * seconds("2026-12-24 10:00:01 INFO request 17 took 35 ms\n" * 2_100)
