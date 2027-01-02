"""Tasks in the cloud, from start to merge. Cursor and GitHub are stand-ins: an API in memory behind
the real client, and a bare repository."""

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
from conftest import sh
from fastapi.testclient import TestClient

from cabana import cloud, forge, prompts, skills, store, suite, undo
from cabana.config import NOWHERE, CabanaError
from cabana.ops import Ops
from cabana.runner.base import RunnerError, SessionLost, SessionStatus
from cabana.runner.cursor_cloud import CursorCloud, KeyRefused, Refused
from cabana.store import Store
from cabana.supervisor import Supervisor
from cabana.web.app import create_app, view
from cabana.worktree import git

HOST = "http://127.0.0.1:4317"
KEY = "key_never-shown-anywhere"
ASK = {
    "kind": "ask",
    "name": "Login page",
    "workflow": "complex",
    "title": "Which store?",
    "brief": "Sessions need a store.",
    "options": [
        {"key": "a", "label": "SQLite", "detail": "No service.", "visual_html": "<p>A</p>"},
        {"key": "b", "label": "Postgres", "detail": "Needs hosting."},
    ],
    "recommend": "a",
    "undo": "Easy to undo",
    "risks": ["One server only"],
    "decided": ["Sessions last 30 days"],
    "summary": "### Next\nBuild it.",
    "helpers": [{"role": "planner", "doing": "how to log in"}, {"role": "nobody"}, 7],
}


class FakeCursor(CursorCloud):
    """Cursor's server, as it answered on 2026-12-28. `lost` drops the answer after the work."""

    def __init__(self):
        super().__init__(lambda: self.saved)
        self.saved, self.valid, self.down, self.lost = KEY, True, False, 0
        self.agents, self.asked = {}, []

    def _call(self, method, path, body=None, key=None):
        if not self.key():
            raise KeyRefused("No Cursor API key is saved.")
        if self.down:
            raise RunnerError("Cursor could not be reached (URLError).")
        if not self.valid:
            raise KeyRefused("Cursor does not accept the saved API key.")
        self.asked.append((method, path))
        out = self._answer(method, path.removeprefix("/v1/").split("/"), body)
        if self.lost and method == "POST":
            self.lost -= 1
            raise RunnerError("Cursor could not be reached (TimeoutError).")
        return out

    def _answer(self, method, path, body):
        match method, path:
            case "GET", ["models"]:
                efforts = ("low", "medium", "high")
                variants = [{"params": [{"id": "effort", "value": v}]} for v in efforts]
                return {"items": [{"id": "grok-4.7", "variants": variants}]}
            case "POST", ["agents"]:
                if body["agentId"] in self.agents:
                    raise Refused("agent_id_conflict", "Exists.")
                self.agents[body["agentId"]] = SimpleNamespace(
                    body=body, runs=[], archived=False, gone=False
                )
                return {"run": {"id": self._begin(body["agentId"], body)}}
        a = self.agents[path[1]]
        if a.gone:
            raise SessionLost("The cloud agent is gone.")
        match method, path[2:]:
            case "GET", []:
                return {"latestRunId": a.runs[-1]["id"]}
            case "POST", ["runs"]:
                if a.archived:
                    raise Refused("agent_archived", "Archived.")
                if a.runs[-1]["status"] == "RUNNING":
                    raise Refused("agent_busy", "Busy.")
                return {"run": {"id": self._begin(path[1], body)}}
            case "GET", ["runs", run]:
                return next(r for r in a.runs if r["id"] == run)
            case "POST", ["runs", run, "cancel"]:
                next(r for r in a.runs if r["id"] == run)["status"] = "CANCELLED"
            case "GET", ["usage"]:
                return {"cost": {"rawCostCents": 50.0 * len(a.runs)}}
            case "POST", ["archive"]:
                a.archived = True
            case "POST", ["unarchive"]:
                a.archived = False
        return {}

    def _begin(self, agent, body):
        runs = self.agents[agent].runs
        text = body["prompt"]["text"]
        runs.append({"id": f"run-{len(runs) + 1}", "status": "RUNNING", "text": text})
        return runs[-1]["id"]


class FakeHost:
    """GitHub, as far as the branches in this bare repository go."""

    url = "https://github.com/me/app/pull/1"

    def __init__(self, remote):
        self.remote, self.made = remote, []

    def _git(self, *args):
        return forge.run(self.remote, "git", *args).strip()

    def tip(self, branch):
        return self._git("for-each-ref", "--format=%(objectname)", f"refs/heads/{branch}") or None

    def create_branch(self, branch, commit):
        self._git("branch", branch, commit)

    def delete_branch(self, branch, commit):
        if (tip := self.tip(branch)) != commit:
            return tip is None
        self._git("branch", "-D", branch)
        return True

    def compare(self, base, commit):
        since = f"{base}...{commit}"
        counts = self._git("diff", "--numstat", "--no-renames", since).splitlines()
        states = dict(
            x.split("\t")[::-1]
            for x in self._git("diff", "--name-status", "--no-renames", since).splitlines()
        )
        files = []
        for added, removed, name in (x.split("\t") for x in counts):
            shown = [self._git("rev-parse", f"{commit}:{name}")] if states[name] != "D" else []
            files.append(forge.Changed(name, name, states[name], int(added), int(removed), shown))
        commits = int(self._git("rev-list", "--count", commit, "--not", base))
        return forge.Change(commits, files, self.complete)

    complete = True

    def entries(self, commit, folder):
        kinds = {"040000": "folder", "120000": "link", "100644": "file"}
        try:
            found = self._git("ls-tree", f"{commit}:{folder}").splitlines()
        except CabanaError:
            return {}
        return {
            name: forge.Entry(kinds[meta.split()[0]], meta.split()[2])
            for meta, name in (x.split("\t") for x in found)
        }

    def blob(self, id):
        return self._git("cat-file", "blob", id)

    def find_pr(self, branch):
        return None

    def create_pr(self, branch, base, title, body):
        self.made.append((branch, base, title))
        return self.url


