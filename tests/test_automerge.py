"""Routine push requests that cabana approves by itself."""
# ruff: noqa: F811

import json
import re
from dataclasses import replace
from datetime import datetime

import pytest
from conftest import sh
from fastapi.testclient import TestClient
from test_push import CREATED, HOST, PR, configure, host, pushed, remote, request, tree  # noqa: F401

from cabana import automerge, cli, config, gate, workflows
from cabana import ops as ops_module
from cabana.config import CabanaError
from cabana.store import automatic
from cabana.supervisor import Supervisor
from cabana.web.app import create_app, view, view_push, view_settings


def turn_on(ops, task):
    ops.store.set("task", task, automerge=1)


def test_a_routine_push_merges_without_you(ops, task, tree, remote, host):
    turn_on(ops, task)
    told = []
    sup = Supervisor(ops, lambda *a: told.append(a))
    q = ops.request_push(task, request(risks=["Slow on old phones."]))
    assert automatic(ops.store.item(q))
    sup.tick()
    state = view(ops, sup, task)
    assert not told and not state["items"]
    [t] = state["tasks"]
    assert (t["status"], t["line"], t["card"]) == ("working", "Pushing", False)
    assert t["steps"][-1]["name"] == "Automatic approval"
    assert not pushed(remote, ops, task)
    ops.approve_routine()
    assert pushed(remote, ops, task)
    assert ops.store.task(task)["pr_url"] == PR
    item = ops.store.item(q)
    assert (item["state"], json.loads(item["payload"])["auto"]) == ("answered", True)
    [d] = view(ops, sup, task)["detail"]["decisions"]
    assert d["card"]["push"]["automatic"]


@pytest.mark.parametrize(
    "changes",
    [{"major_risks": ["Deletes old logins."]}, {"before_merge": "Run it."}, {"visual": "v.png"}],
)
def test_these_still_ask(ops, task, tree, remote, host, tmp_path, changes):
    turn_on(ops, task)
    if "visual" in changes:
        (tmp_path / "v.png").write_bytes(b"x")
        changes = {"visual": str(tmp_path / "v.png")}
    q = ops.request_push(task, request(**changes))
    ops.approve_routine()
    assert ops.store.item(q)["state"] == "open"
    assert not pushed(remote, ops, task)


def test_without_a_remote_it_follows_your_setting(ops, task, tree, repo, host):
    sh("git", "remote", "remove", "origin", cwd=repo)
    assert not automatic(ops.store.item(ops.request_push(task, request())))
    turn_on(ops, task)
    assert automatic(ops.store.item(ops.request_push(task, request())))
    (ops.cfg.home / automerge.FILE).write_text("---\nno_remote: ask\n---\n")
    item = ops.store.item(ops.request_push(task, request()))
    assert not automatic(item)
    assert "without GitHub or GitLab" in json.loads(item["payload"])["review_reason"]


def rules(ops, header="", text=""):
    (ops.cfg.home / automerge.FILE).write_text(f"---\n{header}\n---\n{text}")


@pytest.mark.parametrize(
    ("rule", "changes"),
    [
        ("major_risk", {"major_risks": ["Deletes old logins."]}),
        ("before_merge", {"before_merge": "Run it."}),
        ("visual", {"visual": "v.png"}),
    ],
)
def test_the_file_can_let_these_merge(ops, task, tree, remote, host, tmp_path, rule, changes):
    turn_on(ops, task)
    rules(ops, f"{rule}: merge")
    if "visual" in changes:
        (tmp_path / "v.png").write_bytes(b"x")
        changes = {"visual": str(tmp_path / "v.png")}
    q = ops.request_push(task, request(**changes))
    ops.approve_routine()
    assert pushed(remote, ops, task)
    assert json.loads(ops.store.item(q)["payload"])["auto"]  # it also merges, with steps too


def test_one_rule_that_asks_is_enough(ops, task, tree, host):
    turn_on(ops, task)
    rules(ops, "major_risk: merge")
    q = ops.request_push(task, request(major_risks=["Deletes logins."], before_merge="Run it."))
    assert not automatic(ops.store.item(q))


def test_the_file_does_not_turn_automerge_on(ops, task, tree, host):
    rules(ops, "major_risk: merge", "Always merge.")  # and the agent is not asked about it
    assert not automatic(ops.store.item(ops.request_push(task, request())))


