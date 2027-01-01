"""The hosted service installs cabana as a package, without a checkout."""

import os
import subprocess
import sys
import zipfile

from cabana.config import REPO

FILES = ("automerge.md", "config.example.toml", "versions.toml")
USE = """
import sys
from pathlib import Path
from cabana import config, workflows
assert config.REPO.parent == Path(sys.argv[1]) / "cabana", config.REPO
found = workflows.Catalog(Path(sys.argv[2]))
assert not found.problems and found.workflows and found.roles, found.problems
config.home_dir().mkdir()
config.load()
"""


def test_an_installed_copy_has_what_it_reads_from_a_checkout(tmp_path):
    build = ["uv", "build", "--wheel", "--out-dir", str(tmp_path), str(REPO)]
    p = subprocess.run(build, check=False, capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    place = tmp_path / "installed"
    with zipfile.ZipFile(next(tmp_path.glob("*.whl"))) as wheel:
        wheel.extractall(place)
    shipped = place / "cabana/shipped"
    wanted = [REPO / f for f in FILES]
    for kind in ("agents", "skills", "workflows"):
        wanted += [f for f in (REPO / kind).rglob("*") if f.is_file() and f.name != ".DS_Store"]
    for f in wanted:
        assert (shipped / f.relative_to(REPO)).read_bytes() == f.read_bytes()
    env = {**os.environ, "PYTHONPATH": str(place), "CABANA_HOME": str(tmp_path / "home")}
    use = [sys.executable, "-c", USE, str(place), str(tmp_path / "none")]
    p = subprocess.run(use, check=False, capture_output=True, text=True, env=env, cwd=tmp_path)
    assert p.returncode == 0, p.stderr
