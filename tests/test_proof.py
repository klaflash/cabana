"""The verifier: what it is told, what a push request needs from it, and what its card shows."""
# ruff: noqa: F811

import json

import pytest
from conftest import sh
from fastapi.testclient import TestClient
from test_cabana import question
from test_push import HOST, out, remote, request, tree  # noqa: F401
from test_repos import other  # noqa: F401
from test_subagents import helper

from cabana import cli, prompts, proof
from cabana.config import CabanaError
from cabana.web.app import create_app, view


@pytest.fixture
def work(ops, task, tree):
    ops.store.set("task", task, workflow="verified")
    return ops._work(task)


def item(n=1, result="pass", **more):
    return {"n": n, "from": "task", "asked": f"Wish {n}", "result": result, "evidence": "ok"} | more


def verify(ops, task, *items):
    """Start a verifier, which saves these items. Returns what it was told."""
    ops.subagent(task, "verifier", "checking", "Run it.", "s1")
    n = proof.runs(ops.store, task)[-1]["n"]
    if items:
        proof.path(ops._work(task), n).write_text(json.dumps({"items": items}))
    return ops.runner.briefs[-1][1]


def commit(tree, text):
    (tree / "login.txt").write_text(text)
    sh("git", "commit", "-am", "more", cwd=tree)


def shown(ops, task):
    q = ops.request_push(task, request())
    return json.loads(ops.store.item(q)["payload"])["proof"]


def results(ops, task):
    return {i["n"]: i["result"] for i in shown(ops, task)["items"]}


def test_a_push_needs_a_result_for_its_commit(ops, task, tree, work):
    with pytest.raises(
        CabanaError, match=f"has not checked this work.*cabana subagent T{task} verifier"
    ):
        ops.request_push(task, request())
    verify(ops, task, item())
    assert results(ops, task) == {1: "pass"}


def test_one_check_is_enough_for_a_task(ops, sup, task, tree, work):
    verify(ops, task, item())
    first = out("git", "rev-parse", "HEAD", cwd=tree)
    commit(tree, "more")
    found = shown(ops, task)
    assert found["checked"] == first and [i["result"] for i in found["items"]] == ["pass"]
    assert view(ops, sup, task)["items"][0]["push"]["proof"]["checked"] == first[:7]
    assert "changed after it was checked" in proof.unconfirmed(found)  # so it does not automerge
    ops.runner.helpers = [helper("v1", "Verifier: x")]
    commit(tree, "again")
    with pytest.raises(CabanaError, match="still running"):
        ops.request_push(task, request())


def test_a_fix_is_checked_once_more(ops, task, tree, work):
    verify(ops, task, item(1), item(2, "fail"))
    commit(tree, "fixed")
    with pytest.raises(CabanaError, match="has not checked your fix"):
        ops.request_push(task, request())
    verify(ops, task, item(2, "fail"))
    commit(tree, "fixed again")
    found = shown(ops, task)
    assert found["checked"] and [i["result"] for i in found["items"]] == ["fail", "pass"]


def test_a_repository_opened_after_the_check_needs_its_own(ops, task, work, other, tmp_path):
    verify(ops, task, item())
    folder = tmp_path / "api-tree"
    sh("git", "worktree", "add", "-b", "api-branch", str(folder), cwd=other)
    ops.store.add_repo(task, "api", "api-branch", folder)
    commit_new(folder)
    with pytest.raises(CabanaError, match="has not checked this work"):
        ops.request_push(task, request(repo="api", last=False))


def commit_new(folder):
    (folder / "new.txt").write_text("x")
    sh("git", "add", ".", cwd=folder)
    sh("git", "commit", "-m", "new", cwd=folder)


def test_other_workflows_need_none(ops, task, tree):
    ops.store.set("task", task, workflow="simple")
    assert "proof" not in json.loads(ops.store.item(ops.request_push(task, request()))["payload"])


def test_two_runs_without_a_result_do_not_block_for_good(ops, task, work):
    verify(ops, task)
    with pytest.raises(CabanaError, match="left no usable result"):
        ops.request_push(task, request())
    verify(ops, task)
    ops.runner.helpers = [helper("v1", "Verifier: x")]
    with pytest.raises(CabanaError, match="still running"):
        ops.request_push(task, request())
    ops.runner.helpers = []
    assert shown(ops, task) == {"items": [], "problem": proof.UNFINISHED}


def test_a_recheck_is_only_about_what_failed(ops, task, tree, work):
    first = verify(ops, task, item(1), item(2, "fail"), item(3, "fail"), item(4, "untested"))
    assert "# What the user asked for" in first and "# Recheck" not in first
    commit(tree, "fixed")
    told = verify(ops, task, item(1, "fail"), item(2))  # 1 was not asked, and 3 is missing
    assert "# Recheck" in told and "# What the user asked for" not in told
    assert '"Wish 2"' in told and '"Wish 3"' in told
    assert '"Wish 1"' not in told and '"Wish 4"' not in told
    assert results(ops, task) == {1: "pass", 2: "pass", 3: "fail", 4: "untested"}
    commit(tree, "again")  # a third commit
    assert "# Recheck" not in verify(ops, task, item())
    assert results(ops, task) == {1: "pass"}


def test_nothing_failed_or_something_new_asked_is_a_full_check(ops, task, tree, work):
    verify(ops, task, item())
    commit(tree, "a")
    assert "# Recheck" not in verify(ops, task, item(1, "fail"))
    ops.note(task, "Make it blue")
    commit(tree, "b")
    told = verify(ops, task, item())
    assert "# Recheck" not in told and "Make it blue" in told


def test_a_checked_commit_is_not_checked_again(ops, task, work):
    verify(ops, task, item(1, "fail"))
    with pytest.raises(CabanaError, match="has been checked"):
        verify(ops, task)


