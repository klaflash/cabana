"""scripts/init.sh on a pretend new computer: every tool is a fake that logs its call."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts/init.sh"

FAKES = {
    "brew": """for last; do :; done
[ "$last" != agent-orchestrator ] || last=ao
cp "$SPARE/$last" "$BIN/$last"
""",
    "uv": '[ "$1 $2" != "tool dir" ] || echo "$HOME/tools"',
    "ao": "",
    "terminal-notifier": "",
    "open": "",
    "curl": '[ -z "${DOWN:-}" ]',
    "uname": "echo Darwin",
}


@pytest.fixture
def mac(tmp_path):
    folders = {n: tmp_path / n for n in ("bin", "spare", "home", "repo/scripts", "repo/.git")}
    for f in folders.values():
        f.mkdir(parents=True)
    log = tmp_path / "log"

    def fake(path, body):
        path.write_text(f'#!/bin/bash\necho "{path.name} $*" >>"{log}"\n{body}\n')
        path.chmod(0o755)

    for name, body in FAKES.items():
        there = name in ("brew", "open", "curl", "uname")
        fake(folders["bin" if there else "spare"] / name, body)
    shutil.copy(SCRIPT, folders["repo/scripts"])
    fake(folders["repo/scripts"] / "setup.sh", 'echo "$PATH" >"$HOME/path"; exit "${SETUP:-0}"')
    env = {
        "PATH": f"{folders['bin']}:/usr/bin:/bin",
        "HOME": str(folders["home"]),
        "BIN": str(folders["bin"]),
        "SPARE": str(folders["spare"]),
        "GIT_CONFIG_NOSYSTEM": "1",
    }

    def run(*options, script=None, **more):
        log.write_text("")
        p = subprocess.run(
            [script or tmp_path / "repo/scripts/init.sh", *options],
            check=False,
            stdin=subprocess.DEVNULL,  # it never asks
            env=env | more,
            capture_output=True,
            text=True,
            timeout=60,
        )
        return p, log.read_text().splitlines()

    run.bin, run.home, run.repo = folders["bin"], folders["home"], tmp_path / "repo"
    return run


PAGE = "open http://127.0.0.1:4317/#setup"


def test_a_new_computer_then_again(mac):
    p, calls = mac()
    assert p.returncode == 0, p.stderr
    assert [c for c in calls if c.startswith("brew")] == [
        "brew install uv",
        "brew install terminal-notifier",
        "brew install --cask agent-orchestrator",
    ]
    assert "setup.sh " in calls and calls[-1] == PAGE
    # setup.sh finds cabana at once. Your own terminal needs a new window.
    assert (mac.home / "path").read_text().startswith(f"{mac.home}/tools:")
    assert "uv tool update-shell" in calls and "Open a new terminal" in p.stdout
    p, calls = mac()
    assert p.returncode == 0 and calls[-1] == PAGE
    assert not [c for c in calls if c.startswith("brew")]


def test_a_failed_check_still_opens_the_page(mac):
    p, calls = mac(SETUP="1")
    assert p.returncode == 0 and "found the problems above" in p.stdout and calls[-1] == PAGE


def test_a_failed_setup_does_not_claim_success(mac):
    p, calls = mac(SETUP="1", DOWN="1")
    assert p.returncode == 1 and "setup did not finish" in p.stderr and PAGE not in calls


def test_without_homebrew(mac):
    os.remove(mac.bin / "brew")
    p, _ = mac()
    assert p.returncode == 1 and "https://brew.sh" in p.stderr


def test_not_in_a_worktree(mac):
    (mac.repo / ".git").rmdir()
    (mac.repo / ".git").write_text("gitdir: elsewhere")
    p, calls = mac()
    assert p.returncode == 1 and "main checkout" in p.stderr
    assert not [c for c in calls if c.startswith("brew")]


def test_options_do_nothing(mac):
    p, calls = mac("--nope")
    assert p.returncode == 1 and "no options" in p.stderr
    assert not [c for c in calls if c.startswith("brew")]


@pytest.mark.parametrize("folder", ["Desktop", "Documents/code"])
def test_not_where_a_login_service_cannot_read(mac, folder):
    there = mac.home / folder / "cabana"
    there.parent.mkdir(parents=True)
    mac.repo.rename(there)
    p, calls = mac(script=there / "scripts/init.sh")
    assert p.returncode == 1 and "Move it to your home folder" in p.stderr
    assert not [c for c in calls if c.startswith("brew")]