class World:
    def __init__(self, ops, remote, work):
        self.ops, self.store, self.cursor = ops, ops.store, ops.cloud
        self.remote, self.work, self.host = remote, work, FakeHost(remote)
        self.watch = cloud.Watch(ops)

    def start(self, title="Add login", **kw):
        self.task = self.store.new_task(title, "app", cloud=True, **kw)
        self.ops.start(self.task)
        return self.task

    @property
    def session(self):
        return self.store.session(self.task)

    @property
    def agent(self):
        return self.cursor.agents[self.session["runner_id"]]

    def end(self, report="", status="FINISHED"):
        """The agent's turn ends, and cabana looks."""
        text = json.dumps(report) if isinstance(report, dict) else report
        self.agent.runs[-1] |= {"status": status, "result": text}
        return self.watch.round()

    def cards(self):
        return [(i["kind"], i["title"]) for i in self.store.open_items(self.task)]

    def commit(self, name="login.txt", text="hi"):
        """What the agent does on the server: commit on the task's branch and push it."""
        branch = self.store.task(self.task)["branch"]
        sh("git", "fetch", "-q", "origin", cwd=self.work)
        sh("git", "checkout", "-q", "-B", branch, f"origin/{branch}", cwd=self.work)
        (self.work / name).write_text(text)
        sh("git", "add", "-A", cwd=self.work)
        sh("git", "commit", "-qm", "work", cwd=self.work)
        sh("git", "push", "-q", "origin", branch, cwd=self.work)
        return self.head()

    def head(self):
        return git(self.work, "rev-parse", "HEAD").strip()

    def push(self, commit=None, **kw):
        return {
            "kind": "request-push",
            "name": "Login page",
            "commit": commit or self.commit(),
            "title": "Add a login page",
            "brief": "Users can log in.",
            "try_it": "",
            "risks": [],
            "decided": [],
            "summary": "### Done\nAll.",
        } | kw

    def branches(self):
        out = git(self.remote, "branch", "--format=%(refname:short)")
        return set(out.split()) - {"main"}


@pytest.fixture
def world(ops, repo, tmp_path, monkeypatch):
    remote, work = tmp_path / "remote.git", tmp_path / "server"
    sh("git", "init", "-q", "--bare", "-b", "main", str(remote), cwd=tmp_path)
    sh("git", "remote", "add", "origin", str(remote), cwd=repo)
    sh("git", "push", "-q", "-u", "origin", "main", cwd=repo)
    sh("git", "clone", "-q", str(remote), str(work), cwd=tmp_path)
    for k, v in (("email", "a@example.com"), ("name", "agent")):
        sh("git", "config", f"user.{k}", v, cwd=work)
    monkeypatch.setattr(forge, "repo_url", lambda p: "https://github.com/me/app")
    world = World(Ops(ops.cfg, ops.store, ops.runner, FakeCursor()), remote, work)
    monkeypatch.setattr(forge, "forge_for", lambda p: world.host)
    return world


def project(world, **kw):
    now = world.ops.cfg.now
    now.projects["app"] = now.projects["app"].__class__(**{**now.projects["app"].__dict__, **kw})


# starting


def test_it_starts_on_its_own_branch_with_all_it_needs(world):
    world.start()
    body = world.agent.body
    text = body["prompt"]["text"]
    assert body["repos"][0]["startingRef"] == "cabana/T1-add-login"
    assert world.branches() == {"cabana/T1-add-login"}
    for part in ("You run in the cloud", "Name the task", "Choose the workflow", "## 2. Build"):
        assert part in text
    assert {h["name"] for h in body["customSubagents"]} >= {"builder", "planner", "reviewer"}
    builder = next(h for h in body["customSubagents"] if h["name"] == "builder")
    assert builder["model"]["params"] == [{"id": "effort", "value": "low"}]
    assert "You are the builder" in builder["prompt"] and "Add login" in builder["prompt"]
    assert not world.ops.runner.started  # nothing on this computer


def test_a_quick_task_gets_its_model_and_no_feature_skill(world):
    world.start(workflow="quick")
    assert world.session["model"] == "grok-4.7@low"
    text = world.agent.body["prompt"]["text"]
    assert "marked this task quick" in text and "Choose the workflow" not in text


def test_a_running_task_shows_the_models_it_started_with(world):
    world.start()
    now = world.ops.cfg.now
    world.ops.cfg.now = replace(now, cloud=dict.fromkeys(now.cloud, "newer"))
    world.end(ASK)
    [helper] = cloud.subagents(world.store, world.task)
    assert helper["model"] == now.cloud["strong"]


def test_a_start_whose_answer_got_lost_does_not_start_two(world):
    world.cursor.lost = 1
    with pytest.raises(RunnerError):
        world.start()
    assert world.store.session(world.task) is None
    world.ops.start(world.task)
    assert len(world.cursor.agents) == 1 and world.session["run_id"] == "run-1"


def on_gitlab(world, monkeypatch):
    project(world, forge="gitlab", forge_host="gitlab.com")
    monkeypatch.setattr(forge, "repo_url", lambda p: "https://gitlab.com/me/app")


@pytest.mark.parametrize("kind", ["github", "gitlab"])
def test_not_on_your_own_server(world, kind):
    project(world, forge=kind, forge_host="git.example.com")
    with pytest.raises(CabanaError, match="not on github.com or gitlab.com"):
        world.start()


def test_a_project_on_gitlab(world, monkeypatch):
    on_gitlab(world, monkeypatch)
    world.start()
    assert world.agent.body["repos"][0]["url"] == "https://gitlab.com/me/app"
    assert world.branches() == {"cabana/T1-add-login"}


@pytest.mark.parametrize(
    "said",
    ["[invalid_argument] Error", "The SCM integration does not have access to repository me/app."],
)
def test_a_repository_on_gitlab_that_cursor_cannot_use(world, monkeypatch, said):
    def refuse(*args):
        raise Refused("validation_error", said)

    on_gitlab(world, monkeypatch)
    monkeypatch.setattr(world.cursor, "create", refuse)
    with pytest.raises(CabanaError, match="Sync Repos"):
        world.start()
    assert not world.branches()


def test_without_a_key_nothing_is_pushed(world):
    world.cursor.saved = None
    with pytest.raises(CabanaError, match="setup page"):
        world.start()
    assert not world.branches()


