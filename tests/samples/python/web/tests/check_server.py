import multiprocessing
import os
import signal
import subprocess
import sys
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


def test_terminate():
    started("server.py").terminate()


def test_kill():
    started("server.py").kill()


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
    process.kill()


def test_child_of_a_child():
    started("starter.py").terminate()  # and the server goes on, until the whole run ends


def test_own_path():
    own = str(ROOT) if WINDOWS else ROOT  # elsewhere a Path is allowed as well
    started("server.py", env={**os.environ, "PYTHONPATH": own}).kill()


@pytest.mark.parametrize("number", range(10))
def test_busy(number):
    started("server.py", "busy").terminate()


def test_forgotten():  # the last one: it runs until the whole run ends, which is now
    started("server.py")
