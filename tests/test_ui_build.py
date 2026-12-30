"""The built UI is committed, so other computers do not need Node."""

import subprocess

import pytest

from cabana.config import REPO
from cabana.web.app import STATIC

UI = REPO / "ui"


@pytest.mark.skipif(not (UI / "node_modules").exists(), reason="UI packages are not installed")
def test_committed_build_matches_its_source(tmp_path):
    p = subprocess.run(
        ["npm", "run", "build", "--", "--outDir", str(tmp_path / "out")],
        cwd=UI,
        check=False,
        capture_output=True,
        text=True,
    )
    assert p.returncode == 0, p.stdout + p.stderr

    def files(folder):
        found = (f for f in folder.rglob("*") if f.is_file())
        return {str(f.relative_to(folder)): f.read_bytes() for f in found}

    fresh, committed = files(tmp_path / "out"), files(STATIC)
    stale = [n for n in fresh | committed if fresh.get(n) != committed.get(n)]
    assert not stale, f"Run `npm run build` in ui/ and commit it. Out of date: {stale}"
