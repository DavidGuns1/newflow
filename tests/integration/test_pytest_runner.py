"""Small real projects run their own pytest here: which tests ran, which failed, which source lines they executed."""

import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from newflow import proc
from newflow.checks import runners
from newflow.checks.runners import pytest as pytest_runner
from newflow.config import Suite

SAMPLES = Path(__file__).parents[1] / "samples" / "python"  # their tests are check_*.py, so the run of the kit does not take them
ADD = "tests/unit/check_calc.py::test_add"
ONE = r"tests/unit/check_calc.py::test_describe[\u043e\u0434\u0438\u043d]"
TWO = "tests/unit/check_calc.py::test_describe[a::b [c]]"
RUSSIAN = "tests/unit/check_calc.py::TestСкидка::test_русское_имя"
LATER = "tests/unit/check_calc.py::test_later"
INSIDE = "tests/e2e/check_tool.py::test_tool_from_another_folder[inside]"
OUTSIDE = "tests/e2e/check_tool.py::test_tool_from_another_folder[outside]"


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "Мой проект"
    folder.mkdir()
    return folder


@pytest.fixture
def shop(root):
    return Path(shutil.copytree(SAMPLES / "shop", root, dirs_exist_ok=True))


def write(root, **files):
    for name, text in files.items():
        file = root / f"{name.replace('__', '/')}.py"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(textwrap.dedent(text), encoding="utf-8")


def start(where, *paths, coverage=False, only=(), stop_first=False, timeout=300, env=None, **settings):
    suite = Suite("pytest", paths=paths, **{"python": sys.executable, **settings})
    return runners.run(suite, where, coverage=coverage, only=only, stop_first=stop_first, timeout=timeout, env=env or {})


def statuses(run):
    return {case.id: case.status for case in run.cases}


# --- what ran and what it executed -----------------------------------------------------------------------------------


def test_which_tests_ran_and_which_lines_they_executed(shop):
    run = start(shop, "tests", coverage=True)

    assert (run.ok, run.broken) == (True, "")
    ran = dict.fromkeys([ADD, ONE, TWO, RUSSIAN, INSIDE, OUTSIDE], "passed")
    assert statuses(run) == {**ran, LATER: "skipped"}
    assert {case.id: case.message for case in run.cases if case.message} == {LATER: "Skipped: not today"}

    assert run.executed["calc.py"] == {3, 6, 7, 8, 11, 12, 13, 14, 15, 18}  # 12 to 15 are one statement
    assert run.executable["calc.py"] == run.executed["calc.py"] | {19, 20, 21}
    assert run.executed["tool.py"] == run.executable["tool.py"] == {3, 4, 6, 9, 10, 11, 14, 15}  # only ever a process of its own
    assert (run.executed["unused.py"], run.executable["unused.py"]) == (set(), {4, 5})
    assert set(run.executable) == {"calc.py", "tool.py", "unused.py", "tests/unit/check_calc.py", "tests/e2e/check_tool.py"}

    assert run.by_line["calc.py"][7] == {ADD, RUSSIAN, INSIDE, OUTSIDE}
    assert run.by_line["calc.py"][13] == {ONE, TWO}
    assert run.by_line["calc.py"][3] == set(ran)  # executed by the import, so every test may depend on it
    assert run.by_line["tool.py"][10] == {INSIDE, OUTSIDE}
    assert 20 not in run.by_line["calc.py"]


def test_a_file_that_no_test_loads_costs_time_only_when_it_is_asked_for(shop):
    def lines(*wanted):
        run = runners.run(Suite("pytest", paths=("tests",), python=sys.executable), shop, coverage=True, timeout=300, wanted=wanted)
        assert run.ok, run.output
        return run
    run = lines("calc.py", "gone.py", "README.md")
    assert "unused.py" not in run.executable
    assert {"calc.py", "tool.py"} <= set(run.executable), "what a test has loaded is always known"
    assert (run.executed["calc.py"], "gone.py" in run.executable) == (lines("unused.py").executed["calc.py"], False)
    run = lines("unused.py")
    assert (run.executed["unused.py"], run.executable["unused.py"]) == (set(), {4, 5})


