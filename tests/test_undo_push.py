"""Undo an approved push that is not merged: nothing merges, and the pull request stays open."""

import json
import threading

import pytest
from fastapi.testclient import TestClient
from test_cabana import question
from test_push import HOST, out, request
from test_repos import Host, commit, folder, follow, other, server, tree  # noqa: F401

from cabana import forge, undo
from cabana.config import CabanaError
from cabana.ops import Ops
from cabana.runner.base import SessionStatus
from cabana.store import Store
from cabana.supervisor import watch_prs
from cabana.web.app import create_app


@pytest.fixture
def github(task, tree, server):  # noqa: F811
    """The fake server, with a remote for both repositories. The task's folder has one commit."""
    commit(tree, "login.txt")
    server.folder = tree
    return server


def ship(ops, task, **changes):
    """Request a push and approve it. Returns the card and its pull request."""
    q = ops.request_push(task, request(**changes))
    return q, ops.approve(q)


def item(ops, item_id):
    return ops.store.item(item_id)


def payload(ops, item_id):
    return json.loads(item(ops, item_id)["payload"])


def offered(ops, item_id):
    return undo.offers(ops.store, item(ops, item_id))


def open_cards(ops):
    return [i["id"] for i in ops.store.open_items()]


def another(ops):
    """For another thread, which needs its own database connection."""
    return Ops(ops.cfg, Store(ops.cfg.home / "cabana.db"), ops.runner)


def deliver(ops, sup):
    """What waits goes to the agent, which then works on it."""
    if ops.runner.sessions["s1"] is SessionStatus.WORKING:
        ops.runner.sessions["s1"] = SessionStatus.IDLE
    sup.tick()
    ops.runner.sessions["s1"] = SessionStatus.WORKING
    return ops.runner.sent[-1][1]


def test_undo_while_checks_run_merges_nothing(ops, task, github, sup):
    github.checks = "running"
    q, url = ship(ops, task)
    watch_prs(ops, {})
    assert offered(ops, q) == "undo"
    web = TestClient(create_app(sup), base_url=HOST, headers={"Origin": HOST})
    state = web.post(f"/api/items/{q}/undo")
    assert state.status_code == 200
    [card] = state.json()["items"]
    assert (card["id"], card["push"]["undone"], card["push"]["pushed"]) == (q, True, False)
    i = item(ops, q)
    assert (i["state"], i["answer"], i["answered_at"]) == ("open", None, None)
    assert not {"auto", "pushed", "automatic", "error"} & payload(ops, q).keys()
    t = ops.store.task(task)
    assert (t["pr"], t["pr_url"], t["state"]) == (None, url, "active")
    assert ops.store.session(task)["held_at"] and offered(ops, q) is None

    github.checks = "passed"
    watch_prs(ops, {})
    assert github.prs[url]["state"] == "open" and open_cards(ops) == [q]
    with pytest.raises(CabanaError, match="no approved pull request"):
        ops.merge(task)


@pytest.mark.parametrize("who", ["cabana", "you"])
def test_a_merge_under_way_finishes_and_undo_is_refused(
    ops,
    task,
    github,
    monkeypatch,
    who,
):
    github.checks = "running" if who == "you" else "passed"
    q, url = ship(ops, task)
    github.checks = "passed"
    refused, waited, merge = [], [], Host.merge

    def click():
        try:
            undo.undo(another(ops), q)
        except CabanaError as e:
            refused.append(str(e))

    thread = threading.Thread(target=click, daemon=True)

    def during(host, pr, sha):
        thread.start()
        thread.join(0.5)
        waited.append(thread.is_alive())
        merge(host, pr, sha)

    monkeypatch.setattr(Host, "merge", during)
    ops.merge(task) if who == "you" else watch_prs(ops, {})
    thread.join(30)
    assert waited == [True] and not thread.is_alive()
    # After your click the watcher runs at once, and may have finished the task by then.
    assert github.prs[url]["state"] == "merged"
    assert refused in ([undo.MERGED], [f"T{task} is done."])
    assert item(ops, q)["state"] == "answered"


