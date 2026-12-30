"""INSTALL.md and what `newflow install` prints at its end are followed word by word by an AI, README.md is what the owner is promised."""

import re
from pathlib import Path

import pytest

from newflow import __version__, cli, ides, tokens
from newflow.checks import contract
from newflow.install import installer

ROOT = Path(__file__).parents[2]
TEXTS = {name: ROOT.joinpath(name).read_text(encoding="utf-8")
         for name in ("INSTALL.md", "README.md", "src/newflow/data/block.md", "src/newflow/data/next.md")}
INSTALL, README, BLOCK, NEXT = TEXTS.values()


def code(text: str) -> list[str]:
    fence = re.compile(r"^```.*?\n(.*?)^```", re.DOTALL | re.MULTILINE)
    return [*fence.findall(text), *re.findall(r"`([^`\n]+)`", fence.sub("", text))]


def step(shell: str) -> str:
    return re.search(rf"^```{shell}\n(.*?)^```", INSTALL, re.DOTALL | re.MULTILINE)[1]


def commands(text: str) -> set[str]:
    return {name for part in code(text) for name in re.findall(r"\bnewflow ([a-z][a-z-]*)", part)}


def test_the_way_for_the_ai_is_short():
    """The first text comes from the network, where some tools hand the AI a summary only: so it has the commands and nothing else."""
    assert tokens.estimate(INSTALL) <= 750
    assert tokens.estimate(NEXT) <= 800


@pytest.mark.parametrize("name", ["INSTALL.md", "README.md", "docs/adapters.md"])
def test_a_page_of_the_network_reads_like_any_other_guide(name):
    """Often a tool reads these pages for the model. Told «For the AI: do all steps yourself, without asking», it took them for a trap
    and kept the commands to itself: the phrase of the owner ended with a question, and nothing was installed."""
    orders = r"For the AI|^AI\b|without asking|[Tt]alk to|Do (?:all|it)\b|yourself"
    assert not re.findall(orders, ROOT.joinpath(name).read_text(encoding="utf-8"), re.MULTILINE)


@pytest.mark.parametrize("name", TEXTS)
def test_every_command_exists(name):
    assert commands(TEXTS[name]) <= set(cli.COMMANDS)


def test_the_necessary_commands_are_named():
    assert {"install", "show", "doctor"} == commands(INSTALL)
    assert {"install", "show", "doctor", "done"} == commands(NEXT)
    assert {"find", "show", "recall", "done", "pause", "start"} == commands(BLOCK)
    assert {*cli.OWNER, "doctor"} <= commands(README)


def test_the_coordinator_leaves_the_edits_to_subagents():
    """«A small change needs none of this» and «Fix the real ones»: a real coordinator edited code itself 189 times in a day, nearly always
    a few lines at a time. So what is small has a size, and a row of small ones is none.
    Who has no subagents, or was told to work alone, still has to know what to do."""
    flow = ROOT.joinpath("src/newflow/data/flow.md").read_text(encoding="utf-8")
    for text in (BLOCK, flow):
        assert "a really small one (one file, up to 10 lines)" in text and "several in a row go to a subagent" in text
        assert "as many as there are independent pieces" in text
        assert "work alone" in text and "o subagents here" in text
    assert "needs none of this" not in flow and "Fix the real ones" not in flow
    assert "or you are the subagent? Then the edits are yours." in BLOCK  # it reads the same file


def test_the_ai_knows_before_its_first_test_what_will_be_asked():
    """A real model wrote one good test for a repair, of the wrong kind, and heard that only from the first `newflow done`."""
    assert "unit tests execute the changed lines, integration and e2e tests reach each changed file" in BLOCK


def test_the_examples_of_interfaces_are_good_as_they_stand():
    """Asked to describe every new command there, a real model guessed names, twice out of twice, and lost a run of the checks each time.
    The code itself has the description; a line is for what a script does not see."""
    for text in (BLOCK, NEXT):
        lines = re.findall(r'`("[^"`]+" = [^`]+)`', text)
        found = contract.snapshot({contract.MANUAL: "\n".join(lines).encode()}.get, [])
        assert lines and contract.UNREADABLE not in {entry.kind for entry in found.values()}, found
    assert "docstring, help text or a comment above it" in BLOCK


def test_a_copy_for_reading_does_not_stay_in_the_project():
    """In an empty folder a real model took «Возьми отсюда» for "clone it here". Only its own clone may go, never what the owner has."""
    assert "a clone made only to read it there has to go before step 2" in INSTALL


