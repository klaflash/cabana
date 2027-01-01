"""Which projects a workflow is for, changed in the settings: in its file, or outside it for a shipped one."""

import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from test_steps import sup  # noqa: F401
from test_workflows import HOST, put, with_app

from cabana import notify, workflows
from cabana.config import CabanaError, Project
from cabana.web.app import create_app
from cabana.web.steps import plan_of
from cabana.workflows import Catalog, save_projects, with_projects

SIMPLE = "workflows/simple.md"
KNOWN = ["app", "web"]
PLAIN = "---\ndescription: Mine\n---\nDo it.\n"


@pytest.fixture
def shipped(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "agents").mkdir(parents=True)
    source = put(repo, SIMPLE, "---\ndescription: One\n---\nDo it.\n")
    monkeypatch.setattr(workflows, "REPO", repo)
    return source


@pytest.fixture
def home(tmp_path, shipped):
    workflows.install(tmp_path / "home")
    return tmp_path / "home"


def catalog(home):
    return Catalog(home, shipped=workflows.REPO)


def shown(home, name="simple"):
    return catalog(home).workflow(name).projects


def saved(home):
    path = home / workflows.LIMITS
    return json.loads(path.read_text()) if path.exists() else {}


def test_a_shipped_file_stays_as_it_is_and_gets_updates(home, shipped):
    mine = home / SIMPLE
    save_projects(home, "simple", ["web", "web"], KNOWN)
    assert shown(home) == ("web",) and saved(home) == {"simple": ["web"]}
    assert mine.read_bytes() == shipped.read_bytes()
    shipped.write_text("---\ndescription: Two\n---\nDo it.\n")
    assert shown(home) == ("web",)  # also between the update and the sync
    assert workflows.install(home) == [SIMPLE]
    assert catalog(home).workflow("simple").description == "Two"
    assert shown(home) == ("web",) and workflows.outdated(home) == []
    save_projects(home, "simple", [], KNOWN)
    assert shown(home) == () and saved(home) == {}


def test_a_list_in_the_file_takes_over(home):
    save_projects(home, "simple", ["web"], KNOWN)
    mine = put(home, SIMPLE, "---\ndescription: One\nprojects:\n  - app\n---\nDo it.\n")
    assert shown(home) == ("app",) and saved(home) == {}
    save_projects(home, "simple", ["web"], KNOWN)  # from now on in the file
    assert "- web" in mine.read_text() and saved(home) == {}
    save_projects(home, "simple", [], KNOWN)
    assert "projects" not in mine.read_text() and shown(home) == ()
    save_projects(home, "simple", ["app"], KNOWN)  # it is as shipped again
    assert "projects" not in mine.read_text() and saved(home) == {"simple": ["app"]}


def test_the_list_moves_into_a_file_changed_in_another_way(home):
    save_projects(home, "simple", ["web"], KNOWN)
    mine = put(home, SIMPLE, PLAIN)
    assert shown(home) == ("web",) and saved(home) == {}
    assert mine.read_text() == "---\ndescription: Mine\nprojects:\n  - web\n---\nDo it.\n"


@pytest.mark.parametrize("text", ["", "---\ndescription: One\nprojects:\n---\nDo it.\n"])
def test_a_half_written_file_is_left_alone(home, text):
    save_projects(home, "simple", ["web"], KNOWN)
    mine = put(home, SIMPLE, text)
    assert "simple" in catalog(home).broken and len(catalog(home).problems) == 1
    assert mine.read_text() == text and saved(home) == {"simple": ["web"]}


def test_a_file_that_cannot_be_written_keeps_the_limit(home):
    save_projects(home, "simple", ["web"], KNOWN)
    put(home, SIMPLE, PLAIN)
    (home / "workflows").chmod(0o500)
    try:
        files = catalog(home)
        assert files.workflow("simple").projects == ("web",)
        assert "could not move into its file" in files.problems[0]
    finally:
        (home / "workflows").chmod(0o700)
    assert shown(home) == ("web",) and saved(home) == {}


def test_a_workflow_that_is_gone_leaves_no_list(home, shipped):
    save_projects(home, "simple", ["web"], KNOWN)
    shipped.unlink()
    (home / SIMPLE).unlink()
    catalog(home)
    assert saved(home) == {}


def test_your_own_file(home):
    mine = put(home, "workflows/mine.md", PLAIN)
    save_projects(home, "mine", ["app", "web"], KNOWN)
    assert mine.read_text() == "---\ndescription: Mine\nprojects:\n  - app\n  - web\n---\nDo it.\n"
    assert saved(home) == {}
    save_projects(home, "mine", [], KNOWN)
    assert mine.read_text() == PLAIN


def test_a_started_task_keeps_the_list(home, tmp_path):
    save_projects(home, "simple", ["web"], KNOWN)
    kept = catalog(home).copy_to(tmp_path / "kept")
    save_projects(home, "simple", [], KNOWN)
    assert kept.workflow("simple").projects == ("web",)
    with pytest.raises(CabanaError, match="only for web"):
        kept.check_project("simple", "app")


def test_only_known_projects_but_one_that_is_gone_can_stay(home):
    put(home, "workflows/mine.md", with_projects(PLAIN, ["old"]))
    save_projects(home, "mine", ["old", "app"], KNOWN)
    assert shown(home, "mine") == ("old", "app")
    with pytest.raises(CabanaError, match="Unknown project: nope"):
        save_projects(home, "mine", ["nope"], KNOWN)
    with pytest.raises(CabanaError, match="Unknown workflow"):
        save_projects(home, "../mine", ["app"], KNOWN)
    save_projects(home, "simple", ["web"], KNOWN)
    [_, line] = sorted(catalog(home).unknown_projects(["app"]), reverse=True)
    assert line == "The list of simple names projects that do not exist: web."


