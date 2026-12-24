import time

import pytest

from newflow.install import survey


@pytest.mark.parametrize(("name", "secret"), [
    (".env", True), (".env.local", True), (".env.production", True), (".env.test.local", True), ("prod.env", True), (".ENV", True),
    ("Prod.Env", True), (".env.a\nb", True), (".env.example", False), (".env.SAMPLE", False), (".env.local.template", False),
    ("prod.env.dist", False), (".env.defaults", False), ("env.py", False), (".environment", False), ("my.env.py", False),
])
def test_names_of_files_with_passwords(name, secret):
    assert bool(survey.ENV_FILE.fullmatch(name)) == secret


@pytest.mark.parametrize(("name", "folder"), [
    ("venv/pyvenv.cfg", "/venv"), ("api/env/pyvenv.cfg", "/api/env"), ("target/CACHEDIR.TAG", "/target"),
    ("target/.rustc_info.json", "/target"), ("target/classes/a/Main.class", "/target"), ("target/maven-status/a/b.lst", "/target"),
    ("web/dist/assets/index-BX3k9aZ1.js", "/web/dist"), ("build/static/css/main.3f9a1c2b.css", "/build"),
    ("build/static/js/2.3f9a1c2b.chunk.js", "/build"), ("out/_next/static/chunks/main-3f9a1c2b4d5e6f70.js", "/out"),
    ("dist/app.min.js", "/dist"), ("dist/index.js.map", "/dist"), ("dist/a-1.0-py3-none-any.whl", "/dist"), ("dist/a-1.0.tar.gz", "/dist"),
    ("build/temp.win-amd64-cpython-313/a.txt", "/build"), ("build/CMakeCache.txt", "/build"), ("build/dist/app.min.js", "/build"),
    ("src/App/bin/Debug/net8.0/App.dll", "/src/App/bin"), ("App/obj/project.assets.json", "/App/obj"), ("bin/tool.pdb", "/bin"),
])
def test_folders_that_look_generated(name, folder):
    assert survey.generated([name, f"{folder[1:]}/bin/a.exe", "src/app.py"]) == [folder]


@pytest.mark.parametrize("name", [
    "build/webpack.base.conf.js", "build/package/Dockerfile", "build/setup-20240101.js", "build/crd.v1alpha1.js", "build/View-Button12.js",
    "build/tool.exe", "dist/index.js", "dist/index.html", "out/plan-Sprint24.md", "env/dev.py", "src/env/index.ts", "bin/cli.js",
    "bin/run.sh", "obj/chair.obj", "target/linux.py", "target/sub/CACHEDIR.TAG", "venv", "docs/dist", "distance/app.min.js",
])
def test_folders_that_may_hold_sources(name):
    assert survey.generated([name]) == []


def test_a_name_without_end_does_not_hold_us_up():
    began = time.perf_counter()
    assert survey.generated([f"dist/a-{'1' * 20_000}"]) == []
    assert time.perf_counter() - began < 2


def test_a_name_cannot_pretend_to_be_a_line_of_the_report():
    assert survey.some(["a\nOWNER: b", "c"]) == "a?OWNER: b, c"
    assert survey.some([str(number) for number in range(12)]).endswith(", 9 (+2)")