def test_a_repository_that_cursor_cannot_use(world, monkeypatch):
    def refuse(*args):
        raise Refused("validation_error", "No access to repository me/app to verify.")

    monkeypatch.setattr(world.cursor, "create", refuse)
    with pytest.raises(CabanaError, match="Allow it under"):
        world.start()
    assert not world.branches()  # nothing is left behind


def test_unpushed_commits_are_named(world, repo):
    sh("git", "commit", "-q", "--allow-empty", "-m", "mine", cwd=repo)
    world.start()
    assert world.cards() == [("reminder", "Started without your unpushed commits on main")]


def test_its_lead_can_be_picked_until_it_starts(world):
    task = world.store.new_task("X", "app", cloud=True)
    lead = lambda: world.ops.lead(world.store.task(task))["model"]
    with pytest.raises(CabanaError, match="runs on Cursor"):
        world.ops.pick_lead(task, "codex", "other")
    world.ops.pick_lead(task, "cursor", "grok-4.7@medium")  # the standard one
    assert world.store.task(task)["lead"] is None and lead() == "grok-4.7@medium"
    world.ops.pick_lead(task, "cursor", "grok-4.7@high")
    assert lead() == "grok-4.7@high"
    agent = world.ops.start(task)
    body = world.cursor.agents[agent].body
    assert body["model"]["params"] == [{"id": "effort", "value": "high"}]
    cheap = [{"id": "effort", "value": "low"}]
    assert cheap in [a["model"]["params"] for a in body["customSubagents"]]
    assert world.store.session(task)["model"] == "grok-4.7@high"
    with pytest.raises(CabanaError, match="has started"):
        world.ops.pick_lead(task, "cursor", "grok-4.7@low")


def test_another_lead_ends_a_quick_task_in_the_cloud(world):
    task = world.store.new_task("X", "app", cloud=True, workflow="quick")
    world.ops.pick_lead(task, "cursor", "grok-4.7@low")
    t = world.store.task(task)
    assert (t["workflow"], t["lead"]) == ("quick", None)
    world.ops.pick_lead(task, "cursor", "grok-4.7@medium")
    t = world.store.task(task)
    assert (t["workflow"], t["lead"]) == (None, None)


# reports


def test_a_question_becomes_a_card_and_the_answer_goes_back(world):
    world.start()
    assert world.watch.round() is None and not world.cards()  # still working
    world.end(ASK)
    [item] = world.store.open_items(world.task)
    assert item["kind"] == "decision" and world.store.task(world.task)["name"] == "Login page"
    assert world.store.task(world.task)["workflow"] == "complex"
    shown = json.loads(item["options"])[0]["visual"]
    assert (world.ops.cfg.home / "files" / "T1" / shown).read_text() == "<p>A</p>"
    world.watch.round()
    assert len(world.store.open_items(world.task)) == 1
    world.ops.answer(item["id"], "a")
    world.watch.round()
    assert "a. SQLite" in world.agent.runs[-1]["text"] and len(world.agent.runs) == 2
    assert world.session["turn_open"] and world.session["run_id"] == "run-2"


def test_several_questions_go_back_as_one_message(world):
    world.start()
    one = {k: ASK[k] for k in ("title", "brief", "options", "recommend", "undo", "risks")}
    top = {k: v for k, v in ASK.items() if k not in one}
    two = one | {"title": "How long?", "visual_html": "<p>wide</p>"}
    world.end(top | {"title": "How do sessions work?", "questions": [one, two]})
    [item] = world.store.open_items(world.task)
    asked = json.loads(item["payload"])["questions"]
    folder = world.ops.cfg.home / "files" / "T1"
    assert (folder / asked[1]["visual"]).read_text() == "<p>wide</p>"
    assert (folder / asked[0]["options"][0]["visual"]).read_text() == "<p>A</p>"
    world.ops.followup(item["id"], "Why?", 2)
    world.watch.round()
    assert f"Q{item['id']}.2 (How long?)" in world.agent.runs[-1]["text"]
    world.end({"kind": "reply", "item": f"Q{item['id']}.2", "text": "Because."})
    assert [m["question"] for m in world.store.thread(item["id"])] == [2, 2]
    world.ops.answer(item["id"], "1a 2b")
    world.watch.round()
    text = world.agent.runs[-1]["text"]
    assert "1. Which store?\na. SQLite" in text and "2. How long?\nb. Postgres" in text


def test_sub_agents_show_as_steps(world):
    world.start()
    world.end(ASK)
    state = view(world.ops, Supervisor(world.ops), world.task)
    steps = {s["name"]: s for s in state["detail"]["steps"]}
    assert steps["Plan"]["agent"]["doing"] == "how to log in"
    assert state["detail"]["cost"]["usd"] == 0.5
    assert state["detail"]["chat_url"].startswith("https://cursor.com/agents/bc-")


def test_a_reply_a_message_and_finished_work(world):
    world.start(name="Login")
    world.end(ASK)
    [item] = world.store.open_items(world.task)
    world.ops.followup(item["id"], "Why?")
    world.watch.round()
    world.end({"kind": "reply", "item": f"Q{item['id']}", "text": "Because."})
    assert [m["body"] for m in world.store.thread(item["id"])] == ["Why?", "Because."]
    world.ops.answer(item["id"], "a")
    world.watch.round()
    world.end({"kind": "done-step", "text": "Found it.", "decided": ["Kept the old one"]})
    assert world.cards() == [("finished", "Finished: Login")]
    assert "Kept the old one" in [p["text"] for p in world.store.points(world.task, "decided")]


def test_a_reply_to_a_question_you_answered_meanwhile_is_dropped(world):
    world.start()
    world.end(ASK)
    [item] = world.store.open_items(world.task)
    world.ops.followup(item["id"], "Why?")
    world.watch.round()
    world.ops.answer(item["id"], "a")
    world.end({"kind": "reply", "item": f"Q{item['id']}", "text": "Because."})
    world.watch.round()
    assert "Answer to Q" in world.agent.runs[-1]["text"]


