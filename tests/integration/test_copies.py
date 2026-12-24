"""Copies of the project for tests that may break everything. The first rule: what a copy links to never loses a file."""

import locale
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping
from contextlib import nullcontext
from pathlib import Path

import pytest

from newflow import gitx, paths, proc, textio
from newflow.checks import copies, ignored
from newflow.config import Suite
from newflow.errors import NewflowError

DAY = 24 * 3600
PACKAGES = {
    "react/index.js": "react", "react/lib/deep/x.js": "deep", "@types/node/index.d.ts": "types", ".bin/tool": "#!/bin/sh\n",
    ".package-lock.json": "{}", "coverage/index.js": "a package with the name of a folder that is never copied",
}


@pytest.fixture(autouse=True)
def temp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Copies land here, also those of child processes, so that a test sees only its own."""
    folder = tmp_path / "temp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    for name in ("TEMP", "TMP", "TMPDIR"):
        monkeypatch.setenv(name, str(folder))
    return folder


def write(folder: Path, files: Mapping[str, str | bytes]) -> None:
    for name, text in files.items():
        file = folder / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(text if isinstance(text, bytes) else text.encode())


def link(place: Path, target: Path) -> None:
    place.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(target), str(place))
    else:
        place.symlink_to(target)


def contents(folder: Path) -> dict[str, bytes]:
    """Also what lies behind links."""
    files = [Path(place, name) for place, _, names in os.walk(folder, followlinks=True) for name in names]
    return {file.relative_to(folder).as_posix(): file.read_bytes() for file in files if file.is_file()}


@pytest.fixture
def modules(project: Path) -> Path:
    """The dependencies of the project, ignored by git."""
    write(project, {".gitignore": "node_modules/\n.env\ndist/\ndata/\n*.log\n.venv/\n"})
    write(project / "node_modules", PACKAGES)
    return project / "node_modules"


# --- what is in it


def test_a_copy_holds_the_tree_and_not_later_edits(project: Path, temp: Path) -> None:
    write(project, {"src/новый файл.py": "new = 1\n"})
    before, tree = contents(project / "src"), gitx.work_tree(project)
    write(project, {"src/app.py": "broken(", "src/later.py": "later = 1\n"})

    with copies.copy(project, tree) as copy:
        assert contents(copy.path / "src") == before and before["новый файл.py"] == b"new = 1\n"
        assert copy.path.name == project.name  # some programs take their name from the folder
        assert copy.path.is_relative_to(os.path.realpath(temp))
        assert copy.env["PYTHONDONTWRITEBYTECODE"] == copy.env["UV_NO_SYNC"] == "1"

    assert list(temp.iterdir()) == []
    assert (project / "src" / "app.py").read_text(encoding="utf-8") == "broken("


def test_an_overlay_replaces_adds_and_removes_files(project: Path) -> None:
    write(project, {"src/shop/cart.py": "x = 1\n", "styles": "a file\n"})
    overlay = {"src/app.py": b"old = 1\n", "src/shop/cart.py": None, "src/gone.py": None, "styles/a.css": b"a {}", "styles": None}

    with copies.copy(project, gitx.work_tree(project), overlay) as copy:
        assert contents(copy.path) == {"src/app.py": b"old = 1\n", "styles/a.css": b"a {}"}
        assert not (copy.path / "src" / "shop").exists()  # an empty folder would still be a package for Python
        copy.put("src/app.py", b"next = 1\n")
        assert contents(copy.path)["src/app.py"] == b"next = 1\n"
        copy.change({"styles": b"a file again\n", "styles/a.css": None})
        assert contents(copy.path)["styles"] == b"a file again\n"


@pytest.mark.parametrize("path", ["../outside.txt", "src/../../outside.txt", "{outside}", "node_modules/react/index.js", "."])
def test_nothing_is_written_outside_of_the_copy(project: Path, modules: Path, tmp_path: Path, path: str) -> None:
    before = contents(modules)
    with copies.copy(project, gitx.work_tree(project)) as copy:
        for data in (b"evil", None):
            with pytest.raises(NewflowError, match="not a file of the copy"):
                copy.put(path.format(outside=tmp_path / "outside.txt"), data)
        assert not (copy.path.parent / "outside.txt").exists()
    assert contents(modules) == before and not (tmp_path / "outside.txt").exists()


def test_what_git_ignores_comes_along_when_it_is_small(project: Path, modules: Path) -> None:
    write(project, {
        ".env": "KEY=1\n", "data/seed.json": "[]", "data/deep/more.json": "{}", "dist/app.js": "old build", "отчёт.log": "log\n",
        "src/__pycache__/app.cpython-312.pyc": b"\0", "data/.pytest_cache/x": "cache", "web/node_modules/vue/index.js": "vue",
        "data/node_modules/tool/index.js": "tool", "big/film.log": b"\0" * (ignored.SMALL + 1), "tsconfig.tsbuildinfo": "{}",
    })
    write(project, {".gitignore": (project / ".gitignore").read_text() + "__pycache__/\n*.tsbuildinfo\nvendor\n", "web/app.js": "1"})
    write(project, {".git/info/exclude": "secret.py\n.idea/\n.env.local\n", "src/secret.py": "x = 1\n", ".idea/a.xml": "<a/>",
                    ".env.local": "KEY=2\n", "web/vendor": "a file\n"})

    with copies.copy(project, gitx.work_tree(project)) as copy:
        found = set(contents(copy.path))
        assert {".env", ".env.local", "web/vendor", "data/seed.json", "data/deep/more.json", "отчёт.log", "web/node_modules/vue/index.js",
                "data/node_modules/tool/index.js", "node_modules/react/lib/deep/x.js", "node_modules/@types/node/index.d.ts"} <= found
        assert not {name for name in found if "__pycache__" in name or ".pytest_cache" in name or name.startswith(("dist", "big"))}
        assert not {"src/secret.py", "tsconfig.tsbuildinfo"} & found
        said = dict(line.split(": ", 1) for line in copy.missing)
    assert said[ignored.HIDDEN] == "src/secret.py"  # CI has none either
    assert said[ignored.LARGE] == "big" and said[ignored.BUILD.split(": ")[0]].endswith(": dist") and len(said) == 3


def test_dependencies_that_only_the_owner_ignores_come_along_too(project: Path) -> None:
    write(project, {".git/info/exclude": "node_modules/\n", **{f"node_modules/{name}": text for name, text in PACKAGES.items()}})
    with copies.copy(project, gitx.work_tree(project)) as copy:
        assert contents(copy.path / "node_modules")["react/index.js"] == b"react"
        assert copy.missing == []


def test_a_folder_with_files_of_git_and_of_a_package_manager_has_both(project: Path) -> None:
    write(project, {".gitignore": "vendor/*\n!vendor/own/\nvendor/own/*.tmp\n", "vendor/own/a.go": "a", "vendor/other/b.go": "b",
                    "vendor/own/c.tmp": "c"})
    with copies.copy(project, gitx.work_tree(project)) as copy:
        assert contents(copy.path / "vendor") == {"own/a.go": b"a", "other/b.go": b"b", "own/c.tmp": b"c"}


def test_a_build_folder_is_a_dependency_only_for_cargo(project: Path) -> None:
    write(project, {".gitignore": "target/\n", "java/target/a.class": "old", "rust/Cargo.toml": "", "rust/target/a": "x"})
    with copies.copy(project, gitx.work_tree(project)) as copy:
        assert (copy.path / "rust" / "target" / "a").is_file()
        assert not (copy.path / "java" / "target").exists()  # Maven would write classes of the old code into the original


# --- the originals lose nothing


@pytest.mark.parametrize("error", [None, ValueError, KeyboardInterrupt])
def test_the_original_dependencies_stay_whole(project: Path, modules: Path, temp: Path, error: type[BaseException] | None) -> None:
    before = contents(modules)
    with pytest.raises(error) if error else nullcontext(), copies.copy(project, gitx.work_tree(project)) as copy:
        assert contents(copy.path / "node_modules") == before
        if error:
            raise error
    assert contents(modules) == before and len(before) == len(PACKAGES)
    assert list(temp.iterdir()) == []


def test_a_copy_that_cannot_be_finished_leaves_nothing(project: Path, modules: Path, temp: Path) -> None:
    before = contents(modules)
    with pytest.raises(NewflowError), copies.copy(project, gitx.work_tree(project), {"../evil": b""}):
        pass
    assert contents(modules) == before and list(temp.iterdir()) == []


def empty_with_python(folder: Path) -> None:
    for entry in list(folder.iterdir()):
        try:
            entry.unlink()  # takes a link away
        except OSError:
            entry.rmdir() if paths.is_link(entry) else shutil.rmtree(entry)


def empty_like_npm_ci(folder: Path) -> None:
    if not shutil.which("node"):
        pytest.skip("there is no Node here")
    program = "const fs = require('fs'); for (const f of fs.readdirSync('.')) fs.rmSync(f, {recursive: true, force: true})"
    subprocess.run(["node", "-e", program], cwd=folder, check=True)


@pytest.mark.parametrize("empty", [empty_with_python, empty_like_npm_ci])
def test_a_program_that_empties_the_dependencies_of_the_copy(project: Path, modules: Path, empty: Callable[[Path], None]) -> None:
    """`npm ci` as a command before the tests does just that. With one link for the whole folder it would empty the original."""
    before = contents(modules)
    with copies.copy(project, gitx.work_tree(project)) as copy:
        empty(copy.path / "node_modules")
        assert contents(copy.path / "node_modules") == {}
    assert contents(modules) == before


def test_pnpm_may_throw_a_package_away_in_the_copy(project: Path, modules: Path) -> None:
    write(modules, {".pnpm/vue@3/node_modules/vue/index.js": "vue"})
    link(modules / "vue", modules / ".pnpm" / "vue@3" / "node_modules" / "vue")
    with copies.copy(project, gitx.work_tree(project)) as copy:
        assert (copy.path / "node_modules" / "vue" / "index.js").read_text() == "vue"
        empty_with_python(copy.path / "node_modules" / ".pnpm")
    assert (modules / "vue" / "index.js").read_text() == "vue"


def test_working_folders_that_share_their_dependencies(project: Path, tmp_path: Path) -> None:
    write(tmp_path / "shared", PACKAGES)
    write(project, {".gitignore": "node_modules\ntools/\n", "tools/a.txt": "a"})
    link(project / "node_modules", tmp_path / "shared")
    link(project / "tools" / "node_modules", tmp_path / "shared")
    with copies.copy(project, gitx.work_tree(project)) as copy:
        for folder in (copy.path / "node_modules", copy.path / "tools" / "node_modules"):
            assert contents(folder)["react/index.js"] == b"react"
            empty_with_python(folder)
    assert len(contents(tmp_path / "shared")) == len(PACKAGES)


def test_a_file_can_take_the_place_of_a_link(project: Path, modules: Path) -> None:
    before = contents(modules)
    with copies.copy(project, gitx.work_tree(project)) as copy:
        copy.put("node_modules/react", None)
        assert not (copy.path / "node_modules" / "react").exists()
        copy.put("node_modules/@types/node", b"a file")
        with pytest.raises(NewflowError, match="cannot change src in the copy"):
            copy.put("src", b"a folder is there")
    assert contents(modules) == before


def test_nothing_is_written_through_a_link_of_the_tree(project: Path, tmp_path: Path) -> None:
    """The tree has a link where the working folder has an ignored folder by now. On Windows git writes a file with its text instead."""
    write(tmp_path / "outside", {"keep.txt": "owner"})
    write(project, {".gitignore": "data/\nvendor/\n"})
    env = {**os.environ, "GIT_INDEX_FILE": str(tmp_path / "index")}

    def git(*args: str, text: str = "") -> str:
        return subprocess.run(["git", *args], cwd=project, env=env, input=text, check=True, capture_output=True, text=True).stdout.strip()

    git("read-tree", "HEAD")
    blob = git("hash-object", "-w", "--stdin", text=(tmp_path / "outside").as_posix())
    for name in ("data", "vendor"):
        git("update-index", "--add", "--cacheinfo", f"120000,{blob},{name}")
    write(project, {"data/keep.txt": "mine", "data/more.txt": "mine", "vendor/lib/a.go": "mine", "vendor/b.go": "mine"})
    with copies.copy(project, git("write-tree")) as copy:
        assert (copy.path / "src" / "app.py").is_file()
    assert contents(tmp_path / "outside") == {"keep.txt": b"owner"}


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such files and folders")
def test_what_cannot_be_read_stops_nothing(project: Path) -> None:
    write(project, {".gitignore": "data/\npg/\n", "data/a.txt": "a", "pg/b.txt": "b"})
    os.mkfifo(project / "data" / "pipe")  # reading it would wait forever
    (project / "pg").chmod(0)
    try:
        with copies.copy(project, gitx.work_tree(project)) as copy:
            assert contents(copy.path / "data") == {"a.txt": b"a"}
            assert os.getuid() == 0 or copy.missing == [f"{ignored.UNREAD}: pg"]
    finally:
        (project / "pg").chmod(0o700)


def test_links_that_tests_made_are_not_followed_either(project: Path, tmp_path: Path, temp: Path) -> None:
    write(tmp_path / "outside", {"a/b.txt": "owner"})
    with copies.copy(project, gitx.work_tree(project)) as copy:
        link(copy.path / "src" / "deep" / "out", tmp_path / "outside")
        link(copy.path.parent / "beside", tmp_path / "outside")
        write(copy.path, {"src/locked.txt": "x"})
        (copy.path / "src" / "locked.txt").chmod(0o400)
        deep = "/".join([str(copy.path), *["a" * 60] * 5])  # more than Windows allows without a prefix
        deep = "\\\\?\\" + deep.replace("/", "\\") if sys.platform == "win32" else deep
        Path(deep).mkdir(parents=True)
        Path(deep, "b.txt").write_text("deep")
    assert contents(tmp_path / "outside") == {"a/b.txt": b"owner"}
    assert list(temp.iterdir()) == []


SLEEPER = """
import sys
from pathlib import Path
from newflow import gitx
from newflow.checks import copies, ignored
with copies.copy(Path(sys.argv[1]), sys.argv[2]) as copy:
    print(copy.path.parent.name, flush=True)
    sys.stdin.read()
