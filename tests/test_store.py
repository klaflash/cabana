import sqlite3
import subprocess
from pathlib import Path

import pytest

from cabana import config
from cabana.config import CabanaError
from cabana.store import MIGRATIONS, VERSION, Store

FILE = "src/cabana/store.py"


def version(path):
    db = sqlite3.connect(path)
    try:
        return db.execute("PRAGMA user_version").fetchone()[0]
    finally:
        db.close()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """cabana's own folder, on `main`, with a made-up home folder beside it."""
    repo = tmp_path / "repo"
    (repo / FILE).parent.mkdir(parents=True)
    (repo / FILE).write_text("merged\n")
    run(repo, "init", "-q", "-b", "main")
    commit(repo)
    monkeypatch.setattr(config, "REPO", repo)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    return repo


def run(repo, *args):
    who = ("-c", "user.name=t", "-c", "user.email=t@example.com")
    subprocess.run(["git", "-C", str(repo), *who, *args], check=True, capture_output=True)


def commit(repo):
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "x")


def old(folder, monkeypatch):
    """A database one version behind."""
    path = folder / "cabana.db"
    Store(path).db.close()
    db = sqlite3.connect(path)
    db.execute(f"PRAGMA user_version = {VERSION - 1}")
    db.close()
    monkeypatch.setitem(MIGRATIONS, VERSION - 1, ["CREATE TABLE added (id INTEGER)"])
    return path


def test_merged_code_upgrades_your_database(repo, tmp_path, monkeypatch):
    path = old(tmp_path / ".cabana", monkeypatch)
    Store(path)
    assert version(path) == VERSION


@pytest.mark.parametrize("committed", [False, True])
def test_unmerged_code_leaves_your_database_alone(repo, tmp_path, monkeypatch, committed):
    path = old(tmp_path / ".cabana", monkeypatch)
    run(repo, "switch", "-qc", "feature")
    (repo / FILE).write_text("unmerged\n")
    if committed:
        commit(repo)
    with pytest.raises(CabanaError, match="not merged"):
        Store(path)
    assert version(path) == VERSION - 1
    run(repo, "add", ".")
    if not committed:
        commit(repo)
    run(repo, "switch", "-q", "main")
    run(repo, "merge", "-q", "feature")
    Store(path)
    assert version(path) == VERSION


def test_unmerged_code_upgrades_a_database_elsewhere(repo, tmp_path, monkeypatch):
    (repo / FILE).write_text("unmerged\n")
    path = old(tmp_path / "other", monkeypatch)
    Store(path)
    assert version(path) == VERSION
