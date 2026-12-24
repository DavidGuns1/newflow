"""Who may confirm, and what the owner is told about weaker rules."""

import io
import os
import re
import subprocess
import sys
from dataclasses import replace

import pytest
import test_policy

from newflow.config import Limits, Suite
from newflow.errors import NewflowError
from newflow.guard import owner, policy

# What stands in a terminal that a person has opened inside of VS Code or Cursor, or beside Claude Code
OF_A_PERSON = {"CLAUDECODE": "1", "CLAUDE_CODE_SSE_PORT": "40123", "CURSOR_TRACE_ID": "x", "TERM_PROGRAM": "vscode", "VSCODE_PID": "7",
               "CODEX_HOME": "x"}
WEAKER = [new for new, _ in test_policy.test_weaker.pytestmark[0].args[1]]


@pytest.fixture
def types(monkeypatch):
    """A person in the terminal of an IDE types this. The code on the screen is 0042."""
    def types(text):
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(text.encode()), encoding="utf-8"))

    for name, value in OF_A_PERSON.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(owner, "_is_terminal", lambda stream: True)
    monkeypatch.setattr(owner.secrets, "randbelow", lambda limit: 42)
    return types


@pytest.mark.parametrize("answer", ["0042\n", " 0042\r\n"])
def test_the_code_on_the_screen_is_the_consent(types, capsys, answer):
    types(answer)
    owner.confirm(["Правила станут мягче."])
    said = capsys.readouterr().out
    assert said.index("Правила станут мягче.") < said.index("0042")


@pytest.mark.parametrize("answer", ["", "\n", "y\n", "42\n", "0043\n", "0042 0042\n", "0043\n0042\n", "да\n"])
def test_everything_else_is_a_refusal(types, answer):
    """One attempt: the right code after a wrong one comes too late."""
    types(answer)
    with pytest.raises(NewflowError, match="ничего не изменилось"):
        owner.confirm(["?"])


@pytest.mark.parametrize("name", ["CLAUDE_CODE_CHILD_SESSION", "CODEX_CI", "CODEX_THREAD_ID", "CURSOR_AGENT", "OPENCODE"])
def test_the_shell_of_an_ai_is_refused_and_told_nothing(types, monkeypatch, capsys, name):
    """Codex can give its commands a real terminal."""
    types("0042\n")
    monkeypatch.setenv(name, "1")
    with pytest.raises(NewflowError, match="an AI cannot") as refused:
        owner.confirm(["Правила станут мягче."])
    assert "отдельное окно терминала" in refused.value.hint
    assert name not in str(refused.value) + refused.value.hint, "this would say what to take away"
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("redirected", ["stdin", "stdout"])
def test_a_terminal_is_needed_on_both_sides(types, monkeypatch, redirected):
    types("0042\n")
    monkeypatch.setattr(owner, "_is_terminal", lambda stream: stream is not getattr(sys, redirected))
    with pytest.raises(NewflowError, match="an AI cannot"):
        owner.confirm(["?"])


def test_the_empty_device_is_no_terminal():
    """`os.isatty` says yes to it on Windows."""
    code = "import sys; from newflow.guard import owner; sys.exit(any(map(owner._is_terminal, (sys.stdin, sys.stdout, None))))"
    done = subprocess.run([sys.executable, "-c", code], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                          env=dict(os.environ), check=False)
    assert (done.returncode, done.stderr) == (0, b"")


# --- weaker rules in the words of the owner


@pytest.mark.parametrize("new", WEAKER)
def test_every_weaker_rule_is_told_in_russian(new):
    """A new kind of line in `policy.weakened` needs its words here as well."""
    old = test_policy.rules()
    lines = owner.weaker(old, new)
    assert len(lines) >= len(policy.weakened(old, new)) > 0
    assert all(re.match("- [А-Я]", line) for line in lines), lines


def test_the_numbers_and_what_comes_instead():
    old = test_policy.rules()
    narrow = Suite("pytest", paths=("tests/unit",), exclude=("tests/unit/pay",))
    new = test_policy.rules(replace(test_policy.RULES, limits=Limits(unit_lines=50), unit=(narrow,)))
    lines = "\n".join(owner.weaker(old, new))
    assert "80 → 50" in lines
    assert lines.index("paths=('tests/unit',)") < lines.index("exclude=('tests/unit/pay',)"), "what goes, then what comes"


def test_a_line_without_russian_words_is_shown_as_it_is(monkeypatch):
    monkeypatch.setattr(policy, "weakened", lambda old, new: ["the moon is gone"])
    assert "- the moon is gone" in owner.weaker(test_policy.rules(), test_policy.rules())


def test_many_forgiven_errors_do_not_hide_the_rest():
    finding = {**test_policy.FINDING, "text": "x " * 5000}
    many = {**test_policy.OLD, "commit": "b" * 40, "findings": [{**finding, "path": f"src/{number}\nСтрока.py"} for number in range(300)]}
    lines = owner.weaker(test_policy.rules(), test_policy.rules(baseline=many))
    assert len(lines) < 20 and all(len(line) < 400 and "\n" not in line for line in lines)
    assert any("b" * 40 in line for line in lines), "that commit forgives most of all"
    assert any(str(300 - owner.SHOWN) in line for line in lines), "how many are not shown"


def test_nothing_weaker_is_nothing_to_tell():
    more = replace(test_policy.RULES, unit=(*test_policy.RULES.unit, Suite("vitest")))
    assert owner.weaker(test_policy.rules(), test_policy.rules(more)) == []


@pytest.mark.parametrize(("text", "shown"), [
    ("a\n b\tc", "a b c"), ("x" * 50, "x" * 50), ("src/" + "x" * 60 + "/pay.py", f"src/{'x' * 18} ... {'x' * 15}/pay.py")])
def test_a_long_name_keeps_its_end(text, shown):
    assert owner.short(text, 50) == shown


# Unicode calls many of these printable: the fillers of Hangul and Khmer, the selectors behind an emoji, a letter of Braille without a dot
UNSEEN = [(0x00, 0x20), (0x7F, 0xA0), (0xAD, 0xAD), (0x34F, 0x34F), (0x61C, 0x61C), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F),
          (0x200B, 0x200F), (0x2028, 0x202E), (0x2060, 0x206F), (0x2800, 0x2800), (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF),
          (0xFFA0, 0xFFA0), (0xFFF9, 0xFFFB), (0xE0001, 0xE007F), (0xE0100, 0xE01EF)]


def test_nothing_stays_that_only_an_ai_reads():
    stay = [hex(number) for first, last in UNSEEN for number in range(first, last + 1) if owner.clean(f"a{chr(number)}b") != "a b"]
    assert not stay


@pytest.mark.parametrize("text", ["«Цены» — 5 €, и\u0306, 価格, ✔, \U0001f469", "a_b `c` [d](e) <f>"])
def test_what_a_person_sees_stays(text):
    assert owner.clean(f" {text}\n") == text