"""


def test_a_killed_process_harms_nothing_and_the_next_day_cleans_up(project: Path, modules: Path, temp: Path) -> None:
    before, tree = contents(modules), gitx.work_tree(project)
    program = [sys.executable, "-c", SLEEPER, project, tree]
    with subprocess.Popen(program, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as process:
        assert process.stdout
        left = temp / process.stdout.readline().strip()
        proc.kill_tree(process.pid)  # on Windows the first process only starts the real Python, which would clean up without it
    assert contents(left / project.name / "node_modules") == before  # links and all: nobody could clean up

    with copies.copy(project, tree):
        assert left.exists()  # it could belong to a run that is still at work
    os.utime(left, (time.time() - DAY - 60,) * 2)
    with copies.copy(project, tree) as copy:
        assert [folder.name for folder in temp.iterdir()] == [copy.path.parent.name]
    assert contents(modules) == before


def test_a_leftover_from_yesterday_goes_without_what_it_links_to(project: Path, modules: Path, temp: Path) -> None:
    """Made by hand: by an older version, or cut off anywhere. What is in it decides, and no list of links that could be missing."""
    before = contents(modules)
    left = temp / f"{copies.PREFIX}old"
    write(left, {"shop/a.txt": "a", "shop/empty/x": "x"})
    link(left / "shop" / "node_modules", modules)
    link(left / "shop" / "web" / "node_modules" / "react", modules / "react")
    link(temp / f"{copies.PREFIX}link", modules)
    write(temp, {"newflow-other/a.txt": "not ours", f"{copies.PREFIX}file": "no folder"})
    others = {folder.name for folder in temp.iterdir()} - {left.name}
    for path in temp.iterdir():
        os.utime(path, (time.time() - DAY - 60,) * 2, follow_symlinks=os.utime not in os.supports_follow_symlinks)

    with copies.copy(project, gitx.work_tree(project)) as copy:
        assert {folder.name for folder in temp.iterdir()} == {*others, copy.path.parent.name}
        assert copy.notes == []
    assert contents(modules) == before


@pytest.mark.parametrize("where", ["body", "yesterday"])
def test_in_doubt_the_copy_stays_and_it_is_said(
        project: Path, modules: Path, temp: Path, monkeypatch: pytest.MonkeyPatch, where: str) -> None:
    """A link that cannot be taken away: from there on nothing is deleted."""
    before = contents(modules)

    def refuse(path: str) -> None:
        raise PermissionError(13, "somebody holds it", path)

    monkeypatch.setattr(copies, "PAUSES", (0,))
    if where == "yesterday":
        write(temp / f"{copies.PREFIX}old", {"a.txt": "a"})
        link(temp / f"{copies.PREFIX}old" / "link", modules)
        os.utime(temp / f"{copies.PREFIX}old", (time.time() - DAY - 60,) * 2)
    with monkeypatch.context() as patch:
        patch.setattr(copies, "_drop_link", refuse)
        with copies.copy(project, gitx.work_tree(project)) as copy:
            made = contents(copy.path)
        assert contents(copy.path) == made  # no file of it is gone
        assert (copy.path / "src" / "app.py").is_file()
    assert contents(modules) == before
    names = [copy.path.parent.name] if where == "body" else [copy.path.parent.name, f"{copies.PREFIX}old"]
    log = textio.read_text(paths.state() / "errors.log") or ""
    for name in names:
        assert any(name in note and "left behind" in note and "somebody holds it" in note for note in copy.notes)
        assert name in log


def test_links_that_come_back_are_a_doubt_as_well(project: Path, modules: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Somebody is still at work in the copy: a file that is deleted there could be one of the original by now."""
    before, drop = contents(modules), copies._drop_link

    def drop_and_bring_back(path: str) -> None:
        drop(path)
        link(Path(path), modules / "react")

    monkeypatch.setattr(copies, "PAUSES", (0,))
    monkeypatch.setattr(copies, "_drop_link", drop_and_bring_back)
    with copies.copy(project, gitx.work_tree(project)) as copy:
        pass
    assert (copy.path / "src" / "app.py").is_file() and "left behind" in copy.notes[-1]
    assert contents(modules) == before