def test_undo_just_before_cabana_merges(ops, task, github):
    q, url = ship(ops, task)
    auto = ops._auto_merge

    def late(*args):  # after the check read your approval, before it merges
        undo.undo(ops, q)
        auto(*args)

    ops._auto_merge = late
    watch_prs(ops, {})
    assert github.prs[url]["state"] == "open" and open_cards(ops) == [q]


def test_undo_while_your_merge_click_is_checking(
    ops,
    task,
    github,
    monkeypatch,
):
    q, url = ship(ops, task)
    status = Host.status

    def first(host, pr):
        monkeypatch.setattr(Host, "status", status)
        undo.undo(ops, q)
        return status(host, pr)

    monkeypatch.setattr(Host, "status", first)
    with pytest.raises(CabanaError, match="no approved pull request"):
        ops.merge(task)
    assert github.prs[url]["state"] == "open" and open_cards(ops) == [q]


def test_a_pull_request_merged_on_the_website(ops, task, github):
    q, url = ship(ops, task)
    github.of(ops.cfg.projects["app"]).merge(url, payload(ops, q)["commit"])
    with pytest.raises(CabanaError, match="already merged. Use Revert"):
        undo.undo(ops, q)
    assert item(ops, q)["state"] == "answered" and payload(ops, q)["auto"] is False
    follow(ops)
    assert ops.store.task(task)["state"] == "done" and open_cards(ops) == []


def test_the_server_cannot_be_reached(ops, task, github, monkeypatch):
    q, url = ship(ops, task)
    status = Host.status

    def down(host, pr):
        raise CabanaError("No network.")

    monkeypatch.setattr(Host, "status", down)
    said = (
        "will not merge it by itself any more, but could not check the pull request: No network. "
    )
    with pytest.raises(CabanaError, match=said + "Try again."):
        undo.undo(ops, q)
    assert item(ops, q)["state"] == "answered" and not ops.store.session(task)["held_at"]
    monkeypatch.setattr(Host, "status", status)
    watch_prs(ops, {})
    assert github.prs[url]["state"] == "open"  # only a card that says it can be merged
    assert offered(ops, q) == "undo"
    undo.undo(ops, q)
    assert open_cards(ops) == [q]


def test_an_automatic_approval_can_be_undone(ops, task, github):
    github.checks = "running"
    ops.store.set("task", task, automerge=1)
    q = ops.request_push(task, request())
    ops.approve_routine()
    assert item(ops, q)["state"] == "answered"
    undo.undo(ops, q)
    assert "automatic" not in payload(ops, q)
    ops.approve_routine()
    assert item(ops, q)["state"] == "open"


def test_request_changes_adds_to_the_same_pull_request(
    ops,
    task,
    github,
    sup,
    tmp_path,
):
    github.checks = "running"
    q, url = ship(ops, task)
    undo.undo(ops, q)
    ops.answer(q, "Rename the folder.")
    text = deliver(ops, sup)
    state = "was pushed and its pull request is open, but the user stopped the merge."
    assert f"Q{q} (feat: add login) {state}" in text
    assert "The user wants changes first:\nRename the folder." in text
    assert "Add new commits. Do not rewrite the pushed ones." in text
    assert "changed the answer" not in text

    head = commit(github.folder, "rename")
    q2, url2 = ship(ops, task)
    assert url2 == url and list(github.prs) == [url] and "undone" not in payload(ops, q2)
    branch = ops.store.task(task)["branch"]
    assert out("git", "rev-parse", branch, cwd=tmp_path / "app.git") == head
    github.checks = "passed"
    watch_prs(ops, {})
    assert github.prs[url]["state"] == "merged"


