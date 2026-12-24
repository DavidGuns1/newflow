"""`python -m newflow`"""

import sys

if not sys.flags.safe_path:
    del sys.path[0]  # the current folder: a project file named like a standard module would be executed

from newflow.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
