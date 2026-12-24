"""Run a command with a separate home folder, so that no tool can touch the real one.

usage: python tools/sandbox.py [--home DIR] -- <command> [arguments]

Without --home a temporary folder is used and removed afterwards. Package caches stay shared: they hold downloads only.
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# Only these pass from the caller's environment: anything else could carry a login or point back to the real home.
KEEP = {
    "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "OS", "TEMP", "TMP", "TMPDIR", "TERM", "LANG", "TZ", "CI",
    "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432",
    "COMMONPROGRAMFILES", "COMMONPROGRAMFILES(X86)", "SSL_CERT_FILE", "SSL_CERT_DIR",
    "NEWFLOW_SOURCE_ECC", "NEWFLOW_SOURCE_PONYTAIL", "NEWFLOW_GRAPHIFY", "NEWFLOW_DEBUG",
}
GITCONFIG = """[user]
\tname = Test
\temail = test@example.invalid
[init]
\tdefaultBranch = main
[core]
\tautocrlf = false
[maintenance]
\tauto = false
[gc]
\tauto = 0
"""  # the last two: git would work on in the background, in a folder that a test copies or deletes at that moment


def caches() -> dict[str, str]:
    """Where downloads are kept now, before the home folder is replaced."""
    home = Path.home()
    if os.name == "nt":
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        roaming = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
        places = {"UV_CACHE_DIR": local / "uv" / "cache", "UV_PYTHON_INSTALL_DIR": roaming / "uv" / "python",
                  "npm_config_cache": local / "npm-cache", "PLAYWRIGHT_BROWSERS_PATH": local / "ms-playwright"}
    else:
        browsers = home / ("Library/Caches" if sys.platform == "darwin" else ".cache") / "ms-playwright"
        places = {"UV_CACHE_DIR": home / ".cache" / "uv", "UV_PYTHON_INSTALL_DIR": home / ".local" / "share" / "uv" / "python",
                  "npm_config_cache": home / ".npm", "PLAYWRIGHT_BROWSERS_PATH": browsers}
    return {name: os.environ.get(name) or str(path) for name, path in places.items()}


def environment(home: Path) -> dict[str, str]:
    """A clean environment in which every known home, settings and tool folder lies under `home`."""
    env = {name: value for name, value in os.environ.items() if name.upper() in KEEP or name.upper().startswith("LC_")}
    env.update(caches())
    places = {
        "HOME": home, "USERPROFILE": home, "APPDATA": home / "AppData" / "Roaming", "LOCALAPPDATA": home / "AppData" / "Local",
        "XDG_CONFIG_HOME": home / ".config", "XDG_CACHE_HOME": home / ".cache", "XDG_DATA_HOME": home / ".local" / "share",
        "XDG_STATE_HOME": home / ".local" / "state", "NEWFLOW_HOME": home / ".newflow", "UV_TOOL_DIR": home / "uv-tools",
        "UV_TOOL_BIN_DIR": home / "bin", "CLAUDE_CONFIG_DIR": home / ".claude", "CODEX_HOME": home / ".codex",
        "npm_config_prefix": home / "npm", "SEMGREP_SETTINGS_FILE": home / ".semgrep" / "settings.yml",
    }
    for path in places.values():
        folder = path.parent if path.suffix else path
        folder.mkdir(parents=True, exist_ok=True)
    env.update({name: str(path) for name, path in places.items()})
    gitconfig = home / ".gitconfig"
    if not gitconfig.exists():
        gitconfig.write_text(GITCONFIG, encoding="utf-8")
    npm_bin = home / "npm" if os.name == "nt" else home / "npm" / "bin"
    env.update({
        "GIT_CONFIG_GLOBAL": str(gitconfig), "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
        "GRAPHIFY_NO_AUTO_REFRESH": "1", "SEMGREP_SEND_METRICS": "off", "SEMGREP_ENABLE_VERSION_CHECK": "0",
        "UV_LINK_MODE": "copy", "UV_NO_PROGRESS": "1",
        "PATH": os.pathsep.join([str(home / "bin"), str(npm_bin), env.get("PATH", "")]),
    })
    return env


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--home", type=Path, help="keep this folder as the home (created when missing)")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("no command given")
    home = args.home.resolve() if args.home else Path(tempfile.mkdtemp(prefix="newflow-home-"))
    real = Path.home().resolve()  # a home may have two names: /var is a link on macOS, Windows has short names
    if home == real or home in real.parents:
        parser.error(f"{home} is the real home folder")
    home.mkdir(parents=True, exist_ok=True)
    env = environment(home)
    program = shutil.which(command[0], path=env["PATH"])
    if program is None:
        print(f"sandbox: program not found: {command[0]}", file=sys.stderr)
        return 127
    try:
        return subprocess.run([program, *command[1:]], env=env, check=False).returncode
    finally:
        if not args.home:
            shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