def test_it_starts_on_committed_work_in_the_lead_s_folder(ops, task, tree, work):
    with pytest.raises(CabanaError, match="without --worktree"):
        ops.subagent(task, "verifier", "x", "Job", "s1", worktree=True)
    (tree / "new.txt").write_text("x")
    with pytest.raises(CabanaError, match="^There is uncommitted work"):
        verify(ops, task)
    assert proof.runs(ops.store, task) == [] and ops.runner.briefs == []


@pytest.mark.parametrize(
    ("running", "starts"), [("Builder", "verifier"), ("Verifier", "builder"), ("Verifier",) * 2]
)
def test_nothing_changes_while_it_tests(ops, task, work, running, starts):
    ops.runner.helpers = [helper("h1", f"{running}: x")]
    with pytest.raises(CabanaError, match=f"{running} is still running"):
        ops.subagent(task, starts.lower(), "x", "Job", "s1")
    ops.subagent(task, "researcher", "x", "Job", "s1")


def test_only_the_pushed_repository_counts(ops, task, tree, work, other, tmp_path):
    folder = tmp_path / "api-tree"
    sh("git", "worktree", "add", "-b", "api-branch", str(folder), cwd=other)
    ops.store.add_repo(task, "api", "api-branch", folder)
    verify(ops, task, item())
    assert set(proof.runs(ops.store, task)[0]["commits"]) == {"app", "api"}
    sh("git", "commit", "--allow-empty", "-m", "later", cwd=folder)
    q = ops.request_push(task, request(repo="app", last=False))
    assert json.loads(ops.store.item(q)["payload"])["proof"]["items"]


def test_a_revert_needs_none(ops, task, work):
    ops.store.event(task, "revert", "{}")
    assert "proof" not in json.loads(ops.store.item(ops.request_push(task, request()))["payload"])


def test_the_lead_cannot_leave_the_workflow_after_a_check(ops, task, work):
    ops.choose_workflow(task, "complex")
    ops.choose_workflow(task, "verified")
    verify(ops, task)
    with pytest.raises(CabanaError, match="stays on verified"):
        ops.choose_workflow(task, "simple")
    ops.choose_workflow(task, "verified")


def test_all_you_asked_for_is_told(ops, task, work):
    ops.store.set("task", task, body="With a password.")
    first = ops.ask(task, question())
    ops.answer(first, "a")
    own = ops.ask(task, question(title="Which color?"))
    ops.answer(own, "Neither, use green")
    for n in range(7):
        ops.note(task, f"Wish number {n}")
    verify(ops, task, item())
    push = ops.request_push(task, request())
    ops.answer(push, "Move the button left")
    told = prompts.asked(ops.store, task)
    assert told.startswith("## task\nAdd login\n\nWith a password.")
    brief = ops.store.item(first)["brief"]
    assert brief in told and "a. SQLite: simple" in told and f"## Q{own}\n" in told
    assert "Neither, use green" in told and f"## Q{push}\n" in told
    assert all(f"Wish number {n}" in told for n in range(7))
    assert told.index("Neither, use green") < told.index("Wish number 0")
    assert told.index("Wish number 6") < told.index("Move the button left")


def test_a_changed_answer_and_an_approval_are_not_told(ops, task, work):
    old = ops.ask(task, question())
    ops.answer(old, "a")
    new = ops.store.add_item(task, "decision", "Changed", "", payload=json.dumps({"reverses": old}))
    done = ops.store.add_item(task, "push", "t", "b", payload="{}")
    at = ops.store.item(old)["answered_at"]
    ops.store.set("item", new, state="answered", answer="b. Postgres", answered_at=at)
    ops.store.set("item", done, state="answered", answer="Approved. x", answered_at=at)
    told = prompts.asked(ops.store, task)
    assert f"## Q{old}\n" not in told and f"## Q{done}\n" not in told and "b. Postgres" in told


def test_the_card_shows_what_needs_you_first(ops, sup, task, work, tmp_path, capsys):
    picture = tmp_path / "a.png"
    picture.write_bytes(b"png")
    gone = str(tmp_path / "gone.png")
    verify(
        *(ops, task, item(1, screenshot=str(picture)), item(2, "yours")),
        *(item(3, "untested", screenshot=gone), item(4, "fail", evidence="x" * 1200 + "end")),
    )
    q = ops.request_push(task, request())
    picture.unlink()
    [card] = view(ops, sup, task)["items"]
    items = card["push"]["proof"]["items"]
    assert [i["result"] for i in items] == ["fail", "untested", "yours", "pass"]
    assert len(items[0]["evidence"]) == 1000 and items[0]["evidence"].endswith("end")
    assert items[1]["screenshot"] is None
    assert items[3]["screenshot"] == f"/files/T{task}/Q{q}-proof-1.png"
    web = TestClient(create_app(sup), base_url=HOST, headers={"Origin": HOST})
    assert web.get(items[3]["screenshot"]).content == b"png"
    cli.show_item(ops.store, ops.store.item(q))
    said = capsys.readouterr().out
    assert "1 of 4 confirmed" in said and "fail: Wish 4 (task)" in said


@pytest.mark.parametrize(
    "text",
    [
        *("nope", "[]", '{"items": []}', '{"items": [1]}'),
        json.dumps({"items": [item(result="maybe")]}),
        json.dumps({"items": [item(evidence=" ")]}),
        json.dumps({"items": [item("1")]}),
        json.dumps({"items": [item(1), item(1)]}),
    ],
)
def test_a_broken_file_is_no_result(tmp_path, text):
    file = tmp_path / "proof-1.json"
    file.write_text(text)
    with pytest.raises(CabanaError, match="proof-1.json"):
        proof.read(file)