def test_what_is_no_link_is_never_removed_as_one(tmp_path: Path) -> None:
    write(tmp_path / "real", {"a.txt": "a"})
    with pytest.raises(OSError, match="not a link"):
        copies._drop_link(str(tmp_path / "real"))
    assert contents(tmp_path / "real") == {"a.txt": b"a"}


# --- the copy runs its own code


def test_a_package_of_the_project_itself_comes_from_the_copy(project: Path, modules: Path) -> None:
    write(project, {"packages/lib/index.js": "new", "packages/tool/index.js": "tool", "elsewhere": "x"})
    write(project.parent / "neighbour", {"index.js": "neighbour"})
    link(modules / "@shop" / "lib", project / "packages" / "lib")
    link(modules / "tool", project / "packages" / "tool")
    link(modules / "neighbour", project.parent / "neighbour")
    link(modules / "built", project / "dist" / "built") if sys.platform != "win32" else None

    with copies.copy(project, gitx.work_tree(project), {"packages/lib/index.js": b"old"}) as copy:
        inside = copy.path / "node_modules"
        assert (inside / "@shop" / "lib" / "index.js").read_text() == "old"
        assert (inside / "tool").resolve() == copy.path / "packages" / "tool"
        assert (inside / "neighbour" / "index.js").read_text() == "neighbour"
        assert (inside / "react").resolve() == Path(os.path.realpath(modules / "react"))
    assert (project / "packages" / "lib" / "index.js").read_text() == "new"


