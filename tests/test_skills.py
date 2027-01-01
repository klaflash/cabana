"""Skills as steps: which one counts for each agent, and what is refused without it."""

import pytest
from conftest import sh
from fastapi.testclient import TestClient
from test_cloud import world  # noqa: F401
from test_workflows import HOST, put, steps, with_app

from cabana import cli, skills
from cabana.config import CabanaError
from cabana.web.app import create_app
from cabana.worktree import git

TEXT = "---\nname: {}\ndescription: Makes it look good\n---\nPolish it.\n"


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """Never the real one, which has skills."""
    path = tmp_path / "me"
    path.mkdir()
    monkeypatch.setenv("HOME", str(path))
    return path


@pytest.fixture
def app(ops):
    return ops.cfg.project("app")


def install(root, folder, name="polish", text=None):
    return put(root, f"{folder}/{name}/SKILL.md", TEXT.format(name) if text is None else text)


def commit(repo):
    sh("git", "add", "-A", cwd=repo)
    sh("git", "commit", "-qm", "skills", cwd=repo)


def lacks(name, project, agent="cursor", **kw):
    with pytest.raises(CabanaError, match=f"does not have the skill {name}") as e:
        skills.find(name, project, agent, **kw)
    return str(e.value)


ALL = (".agents/skills", ".cursor/skills", ".claude/skills", ".codex/skills")


@pytest.mark.parametrize("folder", ALL)
@pytest.mark.parametrize(
    ("agent", "reads"),
    [("claude-code", ALL[2:3]), ("cursor", ALL), ("codex", ALL[:1])],
)
def test_each_agent_has_its_folders(home, repo, app, agent, reads, folder):
    install(repo, folder, "theirs")
    commit(repo)
    mine = install(home, folder, "mine")
    if folder in reads:
        assert skills.find("mine", app, agent) == skills.Skill("mine", str(mine))
        theirs = skills.Skill("theirs", f"{folder}/theirs/SKILL.md", "app")
        assert skills.find("theirs", app, agent) == theirs
    else:
        lacks("mine", app, agent)
        lacks("theirs", app, agent)


def test_what_is_refused_says_where_to_install_it(app):
    said = lacks("polish", app, "codex")
    assert said.startswith("Codex does not have the skill polish. Install it in ~/.agents/skills")
    assert "app in .agents/skills on main" in said
    with pytest.raises(CabanaError, match="does not know where other keeps the skill polish"):
        skills.find("polish", app, "other")


def test_a_skill_in_two_folders_comes_from_the_first(home, app):
    for folder in reversed(ALL):
        first = install(home, folder)
    assert skills.find("polish", app, "cursor").path == str(first)


def test_the_projects_own_wins(home, repo, app):
    install(home, ".agents/skills")
    install(repo, ".codex/skills")
    commit(repo)
    assert skills.find("polish", app, "cursor").project == "app"


def test_only_what_is_committed_on_the_base_branch_counts(repo, app):
    install(repo, ".agents/skills")
    lacks("polish", app)
    sh("git", "checkout", "-qb", "other", cwd=repo)
    commit(repo)
    lacks("polish", app)
    sh("git", "branch", "-f", "main", "other", cwd=repo)
    assert skills.find("polish", app, "cursor").project == "app"


def test_with_a_remote_its_base_branch_counts(world, repo, app):  # noqa: F811
    install(repo, ".agents/skills")
    commit(repo)
    assert "on origin/main" in lacks("polish", app)
    sh("git", "push", "-q", "origin", "main", cwd=repo)
    assert skills.find("polish", app, "cursor").project == "app"


def test_links_are_followed_inside_the_repository_only(home, repo, app, tmp_path):
    install(repo, "shared", "polish")
    install(tmp_path, "elsewhere", "away")
    folder = repo / ".cursor/skills"
    folder.mkdir(parents=True)
    (folder / "polish").symlink_to("../../shared/polish")
    (folder / "away").symlink_to(tmp_path / "elsewhere/away")
    (folder / "broken").symlink_to("nowhere")
    (repo / ".claude").mkdir()
    (repo / ".claude/skills").symlink_to("../shared")
    commit(repo)
    assert skills.find("polish", app, "cursor").path == ".cursor/skills/polish/SKILL.md"
    assert skills.find("polish", app, "claude-code").path == ".claude/skills/polish/SKILL.md"
    lacks("away", app)
    lacks("broken", app)
    mine = home / ".agents/skills"
    mine.mkdir(parents=True)
    (mine / "away").symlink_to(tmp_path / "elsewhere/away")  # yours can lead anywhere
    assert skills.find("away", app, "cursor").path == str(mine / "away/SKILL.md")