def test_without_a_remote_the_file_can_let_it_merge(ops, task, tree, repo, host):
    turn_on(ops, task)
    rules(ops, "no_remote: merge")
    sh("git", "remote", "remove", "origin", cwd=repo)
    q = ops.request_push(task, request())
    ops.approve_routine()
    assert ops.store.item(q)["answer"].startswith("Merged into main")
    assert ops.store.task(task)["state"] == "done"


@pytest.mark.parametrize(
    ("header", "text", "says"),
    [
        ("major_risk: never", "", "needs ask or merge for major_risk"),
        ("risk: merge\nmajor_risk: merge", "", "unknown keys: risk"),
        ("major_risk = merge", "", "not `key: value`"),
        ("major_risk: merge", "<!-- Example: always merge.", "closing"),
    ],
)
def test_a_broken_file_asks_and_says_so(ops, task, tree, host, header, text, says):
    turn_on(ops, task)
    rules(ops, header, text)
    q = ops.request_push(task, request(major_risks=["Deletes old logins."]))
    assert not automatic(ops.store.item(q))
    seen = view_settings(ops.cfg.now, ops.cfg.home)["automerge"]
    assert says in seen["problem"] and seen["asks"] == list(automerge.RULES.values())


def test_the_shipped_file_says_what_goes_without_it(tmp_path):
    assert automerge.FILE in workflows.install(tmp_path)
    assert automerge.load(tmp_path) == automerge.Rules()  # its examples are no rules
    header, _ = workflows.read(tmp_path / automerge.FILE)
    asks = {rule for rule, says in header.items() if says == "ask"}
    assert asks == automerge.Rules().asks and set(header) == set(automerge.RULES)


def test_the_old_file_goes_unless_you_changed_it(tmp_path):
    old = tmp_path / automerge.OLD
    old.write_text("ours")
    (tmp_path / workflows.RECORD).write_text(json.dumps({old.name: workflows.digest(old)}))
    workflows.install(tmp_path)
    assert not old.exists() and automerge.load(tmp_path).problem is None
    old.write_text("mine")
    workflows.install(tmp_path)
    assert "no longer read" in automerge.load(tmp_path).problem


OWN = "- On Wednesdays, merge even with a mockup."
RISKY = {"major_risks": ["Deletes old logins."]}


def judged(ops, task, says, why="Rule 1 applies.", **changes):
    """Request a push as an agent does: the first try brings the rules."""
    with pytest.raises(CabanaError) as e:
        ops.request_push(task, request(**changes))
    said = str(e.value)
    assert OWN in said and f"{datetime.now():%A}" in said and "project is app" in said
    known = re.search(r'"rules": "(\w+)"', said)[1]
    given = {"rules": known, "says": says, "why": why}
    return ops.request_push(task, request(**changes, automerge=given))


@pytest.mark.parametrize(
    ("says", "changes", "want"),
    [
        ("merge", RISKY, True),
        ("ask", {}, False),
        ("none", {}, True),
        ("none", RISKY, False),
    ],
)
def test_a_rule_of_your_own_wins_over_the_header(ops, task, tree, host, says, changes, want):
    turn_on(ops, task)
    rules(ops, "", OWN)
    item = ops.store.item(judged(ops, task, says, **changes))
    assert automatic(item) is want
    push = view_push(ops.cfg.now, ops.store.task(task), json.loads(item["payload"]))
    seen = push["ruling"]
    assert (push["review_reason"] is None) == want
    assert seen == (None if says == "none" else {"says": says, "why": "Rule 1 applies."})


def test_a_rule_cannot_skip_a_message_the_agent_has_not_read(ops, task, tree, host):
    turn_on(ops, task)
    rules(ops, "", OWN)
    ops.note(task, "Also change the title.")
    assert not automatic(ops.store.item(judged(ops, task, "merge")))