SHOW = """
import importlib
for name in ("shop.cart", "extra.new"):
    try:
        print(importlib.import_module(name).WHERE)
    except ImportError:
        print("nothing")
"""


def environment(project: Path, layout: str) -> Path:
    """An environment with an editable install, as uv and pip write it (`pth`) and as setuptools does it for a flat project (`finder`)."""
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", project / ".venv"], check=True)
    site = next((project / ".venv").glob("[Ll]ib/**/site-packages"))
    source = project / "src"
    if layout == "pth":
        try:  # an older Python reads it in the encoding of the system
            text = f"{source}\n".encode("utf-8" if sys.version_info >= (3, 12, 4) else locale.getencoding())
        except UnicodeEncodeError:
            pytest.skip("this Python cannot find a project in such a folder")
        (site / "_shop.pth").write_bytes(text)
    else:
        mapping = {name: str(source / name) for name in ("shop", "extra")}
        write(site, {"__editable__.shop-1.pth": "import __editable___shop_1_finder; __editable___shop_1_finder.install()\n",
                     "__editable___shop_1_finder.py": f"MAPPING: dict[str, str] = {mapping!r}\n" + FINDER})
    write(site, {"shop-1.dist-info/direct_url.json": '{"dir_info": {"editable": true}}', "other/__init__.py": "x = 1\n"})
    return Path(sys.executable).relative_to(sys.prefix)


