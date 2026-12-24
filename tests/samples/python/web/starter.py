"""Starts the server as a program of its own, as the reloaders of web frameworks do."""

import subprocess
import sys
from pathlib import Path

subprocess.run([sys.executable, Path(__file__).with_name("server.py")])