@pytest.mark.parametrize(("only", "ran"), [
    ([TWO], [TWO]),
    ([RUSSIAN, ADD], [ADD, RUSSIAN]),
    (["tests/unit/check_calc.py::test_describe"], [ONE, TWO]),
    (["tests/unit/gone.py::test_gone"], []),
])
def test_only_runs_exactly_these_tests(shop, only, ran):
    run = start(shop, "tests", only=only)
    assert [case.id for case in run.cases] == ran
    assert (run.ok, run.broken) == (bool(ran), "")
    assert run.executed is run.executable is run.by_line is None


def test_a_shared_fixture_belongs_to_every_test(root):
    write(root, app="def make():\n    return {'a': 1, 'b': 2}\n", test_app="""
        import pytest
        import app

        @pytest.fixture(scope="module")
        def made():
            return app.make()

        def test_a(made):
            assert made["a"] == 1

        def test_b(made):
            assert made["b"] == 2
    """)
    run = start(root, coverage=True)
    assert run.by_line["app.py"][2] == {"test_app.py::test_a", "test_app.py::test_b"}


def test_ids_and_paths_start_at_the_project_not_at_the_folder_of_the_suite(root):
    (root / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    write(root, backend__lib="def one():\n    return 1\n", shared="def two():\n    return 2\n",
          backend__tests__test_lib="""
              import sys
              sys.path.append("..")
              import lib, shared

              def test_one():
                  assert lib.one() == 1

              def test_two():
                  assert shared.two() == 2
          """, backend__tests__old__test_old="def test_old():\n    assert False\n")
    run = start(root, "tests", cwd="backend", exclude=("tests/old",), coverage=True)
    one, two = "backend/tests/test_lib.py::test_one", "backend/tests/test_lib.py::test_two"
    assert (run.broken, statuses(run)) == ("", {one: "passed", two: "passed"})
    assert (run.by_line["backend/lib.py"][2], run.by_line["shared.py"][2]) == ({one}, {two})
    assert statuses(start(root, "tests", cwd="backend", only=[two])) == {two: "passed"}


def test_a_server_that_its_test_terminates(root):
    write(root, server="""
        import time
        print("ready", flush=True)
        time.sleep(600)
    """, test_a="""
        import subprocess, sys

        def test_server():
            server = subprocess.Popen([sys.executable, "server.py"], stdout=subprocess.PIPE)
            assert server.stdout.readline().strip() == b"ready"
            server.terminate()
            server.wait()
    """)
    run = start(root, coverage=True)
    assert (run.ok, run.executed["server.py"] - {4}) == (True, {2, 3})  # the end may come before the last line begins


@pytest.fixture
def period(tmp_path, monkeypatch):
    """Changes how often a program writes down its lines. With a long time only those are there that somebody has asked for."""
    def change(seconds):
        data = Path(shutil.copytree(pytest_runner.DATA, tmp_path / "data"))
        text = (data / "sitecustomize.py").read_text(encoding="utf-8")
        assert "\nPERIOD = 0.1\n" in text
        (data / "sitecustomize.py").write_text(text.replace("\nPERIOD = 0.1\n", f"\nPERIOD = {seconds}\n"), encoding="utf-8")
        monkeypatch.setattr(pytest_runner, "DATA", data)
        return data

    return change


def test_every_way_to_stop_a_server_keeps_the_lines_of_its_requests(root, period):
    shutil.copytree(SAMPLES / "web", root, dirs_exist_ok=True)
    period(0.5)
    run = start(root, "tests", coverage=True)
    assert [f"{case.id}: {case.message}" for case in run.cases if case.status == "failed"] == []
    assert (run.ok, run.broken) == (True, "")
    ran = {name for name, status in statuses(run).items() if status == "passed"}
    assert len(ran) == (17 if proc.WINDOWS else 16)
    lost = {line: ran - run.by_line["server.py"].get(line, set()) for line in range(11, 16)}
    assert lost == dict.fromkeys(range(11, 16), set())  # do_GET, in the program of every single test
    assert not run.executed["server.py"] & {18}  # do_POST


@pytest.mark.skipif(proc.WINDOWS, reason="a program there cannot make a copy of itself")
def test_a_program_that_copies_itself_or_closes_every_file(root):
    write(root, copies="""
        import os, time
        child = os.fork()
        if child:
            print(child, flush=True)
            os._exit(0)
        time.sleep(600)
    """, closes="""
        import os, time
        os.closerange(3, 30)
        with open("mine.txt", "w") as mine:  # and it gets the number of the file that says that we live
            mine.write("mine")
            mine.flush()
            if not os.fork():
                mine.write(" and of my child")
                mine.flush()
                os._exit(0)
            os.wait()
            time.sleep(0.5)  # long enough to answer the question of the first test
            print("ready", flush=True)
            time.sleep(600)
    """, test_a="""
        import os, signal, subprocess, sys, time
        from pathlib import Path

        def test_copies():
            program = subprocess.Popen([sys.executable, "copies.py"], stdout=subprocess.PIPE)
            child = int(program.stdout.readline())
            program.wait()
            began = time.monotonic()
            os.kill(child, signal.SIGKILL)
            assert time.monotonic() - began < 5, "somebody has waited for an answer of the parent, who is gone"

        def test_closes():
            program = subprocess.Popen([sys.executable, "closes.py"], stdout=subprocess.PIPE)
            assert program.stdout.readline() == b"ready\\n"
            program.kill()
            assert Path("mine.txt").read_text() == "mine and of my child"
    """)
    run = start(root, coverage=True)
    assert (run.ok, run.broken) == (True, ""), run.output
    assert {2, 3, 4, 5, 6, 7} <= run.executed["copies.py"]
    assert set(range(2, 13)) <= run.executed["closes.py"]  # not surely what came after its pause: nobody can ask this one


@pytest.mark.skipif(proc.WINDOWS, reason="no signal there holds a program")
def test_a_program_that_hangs_is_waited_for_once(root):
    """And not at the end of every other one: a suite stops hundreds of them. A short sleep may take four times as long, as on macOS."""
    write(root, server="""
        import time
        print("ready", flush=True)
        time.sleep(600)
    """, test_a="""
        import os, signal, subprocess, sys, time
        import newflow_context
        newflow_context.sleep = lambda seconds: time.sleep(4 * seconds)

        def started():
            server = subprocess.Popen([sys.executable, "server.py"], stdout=subprocess.PIPE)
            assert server.stdout.readline().strip() == b"ready"
            return server

        def test_stops():
            hangs, others = started(), [started() for _ in range(3)]
            os.kill(hangs.pid, signal.SIGSTOP)
            began = time.monotonic()
            for other in others:
                other.kill()
            assert 4 < time.monotonic() - began < 9
            hangs.kill()
    """)
    run = start(root, coverage=True)
    assert [case.message for case in run.cases] == [""]


def test_a_program_that_ends_by_itself_notices_nothing(root, period):
    data = period(600)  # whoever waits for the thread now waits for ten minutes
    write(root, own__sitecustomize="import builtins\nbuiltins.own = 'loaded'\n", program="""
        import os, threading
        if hasattr(os, "fork") and not os.fork(): os._exit(0)
        print(own, threading.active_count())
        raise SystemExit(3)
    """, test_a="""
        import subprocess, sys

        def test_program():
            done = subprocess.run([sys.executable, "program.py"], capture_output=True, text=True, timeout=100)
            assert (done.returncode, done.stdout, done.stderr) == (3, "loaded 1\\n", "")
    """)
    places = [str(data), str(root / "own")]  # the first one as in a run inside of another run: our file is on the path twice
    run = start(root, coverage=True, env={"PYTHONPATH": os.pathsep.join(places)})
    assert (run.ok, run.broken, run.executed["program.py"]) == (True, "", {2, 3, 4, 5}), run.output


def test_a_run_inside_of_a_run(root):
    """As in the tests of this kit. Each run keeps its own list of tests, its own log and its own lines."""
    write(root, inner__app="def pay():\n    return 1\n", inner__test_b="""
        import subprocess, sys

        def test_b():
            subprocess.run([sys.executable, "-c", "import app; app.pay()"], check=True)

        def test_c():
            assert False
    """, test_a="""
        import sys
        from pathlib import Path
        from newflow.checks import runners
        from newflow.config import Suite

        def test_a():
            inner = Path("inner").resolve()
            run = runners.run(Suite("pytest", paths=("test_b.py",), python=sys.executable), inner, coverage=True, timeout=300,
                              env={"PYTHONPATH": str(inner)})
            assert {case.id: case.status for case in run.cases} == {"test_b.py::test_b": "passed", "test_b.py::test_c": "failed"}
            assert (run.broken, run.by_line["app.py"][2]) == ("", {"test_b.py::test_b"})
    """)
    run = start(root, "test_a.py", coverage=True)
    assert ([case.message for case in run.cases], run.broken, statuses(run)) == ([""], "", {"test_a.py::test_a": "passed"})
    assert run.executed["test_a.py"] == {2, 3, 4, 5, *range(7, 13)}


@pytest.mark.parametrize(("last", "code", "said"), [
    ('["test_a", {"FILE": [3', 0, ""),
    ('["test_a", {"FI["test_b", {"FILE": [3]}]\n', 0, ""),
    ('"AttributeError: no such thing"\n', 1, "AttributeError: no such thing"),
], ids=["stopped while it wrote", "and the next program has its number", "a coverage that works differently"])
def test_lines_that_a_stopped_program_wrote_down(root, last, code, said):
    write(root, app="def pay():\n    a = 1\n    return a\n")
    (root / "run").mkdir()
    app = str(root / "app.py").replace("\\", "\\\\")
    (root / "run" / "rc").write_text(pytest_runner.SETTINGS, encoding="utf-8")
    (root / "run" / "files").write_text("[]", encoding="utf-8")
    (root / "run" / "lines-1").write_text(f'["test_a", {{"{app}": [1, 2]}}]\n{last.replace("FILE", app)}', encoding="utf-8")
    command = [sys.executable, pytest_runner.DATA / "coverage_lines.py", root / "run", os.path.realpath(root)]
    done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8")
    assert (done.returncode, said in done.stderr) == (code, True)
    if not code:
        found = json.loads((root / "run" / "lines").read_text(encoding="utf-8"))
        assert [(lines["executed"], lines["tests"]) for lines in found.values()] == [([1, 2], [[["test_a"], [1, 2]]])]


def test_lines_marked_as_not_worth_testing_still_count(root):
    write(root, app="def pay():  # pragma: no cover\n    return 1\n", test_app="import app\ndef test_app():\n    assert app\n")
    run = start(root, coverage=True)
    assert (run.executed["app.py"], run.executable["app.py"]) == ({1}, {1, 2})


# --- failures --------------------------------------------------------------------------------------------------------


def test_a_failure_arrives_with_its_place_and_message(root):
    write(root, test_a="""
        import pytest

        def test_good():
            pass

        def test_bad():
            assert 1 + 1 == 3, "не сходится"

        @pytest.fixture
        def broken():
            yield
            raise RuntimeError("no way to clean up")

        def test_teardown(broken):
            pass
    """)
    run = start(root, coverage=True)
    assert (run.ok, run.broken) == (False, "")
    assert statuses(run) == {"test_a.py::test_good": "passed", "test_a.py::test_bad": "failed", "test_a.py::test_teardown": "failed"}
    messages = {case.id: case.message for case in run.cases}
    assert messages["test_a.py::test_bad"].startswith("test_a.py:8: AssertionError: не сходится")
    assert "no way to clean up" in messages["test_a.py::test_teardown"]
    assert "не сходится" in run.output
    assert 5 in run.executed["test_a.py"]  # a failure from before the installation must not hide the lines

    first = start(root, stop_first=True)
    assert statuses(first) == {"test_a.py::test_good": "passed", "test_a.py::test_bad": "failed"}


def test_the_place_of_a_failure_is_the_line_of_the_test(root):
    write(root, helper="def check(value):\n    raise ValueError(value)\n", test_a="""
        import os, unittest
        from helper import check

        class TestOld(unittest.TestCase):
            def test_equal(self):
                os.chdir("..")
                self.assertEqual(1, 2)

            def test_helper(self):
                check("wrong")
    """)
    assert [case.message for case in start(root).cases] == ["test_a.py:8: AssertionError: 1 != 2", "helper.py:2: ValueError: wrong"]


@pytest.mark.parametrize("paths", [("tests/nowhere",), ("empty",), ()])
def test_no_tests_is_not_ok_and_not_broken(root, paths):
    (root / "empty").mkdir()
    run = start(root, *paths)
    assert (run.ok, run.cases, run.broken) == (False, [], "")
    assert run.output


def test_a_file_that_cannot_be_loaded(root):
    write(root, bad__test_bad="def test_bad(:\n    pass\n", test_good="def test_good():\n    pass\n")
    alone = start(root, "bad")
    assert (alone.ok, statuses(alone)) == (False, {"bad/test_bad.py": "failed"})
    assert "bad/test_bad.py" in alone.broken
    assert "SyntaxError" in alone.broken

    beside = start(root)
    assert (beside.ok, beside.broken) == (False, "")  # the others were tested all the same
    assert statuses(beside) == {"bad/test_bad.py": "failed", "test_good.py::test_good": "passed"}


def test_a_conftest_that_raises(root):
    write(root, conftest="raise RuntimeError('нет базы')\n", test_a="def test_a():\n    pass\n")
    run = start(root, coverage=True)
    assert (run.ok, run.cases) == (False, [])
    assert "conftest.py" in run.broken
    assert "нет базы" in run.broken


def test_a_process_that_dies_names_the_test_and_keeps_the_others(root):
    write(root, test_a="import os\ndef test_good():\n    pass\ndef test_dies():\n    os._exit(3)\n")
    run = start(root, coverage=True)
    assert (run.ok, statuses(run)) == (False, {"test_a.py::test_good": "passed", "test_a.py::test_dies": "failed"})
    assert "code 3" in run.cases[-1].message


# --- time limit ------------------------------------------------------------------------------------------------------


def test_a_hanging_test_is_stopped_and_named(root):
    write(root, test_slow="""
        import subprocess, sys, time
        from pathlib import Path

        def test_quick():
            pass

        def test_hangs():
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
            Path("child").write_text(str(child.pid))
            time.sleep(600)
    """)
    for limit in (5, 20, 80):  # a busy machine may need longer than the first ones to reach the test
        run = start(root, timeout=limit)
        if (root / "child").exists():
            break
    assert (run.ok, statuses(run)) == (False, {"test_slow.py::test_quick": "passed", "test_slow.py::test_hangs": "failed"})
    assert f"{limit} s" in run.cases[-1].message
    assert not proc.alive(int((root / "child").read_text()))


@pytest.mark.parametrize(("text", "ran", "reason"), [
    ("def test_a():\n    threading.Thread(target=time.sleep, args=(600,)).start()\n", {"test_a.py::test_a": "passed"},
     "their process did not end"),
    ("time.sleep(600)\n", {}, "loading test_a.py did not end"),
], ids=["at the end", "while loading"])
def test_a_process_that_hangs_outside_of_a_test(root, text, ran, reason):
    write(root, test_a=f"import threading, time\n{text}")
    for limit in (4, 20, 80):
        run = start(root, timeout=limit)
        if reason in run.broken:
            break
    assert (run.ok, statuses(run)) == (False, ran)
    assert f"{reason} within {limit} s" in run.broken


# --- the project's own settings and environment ----------------------------------------------------------------------


def test_options_of_the_project_that_would_disturb_are_off(root):
    (root / "pytest.ini").write_text("[pytest]\naddopts = -p like_cov --cov=. -x --color=yes\n    -n 2 --dist load --tx 2*popen\n",
                                     encoding="utf-8")
    write(root, like_cov="""
        import pytest  # does what pytest-cov does: it looks at the options before anybody else can change them

        def pytest_addoption(parser):
            parser.addoption("--cov", dest="cov_source", action="append", default=[])
            parser.addoption("--no-cov", dest="no_cov", action="store_true")

        @pytest.hookimpl(tryfirst=True)
        def pytest_load_initial_conftests(early_config):
            options = early_config.known_args_namespace
            if options.cov_source and not options.no_cov:
                raise pytest.UsageError("two measurements at once")
    """, test_a="""
        import os

        def test_one():
            print("\\x1b[38:5:9mкрасный\\x1b[0m")
            assert "PYTEST_XDIST_WORKER" in os.environ

        def test_two():
            assert "PYTHONUTF8" in os.environ or "PYTHONIOENCODING" in os.environ
    """)
    run = start(root, coverage=True)
    assert (run.broken, statuses(run)) == ("", {"test_a.py::test_one": "failed", "test_a.py::test_two": "failed"})
    assert "красный" in run.output
    assert "\x1b" not in run.output


def test_five_megabytes_of_output(root):
    write(root, test_a="def test_a():\n    print('0123456789' * 500_000)\n")
    (root / "pytest.ini").write_text("[pytest]\naddopts = -s\n", encoding="utf-8")
    run = start(root, coverage=True)
    assert (run.ok, statuses(run)) == (True, {"test_a.py::test_a": "passed"})
    assert len(run.output) > 5_000_000


def test_environment_and_commands_before_the_tests(root):
    write(root, make="import os\nopen('made', 'w').write(os.environ['WHO'])\n", library__helper="NAME = 'helper'\n", test_a="""
        import os
        import helper

        def test_a():
            assert open("made").read() == os.environ["WHO"] == "caller"
            assert os.environ["KIND"] == "suite"
    """)
    settings = {"env": ("WHO=suite", "KIND=suite", f"PYTHONPATH={root / 'library'}"), "before": (f'"{sys.executable}" make.py',)}
    suite = Suite("pytest", python=sys.executable, **settings)
    run = runners.run(suite, root, coverage=False, timeout=300, env={"WHO": "caller"})
    assert (run.ok, run.broken) == (True, "")


    (root / "made").unlink()
    write(root, make="raise SystemExit('нет сборки')\n")
    run = runners.run(suite, root, coverage=False, timeout=300, env={"WHO": "caller"})
    assert (run.ok, run.cases) == (False, [])
    assert "make.py" in run.broken


@pytest.mark.skipif(sys.prefix == sys.base_prefix, reason="this Python has no environment of its own")
def test_commands_of_an_environment_that_is_not_activated(root):
    write(root, test_a="import shutil\ndef test_a():\n    assert shutil.which('python')\n")
    assert start(root, env={"PATH": str(root)}).ok


# --- a Python without the tools --------------------------------------------------------------------------------------


@pytest.mark.parametrize("coverage", [True, False])
def test_missing_packages_are_named_with_the_command_that_installs_them(root, coverage):
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", root / ".venv"], check=True)
    write(root, test_a="def test_a():\n    pass\n")
    run = start(root, python="", coverage=coverage)
    assert (run.ok, run.cases) == (False, [])
    program = ".venv/Scripts/python.exe" if proc.WINDOWS else ".venv/bin/python"
    assert f'uv pip install --python {program} pytest "coverage>=7.10.3"' in run.broken


def test_a_project_without_a_python_of_its_own_gets_one(root, monkeypatch):
    """A real model was told to put pytest into the Python that every project of the computer uses. Settings may ask for just that."""
    write(root, test_a="def test_a():\n    pass\n")
    monkeypatch.setattr(proc, "run", lambda *args, **more: proc.Result(1, "No module named pytest", 0.1, False))
    assert 'Run: uv venv, then uv pip install pytest "coverage>=7.10.3"' in start(root, python="").broken
    assert start(root, python="python").broken.endswith('Run: uv pip install --python python pytest "coverage>=7.10.3"')


def test_a_coverage_that_cannot_measure_other_processes_is_too_old(root):
    write(root, old__sitecustomize="import coverage\ncoverage.version_info = (7, 10, 2, 'final', 0)\n", test_a="def test_a():\n    pass\n")
    run = start(root, coverage=True, env={"PYTHONPATH": str(root / "old")})
    assert not run.ok
    assert "coverage 7.10.2" in run.broken
    assert run.broken.partition("Run: uv pip install --python ")[2].endswith(' pytest "coverage>=7.10.3"')


def test_a_python_that_does_not_exist(root):
    write(root, test_a="def test_a():\n    pass\n")
    run = start(root, python="no-such-python")
    assert (run.ok, run.cases) == (False, [])
    assert "no-such-python" in run.broken