FINDER = """
import sys
from importlib.util import spec_from_file_location
from pathlib import Path
class Finder:
    @classmethod
    def find_spec(cls, name, path=None, target=None):
        folder = MAPPING.get(name)
        if folder and Path(folder, "__init__.py").exists():
            return spec_from_file_location(name, Path(folder, "__init__.py"), submodule_search_locations=[folder])
def install():
    sys.meta_path.insert(0, Finder)
"""


@pytest.mark.parametrize("layout", ["pth", "finder"])
def test_an_editable_install_runs_the_code_of_the_copy(project: Path, modules: Path, layout: str) -> None:
    """Also for a package that the copy does not have: the one of the original must not take its place."""
    write(project, {f"src/{name}/__init__.py": "" for name in ("shop", "extra")})
    write(project, {"src/shop/cart.py": "WHERE = 'original'\n", "src/extra/new.py": "WHERE = 'original'\n", "show.py": SHOW})
    python = environment(project, layout)
    before = contents(project / ".venv")
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}

    def shown(program: Path, folder: Path, **more: str) -> list[str]:
        done = subprocess.run([program, "show.py"], cwd=folder, env={**env, **more}, check=True, capture_output=True, text=True)
        return done.stdout.split()

    assert shown(project / ".venv" / python, project) == ["original", "original"]
    overlay = {"src/shop/cart.py": b"WHERE = 'copy'\n", "src/extra/new.py": None, "src/extra/__init__.py": None}
    with copies.copy(project, gitx.work_tree(project), overlay) as copy:
        assert shown(copy.path / ".venv" / python, copy.path) == ["copy", "nothing"]  # some tests start programs without our variables
        assert shown(copy.path / ".venv" / python, copy.path, **copy.env) == ["copy", "nothing"]
        if layout == "pth":  # a command like `shop.exe` knows the Python of the original by its full path
            assert shown(project / ".venv" / python, copy.path, **copy.env)[0] == "copy"
        # `uv sync` and `pip install -e .` take away what an earlier installation of the project brought, file by file
        shutil.rmtree(next((copy.path / ".venv").glob("[Ll]ib/**/shop-1.dist-info")))
        for program in (copy.path / ".venv" / python).parent.iterdir():
            program.unlink()
    assert contents(project / ".venv") == before