@pytest.mark.parametrize(
    "bad",
    [
        "I am done.",
        "",
        "[]",
        '{"kind": "party"}',
        {**ASK, "options": 3},
        {**ASK, "brief": "x " * 50},
    ],
)
def test_a_bad_report_goes_back_twice_and_then_to_you(world, bad):
    world.start(name="Login")
    for n in (1, 2):
        world.end(bad)
        assert not world.cards()
        world.watch.round()
        assert "Your report was rejected" in world.agent.runs[-1]["text"]
        assert len(world.agent.runs) == n + 1
    world.end(bad)
    assert world.cards() == [("stopped", "Its reports were rejected")]
    world.ops.resume(world.task)
    world.watch.round()
    world.end(f"Here it is:\n```json\n{json.dumps(ASK)}\n```")
    assert world.cards() == [("decision", "Which store?")]


# pushing


def test_a_push_is_tested_here_and_approved_as_usual(world, repo, monkeypatch):
    project(world, setup=["echo made > made.tmp"], test=["test -f login.txt && rm made.tmp"])
    world.start()
    commit = world.commit()
    world.end(world.push(commit))
    assert suite.test_next(world.ops)
    [item] = world.store.open_items(world.task)
    p = json.loads(item["payload"])
    assert p["commit"] == commit and p["checks"] == ["Tests"] and p["added"] == 1
    assert not (world.ops.cfg.home / "files" / "T1" / "tests").exists()
    assert len(git(repo, "worktree", "list").splitlines()) == 1
    monkeypatch.setattr(forge, "push", lambda *a: pytest.fail("the agent did that"))
    assert world.ops.approve(item["id"]) == world.host.url
    assert world.host.made == [("cabana/T1-add-login", "main", "Add a login page")]
    assert world.agent.archived and world.session["closed_at"]


@pytest.mark.parametrize("good", [True, False])
def test_a_pipeline_can_run_setup_lint_and_tests_instead(world, good):
    class Pipeline:
        def look(self, ops):
            [item] = [i for i in ops.store.open_items() if store.testing(i)]
            if good:
                suite.passed(ops.store, item["id"], names=["Tests", "Lint"])
            else:
                suite.hand_back(ops, item["id"], "broken there")

    project(world, test=["false"], lint=["false"], setup=["false"])  # none of them runs here
    world.ops.pipeline = Pipeline()
    world.start()
    world.end(world.push())
    [item] = world.store.open_items(world.task)
    assert store.testing(item) and not suite.test_next(world.ops)
    if good:
        [item] = world.store.open_items(world.task)
        assert json.loads(item["payload"])["checks"] == ["Tests", "Lint"] and not store.testing(
            item
        )
        return
    world.watch.round()
    assert not world.cards() and "broken there" in world.agent.runs[-1]["text"]


def test_a_failed_test_goes_back_to_the_agent(world):
    project(world, test=["echo broken; false"])
    world.start()
    world.end(world.push())
    assert world.cards() and suite.test_next(world.ops) and not world.cards()
    world.watch.round()
    assert "broken" in world.agent.runs[-1]["text"]


def test_the_tests_wait_while_github_is_away(world, monkeypatch):
    project(world, test=["true"])
    world.start()
    world.end(world.push())
    real = forge.run

    def offline(*args, **kw):
        raise CabanaError("git fetch: Could not resolve host")

    monkeypatch.setattr(forge, "run", offline)
    with pytest.raises(RunnerError):
        suite.test_next(world.ops)
    assert world.cards()
    monkeypatch.setattr(forge, "run", real)
    assert suite.test_next(world.ops) and world.cards()


def test_a_report_about_another_commit_is_refused(world):
    world.start()
    world.commit()
    world.end(world.push("0" * 40))
    world.watch.round()
    assert "Push your work" in world.agent.runs[-1]["text"]


def test_an_approval_covers_only_the_commit_you_saw(world):
    world.start()
    world.end(world.push())
    [item] = world.store.open_items(world.task)
    world.commit("more.txt")
    with pytest.raises(CabanaError, match="moved"):
        world.ops.approve(item["id"])


def test_an_approval_after_the_branch_is_gone(world):
    world.start()
    commit = world.commit()
    world.end(world.push(commit))
    [item] = world.store.open_items(world.task)
    world.host.delete_branch("cabana/T1-add-login", commit)
    with pytest.raises(CabanaError, match="no longer on the server"):
        world.ops.approve(item["id"])


@pytest.mark.parametrize("more", [False, True])
def test_the_branch_goes_after_the_merge_unless_it_has_more(world, more):
    world.start()
    world.end(world.push())
    [item] = world.store.open_items(world.task)
    world.ops.approve(item["id"])
    world.store.set("task", world.task, pr=json.dumps({"state": "merged", "checks": "none"}))
    if more:
        world.commit("more.txt")
    world.ops.done(world.task, force=True)
    assert world.branches() == ({"cabana/T1-add-login"} if more else set())


def test_github_being_away_is_not_the_agents_fault(world, monkeypatch):
    world.start()
    report = world.push()
    real = forge.run

    def offline(*args, **kw):
        raise CabanaError("git fetch: Could not resolve host")

    monkeypatch.setattr(forge, "run", offline)
    assert "resolve host" in world.end(report)
    assert world.session["turn_open"] and not world.session["rejected"]
    monkeypatch.setattr(forge, "run", real)
    world.watch.round()
    assert world.cards() == [("push", "Add a login page")]


def test_leftovers_of_an_interrupted_check_do_not_matter(world, repo):
    world.start()
    left = world.ops.cfg.home / "files" / "T1" / "checks"
    sh("git", "worktree", "add", "-q", "--detach", str(left), "main", cwd=repo)
    (left / "junk").write_text("x")
    world.end(world.push())
    assert world.cards() == [("push", "Add a login page")]


def test_a_failed_pipeline_sends_the_log_itself(world, monkeypatch):
    world.start()
    world.end(world.push())
    payload = json.dumps({"label": "x", "failed": [["ci", "u"]], "url": "u"})
    world.store.add_item(world.task, "stopped", "Pipeline failed", "ci", payload=payload)
    [push, _] = world.store.open_items(world.task)
    world.store.set("item", push["id"], state="answered", answer="Approved. https://x")
    log = SimpleNamespace(name="ci", url="u", text="start\n" + "x\n" * 200 + "the cause")
    host = SimpleNamespace(failed_logs=lambda name, url: [log])
    monkeypatch.setattr(forge, "forge_for", lambda p: host)
    world.ops.resume(world.task)
    world.watch.round()
    text = world.agent.runs[-1]["text"]
    assert "the cause" in text and "start\n" in text and str(world.ops.cfg.home) not in text


