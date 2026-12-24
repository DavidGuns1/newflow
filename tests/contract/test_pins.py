"""The file that decides what comes from the network onto the computer of the owner."""

import re

import pytest

from newflow import tools
from newflow.catalog import library

PINS = tools.pins()


@pytest.mark.parametrize("pin", [*PINS["libraries"].values(), PINS["semgrep-rules"]])
def test_texts_are_named_by_commit_and_digest(pin):
    assert re.fullmatch(r"https://codeload\.github\.com/[\w-]+/[\w-]+/tar\.gz/[0-9a-f]{40}", pin["url"])
    assert re.fullmatch(r"[0-9a-f]{64}", pin["digest"])


def test_the_libraries_and_what_is_kept_of_them():
    assert {name: pin["keep"] for name, pin in PINS["libraries"].items()} == {
        "ecc": ["agents", "skills", "commands", "rules", "LICENSE"], "ponytail": ["AGENTS.md", "skills", "LICENSE"]}
    assert all(library.VERSION.fullmatch(pin["version"]) for pin in PINS["libraries"].values())


@pytest.mark.parametrize("system", ["windows_x64.zip", "windows_arm64.zip", "darwin_arm64.tar.gz", "darwin_x64.tar.gz", "linux_x64.tar.gz",
                                    "linux_arm64.tar.gz"])
def test_gitleaks_has_a_checked_file_for_every_usual_system(system):
    assert re.fullmatch(r"[0-9a-f]{64}", PINS["gitleaks"]["sha256"][system])
    assert PINS["gitleaks"]["url"].endswith(f"/v{PINS['gitleaks']['version']}")


def test_python_tools_have_one_exact_version_and_a_day_for_the_rest():
    pins = dict(PINS["python"])
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT00:00:00Z", pins.pop("before"))
    assert pins.keys() == {"graphifyy", "mypy", "ruff", "semgrep"}
    others = PINS["python on an Intel Mac"]
    assert others.keys() <= pins.keys()
    assert all(re.fullmatch(r"\d+(\.\d+)+", version) for version in (*pins.values(), *others.values()))