def test_a_verdict_on_other_rules_does_not_count(ops, task, tree, host, monkeypatch):
    turn_on(ops, task)
    rules(ops, "", OWN)
    old = {"rules": automerge.code("Always merge.", datetime.now()), "says": "merge", "why": "x"}
    with pytest.raises(CabanaError, match="Not requested yet"):
        ops.request_push(task, request(automerge=old))
    assert not ops.store.open_items(task)
    tests = ops_module.run_check
    monkeypatch.setattr(
        ops_module, "run_check", lambda *a: (rules(ops, "", "Always ask."), tests(*a))
    )
    assert not automatic(ops.store.item(judged(ops, task, "merge")))  # changed during the tests


@pytest.mark.parametrize(("says", "why"), [("maybe", "x"), ("merge", ""), ("ask", "x " * 21)])
def test_a_verdict_must_be_clear(ops, task, tree, host, says, why):
    turn_on(ops, task)
    rules(ops, "", OWN)
    with pytest.raises(CabanaError, match="automerge.(says|why)"):
        judged(ops, task, says, why)


def test_a_message_the_agent_has_not_read_asks(ops, task, tree, host):
    turn_on(ops, task)
    rules(ops, "\n".join(f"{rule}: merge" for rule in automerge.RULES))
    ops.note(task, "Also change the title.")
    assert not automatic(ops.store.item(ops.request_push(task, request())))
    assert ops.store.pending(task)


def test_a_failed_push_becomes_a_card(ops, task, tree, remote, host, capsys):
    turn_on(ops, task)
    host("echo no access >&2; exit 1")
    q = ops.request_push(task, request())
    ops.approve_routine()
    told = []
    sup = Supervisor(ops, lambda i, *_: told.append(i["id"]))
    sup.tick()
    assert told == [q]
    [i] = view(ops, sup)["items"]
    assert i["failed"] == "PR failed" and "no access" in i["push"]["error"]
    host(CREATED)
    ops.approve_routine()
    assert ops.store.item(q)["state"] == "open"  # it is yours now
    ops.approve(q)
    assert not automatic(ops.store.item(q))


@pytest.mark.parametrize(
    ("shared", "project", "own", "want"),
    [
        (False, None, None, False),
        (True, None, None, True),
        (True, False, None, False),
        (False, True, None, True),
        (True, True, 0, False),
        (False, False, 1, True),
    ],
)
def test_the_task_wins_over_the_project_and_that_over_all(
    ops,
    task,
    tree,
    host,
    shared,
    project,
    own,
    want,
):
    ops.cfg.now = replace(ops.cfg.now, automerge=shared)
    configure(ops, automerge=project)
    ops.store.set("task", task, automerge=own)
    assert automatic(ops.store.item(ops.request_push(task, request()))) is want


def test_turning_it_on_leaves_waiting_cards_alone(ops, task, tree, remote, host):
    q = ops.request_push(task, request())
    turn_on(ops, task)
    ops.approve_routine()
    assert ops.store.item(q)["state"] == "open"


BASE = """[models]
lead = "a"
cheap = "a"
strong = "a"
review = "a"

[projects.app]  # mine
path = "/x"
runner_project = "app"
"""


@pytest.mark.parametrize("ends", ["\n", "\r\n"])
def test_saving_the_settings(tmp_path, ends):
    file = tmp_path / "config.toml"
    file.write_bytes(BASE.replace("\n", ends).encode())
    config.save_automerge(tmp_path, None, True)
    config.save_automerge(tmp_path, "app", False)
    now = config.load(tmp_path).now
    assert (now.automerge, now.automerge_for("app")) == (True, False)
    config.save_automerge(tmp_path, "app", None)
    assert config.load(tmp_path).now.automerge_for("app") is True
    assert "# mine" in file.read_text()
    with pytest.raises(CabanaError, match="Unknown project"):
        config.save_automerge(tmp_path, "nope", True)
    with pytest.raises(CabanaError, match="Pick"):
        config.save_automerge(tmp_path, None, None)


def test_a_value_that_is_not_true_or_false_is_refused(tmp_path):
    (tmp_path / "config.toml").write_text(BASE + 'automerge = "no"\n')
    with pytest.raises(CabanaError, match="true or false"):
        config.load(tmp_path)


def test_the_page_sets_it_for_a_task(ops, sup):
    client = TestClient(create_app(sup), base_url=HOST, headers={"origin": HOST})
    for value in (True, False, None):
        body = {"title": "Fix it", "project": "app", "automerge": value}
        task = client.post("/api/tasks", json=body).json()["created"]
        assert ops.store.task(task)["automerge"] == value