def test_a_module_named_like_one_of_python_does_not_break_python(project: Path) -> None:
    write(project, {"src/types.py": "x = 1\n", "lib/app.py": ""})
    with copies.copy(project, gitx.work_tree(project)) as copy:
        assert str(copy.path / "src") not in copy.env["PYTHONPATH"].split(os.pathsep)
        subprocess.run([sys.executable, "-c", "import types; types.ModuleType"], env={**os.environ, **copy.env}, check=True)


def test_variables_that_lead_into_the_project_lead_into_the_copy(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write(project, {"src/types.py": ""})  # so that `src` itself does not count as a source folder
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(project / "lib"), str(tmp_path / "other")]))
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", str(project / ".env-3"))
    monkeypatch.setenv("VIRTUAL_ENV", str(tmp_path / f"{project.name} 2"))  # begins with the same letters
    with copies.copy(project, gitx.work_tree(project)) as copy:
        assert copy.env["PYTHONPATH"].split(os.pathsep) == [str(copy.path / "lib"), str(tmp_path / "other"), str(copy.path)]
        assert copy.env["UV_PROJECT_ENVIRONMENT"] == str(copy.path / ".env-3")
        assert "VIRTUAL_ENV" not in copy.env


def test_a_suite_in_the_copy_keeps_its_own_settings(project: Path) -> None:
    write(project, {"show.py": "import os; print(os.environ['PYTHONPATH'].split(os.pathsep)); print(os.environ['MODE'], os.getcwd())"})
    suite = Suite("command", command=f'"{sys.executable}" ../show.py', cwd="src", env=("PYTHONPATH=helpers", "MODE=test", "PYTHONUTF8=1"))
    with copies.copy(project, gitx.work_tree(project)) as copy:
        run = copy.run(suite, timeout=60)
        assert run.ok, run.output
        assert "'helpers', " in run.output.partition(repr(str(copy.path)))[0]  # a run around this test puts its own folder first
        assert run.output.rstrip().endswith(f"test {copy.path / 'src'}")