def test_the_second_answer_after_an_undo(ops, task, github, sup):
    github.checks = "running"
    q, _ = ship(ops, task)
    undo.undo(ops, q)
    ops.answer(q, "Rename the folder.")
    deliver(ops, sup)
    undo.undo(ops, q)  # the agent has this one, so the next replaces it
    ops.answer(q, "Delete the folder.")
    text = deliver(ops, sup)
    assert f"changed the answer to Q{q}. Before, it was:\nRename the folder." in text
    assert "the user stopped the merge" in text

    undo.undo(ops, q)
    ops.approve(q)
    undo.undo(ops, q)  # what it said before this approval no longer counts
    ops.answer(q, "Add a test.")
    assert "changed the answer" not in deliver(ops, sup)


def test_approving_the_reopened_card_merges_it(ops, task, github):
    github.checks = "running"
    q, url = ship(ops, task)
    undo.undo(ops, q)
    assert ops.approve(q) == url
    assert payload(ops, q)["auto"] is True and "undone" not in payload(ops, q)
    github.checks = "passed"
    watch_prs(ops, {})
    assert github.prs[url]["state"] == "merged"


@pytest.mark.parametrize("card", ["Ready to merge", "Needs approval", "PR checks failed"])
def test_cards_about_the_pull_request_go(
    ops,
    task,
    github,
    monkeypatch,
    card,
):
    def refuse(host, pr, sha):
        raise forge.NeedsApproval("Someone must review it.")

    if card == "Needs approval":
        monkeypatch.setattr(Host, "merge", refuse)
    github.checks = "failed" if card == "PR checks failed" else "passed"
    q, _ = ship(ops, task, before_merge="Set a key." if card == "Ready to merge" else "")
    watch_prs(ops, {})
    [shown] = ops.store.open_items()
    assert json.loads(shown["payload"])["label"] == card
    undo.undo(ops, q)
    assert open_cards(ops) == [q] and item(ops, shown["id"])["state"] == "withdrawn"


def test_only_the_open_pull_request_is_held(ops, task, github, sup):
    ops.open_repo(task, "api")
    path = folder(ops, task)
    commit(path, "field")
    first, _ = ship(ops, task, repo="api", last=False)
    follow(ops)
    deliver(ops, sup)
    assert offered(ops, first) is None
    with pytest.raises(CabanaError, match="already merged"):
        undo.undo(ops, first)

    github.checks = "running"
    second, url = ship(ops, task, repo="app", last=True)
    before = [item(ops, first)[k] for k in ("state", "answer", "payload")]
    undo.undo(ops, second)
    github.checks = "passed"
    follow(ops)
    assert github.prs[url]["state"] == "open" and open_cards(ops) == [second]
    assert [item(ops, first)[k] for k in ("state", "answer", "payload")] == before
    assert offered(ops, first) is None


def test_the_next_card_ends_undo(ops, task, github):
    q, _ = ship(ops, task)
    ops.ask(task, question())
    assert offered(ops, q) is None
    with pytest.raises(CabanaError, match="moved on. Send it a message."):
        undo.undo(ops, q)


def test_a_chat_that_you_reopened_is_stopped(ops, task, github, sup):
    github.checks = "running"
    q, _ = ship(ops, task)
    ops.note(task, "Why this way?")
    deliver(ops, sup)
    ops.note(task, "And the tests?")  # waits while the agent works
    undo.undo(ops, q)
    assert ops.runner.interrupted == ["s1"]
    sent = len(ops.runner.sent)
    sup.tick()
    assert len(ops.runner.sent) == sent
    ops.answer(q, "Add a test.")
    text = deliver(ops, sup)
    assert "Add a test." in text and "And the tests?" in text


def test_a_local_merge_has_no_undo(ops, task, tree, monkeypatch):  # noqa: F811
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    commit(tree, "login.txt")
    q = ops.request_push(task, request(last=False))
    ops.approve(q)
    assert item(ops, q)["answer"].startswith("Merged into ")
    assert ops.store.task(task)["state"] == "active" and offered(ops, q) is None
    with pytest.raises(CabanaError, match="moved on"):
        undo.undo(ops, q)