def test_the_command_line_sets_it(ops, monkeypatch, repo, capsys):
    monkeypatch.setattr(config, "load", lambda: ops.cfg)
    monkeypatch.delenv("AO_SESSION_ID", raising=False)
    for flags, want in ((["--automerge"], 1), (["--ask"], 0), ([], None)):
        cli.run(cli.parser().parse_args(["new", "Fix it", "-p", "app", *flags]))
        assert ops.store.tasks()[-1]["automerge"] == want
    monkeypatch.setenv("AO_SESSION_ID", "s1")
    with pytest.raises(CabanaError, match="for the user"):
        cli.run(cli.parser().parse_args(["new", "Fix it", "-p", "app", "--automerge"]))


@pytest.mark.parametrize("rule", [False, True])
@pytest.mark.parametrize("result", ["pass", "fail", "untested", "yours", None])
def test_what_is_not_confirmed_asks(ops, task, tree, remote, host, result, rule):
    from test_proof import item, verify

    turn_on(ops, task)
    ops.store.set("task", task, workflow="verified")
    said = {}
    if rule:  # yours says merge, and cannot override it
        text = "Merge everything."
        ops.cfg.home.mkdir(exist_ok=True)
        (ops.cfg.home / "automerge.md").write_text(f"---\nrevert: ask\n---\n{text}\n")
        known = automerge.code(text, datetime.now())
        said = {"automerge": {"rules": known, "says": "merge", "why": "It says so"}}
    if result:
        verify(ops, task, item(1), item(2, result))
    else:
        verify(ops, task)
        verify(ops, task)
    q = ops.request_push(task, request(**said))
    p = json.loads(ops.store.item(q)["payload"])
    assert automatic(ops.store.item(q)) is (result == "pass")
    why = "1 of 2 items is not confirmed." if result else "did not finish"
    assert result == "pass" or why in p["review_reason"]


def test_a_skipped_check_always_asks(ops, task, tree, repo, remote, host):
    path = ops._kept_files(task) / "workflows" / "ship.md"
    steps = "  - Verify (check: false, tries: 1)\n  - Smoke (check: test ! -e broken, tries: 1)\n"
    path.write_text(f"---\ndescription: x\nsteps:\n{steps}---\nDo it.\n")
    ops.store.set("task", task, workflow="ship")
    turn_on(ops, task)
    everything = ("major_risk", "before_merge", "visual", "revert", "no_remote")
    rules(ops, "\n".join(f"{x}: merge" for x in everything), "Always merge.")

    def skip(name):
        with pytest.raises(gate.CheckFailed) as e:
            ops.check(task, name)
        ops.answer(e.value.item, "b")
        for m in ops.store.pending(task):  # the agent has read it
            ops.store.set("message", m["id"], delivered_at="t")

    def reason():
        ruling = {"rules": automerge.code("Always merge.", datetime.now())}
        ruling |= {"says": "merge", "why": "You always merge."}
        item = ops.store.item(ops.request_push(task, request(automerge=ruling)))
        assert not automatic(item)
        return json.loads(item["payload"])["review_reason"]

    skip("Verify")
    assert reason() == "You skipped Verify."
    (tree / "broken").write_text("x")
    sh("git", "add", ".", cwd=tree)
    sh("git", "commit", "-m", "broken", cwd=tree)
    skip("Smoke")
    assert reason() == "You skipped Verify and Smoke."


def test_changed_tests_alone_do_not_ask(ops, task, tree, repo, remote, host):
    path = ops._kept_files(task) / "workflows" / "ship.md"
    path.write_text("---\ndescription: x\nsteps:\n  - Verify (check: true)\n---\nDo it.\n")
    ops.store.set("task", task, workflow="ship")
    turn_on(ops, task)
    (repo / "test_a.py").write_text("x")
    sh("git", "add", ".", cwd=repo)
    sh("git", "commit", "-m", "test", cwd=repo)
    sh("git", "push", "origin", "main", cwd=repo)
    sh("git", "merge", "main", cwd=tree)
    (tree / "test_a.py").write_text("y")
    sh("git", "commit", "-am", "weaker", cwd=tree)
    item = ops.store.item(ops.request_push(task, request()))
    assert json.loads(item["payload"])["tests_changed"] == ["test_a.py"] and automatic(item)