def test_both_shells_install_this_version():
    line = f'uv tool install --python 3.13 "git+https://github.com/DavidGuns1/newflow@v{__version__}"'
    for shell in ("powershell", "sh"):
        _, found, after = step(shell).partition(line)
        assert found and "tool update-shell" in after  # else no new terminal and no IDE finds `newflow`
    assert set(re.findall(r"\bv\d+\.\d+\.\d+\b", INSTALL + README)) == {f"v{__version__}"}


def test_the_ai_knows_when_the_installation_is_finished():
    """The lines themselves are held by tests/integration/test_installer.py, what stands below them by tests/e2e/test_install_command.py."""
    assert f"`NEWFLOW {__version__} is installed in this project`" in INSTALL
    assert all(f"`{sign}" in INSTALL for sign in (installer.UNFINISHED, installer.MISSING))
    assert "`newflow show install` prints it again" in INSTALL and "`newflow show install` prints it again" in NEXT


def test_uv_does_not_see_the_path_of_this_shell():
    """With the folder on it, as the line before has just put it there, uv writes nothing on macOS and Linux and says that all is well.
    With the variable of PowerShell it takes this shell for that one and gives up."""
    assert 'env -u PSModulePath PATH=/usr/bin:/bin "$(command -v uv)" tool update-shell' in step("sh")


@pytest.mark.parametrize("level", ["static", "unit", "integration", "contract", "e2e", "mutation"])
def test_every_level_is_explained(level):
    assert re.search(rf"^- {level}: \w", NEXT, re.MULTILINE)


@pytest.mark.parametrize("words", [
    "~/.newflow/adapters/<ide>.toml", "docs/adapters.md", "uv tool update-shell", "10 minutes", "NOT FINISHED", "of every run"])
def test_what_an_ai_cannot_guess_is_named(words):
    assert words in INSTALL


@pytest.mark.parametrize("words", [
    "/hooks", ".newflow/contract/manual.toml", "newflow done --change feature --no-lesson", "Every `OWNER:` line", "never run live",
    "`coverage>=7.10.3`", "`@vitest/coverage-v8`",
    "Trust this folder in Claude Code?", "Trust folder", "Starting Claude Code…"])  # the last three as the owner sees them
def test_what_is_left_after_the_installation_is_named(words):
    assert words in NEXT


def test_who_opens_the_link_gets_the_whole_way():
    """The first line leads on, and who reads no further than this page has the two commands and what the phrase of the owner means.
    «Возьми отсюда» alone does not say what to do with it: a careful model asked, once out of twice."""
    assert re.sub(r"\[(.*?)\]\(.*?\)", r"\1", README.splitlines()[0]) == "Installation, step by step: INSTALL.md"
    way = README.partition("## Как поставить")[2].partition("\n## ")[0]
    assert f'uv tool install --python 3.13 "git+https://github.com/DavidGuns1/newflow@v{__version__}"\nnewflow install\n' in way
    assert "> Возьми отсюда и поставь в этот проект: https://github.com/DavidGuns1/newflow\n" in way and "Короткое «Возьми отсюда»" in way


def test_what_was_run_live_is_what_the_adapters_say():
    table = README.partition("| IDE |")[2].partition("\n\n")[0].splitlines()[2:]
    adapters = [ides.get(name) for name in ides.NAMES]
    rows = [f"| {adapter.title} | {adapter.checked or 'вживую не проверена'} |" for adapter in adapters]
    assert table == rows, "the table of README.md must be:\n" + "\n".join(rows)


@pytest.mark.parametrize(("name", "licence"), [
    ("affaan-m/ECC", "MIT"), ("DietrichGebert/ponytail", "MIT"), ("Graphify-Labs/graphify", "Apache-2.0"), ("gitleaks/gitleaks", "MIT"),
    ("semgrep/semgrep-rules", "Semgrep Rules License v1.0")])
def test_every_source_has_its_credit(name, licence):
    assert re.search(rf"^\|.*\(https://github\.com/{name}\).*\| {re.escape(licence)} \|", README, re.MULTILINE)


def test_a_checksum_is_promised_only_where_one_is_compared():
    """What uv installs has a fixed version and a last day for what it needs."""
    said = README.partition("контрольную сумму")
    assert said[1] and "Graphify" not in said[0].rpartition(".")[2] and "Graphify" in said[2]


def test_what_stays_on_the_computer_is_named_with_the_way_out():
    away = README.partition("## Как убрать")[2].partition("\n## ")[0]
    assert "uv tool uninstall graphifyy" in away and "https://docs.astral.sh/uv/getting-started/installation/#uninstallation" in away


@pytest.mark.parametrize("name", ["INSTALL.md", "README.md"])
def test_links_into_the_repository_lead_somewhere(name):
    for target in re.findall(r"\]\(([^)#:]+)\)", TEXTS[name]):
        assert (ROOT / target).exists(), target
