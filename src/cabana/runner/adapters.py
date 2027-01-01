"""The programs that let Claude Code and Codex speak ACP. cabana installs them from npm."""

import re
import shutil
import subprocess
import tempfile
import tomllib
from pathlib import Path

from cabana import config
from cabana.runner.base import RunnerError

NODE = 22  # the oldest that they run on
INSTALL_SECONDS = 5 * 60


def pinned(name: str) -> str:
    return tomllib.loads((config.REPO / "versions.toml").read_text())[name]


def folder(home: Path, name: str) -> Path:
    """One for each version, because chats still run on the last one during an update."""
    return home / "adapters" / f"{name}-{pinned(name)}"


def program(home: Path, name: str) -> Path:
    return folder(home, name) / "node_modules" / ".bin" / name


def install(home: Path, name: str) -> bool:
    """Get the adapter if this version is not there yet. Returns whether it did."""
    if program(home, name).exists():
        return False
    with config.locked(home, "adapters"):
        if program(home, name).exists():
            return False
        _check_node(name)
        path = folder(home, name)
        path.parent.mkdir(exist_ok=True)
        # Made elsewhere and moved, so an install that was cut off never counts.
        new = Path(tempfile.mkdtemp(prefix="new-", dir=path.parent))
        try:
            (new / "package.json").write_text('{"private": true}\n')
            what = f"@agentclientprotocol/{name}@{pinned(name)}"
            # The optional part is another copy of the agent. It uses the installed one.
            args = ("npm", "install", "--omit=optional", "--no-audit", "--no-fund", what)
            try:
                p = subprocess.run(
                    args,
                    cwd=new,
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=INSTALL_SECONDS,
                    stdin=subprocess.DEVNULL,
                )
            except (OSError, subprocess.TimeoutExpired) as e:
                raise RunnerError(f"{name} could not be installed: {e}") from e
            if p.returncode:
                raise RunnerError(f"{name} could not be installed: {p.stderr.strip()[-300:]}")
            shutil.rmtree(path, ignore_errors=True)
            new.rename(path)
        finally:
            shutil.rmtree(new, ignore_errors=True)
    return True


def _check_node(name: str) -> None:
    try:
        p = subprocess.run(
            ["node", "--version"], check=False, capture_output=True, text=True, timeout=10
        )
        found = re.match(r"v(\d+)", p.stdout)
    except (OSError, subprocess.TimeoutExpired):
        found = None
    if not found or int(found[1]) < NODE or not shutil.which("npm"):
        raise RunnerError(f"{name} needs Node {NODE} or newer. Run `brew install node`.")