# outages


def restarted(world):
    """cabana stopped and started again: only the database is left."""
    store = Store(world.ops.cfg.home / "cabana.db")
    world.ops = Ops(world.ops.cfg, store, world.ops.runner, world.cursor)
    world.store, world.watch = store, cloud.Watch(world.ops)


@pytest.mark.parametrize("restart", [False, True])
def test_offline_changes_nothing(world, restart):
    world.start()
    world.agent.runs[-1] |= {"status": "FINISHED", "result": json.dumps(ASK)}
    world.cursor.down = True
    for _ in range(5):
        assert "could not be reached" in world.watch.round()
    assert not world.cards() and world.session["turn_open"]
    if restart:
        restarted(world)
    world.cursor.down = False
    assert world.watch.round() is None
    assert world.cards() == [("decision", "Which store?")]


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("arrived", [False, True])
def test_an_answer_is_neither_lost_nor_sent_twice(world, monkeypatch, arrived, restart):
    monkeypatch.setattr(cloud, "RETRY", cloud.timedelta())
    world.start()
    world.end(ASK)
    world.ops.answer(world.store.open_items(world.task)[0]["id"], "a")
    if arrived:
        world.cursor.lost = 1
    else:
        world.cursor.down = True
    assert "could not be reached" in world.watch.round()
    assert world.store.pending(world.task)[0]["error"]
    world.cursor.down = False
    if restart:
        restarted(world)
    world.watch.round()
    assert not world.store.pending(world.task)
    assert [("SQLite" in r["text"]) for r in world.agent.runs[1:]] == [True]
    world.end({"kind": "done-step", "text": "Done."})
    assert world.cards() == [("finished", "Finished: Login page")]


def test_a_refused_key_gives_one_card_until_it_works(world):
    world.start()
    world.agent.runs[-1] |= {"status": "FINISHED", "result": json.dumps(ASK)}
    world.cursor.valid = False
    for _ in range(3):
        assert "does not accept" in world.watch.round()
    [card] = world.store.open_items(world.task)
    assert card["title"] == "Cursor needs a new API key"
    world.ops.dismiss(card["id"])
    world.watch.round()
    assert not world.cards()  # not again
    world.cursor.valid = True
    world.watch.round()
    assert world.cards() == [("decision", "Which store?")]


def test_a_turn_that_fails_gets_one_more(world):
    world.start()
    world.end(status="ERROR")
    world.watch.round()
    assert len(world.agent.runs) == 2 and not world.cards()
    world.end(status="EXPIRED")
    assert world.cards() == [("stopped", "Stopped early twice")]


def test_one_you_cancelled_at_cursor_waits_for_you(world):
    world.start()
    world.end(status="CANCELLED")
    assert world.cards() == [("stopped", "Stopped at Cursor")]


def test_a_new_agent_takes_over_from_one_that_is_gone(world):
    world.start()
    world.commit()
    world.end(ASK)
    first = world.agent
    first.gone = True
    world.ops.answer(world.store.open_items(world.task)[0]["id"], "a")
    world.watch.round()
    text = world.agent.runs[0]["text"]
    assert world.agent is not first and len(world.cursor.agents) == 2
    assert "Its commits are on this branch" in text and "a. SQLite" in text
    assert "You run in the cloud" in text and world.agent.body["repos"][0]["startingRef"]
    assert not world.store.pending(world.task) and world.session["turn_open"]


def test_one_bad_task_does_not_hold_up_another(world):
    world.start("First")
    world.agent.runs.clear()  # makes the stand-in fail in an unexpected way
    first = world.task
    world.start("Second")
    world.end(ASK)
    assert world.cards() == [("decision", "Which store?")]
    assert not world.store.open_items(first)


def test_the_local_loop_leaves_cloud_tasks_alone(world):
    world.start()
    world.end(ASK)
    world.ops.answer(world.store.open_items(world.task)[0]["id"], "a")
    world.cursor.down = True
    local = world.store.new_task("Here", "app", name="Here")
    world.ops.start(local)
    asked = len(world.cursor.asked)
    Supervisor(world.ops).tick()
    assert len(world.cursor.asked) == asked and world.store.pending(world.task)
    assert world.store.session(local)["status"] == "idle"


# ending


def test_cancelling_removes_an_empty_branch(world):
    world.start()
    world.ops.cancel(world.task)
    assert world.agent.archived and world.agent.runs[-1]["status"] == "CANCELLED"
    assert not world.branches() and not world.store.events(world.task, "kept")


def test_cancelling_keeps_a_branch_with_work(world):
    world.start()
    world.commit()
    world.ops.cancel(world.task)
    assert world.branches() == {"cabana/T1-add-login"}
    assert "kept on GitHub" in world.store.events(world.task, "kept")[0]["body"]


def test_a_task_you_cancel_during_the_tests_gets_no_card(world):
    world.start()
    report = world.push()
    s = world.session
    world.ops.cancel(world.task)
    world.watch._take(s, json.dumps(report))
    assert not world.cards() and not world.store.pending(world.task)


def test_closing_a_working_task_needs_force(world):
    world.start()
    with pytest.raises(CabanaError, match="working"):
        world.ops.close(world.task)
    world.ops.close(world.task, force=True)
    assert world.agent.archived
    world.ops.resume(world.task)
    world.watch.round()
    assert not world.agent.archived and world.session["turn_open"]


def test_the_key_is_nowhere(world, capfd):
    world.start()
    world.end(ASK)
    world.cursor.valid = False
    world.ops.answer(world.store.open_items(world.task)[0]["id"], "a")
    world.watch.round()
    page = json.dumps(view(world.ops, Supervisor(world.ops), world.task))
    out = capfd.readouterr()
    files = [p.read_bytes() for p in world.ops.cfg.home.rglob("*") if p.is_file()]
    assert KEY not in page + out.out + out.err and not any(KEY.encode() in f for f in files)
    assert all(KEY not in r["text"] for r in world.agent.runs)


