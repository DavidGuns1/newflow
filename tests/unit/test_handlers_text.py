"""How the handlers read command lines, search patterns and the output of failed commands."""

import pytest

from newflow.hooks import handlers


@pytest.mark.parametrize("command", [
    "ls", "ls -la src", "cat 'мой файл.py' | head -20", "cd \"/c/Мой проект\" && git status --short", "echo done\nls",
    "git -C ../x --no-pager log --oneline -5", "git diff HEAD~1 -- a.py", "git show abc:src/a.py | grep def",
    "grep -rn \"a > b; rm x\" src 2>/dev/null | wc -l", "rg foo 2>&1 | tail -5", "find . -name '*.py' -type f",
    "newflow done --wait", "newflow recall \"кнопка не работает\"; ls", "graphify query \"x\" --budget 500", "graphify affected X",
    "Get-ChildItem -Recurse src | Select-Object -First 5", "Get-Content C:\\x\\a.txt 2>$null",
])
def test_commands_that_only_read(command):
    assert handlers._only_reads(command)


@pytest.mark.parametrize("command", [
    "", "npm test", "sed -i s/a/b/ x.py", "ls > files.txt", "cat a >> b", "cat <<EOF\nx\nEOF", "ls 2>errors.txt", "echo x >&3",
    "ls && rm x", "ls; rm x", "ls\nrm x", "ls | xargs rm", "ls & rm x", "echo $(rm x)", "echo `rm x`", "cat <(rm x)", "tee x",
    "find . -name x -delete", "find . -exec rm {} \\;", "find . -fprint x", "git diff --output=x", "git checkout main", "git stash",
    "git -C x commit -m y", "git log-x", "graphify claude install", "\"rm\" ls", "echo \\\" ; rm x ; echo \\\"", "FOO=1 make", "echo 'open",
    "Get-ChildItem | ForEach-Object { Remove-Item $_ }", "Select-Object {rm x}", "Get-Content (Remove-Item x)",
    "lsof", "catalog", "newflowx", "python -c 'open(\"a\", \"w\")'", "ls " + "x" * 5000,
])
def test_in_doubt_a_command_writes(command):
    assert not handlers._only_reads(command)


@pytest.mark.parametrize(("command", "sought"), [
    ("grep -rn \"useAuth\" src/", "useAuth"),
    ("cd web && rg -t py -A 3 'def load_config' .", "def load_config"),
    ("grep -r --include='*.py' foo .", "foo"),
    ("find src -name '*auth*' -o -iname 'login.ts'", "*auth* login.ts"),
    ("npm test | grep FAIL", ""),  # a filter, not a search in the code
    ("rg --files -g '*.py'", ""),
    ("find . -type f", ""),
    ("grep foo a.py > found.txt", ""),
    ("npm run build", ""),
    ("grep", ""),
])
def test_what_a_search_in_the_shell_looks_for(command, sought):
    assert handlers._sought(command) == sought


@pytest.mark.parametrize(("pattern", "words"), [
    ("useAuth", "useAuth"),
    (r"\bload_config\s*\(", "load_config"),
    (r"(foo|bar|foo)\.baz[A-Z]+", "foo bar baz"),
    ("def __init__", "def __init__"),
    ("оплата|checkout", "оплата checkout"),
    ("**/*.tsx", ""),
    ("src/**/auth*.py", "src auth"),
    (r"^\d+\w{3}$", ""),
    ("--config=/etc/passwd", "config etc passwd"),
    (" ".join(f"word{number}" for number in range(50)), " ".join(f"word{number}" for number in range(10))),
])
def test_words_for_the_code_map(pattern, words):
    assert handlers._words(pattern) == words


def test_lines_that_look_like_an_error():
    text = "\n".join(["> build", "src/a.ts(3,4): error TS2304: Cannot find name 'x'.", "compiled 3 files", "Ошибка: файл не найден",
                      "src/a.ts(3,4): error TS2304: Cannot find name 'x'.", "   npm ERR! code 1  ", "bye"])
    assert handlers._errors(text) == ["Ошибка: файл не найден", "src/a.ts(3,4): error TS2304: Cannot find name 'x'.", "npm ERR! code 1"]


def test_errors_are_at_most_two_kilobytes():
    many = handlers._errors("\n".join(f"ошибка номер {number} {'я' * 500}" for number in range(100)))
    assert 1000 < len("\n".join(many).encode()) <= 2048
    assert many[-1].startswith("ошибка номер 99 ")


@pytest.mark.parametrize("piece", ["a", "a.", "./", "'", "\"", "error ", "\\", "[", " -", "*.", "\x1b[", "\\b", ";", "|"])
def test_hostile_texts_take_no_time(piece, tmp_path):
    """Anything quadratic would need minutes for these."""
    text = piece * (300_000 // len(piece))
    handlers._only_reads(text)
    handlers._sought(text)
    handlers._words(text)
    handlers._errors(text)
    handlers._named(tmp_path, "", text)