def test_the_rest_of_a_file_stays_as_it_was():
    text = (
        "---\r\n# mine\r\ndescription: 'x: y'\r\nprojects:\r\n    - \"web\"\r\n    # soon\r\n"
        "    - old\r\n\r\nsteps:\r\n  - Look (check: a, b)\r\n---\r\n\r\nprojects:\r\n  - no\r\n"
    )
    out = with_projects(text, ["web", "app"])
    assert out == text.replace("    # soon\r\n    - old\r\n", "    - app\r\n    # soon\r\n")
    assert with_projects(with_projects(PLAIN, ["app"]), []) == PLAIN


def test_the_api(ops, repo, sup):  # noqa: F811
    with_app(ops, repo)
    put(ops.cfg.home, "workflows/mine.md", PLAIN)
    with TestClient(create_app(sup), base_url=HOST, headers={"Origin": HOST}) as c:
        for name in ("mine", "simple"):
            out = c.post(
                "/api/settings/workflow", json={"workflow": name, "projects": ["app"]}
            ).json()
            assert {w["name"]: w["projects"] for w in out["workflows"]}[name] == ["app"]
        bad = c.post("/api/settings/workflow", json={"workflow": "mine", "projects": ["x"]})
        assert bad.status_code == 409 and "Unknown project" in bad.text


def test_open_the_folder(ops, sup, monkeypatch):  # noqa: F811
    ran, problems = [], [None, "open: exit 1"]
    monkeypatch.setattr(notify, "attempt", lambda cmd: ran.append(cmd) or problems.pop(0))
    with TestClient(create_app(sup), base_url=HOST, headers={"Origin": HOST}) as c:
        assert "workflows" in c.post("/api/settings/workflows/open").json()
        bad = c.post("/api/settings/workflows/open")
    assert ran == [["open", str(ops.cfg.home / "workflows")]] * 2
    assert (ops.cfg.home / "workflows").is_dir()
    assert bad.status_code == 409 and "open: exit 1" in bad.text


def test_the_plan_of_a_workflow(ops):
    steps = "steps:\n  - Look (planner, ask, optional)\n  - Fix (skill: tidy, check: make a, b)\n"
    put(ops.cfg.home, "workflows/mine.md", f"---\ndescription: Mine\n{steps}---\nDo it.\n")
    put(ops.cfg.home, "workflows/plain.md", PLAIN)
    files = Catalog(ops.cfg.home)
    app, web, api = (
        Project(name, ops.cfg.home, test=test, automerge=auto)
        for name, test, auto in (("app", ["t"], True), ("web", [], None), ("api", [], None))
    )

    def plan(name, *projects, asks_all=False, automerge=False, only=()):
        now = replace(ops.cfg.now, projects={p.name: p for p in projects}, automerge=automerge)
        return plan_of(replace(files.workflow(name), projects=only), files, now, asks_all, {})

    def added(*args, **kw):
        return [(b["name"], b["note"]) for b in plan(*args, **kw) if b["added"]]

    look, fix, checks, yours = plan("mine", web)
    assert (look["who"], look["ask"], look["optional"]) == ("Planner", True, True)
    assert (fix["who"], fix["skill"], fix["check"]) == ("Lead", "tidy", "make a, b")
    assert (checks["name"], yours["name"], yours["who"]) == ("Run checks", "Your approval", "You")
    alone = ("Automatic approval", "Asks you if the work is not routine")
    assert added("plain", web) == [("Your approval", None)]
    assert added("plain", app) == [("Run tests", None), alone]
    some = [("Run tests", "Only in app"), ("Your approval", "Automatic in app")]
    assert added("plain", app, web, api) == some
    assert added("plain", app, web, only=("app",)) == [("Run tests", None), alone]
    assert added("plain", app, web, automerge=True)[1] == alone
    assert added("plain", app, asks_all=True)[1] == ("Your approval", None)
    assert added("plain") == [("Your approval", None)]


def test_where_a_workflow_goes_back(ops):
    steps = "  - Build (builder, parts)\n  - Lint (check: a)\n  - Once (check: b, tries: 1)\n"
    for name, more in (("mine", ""), ("proven", "  - Verify (verifier)\n")):
        text = f"---\ndescription: x\nsteps:\n{more or steps}---\nDo it.\n"
        put(ops.cfg.home, f"workflows/{name}.md", text)
    files = Catalog(ops.cfg.home)

    def loops(name):
        plan = plan_of(files.workflow(name), files, ops.cfg.now, False, {})
        return {
            b["name"]: (plan[b["loop"]["to"]]["name"], b["loop"]["says"]) for b in plan if b["loop"]
        }

    once = "once, if something failed"
    assert loops("verified") == {"Fix what failed": ("Verify", once)}
    assert loops("proven") == {"Verify": ("Verify", once)}
    assert loops("epic") == {"Build": ("Build", "until every part is done")}
    assert loops("mine") == {
        "Build": ("Build", "until every part is done"),
        "Lint": ("Lint", "until its check passes, 3 tries before it asks you"),
    }
    assert loops("simple") == loops("complex") == {}
