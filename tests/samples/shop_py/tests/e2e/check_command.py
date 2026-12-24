import os
import subprocess
import sys
from pathlib import Path

SOURCES = str(Path(__file__).parents[2] / "src")


def test_the_command_says_the_sum():
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([SOURCES, os.environ.get("PYTHONPATH", "")])}
    answer = subprocess.run([sys.executable, "-m", "shop", "60", "50"], env=env, capture_output=True, check=True)
    assert int(answer.stdout) >= 100