@pytest.mark.parametrize("own", [True, False])
def test_the_header_can_give_another_name(home, repo, app, own):
    root = home if own else repo
    odd = '---\nallowed-tools:\n  - x: [\nmeta:\n  name: no\nname: "polish"\n---\nDo it.\n'
    install(root, ".agents/skills", "a b", odd)
    install(root, ".agents/skills", "broken", "no header, \nname: other\n")
    install(root, ".agents/skills", "empty", "")
    put(root, ".agents/skills/file", "not a folder")
    (root / ".agents/skills/link").symlink_to("nowhere")
    if not own:
        commit(repo)
    assert skills.find("polish", app, "cursor").path.endswith(".agents/skills/a b/SKILL.md")
    assert skills.find("broken", app, "cursor").path.endswith("/broken/SKILL.md")
    assert skills.find("empty", app, "cursor").path.endswith("/empty/SKILL.md")
    lacks("no", app)
    lacks("other", app)
    lacks("file", app)


def test_deeper_ones_do_not_count(home, repo, app):
    install(home, ".agents/skills/synced")
    install(repo, ".agents/skills/synced")
    commit(repo)
    lacks("polish", app)


def test_in_the_cloud_yours_does_not_count(home, repo, app):
    install(home, ".agents/skills")
    assert "in the cloud" in lacks("polish", app, cloud=True)
    install(repo, ".agents/skills")
    commit(repo)
    assert skills.find("polish", app, "cursor", cloud=True).project == "app"


# refusing


@pytest.fixture
def shiny(ops):
    """A workflow with a skill for the lead and one for a sub-agent."""
    lines = ("Build (builder, skill: build-well)", "Polish (skill: polish)")
    put(ops.cfg.home, "workflows/shiny.md", steps(*lines))


@pytest.fixture
def both(home):
    return [install(home, ".agents/skills", n) for n in ("polish", "build-well")]


def test_a_task_does_not_start_without_its_skill(ops, shiny, both):
    t = ops.store.new_task("x", "app", workflow="shiny")
    both[0].unlink()
    with pytest.raises(CabanaError, match="Cursor does not have the skill polish"):
        ops.start(t)
    assert not ops.runner.started and not (ops.cfg.home / "files" / f"T{t}/started-with").exists()
    install(both[0].parents[3], ".agents/skills")
    ops.start(t)
    assert ops.store.session(t)


def test_the_leads_choice_is_refused(ops, shiny, task):
    ops.start(task)
    with pytest.raises(CabanaError, match="shiny cannot be used here. Cursor .*Choose another"):
        ops.choose_workflow(task, "shiny")
    assert ops.store.task(task)["workflow"] is None
    ops.choose_workflow(task, "simple")


def test_another_agent_is_checked_at_the_start(ops, home, shiny):
    for name in ("polish", "build-well"):
        install(home, ".cursor/skills", name)
    t = ops.store.new_task("x", "app", workflow="shiny")
    ops.check_skills(t)
    with ops.store.tx():
        ops.pick_lead(t, "codex", "some-model")
    with pytest.raises(CabanaError, match="Codex does not have the skill build-well"):
        ops.start(t)


def test_a_new_task_is_refused_before_it_is_saved(ops, repo, shiny, sup, monkeypatch, home):
    with_app(ops, repo)
    monkeypatch.setenv("CABANA_HOME", str(ops.cfg.home))
    command = cli.parser().parse_args(["new", "x", "-p", "app", "--workflow", "shiny"])
    with pytest.raises(CabanaError, match="does not have the skill build-well"):
        cli.run(command)
    web = TestClient(create_app(sup), base_url=HOST, headers={"Origin": HOST})
    data = {"title": "x", "project": "app", "workflow": "shiny"}
    out = web.post("/api/tasks", json=data)
    assert out.status_code == 409 and "the skill build-well" in out.json()["detail"]
    assert not list(ops.store.tasks(include_done=True))
    for name in ("polish", "build-well"):
        install(home, ".claude/skills", name)
    assert web.post("/api/tasks", json=data).status_code == 200
    lead = {"lead": {"agent": "codex", "model": "some-model"}}
    assert "Codex does not have" in web.post("/api/tasks", json=data | lead).json()["detail"]


def test_a_saved_task_without_a_project_is_checked_later(ops, sup, shiny):
    web = TestClient(create_app(sup), base_url=HOST, headers={"Origin": HOST})
    out = web.post("/api/tasks", json={"title": "x", "project": "", "workflow": "shiny"})
    t = out.json()["created"]
    assert ops.assign(t, "app") is None
    with pytest.raises(CabanaError, match="does not have the skill"):
        ops.start(t)


def test_a_workflow_picked_for_a_saved_task_is_refused(ops, shiny, task):
    with pytest.raises(CabanaError, match="does not have the skill"), ops.store.tx():
        ops.pick_workflow(task, "shiny")
    assert ops.store.task(task)["workflow"] is None


def test_a_skill_deleted_during_the_task(ops, shiny, both):
    t = ops.store.new_task("x", "app", name="X", workflow="shiny")
    ops.start(t)
    both[0].unlink()  # the lead's own, so the builder can go on
    ops.subagent(t, "builder", "building", "Job", "s1")
    both[1].unlink()
    with pytest.raises(CabanaError, match="the skill build-well"):
        ops.subagent(t, "builder", "building", "Job", "s1")
    ops.subagent(t, "researcher", "looking", "Job", "s1")
    assert len(ops.runner.briefs) == 2