def test_a_conflict_that_clears_does_not_hang(
    ops,
    task,
    github,
    monkeypatch,
):
    """The check after a conflict can find none any more, and merges from within the first try."""
    _, url = ship(ops, task)
    merge, tries, conflicts = Host.merge, [], iter([False, True])

    def refuse_once(host, pr, sha):
        tries.append(sha)
        if len(tries) == 1:
            raise CabanaError("Refused.")
        merge(host, pr, sha)

    monkeypatch.setattr(Host, "merge", refuse_once)
    monkeypatch.setattr(Host, "conflicts", lambda host, branch: next(conflicts, False))
    thread = threading.Thread(target=lambda: watch_prs(another(ops), {}), daemon=True)
    thread.start()
    thread.join(30)
    assert not thread.is_alive() and len(tries) == 2
    assert github.prs[url]["state"] == "merged"


# Change decision


def decide_then_ship(ops, task, sup):
    q = ops.ask(task, question())
    ops.answer(q, "a")
    deliver(ops, sup)
    return q, *ship(ops, task)


def test_change_decision_stops_the_merge(ops, task, github, sup):
    github.checks = "running"
    decision, _, url = decide_then_ship(ops, task, sup)
    undo.change(ops, decision, "b")
    github.checks = "passed"
    watch_prs(ops, {})
    assert github.prs[url]["state"] == "open"
    assert f"The pull request {url} is open" in deliver(ops, sup)


@pytest.mark.parametrize("who", ["cabana", "you"])
def test_change_decision_waits_for_a_merge_under_way(ops, task, github, sup, monkeypatch, who):
    github.checks = "running" if who == "you" else "passed"
    decision, _, url = decide_then_ship(ops, task, sup)
    waited, merge = [], Host.merge
    thread = threading.Thread(target=lambda: undo.change(another(ops), decision, "b"), daemon=True)

    def during(host, pr, sha):
        thread.start()
        thread.join(0.5)
        waited.append(thread.is_alive())
        merge(host, pr, sha)

    monkeypatch.setattr(Host, "merge", during)
    github.checks = "passed"
    if who == "you":
        ops.watch_pr = lambda task_id: None  # so only the merge itself can record it
        ops.merge(task)
    else:
        watch_prs(ops, {})
    thread.join(30)
    assert waited == [True] and not thread.is_alive()
    [told] = ops.store.pending(task)
    assert "decided by" in told["body"] and url not in told["body"]  # it merged, so not "open"
    assert github.prs[url]["state"] == "merged"


def test_a_chat_that_had_ended_is_not_told_it_was_stopped(ops, task, github, sup):
    q, _ = ship(ops, task)
    assert ops.store.session(task)["closed_at"]
    undo.undo(ops, q)
    ops.answer(q, "Add tests")
    sent = deliver(ops, sup)
    assert "Add tests" in sent and "stopped your last turn" not in sent


def test_a_changed_decision_is_heard_before_the_task_ends(ops, task, github, sup):
    decision, _, url = decide_then_ship(ops, task, sup)
    github.checks = "passed"
    github.after = "running"
    follow(ops)
    assert github.prs[url]["state"] == "merged" and ops.store.task(task)["state"] == "active"
    undo.change(ops, decision, "b")
    github.after = "passed"
    follow(ops)
    assert ops.store.task(task)["state"] == "active" and ops.store.pending(task)
    assert "Postgres" in deliver(ops, sup)


def test_approving_after_a_merge_on_the_website_opens_no_second_one(ops, task, github):
    github.checks = "running"
    q, url = ship(ops, task)
    undo.undo(ops, q)
    github.of(ops.cfg.projects["app"]).merge(url, payload(ops, q)["commit"])
    assert ops.approve(q) == url and len(github.prs) == 1
    follow(ops)
    assert ops.store.task(task)["state"] == "done"


def test_change_decision_names_the_pull_request_of_an_undone_push(ops, task, github, sup):
    github.checks = "running"
    decision, q, url = decide_then_ship(ops, task, sup)
    undo.undo(ops, q)
    undo.change(ops, decision, "b")
    sent = deliver(ops, sup)
    assert f"The pull request {url} is open" in sent and "Do not rewrite the pushed ones" in sent