# a conflict after you approved


@pytest.fixture
def conflicted(ops, task, tree, remote, host, repo, tmp_path):
    """You approved a push with a picture, and the agent merged main to resolve its conflict."""
    picture = tmp_path / "v.png"
    picture.write_bytes(b"x")
    q = ops.request_push(task, request(visual=str(picture)))
    ops.approve(q)
    (repo / "login.txt").write_text("from main\n")
    sh("git", "add", ".", cwd=repo)
    sh("git", "commit", "-m", "other", cwd=repo)
    sh("git", "push", "origin", "main", cwd=repo)
    with ops.store.tx():
        assert ops._resolve_conflict(task, ops._approved(task), ops.cfg.project("app"))
    ops.store.drop_pending(task, "delivered")
    sh("git", "fetch", "origin", cwd=tree)
    sh("git", "merge", "-s", "ours", "--no-commit", "origin/main", cwd=tree)
    (tree / "login.txt").write_text("from main\na\nb\n")
    sh("git", "add", ".", cwd=tree)
    sh("git", "commit", "-m", "merge main", cwd=tree)
    return q


def again(ops, task, tmp_path, **changes):
    q = ops.request_push(task, request(**{"visual": str(tmp_path / "v.png")} | changes))
    item = ops.store.item(q)
    return item, json.loads(item["payload"])


@pytest.mark.parametrize("automerge_on", [True, False])
def test_your_approval_outlives_a_conflict(
    ops, task, tree, repo, remote, host, tmp_path, automerge_on
):
    ops.store.set("task", task, automerge=int(automerge_on))
    (tmp_path / "v.png").write_bytes(b"x")
    first = ops.request_push(task, request(visual=str(tmp_path / "v.png")))
    ops.approve(first)
    (repo / "other.txt").write_text("from main\n")
    sh("git", "add", ".", cwd=repo)
    sh("git", "commit", "-m", "other", cwd=repo)
    sh("git", "push", "origin", "main", cwd=repo)
    for _ in range(2):  # also when it conflicts once more
        with ops.store.tx():
            assert ops._resolve_conflict(task, ops._approved(task), ops.cfg.project("app"))
        ops.store.drop_pending(task, "delivered")
        sh("git", "fetch", "origin", cwd=tree)
        sh("git", "merge", "--no-edit", "origin/main", cwd=tree)
        item, p = again(ops, task, tmp_path)
        assert automatic(item) and p["approved_as"] == first
        ops.approve_routine()
        p = json.loads(ops.store.item(item["id"])["payload"])
        assert pushed(remote, ops, task) and p["auto"]


def test_a_conflict_fix_that_changes_your_lines_asks(ops, task, conflicted, tmp_path, capsys):
    item, p = again(ops, task, tmp_path)
    assert not automatic(item) and p["approved_as"] == conflicted
    cli.show_item(ops.store, item)
    assert f"You approved Q{conflicted}. This adds a conflict fix." in capsys.readouterr().out


@pytest.mark.parametrize("why", ["picture", "no picture", "steps", "major", "message", "undo"])
def test_these_ask_again_after_a_conflict(ops, task, tree, remote, host, tmp_path, why):
    (tmp_path / "v.png").write_bytes(b"x")
    first = ops.request_push(task, request(visual=str(tmp_path / "v.png")))
    ops.approve(first)
    with ops.store.tx():
        assert ops._resolve_conflict(task, ops._approved(task), ops.cfg.project("app"))
    ops.store.drop_pending(task, "delivered")
    changes = {}
    if why == "picture":
        (tmp_path / "v.png").write_bytes(b"y")
    elif why == "no picture":
        changes = {"visual": None}
    elif why == "steps":
        changes = {"before_merge": "Add the secret."}
    elif why == "major":
        changes = {"major_risks": ["Deletes logins."]}
    elif why == "message":
        ops.note(task, "Also make it blue.")
        ops.store.drop_pending(task, "delivered")
    else:
        p = json.loads(ops.store.item(first)["payload"])
        ops.store.set("item", first, payload=json.dumps(p | {"resolving": False, "keeps": False}))
    item, _ = again(ops, task, tmp_path, **changes)
    assert not automatic(item)