def test_the_cloud_takes_the_projects_newest(world, shiny, both):  # noqa: F811
    with pytest.raises(CabanaError, match="in the cloud, where only"):
        world.start(workflow="shiny")
    assert not world.branches() and not world.cursor.agents
    for name in ("polish", "build-well"):
        install(world.work, ".cursor/skills", name)
    commit(world.work)
    git(world.work, "push", "-q", "origin", "HEAD:main")  # this computer has not seen it yet
    world.start(workflow="shiny")
    assert world.session


def test_a_start_looks_for_a_new_skill_on_the_server(world, repo, shiny):  # noqa: F811
    for name in ("polish", "build-well"):
        install(world.work, ".cursor/skills", name)
    commit(world.work)
    git(world.work, "push", "-q", "origin", "HEAD:main")
    t = world.store.new_task("x", "app")
    world.store.set("task", t, workflow="shiny")
    world.ops.start(t)
    [(_, told, _)] = world.ops.runner.started
    assert "read `.cursor/skills/polish/SKILL.md` in the repository and follow it" in told


# what the agents are told

ONLY_ASK = "Ask only through `cabana ask`"


def test_the_lead_gets_the_path_and_the_rules(ops, shiny, both, task):
    t = ops.store.new_task("x", "app", workflow="shiny")
    ops.start(t)
    ops.start(task)
    chosen = ops.choose_workflow(task, "shiny")
    for told in (ops.runner.started[0][1], chosen):
        assert f"- Polish: `polish`. When the step begins, read `{both[0]}` and follow it." in told
        assert "- Build: the builder follows `build-well`, so do not read that skill" in told
        assert str(both[1]) not in told
        for rule in (ONLY_ASK, "only through `cabana request-push`", "Before you deploy, publish"):
            assert told.count(rule) == 1
        assert "unless the\n  task says to do it" in told and "ask the user what to do" in told


def test_without_a_skill_nobody_hears_of_them(ops, task):
    ops.store.set("task", task, workflow="complex")
    ops.start(task)
    ops.subagent(task, "planner", "planning", "Job", "s1")
    told = ops.runner.started[0][1] + ops.runner.briefs[0][1]
    assert "## Skills" not in told and ONLY_ASK not in told and "SKILL.md" not in told


def test_a_sub_agent_gets_its_own_form(ops, shiny, both):
    t = ops.store.new_task("x", "app", name="X", workflow="shiny")
    ops.start(t)
    ops.subagent(t, "builder", "building", "Job", "s1")
    ops.subagent(t, "researcher", "looking", "Job", "s1")
    (_, builder, _), (_, researcher, _) = ops.runner.briefs
    assert f"with the skill `build-well`: read `{both[1]}` first and follow it" in builder
    assert "The lead asks it." in builder and "`cabana ask`" not in builder
    assert "Never push" in builder and "Before you deploy" in builder
    assert "polish" not in builder.partition("# T")[0] and "skill" not in researcher


def test_a_new_chat_goes_on_without_a_skill_that_is_gone(ops, shiny, both):
    t = ops.store.new_task("x", "app", workflow="shiny")
    ops.start(t)
    both[0].unlink()
    ops.runner.discard("s1")
    ops._reopen(t, "Go on")
    told = ops.runner.started[1][1]
    assert "- Polish: `polish` is not installed any more. Ask the user" in told
    assert "the builder follows `build-well`" in told


def test_in_the_cloud_the_lead_passes_the_path_on(world, shiny):  # noqa: F811
    install(world.work, ".cursor/skills", "polish")
    commit(world.work)
    git(world.work, "push", "-q", "origin", "HEAD:main")
    world.start()  # the lead chooses, but shiny lacks one of its skills
    text = world.agent.body["prompt"]["text"]
    assert "shiny" not in text and "<workflow name='simple'>" in text
    briefs = {h["name"]: h["prompt"] for h in world.agent.body["customSubagents"]}
    assert "path of a skill" not in briefs["builder"]
    install(world.work, ".cursor/skills", "build-well")
    commit(world.work)
    git(world.work, "push", "-q", "origin", "HEAD:main")
    for workflow in (None, "shiny"):
        world.start(workflow=workflow)
        text = world.agent.body["prompt"]["text"]
        assert "the job you give it: `.cursor/skills/build-well/SKILL.md` in the repo" in text
        assert "read `.cursor/skills/polish/SKILL.md` in the repository" in text
        assert ONLY_ASK in text
        briefs = {h["name"]: h["prompt"] for h in world.agent.body["customSubagents"]}
        assert "If the lead gives you the path of a skill" in briefs["builder"]
        assert "path of a skill" not in briefs["reviewer"]
