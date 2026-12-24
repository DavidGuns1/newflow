"""One git project holds all examples of comments and settings that keep an analyser silent."""

import subprocess
import time

import pytest

from newflow import gitx
from newflow.checks.silenced import silenced

SETTINGS = "the settings of an analyser have changed"
ROWS = [  # path, before, after, what the report says
    ("src/a1.py", "a = 1\n", "a = 1  # noqa: E501\n", "src/a1.py:1: silences an analyser: # noqa: E501"),
    ("src/a2.py", "import os  # noqa: F401\nb = 1\n", "b = 1\nimport os  # noqa: F401\n", ""),
    ("src/a3.py", "c = f(1)  # type: ignore[arg-type]\n", "c = f(2)  # type: ignore[arg-type]\n", ""),
    ("src/a4.py", "d = 1  # type: ignore\n", "d = 1  # type: ignore\ne = 1  # type: ignore\n",
     "src/a4.py:2: silences an analyser: # type: ignore"),
    ("src/a5.py", "e = 1  # noqa\n", "e = 1\n", ""),
    ("src/a6.py", None, "# mypy: ignore-errors\n", "src/a6.py:1: silences an analyser: # mypy: ignore-errors"),
    ("tests/test_a.py", "x = 1\n", "x = 1  #  nosemgrep\n", "tests/test_a.py:1: silences an analyser: nosemgrep"),
    ("web/a.ts", "a()\n", "// @ts-expect-error why\na()\n", "web/a.ts:1: silences an analyser: @ts-expect-error why"),
    ("web/b.js", "b()\n", "// eslint-disable-next-line\nb()\n", "web/b.js:1: silences an analyser: eslint-disable-next-line"),
    ("docs/a.md", "a\n", "Write `# noqa`\n", ""),
    ("ruff.toml", "a = 1\n", "a = 2\n", f"ruff.toml: {SETTINGS}"),
    ("web/.eslintrc.json", None, "{}", f"web/.eslintrc.json: {SETTINGS}"),
    ("web/tsconfig.json", "{}", None, f"web/tsconfig.json: {SETTINGS}"),
    ("pyproject.toml", "[project]\nname = 'a'\n[tool.ruff]\nline-length = 1\n", "[project]\nname = 'b'\n[tool.ruff]\nline-length = 2\n",
     f"pyproject.toml::tool.ruff: {SETTINGS}"),
    ("lib/pyproject.toml", "[project]\nname = 'a'\n", "[project]\nname = 'b'\n", ""),
    ("setup.cfg", "[mypy]\na = 1\n[mypy-a.*]\nignore_errors = 1\n", "[mypy]\na = 1\n[mypy-b.*]\nignore_errors = 1\n",
     f"setup.cfg::mypy: {SETTINGS}"),
]


def difference(root, before, after):
    subprocess.run(["git", "init", "-q", "--template=", str(root)], check=True)
    trees = []
    for files in (before, after):
        for path, text in files.items():
            file = root / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.unlink(missing_ok=True) if text is None else file.write_text(text, encoding="utf-8", newline="\n")
        trees.append(gitx.work_tree(root))
    code = {path for path in (*before, *after) if path.endswith((".py", ".ts", ".js"))}
    return silenced(root, *trees, gitx.diff(root, *trees), code)


@pytest.fixture(scope="module")
def found(tmp_path_factory):
    return difference(tmp_path_factory.mktemp("silenced"), {path: old for path, old, *_ in ROWS}, {path: new for path, _, new, _ in ROWS})


@pytest.mark.parametrize(("path", "said"), [(path, said) for path, *_, said in ROWS])
def test_what_keeps_an_analyser_silent(found, path, said):
    assert [row for row in found if row.startswith((f"{path}:",))] == [said] * bool(said)


def test_settings_that_got_another_name_have_changed_too(tmp_path):
    ruff, mypy = "a = 1\nb = 2\nc = 3\n", "[mypy]\nstrict = 1\nfiles = src\n"
    assert difference(tmp_path, {"ruff.toml": ruff, "setup.cfg": mypy, "a.py": "a = 1\nb = 2\nc = 3\nd = 4  # noqa\n"},
                      {"ruff.toml": None, "ruff.old": ruff, "setup.cfg": None, "setup.old": mypy,
                       "a.py": None, "b.py": "a = 1\nb = 2\nc = 3\nd = 5  # noqa\n"}) == [
        f"ruff.toml: {SETTINGS}", f"setup.cfg::mypy: {SETTINGS}"]


@pytest.mark.parametrize("row", ["#" + " " * 400_000, "# type:" * 60_000, "# ruff:" + " " * 400_000, "#" * 400_000])
def test_the_time_grows_with_the_length_only(tmp_path, row):
    began = time.process_time()
    assert difference(tmp_path, {"a.py": "a = 1\n"}, {"a.py": f"a = 1\n{row}\n"}) == []
    assert time.process_time() - began < 30
