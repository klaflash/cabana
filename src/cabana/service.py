"""Keep `cabana serve` running through a launchd user agent. macOS only, no sudo."""

import http.client
import json
import os
import plistlib
import shutil
import subprocess
import sys
import time
import tomllib
from pathlib import Path

from cabana.config import CabanaError, lock, read

LABEL = "local.cabana.serve"
START_SECONDS = 30  # the first start after an update is slow
SETTLE_SECONDS = 3
TOOLS = (
    *("ao", "cursor-agent", "claude", "codex", "terminal-notifier"),
    *("node", "git", "gh", "glab", "uv", "cabana"),
)
SYSTEM_PATH = ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin")


def plist_path() -> Path:
    return Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"


def definition(home: Path, cabana: str) -> dict:
    # launchd starts with almost no PATH, so name the folders of the tools cabana calls.
    # Git puts its own folder first for a hook. Without it, a pull and a run by hand write the same.
    folders = os.environ.get("PATH", os.defpath).split(":")
    path = ":".join(f for f in folders if Path(f).name != "git-core")
    found = [str(Path(p).parent) for t in TOOLS if (p := shutil.which(t, path=path))]
    env = {"PATH": ":".join(dict.fromkeys([*found, *SYSTEM_PATH]))}
    if "CABANA_HOME" in os.environ:
        env["CABANA_HOME"] = str(home)
    return {
        "Label": LABEL,
        "ProgramArguments": [cabana, "serve"],
        "EnvironmentVariables": env,
        "RunAtLoad": True,
        "KeepAlive": True,
        "StandardOutPath": str(home / "serve.log"),
        "StandardErrorPath": str(home / "serve.log"),
    }


def launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], check=False, capture_output=True, text=True)


def domain() -> str:
    return f"gui/{os.getuid()}"


def loaded() -> bool:
    return launchctl("print", f"{domain()}/{LABEL}").returncode == 0


def running(home: Path) -> bool:
    f = lock(home)
    if f:
        f.close()
    return f is None


def ask(home: Path, path: str) -> bytes | None:
    """What the running cabana answers, or None if it does not."""
    try:
        port = tomllib.loads(read(home)).get("server", {}).get("port", 4317)
        page = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        try:
            page.request("GET", path)
            reply = page.getresponse()
            return reply.read() if reply.status == 200 else None
        finally:
            page.close()
    except (OSError, ValueError, CabanaError, http.client.HTTPException):
        return None


def answers(home: Path) -> bool:
    """The page opens. Holding the lock is not enough: `serve` takes it before it has a page."""
    return ask(home, "/") is not None


def commit(home: Path) -> str | None:
    """The commit that the running cabana started from. None if it does not say."""
    said = ask(home, "/api/version")
    return json.loads(said)["commit"] if said else None


def wait_for(check, seconds: float = 10) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.2)
    return check()


def started(home: Path, seconds: float) -> bool:
    """It serves its page within this time, and still does a moment later."""

    def works() -> bool:
        return running(home) and answers(home)

    if not wait_for(works, seconds):
        return False
    time.sleep(SETTLE_SECONDS)
    return works()


def stop(home: Path) -> None:
    if loaded():
        launchctl("bootout", f"{domain()}/{LABEL}")
        wait_for(lambda: not loaded() and not running(home))


def install(home: Path) -> None:
    """Safe to run again. That also restarts the service, for example after an update."""
    if sys.platform != "darwin":
        raise CabanaError("The login service is only written for macOS.")
    cabana = shutil.which("cabana")
    if not cabana:
        raise CabanaError("cabana is not on PATH.")
    stop(home)
    if running(home):
        raise CabanaError("`cabana serve` is already running in a terminal. Stop it first.")
    path = plist_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    content = plistlib.dumps(definition(home, cabana))
    # macOS announces a rewritten file as a new background item, even with the same content.
    if not path.exists() or path.read_bytes() != content:
        path.write_bytes(content)
    p = launchctl("bootstrap", domain(), str(path))
    if p.returncode:
        raise CabanaError(f"launchctl: {p.stderr.strip()}")
    if not started(home, START_SECONDS):
        raise CabanaError(f"The service did not start. See {home / 'serve.log'}.")
    (home / "update.error").unlink(missing_ok=True)  # what update.py could not do, you did by hand


def uninstall(home: Path) -> None:
    stop(home)
    plist_path().unlink(missing_ok=True)