def test_the_project_under_another_name(project: Path, modules: Path, tmp_path: Path) -> None:
    """A mapped drive, a junction, a symlink: links and paths still lead from the copy into the copy."""
    write(project, {"packages/lib/index.js": "new"})
    link(tmp_path / "other name", project)
    link(modules / "lib", tmp_path / "other name" / "packages" / "lib")
    before = contents(project / "node_modules")
    with copies.copy(tmp_path / "other name", gitx.work_tree(project), {"packages/lib/index.js": b"old"}) as copy:
        assert (copy.path / "node_modules" / "lib" / "index.js").read_text() == "old"
        assert (copy.path / "node_modules" / "react" / "index.js").read_text() == "react"
    assert contents(project / "node_modules") == before


def test_a_submodule_is_a_dependency(project: Path, first_commit: Path) -> None:
    shutil.copytree(first_commit, project / "libs" / "sub")
    subprocess.run(["git", "-c", "advice.addEmbeddedRepo=false", "add", "libs/sub"], cwd=project, check=True, capture_output=True)
    with copies.copy(project, gitx.work_tree(project)) as copy:
        assert (copy.path / "libs" / "sub" / "src" / "app.py").is_file()
        assert copy.missing == []
    assert (project / "libs" / "sub" / "src" / "app.py").is_file()
