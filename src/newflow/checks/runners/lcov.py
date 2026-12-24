"""Lines out of an LCOV report."""

from pathlib import Path

from newflow.checks.runners import repo_path


def read(file: Path, where: Path, cwd: Path) -> tuple[dict[str, set[int]], dict[str, set[int]]]:
    """Executed and executable lines of the files inside the project. A file may come several times, for example once per test."""
    executed: dict[str, set[int]] = {}
    executable: dict[str, set[int]] = {}
    name = None
    for line in file.read_text(encoding="utf-8", errors="replace").splitlines():
        key, _, value = line.strip().partition(":")
        if key == "SF":
            name = repo_path(where, cwd, value)
            if name:
                executed.setdefault(name, set())
                executable.setdefault(name, set())
        elif key == "DA" and name:
            number, _, count = value.partition(",")
            if number.isdecimal():
                executable[name].add(int(number))
                if count.lstrip("0")[:1].isdigit():
                    executed[name].add(int(number))
    return executed, executable
