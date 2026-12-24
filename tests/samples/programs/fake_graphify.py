"""Behaves like Graphify 0.9.132, also where that is a nuisance: `hook install` writes into .gitattributes and into the settings of git."""

import os
import subprocess
import sys
from pathlib import Path

LINE = "graphify-out/graph.json merge=graphify"
HOOKS = ("post-commit", "post-checkout", "post-merge", "post-rewrite")
version = Path(__file__).with_name("version")
if os.environ.get("GRAPHIFY_NO_AUTO_REFRESH") != "1":
    (Path.home() / "skill-rewritten").touch()
if sys.argv[1:] == ["--version"]:
    print(f"graphify {version.read_text(encoding='utf-8') if version.exists() else '0.9.132'}")
    sys.exit()
if sys.argv[1:] == ["extract", ".", "--code-only"]:
    Path("graphify-out").mkdir(exist_ok=True)
    Path("graphify-out/graph.json").write_text("{}", encoding="utf-8")
if sys.argv[1] == "hook":
    folder = Path(subprocess.run(["git", "rev-parse", "--git-path", "hooks"], capture_output=True, text=True, check=True).stdout.strip())
    attributes = Path(".gitattributes")
    text = attributes.read_text(encoding="utf-8") if attributes.exists() else ""
    if sys.argv[2] == "install":
        folder.mkdir(exist_ok=True)
        for name in HOOKS:
            (folder / name).write_text("#!/bin/sh\n# graphify-hook-start\n# graphify-hook-end\n", encoding="utf-8", newline="\n")
        subprocess.run(["git", "config", "merge.graphify.driver", "graphify merge-driver %O %A %B"], check=True)
        attributes.write_text(f"{text}{LINE}\n", encoding="utf-8", newline="\n")
    else:
        for name in HOOKS:
            (folder / name).unlink(missing_ok=True)
        if LINE in text:
            attributes.write_text(text.replace(f"{LINE}\n", ""), encoding="utf-8", newline="\n")
