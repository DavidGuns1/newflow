import json
import multiprocessing
import os
import signal
import subprocess
import sys
import time
from http.client import HTTPConnection
from pathlib import Path

import pytest
import server

ROOT = Path(__file__).parents[1]
WINDOWS = os.name == "nt"


def request(port):
    connection = HTTPConnection("127.0.0.1", port, timeout=60)
    connection.request("GET", "/")
    assert connection.getresponse().read() == b"hello"


def started(*command, **settings):
    program = subprocess.Popen([sys.executable, *command], stdout=subprocess.PIPE, **settings)
    request(int(program.stdout.readline()))
    return program


def written_down():
    """Whether a program of this test has already saved the line that answers the request."""
    test = os.environ["PYTEST_CURRENT_TEST"].partition(" ")[0]
    folder = Path(os.environ["PYTHONPATH"].partition(os.pathsep)[0])
    records = [json.loads(line) for file in folder.glob("lines-*") for line in file.read_text().splitlines()]
    return any(context == test and name.endswith("server.py") and 14 in numbers
               for context, lines in records for name, numbers in lines.items())


def before_a_hard_stop():
    if not WINDOWS:  # only there a program is asked for its last lines, elsewhere it keeps what it has written down by itself
        for _ in range(400):
            if written_down():
                return
            time.sleep(0.05)
        pytest.fail("the program writes nothing down while it runs")


def test_terminate():
    started("server.py").terminate()


def test_kill():
    program = started("server.py")
    before_a_hard_stop()
    program.kill()


@pytest.mark.skipif(not WINDOWS, reason="a signal of Windows")
def test_break():
    program = started("server.py", creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    program.send_signal(signal.CTRL_BREAK_EVENT)
    program.wait()


def test_multiprocessing():
    here, there = multiprocessing.Pipe()
    process = multiprocessing.Process(target=server.serve, args=(there.send,), daemon=True)  # a red test does not wait for it
    process.start()
    request(here.recv())
    before_a_hard_stop()
    process.kill()


def test_child_of_a_child():
    program = started("starter.py")
    before_a_hard_stop()
    program.terminate()  # and the server goes on, until the whole run ends


def test_own_path():
    own = str(ROOT) if WINDOWS else ROOT  # elsewhere a Path is allowed as well
    program = started("server.py", env={**os.environ, "PYTHONPATH": own})
    before_a_hard_stop()
    program.kill()


@pytest.mark.parametrize("number", range(10))
def test_busy(number):
    started("server.py", "busy").terminate()