# the page and the command line


def test_a_new_task_in_the_cloud_is_checked_first(world):
    from fastapi.testclient import TestClient

    from cabana.web.app import create_app

    host = f"http://127.0.0.1:{world.ops.cfg.port}"
    app = create_app(Supervisor(world.ops))
    web = TestClient(app, base_url=host, headers={"Origin": host})
    data = {"title": "Fix it", "project": "app", "cloud": True}
    world.cursor.saved = None
    assert "setup page" in web.post("/api/tasks", json=data).json()["detail"]
    world.cursor.saved = KEY
    said = web.post("/api/tasks", json=data).json()
    assert said["cloud"] and said["tasks"][0]["cloud"] and KEY not in json.dumps(said)
    project(world, forge="gitlab", forge_host="git.example.com")
    assert "github.com" in web.post("/api/tasks", json=data).json()["detail"]
    assert len(world.store.tasks()) == 1


def test_a_failed_check_shows_on_its_own_task(world):
    world.start()
    world.cursor.down = True
    world.watch.round()
    sup = Supervisor(world.ops)
    sup.cloud_errors = dict(world.watch.seen)
    [t] = view(world.ops, sup)["tasks"]
    assert "could not be reached" in t["away"] and t["line"] == "Working"


# which projects can run there


@pytest.fixture
def checks(world, monkeypatch):
    world.cursor.repositories = lambda: ["https://github.com/Me/App"]
    return cloud.Checks(world.ops)


def test_a_project_that_can_run_in_the_cloud(checks):
    assert checks.round() == {"app": {"problem": None, "warnings": []}}


def test_nothing_is_checked_without_a_key(world, checks):
    world.cursor.saved = None
    assert checks.round() == {}


@pytest.mark.parametrize("kind", ["github", "gitlab"])
def test_a_project_elsewhere_is_a_problem(world, checks, kind):
    project(world, forge=kind, forge_host="git.example.com")
    assert checks.round()["app"]["problem"] == "Not on github.com or gitlab.com"


def test_gitlab_is_missing_from_cursors_list_without_a_warning(world, checks, monkeypatch):
    on_gitlab(world, monkeypatch)
    monkeypatch.setattr(world.cursor, "repositories", lambda: pytest.fail("nothing to look up"))
    assert checks.round() == {"app": {"problem": None, "warnings": []}}
    project(world, base="next")
    assert checks.round()["app"]["problem"] == "No next branch on GitLab"


def test_a_project_without_an_address_is_a_problem(checks, monkeypatch):
    monkeypatch.setattr(forge, "repo_url", lambda p: None)
    assert checks.round()["app"]["problem"] == "No GitHub address"


def test_a_base_branch_that_is_only_here_is_a_problem_until_pushed(world, checks, repo):
    sh("git", "branch", "next", cwd=repo)
    project(world, base="next")
    assert checks.round()["app"]["problem"] == "No next branch on GitHub"
    sh("git", "push", "-q", "origin", "next", cwd=repo)
    assert checks.round()["app"]["problem"] is None  # at once


def test_offline_stops_nothing(world, checks, repo, monkeypatch):
    def offline(*args, **kw):
        raise RunnerError("offline")

    project(world, base="next")
    monkeypatch.setattr(forge, "run", offline)
    world.cursor.repositories = offline
    assert checks.round() == {"app": {"problem": None, "warnings": []}}


def test_what_the_agent_would_lack_is_a_warning(world, checks, repo):
    asked = []
    world.cursor.repositories = lambda: asked.append(1) or ["https://github.com/me/other"]
    sh("git", "commit", "-q", "--allow-empty", "-m", "mine", cwd=repo)
    found = checks.round()["app"]
    assert found["problem"] is None
    assert [x["text"] for x in found["warnings"]] == [
        "Cursor may not have access to me/app.",
        "The cloud agent will not see your 1 unpushed commit on main.",
    ]
    checks.round()
    assert len(asked) == 1  # Cursor's limit is strict
    world.cursor.known = world.cursor.saved = "another"
    checks.round()
    assert len(asked) == 2


# stopping


def test_a_stop_cancels_the_turn_and_keeps_the_agent(world):
    world.start()
    world.ops.stop(world.task)
    assert world.agent.runs[-1]["status"] == "CANCELLED" and not world.agent.archived
    assert not world.session["turn_open"] and world.session["cost"] == 0.5
    world.watch.round()
    assert not world.cards()  # not "Stopped at Cursor"
    world.ops.note(world.task, "Use SQLite")
    world.watch.round()
    text = world.agent.runs[-1]["text"]
    assert text.startswith(prompts.AFTER_STOP) and "Use SQLite" in text
    assert world.session["turn_open"] and not world.session["stopped"]


def test_a_report_during_a_stop_gives_no_card(world):
    world.start()
    s = world.session
    world.ops.stop(world.task)
    world.watch._take(s, json.dumps(ASK))
    assert not world.cards() and not world.store.pending(world.task)


def test_after_a_stop_only_what_was_tried_counts_as_tried(world):
    world.start()
    world.commit()
    world.end(ASK)
    world.ops.answer(world.store.open_items(world.task)[0]["id"], "a")
    world.cursor.lost = 1
    world.watch.round()  # it arrived, but the reply to that got lost
    world.ops.stop(world.task)
    world.ops.note(world.task, "Also log out")
    world.store.retry_now(world.task)
    world.watch.round()
    text = world.agent.runs[-1]["text"]
    assert len(world.agent.runs) == 3 and "a. SQLite" in text and "Also log out" not in text
    world.end({"kind": "tell", "text": "Done."})
    world.watch.round()
    assert "Also log out" in world.agent.runs[-1]["text"] and not world.store.pending(world.task)


def test_a_failed_stop_can_be_tried_again(world, monkeypatch):
    world.start()

    def down(*a):
        raise RunnerError("network")

    monkeypatch.setattr(world.ops.cloud, "cancel", down)
    with pytest.raises(RunnerError):
        world.ops.stop(world.task)
    assert world.session["status"] == SessionStatus.WORKING and not world.session["turn_open"]
    assert view(world.ops, Supervisor(world.ops), world.task)["detail"]["busy"]  # so Stop is there


