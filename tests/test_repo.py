"""Finding a project's web page, and the project a folder belongs to."""

from dataclasses import replace

import pytest
from conftest import sh

from cabana import cli, config, forge
from cabana.config import CabanaError
from cabana.store import Store


@pytest.mark.parametrize(
    "origin, url",
    [
        ("git@github.com:me/app.git", "https://git.example.com/me/app"),
        ("work-alias:me/app", "https://git.example.com/me/app"),
        ("ssh://git@ssh.example.com:2222/team/sub/app.git", "https://git.example.com/team/sub/app"),
        ("https://user:secret@git.example.com/me/app.git/", "https://git.example.com/me/app"),
        ("/srv/git/app.git", None),
        ("../app.git", None),
        ("file:///srv/git/app.git", None),
        (None, None),
    ],
)
def test_repository_address(ops, repo, origin, url):
    if origin:
        sh("git", "remote", "add", "origin", origin, cwd=repo)
    project = replace(ops.cfg.projects["app"], forge_host="git.example.com")
    assert forge.repo_url(project) == url


def test_a_missing_folder_has_no_address(ops, tmp_path):
    assert forge.repo_url(replace(ops.cfg.projects["app"], path=tmp_path / "gone")) is None


@pytest.fixture
def new(tmp_path, repo, monkeypatch):
    """Runs `cabana new` in a folder and gives the task's project and state."""
    home = tmp_path / "cabana-home"
    monkeypatch.setenv("CABANA_HOME", str(home))
    monkeypatch.setenv("AO_SESSION_ID", "s1")  # an agent may save tasks
    config.load()
    config.append_project(home, config.Project("app", repo, "app"))

    def run(folder, *args):
        monkeypatch.chdir(folder)
        cli.run(cli.parser().parse_args(["new", "Later", *args]))
        store = Store(home / "cabana.db")
        t = store.tasks(True)[-1]
        assert store.session(t["id"]) is None  # not started
        return t["project"]

    return run


def test_new_finds_the_project_of_a_folder_or_worktree(new, repo, tmp_path):
    (repo / "src").mkdir()
    assert new(repo / "src") == "app"
    sh("git", "worktree", "add", str(tmp_path / "tree"), cwd=repo)
    assert new(tmp_path / "tree") == "app"


def test_new_outside_a_project_names_the_projects(new, repo, tmp_path):
    with pytest.raises(CabanaError, match="belongs to no project.*: app"):
        new(tmp_path)
    assert new(tmp_path, "-p", "app") == "app"
    config.append_project(config.home_dir(), config.Project("twin", repo, "twin"))
    with pytest.raises(CabanaError, match="several projects.*: app, twin"):
        new(repo)
