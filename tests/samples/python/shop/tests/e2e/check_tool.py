import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]


@pytest.mark.parametrize("folder", ["inside", "outside"])
def test_tool_from_another_folder(folder, tmp_path):
    cwd = ROOT / "tests" if folder == "inside" else tmp_path
    done = subprocess.run([sys.executable, ROOT / "tool.py", "2", "3"], cwd=cwd, capture_output=True, text=True, check=True)
    assert done.stdout == "5\n"