def test_a_rejected_reply_goes_back_while_the_rest_is_held(world):
    world.start()
    world.end(ASK)
    q = world.store.open_items(world.task)[0]["id"]
    world.ops.answer(q, "a")
    world.watch.round()
    undo.undo(world.ops, q)
    world.ops.followup(q, "Why?")
    world.watch.round()
    world.end({"kind": "nonsense"})
    world.watch.round()
    assert "Your report was rejected" in world.agent.runs[-1]["text"]


def test_the_cloud_prompt_leaves_out_what_does_not_fit(world):
    path = world.ops.cfg.home / "workflows" / "lock-audit.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("---\ndescription: Audit\nprojects:\n  - web\n---\nDo it.\n")
    world.start()
    text = world.agent.body["prompt"]["text"]
    assert "- complex:" in text and "- lock-audit:" not in text
    assert "<workflow name='lock-audit'>" not in text


def test_a_workflow_with_a_verifier_does_not_run_there(world, monkeypatch, sup):
    monkeypatch.setattr(cloud, "ready", lambda *a: None)
    with pytest.raises(CabanaError, match="does not run in the cloud"):
        world.start(workflow="verified")
    web = TestClient(create_app(sup), base_url=HOST, headers={"Origin": HOST})
    data = {"title": "x", "project": "app", "workflow": "verified", "cloud": True}
    assert "does not run in the cloud" in web.post("/api/tasks", json=data).text
    world.start()
    first = world.agent.runs[0]["text"]
    assert (
        "- complex:" in first
        and "- verified:" not in first
        and "<workflow name='verified'>" not in first
    )
    assert "- verifier:" not in first and "verifier" not in json.dumps(
        world.agent.body["customSubagents"]
    )
    with pytest.raises(CabanaError, match="does not run in the cloud"):
        world.ops.choose_workflow(world.task, "verified")


# Checks of the workflow's steps


CHECK = "echo looking; test -e fixed"


def with_check(world, tries=2, **kw):
    path = world.ops.cfg.home / "workflows" / "ship.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = f"  - Build\n  - Verify (check: {CHECK}, tries: {tries})\n"
    path.write_text(f"---\ndescription: Ship\nsteps:\n{lines}---\nDo it.\n")
    project(world, test=[], lint=[], **kw)
    return world.start(workflow="ship")


def last(world):
    return world.agent.runs[-1]["text"]


def test_a_failed_check_is_no_rejected_report(world):
    task = with_check(world, tries=4)
    for bad in range(2):
        world.end({"kind": "nonsense"})
        world.watch.round()
        assert world.session["rejected"] == bad + 1
    for n in range(1, 4):
        world.end(world.push(world.commit(text=str(n))))
        assert world.session["rejected"] == 2 and not world.store.open_items(task)
        world.watch.round()
        assert f"Verify, try {n} of 4: `{CHECK}` failed." in last(world)
        assert "looking" in last(world) and "report was rejected" not in last(world)
    world.end(world.push(world.commit(text="4")))
    assert world.cards() == [("decision", "Verify failed 4 times")]
    assert not world.store.pending(task) and world.session["status"] == SessionStatus.IDLE
    runs = len(world.agent.runs)
    world.watch.round()
    assert len(world.agent.runs) == runs


def failed(world, tries=1):
    """The card after the last try."""
    with_check(world, tries)
    world.end(world.push())
    return world.store.open_items(world.task)[0]["id"]


def test_try_again_reaches_the_agent(world):
    q = failed(world)
    option = prompts.option_text(world.store.item(q), "a")
    world.ops.answer(q, f"{option}\n\nLook at the clock")
    world.watch.round()
    assert "Look at the clock" in last(world) and "You have 1 more try." in last(world)
    assert "commit, push and request the push again" in last(world)
    assert "run `cabana check" not in last(world)
    world.end(world.push(world.head()))  # the same commit runs again, because it failed
    assert world.cards() == [("decision", "Verify failed")]
    world.ops.answer(world.store.open_items(world.task)[0]["id"], "a")
    world.watch.round()
    world.end(world.push(world.commit("fixed")))
    assert world.cards() == [("push", "Add a login page")]


def test_a_skipped_check_lets_the_push_through(world):
    world.ops.answer(failed(world), "b")
    world.watch.round()
    assert "the user skips Verify" in last(world)
    world.end(world.push(world.head()))
    assert world.cards() == [("push", "Add a login page")]


def test_stop_sends_nothing_until_you_write(world):
    q = failed(world)
    world.ops.answer(q, "c")
    world.watch.round()
    assert not world.store.pending(world.task) and world.session["stopped"]
    assert not any(path.endswith("/cancel") for _, path in world.cursor.asked)
    runs = len(world.agent.runs)
    world.ops.note(world.task, "Go on")
    world.watch.round()
    assert len(world.agent.runs) == runs + 1 and "Go on" in last(world)


def test_a_check_runs_in_the_fresh_folder(world):
    seen = world.work.parent / "seen"
    with_check(world, setup=[f"pwd > {seen}"])
    folder = world.ops.cfg.home / "files" / f"T{world.task}" / "checks"
    world.end(world.push())
    assert seen.read_text().strip().endswith(f"T{world.task}/checks") and not folder.exists()
    with pytest.raises(CabanaError, match="at its push request"):
        world.ops.check(world.task, "Verify")


def test_the_cloud_prompt_leaves_out_the_command(world):
    with_check(world)
    text = world.agent.body["prompt"]["text"]
    assert "`cabana step`, `cabana check`, `cabana parts`" in text
    assert "cabana runs the checks itself when you send" in text


@pytest.fixture
def behind(repo, tmp_path):
    """A repository whose remote has a new commit, and what `origin/main` must become."""
    server, other = tmp_path / "server.git", tmp_path / "other"
    sh("git", "clone", "-q", "--bare", str(repo), str(server), cwd=tmp_path)
    sh("git", "remote", "add", "origin", str(server), cwd=repo)
    cloud.fetch(repo, "main")
    sh("git", "clone", "-q", str(server), str(other), cwd=tmp_path)
    me = ("-c", "user.name=t", "-c", "user.email=t@example.com")
    sh("git", *me, "commit", "-q", "--allow-empty", "-m", "new", cwd=other)
    sh("git", "push", "-q", "origin", "HEAD:main", cwd=other)
    return repo, git(other, "rev-parse", "HEAD").strip()


def sleeps(monkeypatch, sleep):
    """Only in `cloud`. `subprocess` and other threads sleep too."""
    monkeypatch.setattr(cloud, "time", SimpleNamespace(sleep=sleep))


def test_a_fetch_waits_for_another_one_of_the_same_branch(behind, monkeypatch):
    repo, new = behind
    lock = repo / ".git/refs/remotes/origin/main.lock"
    lock.touch()
    waits = []
    sleeps(monkeypatch, lambda s: (waits.append(s), lock.unlink()))
    cloud.fetch(repo, "main")
    assert len(waits) == 1
    assert git(repo, "rev-parse", "origin/main").strip() == new


def test_a_fetch_gives_up_on_a_lock_that_stays(behind, monkeypatch):
    repo, _ = behind
    (repo / ".git/refs/remotes/origin/main.lock").touch()
    waits = []
    sleeps(monkeypatch, waits.append)
    with pytest.raises(RunnerError, match="unable to update local ref"):
        cloud.fetch(repo, "main")
    assert len(waits) == 2


def test_a_fetch_that_fails_otherwise_says_so_at_once(behind, monkeypatch):
    repo, _ = behind
    sh("git", "remote", "set-url", "origin", str(repo / "gone"), cwd=repo)
    sleeps(monkeypatch, lambda s: pytest.fail("it waited"))
    with pytest.raises(RunnerError):
        cloud.fetch(repo, "main")


# a project without a folder on this computer


@pytest.fixture
def nowhere(world):
    """Any use of Git in the project's folder fails, because there is none."""

    class Pipeline:
        def look(self, ops):
            for item in filter(store.testing, ops.store.open_items()):
                suite.passed(ops.store, item["id"])

    world.ops.pipeline = Pipeline()
    project(world, path=NOWHERE, repo="me/app", test=["false"], lint=["false"])
    return world


def payload(world):
    [item] = world.store.open_items(world.task)
    return json.loads(item["payload"])


def test_a_push_without_a_folder(nowhere):
    nowhere.start()
    assert not nowhere.store.open_items(nowhere.task)  # no word about unpushed commits
    commit = nowhere.commit()
    nowhere.end(nowhere.push(commit))
    suite.test_next(nowhere.ops)
    p = payload(nowhere)
    assert p["commit"] == commit and (p["files"], p["added"], p["removed"]) == (1, 1, 0)
    assert p["checks"] == ["Tests"] and p["pipeline_changed"] == [] and "partial" not in p
    [item] = nowhere.store.open_items(nowhere.task)
    assert nowhere.ops.approve(item["id"]) == nowhere.host.url


def test_a_change_of_the_pipeline_is_never_automatic(nowhere):
    project(nowhere, automerge=True)
    nowhere.start()
    nowhere.commit(".gitlab-ci.yml")
    nowhere.end(nowhere.push())
    p = payload(nowhere)
    assert p["pipeline_changed"] == [".gitlab-ci.yml"] and not p.get("automatic")
    assert "pipeline" in p["review_reason"]


def test_a_change_that_the_server_does_not_show_in_full(nowhere):
    project(nowhere, automerge=True)
    nowhere.host.complete = False
    nowhere.start()
    nowhere.end(nowhere.push())
    assert payload(nowhere)["partial"] and "too large" in payload(nowhere)["review_reason"]


def test_an_empty_or_moved_branch_without_a_folder(nowhere):
    nowhere.start()
    nowhere.end(nowhere.push(nowhere.host.tip("main")))
    nowhere.watch.round()
    assert "changes nothing" in nowhere.agent.runs[-1]["text"]
    nowhere.commit()
    nowhere.end(nowhere.push("0" * 40))
    nowhere.watch.round()
    assert "Push your work" in nowhere.agent.runs[-1]["text"]


@pytest.mark.parametrize("work", [True, False])
def test_cancelling_without_a_folder(nowhere, work):
    nowhere.start()
    if work:
        nowhere.commit()
    nowhere.ops.cancel(nowhere.task)
    assert bool(nowhere.branches()) == work


def test_it_starts_only_in_the_cloud_and_with_a_pipeline(nowhere):
    here = nowhere.store.new_task("Here", "app")
    with pytest.raises(CabanaError, match="not on this computer"):
        nowhere.ops.start(here)
    nowhere.ops.pipeline = None
    with pytest.raises(CabanaError, match="Nothing can run the tests"):
        nowhere.start()


def test_a_workflow_with_a_command_needs_a_folder(nowhere):
    flow = nowhere.ops.cfg.home / "workflows" / "smoke.md"
    flow.parent.mkdir(exist_ok=True)
    flow.write_text("---\ndescription: d\nsteps:\n  - Smoke (check: make smoke)\n---\nDo it.\n")
    with pytest.raises(CabanaError, match="does not run in the cloud"):
        nowhere.start(workflow="smoke")


@pytest.mark.parametrize("linked", [False, True])
def test_a_skill_without_a_folder(nowhere, linked):
    sh("git", "checkout", "-q", "main", cwd=nowhere.work)
    (real := nowhere.work / ".agents" / "skills" / "other").mkdir(parents=True)
    (real / "SKILL.md").write_text("---\nname: tidy\n---\nTidy up.\n")
    if linked:
        (nowhere.work / ".claude").mkdir()
        (nowhere.work / ".claude" / "skills").symlink_to("../.agents/skills")
    sh("git", "add", "-A", cwd=nowhere.work)
    sh("git", "commit", "-qm", "skill", cwd=nowhere.work)
    sh("git", "push", "-q", "origin", "main", cwd=nowhere.work)
    p = nowhere.ops.cfg.project("app")
    agent, folder = ("claude-code", ".claude") if linked else ("cursor", ".agents")
    assert skills.find("tidy", p, agent, True).path == f"{folder}/skills/other/SKILL.md"
    with pytest.raises(CabanaError, match="only the project's own"):
        skills.find("gone", p, agent, True)
