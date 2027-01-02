import json
import sqlite3
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient
from test_cabana import FIXTURES, ao, question  # noqa: F401

from cabana import config
from cabana.config import CabanaError
from cabana.runner.base import Cost, RunnerError, SessionStatus, Subagent
from cabana.store import MIGRATIONS, SCHEMA, Store
from cabana.web.app import all_links, create_app, view

HOST = "http://127.0.0.1:4317"


@pytest.fixture
def web(sup):
    return TestClient(create_app(sup), base_url=HOST, headers={"Origin": HOST})


OLD_PUSH = {"commit": "a" * 40, "checks": [], "files": 1, "added": 1, "removed": 0}


def test_question_round_trip_in_the_browser(ops, task, sup, web):
    ops.start(task)
    q = ops.ask(task, question())
    state = web.post(f"/api/items/{q}/followup", json={"text": "Why?"}).json()
    assert state["items"][0]["waiting"] == "sending"
    sup.tick()
    assert view(ops, sup)["items"][0]["waiting"] == "replying"
    ops.reply(q, "**Because.**")
    [item] = view(ops, sup)["items"]
    assert item["waiting"] is None and item["name"] == "Login"
    assert item["chat_url"] == "ao://sessions/app/s1"
    assert "<strong>Because.</strong>" in item["thread"][1]["html"]
    r = web.post(f"/api/items/{q}/answer", json={"option": "b", "text": "but small"})
    assert r.json()["items"] == []
    assert ops.store.item(q)["answer"] == "b. Postgres: bigger\n\nbut small"
    assert web.post(f"/api/items/{q}/answer", json={"option": "a"}).status_code == 409


def test_bad_answers_change_nothing(ops, task, web):
    q = ops.ask(task, question())
    for body in ({"option": "z"}, {"text": "  "}, {}):
        assert web.post(f"/api/items/{q}/answer", json=body).status_code == 409
    assert ops.store.item(q)["state"] == "open"


@pytest.mark.parametrize(
    "headers",
    [{"Origin": "https://evil.example"}, {"Origin": "null"}, {"Host": "evil.example:4317"}],
)
def test_other_sites_cannot_act(ops, task, web, headers):
    q = ops.ask(task, question())
    r = web.post(f"/api/items/{q}/answer", json={"option": "a"}, headers=headers)
    assert r.status_code == 403
    assert ops.store.item(q)["state"] == "open"


def test_missing_origin_and_foreign_host_reads_are_refused(sup):
    bare = TestClient(create_app(sup), base_url=HOST)
    assert bare.post("/api/items/1/dismiss").status_code == 403
    assert bare.get("/", headers={"Host": "evil.example"}).status_code == 403
    assert bare.get("/").status_code == 200


def test_each_option_has_its_own_visual(ops, task, web, sup, tmp_path):
    (tmp_path / "a.html").write_text("<p>dots")
    (tmp_path / "b.svg").write_text("<svg/>")
    options = [
        {"key": "a", "label": "Dots", "visual": str(tmp_path / "a.html")},
        {"key": "b", "label": "Bar", "visual": str(tmp_path / "b.svg")},
    ]
    ops.ask(task, question(options=options))
    urls = [o["visual"] for o in view(ops, sup)["items"][0]["options"]]
    assert urls == [f"/files/T{task}/Q1-a.html", f"/files/T{task}/Q1-b.svg"]
    r = web.get(urls[0])
    assert r.text.startswith("<!DOCTYPE html><p>dots")
    assert r.headers["content-security-policy"].startswith("sandbox allow-scripts; default-src")
    assert web.get("/files/T1/..%2F..%2Fcabana.db").status_code == 404


def test_a_deleted_picture_says_why_it_is_gone(ops, task, web):
    folder = ops.cfg.home / "files" / f"T{task}"
    folder.mkdir(parents=True)
    assert web.get(f"/files/T{task}/Q1.png").status_code == 404
    (folder / "deleted").touch()
    for name, kind in (("Q1.png", "image/svg+xml"), ("Q1-a.html", "text/html; charset=utf-8")):
        r = web.get(f"/files/T{task}/{name}")
        assert r.status_code == 200 and r.headers["content-type"] == kind
        assert "was deleted" in r.text and "sandbox" in r.headers["content-security-policy"]
    assert web.get(f"/files/T{task}/deleted").status_code == 404
    (folder / "Q2.png").write_bytes(b"new")  # the task went on
    assert web.get(f"/files/T{task}/Q2.png").content == b"new"


def test_missing_option_visual_rejects_the_question(ops, task):
    options = [{"key": "a", "label": "x", "visual": "/nope.html"}, {"key": "b", "label": "y"}]
    with pytest.raises(CabanaError, match="visual"):
        ops.ask(task, question(options=options))
    assert ops.store.open_items() == []


def test_agent_text_cannot_inject_html(ops, task, sup):
    brief = "<script>x</script> [a](javascript:x) ![i](https://evil.example/i.png)"
    ops.ask(task, question(brief=brief))
    html = view(ops, sup)["items"][0]["brief"]
    assert "<script" not in html and "<img" not in html and 'href="javascript' not in html


def test_finish_and_dismiss(ops, task, web, sup):
    ops.start(task)
    done = ops.done_step(task, "Did it.")
    reminder = ops.store.add_item(task, "reminder", "Reminder: x", "vendor")
    assert web.post(f"/api/items/{done}/dismiss").status_code == 409
    assert web.post(f"/api/items/{reminder}/dismiss").status_code == 200
    assert web.post(f"/api/items/{done}/finish").json()["items"] == []
    assert ops.store.task(task)["state"] == "done"


def test_undelivered_answer_and_outage_are_shown(ops, task, sup):
    ops.start(task)
    ops.answer(ops.ask(task, question()), "a")
    ops.runner.lost.add("s1")
    ops.runner.start = lambda *a: (_ for _ in ()).throw(CabanaError("no ao"))
    sup.tick()
    assert view(ops, sup)["undelivered"][0]["error"] == "no ao"
    ops.runner.down = True
    with pytest.raises(CabanaError):
        sup.tick()
    state = view(ops, sup)["runner"]
    assert state["error"] == "ao is down" and state["checked_at"]


# short names


def test_agent_must_name_a_task_before_reporting(ops):
    t = ops.store.new_task("Show a weekly streak on each habit card", "app")
    with pytest.raises(CabanaError, match="cabana name"):
        ops.ask(t, question())
    with pytest.raises(CabanaError, match="cabana name"):
        ops.done_step(t, "Done.")
    with pytest.raises(CabanaError, match="29 characters"):
        ops.store.rename(t, "x" * 29)
    ops.store.rename(t, " Weekly  streak ")
    ops.ask(t, question())
    assert ops.store.task(t)["name"] == "Weekly streak"


def test_card_names_the_model_that_wrote_it(ops, task, sup):
    early = ops.ask(task, question())  # reports before the chat is recorded
    assert ops.store.item(early)["model"] is None
    ops.start(task)
    ops.store.db.execute("UPDATE item SET created_at = 'z'")
    ops.store.fill_model(task, "m-lead")
    ops.store.add_item(task, "reminder", "Reminder: x", "y")
    items = view(ops, sup)["items"]
    assert [(i["model"], i["agent"]) for i in items] == [("m-lead", "cursor"), (None, None)]
    ops.store.db.execute("UPDATE session SET agent = NULL")  # from before cabana recorded it
    assert view(ops, sup)["items"][0]["agent"] is None


def test_old_database_is_upgraded(tmp_path):
    path = tmp_path / "cabana.db"
    db = sqlite3.connect(path)
    db.executescript(
        SCHEMA.replace("  name TEXT NOT NULL DEFAULT '',\n", "")
        .replace("  model TEXT,\n", "")
        .replace("  pr TEXT,\n", "")
        .replace(
            "  done_at TEXT,\n  cancelled INTEGER NOT NULL DEFAULT 0,\n"
            "  cloud INTEGER NOT NULL DEFAULT 0,\n  automerge INTEGER,\n"
            "  starts_after INTEGER,\n  starts_at TEXT,\n  repeats TEXT,\n",
            "",
        )
        .replace("  workflow TEXT,\n", "  workflow TEXT NOT NULL,\n")
        .replace("  workflow_by TEXT CHECK (workflow_by IN ('user','lead')),\n", "")
        .replace("  lead TEXT,\n  lead_agent TEXT,\n", "")
        .replace(
            "CREATE TABLE subagent (\n  runner_id TEXT PRIMARY KEY,\n  done_at TEXT NOT NULL\n);\n",
            "",
        )
        .replace(
            "  closed_at TEXT,\n  checks_pid INTEGER,\n  agent TEXT,\n  run_id TEXT,\n"
            "  rejected INTEGER NOT NULL DEFAULT 0,\n  cost REAL,\n"
            "  stopped INTEGER NOT NULL DEFAULT 0,\n  held_at TEXT,\n"
            "  stops INTEGER NOT NULL DEFAULT 0\n",
            "  closed_at TEXT\n",
        )
        .replace(",\n  unsent INTEGER NOT NULL DEFAULT 0,\n  question INTEGER", "")
        .replace(MIGRATIONS[15][0] + ";\n", "")
        .replace("  resets_at TEXT,\n", "")
        .replace(MIGRATIONS[18][0] + ";\n", "")
        .replace(MIGRATIONS[23][0] + ";\n", "")
        .replace("user_version = 24", "user_version = 1")
    )
    db.execute(
        "INSERT INTO task (title, project, workflow, created_at, updated_at) "
        "VALUES ('old', 'app', 'w', 'x', 'x')"
    )
    db.execute(
        "INSERT INTO task (title, project, workflow, state, created_at, updated_at) "
        "VALUES ('older', 'app', 'w', 'done', 'x', 'y')"
    )
    db.execute(
        "INSERT INTO session (task_id, runner_id, model, status, status_at) "
        "VALUES (1, 's1', 'opus', 'idle', 'x')"
    )
    db.execute(
        "INSERT INTO item (task_id, kind, title, brief, created_at) "
        "VALUES (1, 'finished', 't', 'b', 'x')"
    )
    db.commit()
    db.close()
    for _ in range(2):
        task = Store(path).task(1)
        assert (task["title"], task["name"]) == ("old", "")
        assert (task["workflow"], task["workflow_by"]) == (None, None)
        assert (task["lead"], task["lead_agent"]) == (None, None)
        assert Store(path).item(1)["model"] == "opus"
        assert [Store(path).task(i)["done_at"] for i in (1, 2)] == [None, "y"]
        assert Store(path).subagents_done() == {}
        assert [Store(path).session(1)[c] for c in ("stopped", "held_at", "stops")] == [0, None, 0]
        assert Store(path).pending() == []  # with the new column


def test_finish_time_is_kept(ops, task, sup):
    assert view(ops, sup)["tasks"][0]["done_at"] is None
    ops.done(task)
    first = view(ops, sup)["tasks"][0]["done_at"]
    ops.done(task)
    assert first and view(ops, sup)["tasks"][0]["done_at"] == first


# sidebar and task page


def status(ops, sup, task, **kw):
    [t] = [t for t in view(ops, sup, **kw)["tasks"] if t["id"] == task]
    return t["status"], t["line"]


def test_task_status_follows_the_task(ops, task, sup):
    assert status(ops, sup, task) == ("idle", "Not started")
    assert status(ops, sup, task, starting=frozenset({task})) == ("working", "Starting")
    ops.start(task)
    assert status(ops, sup, task) == ("working", "Working")
    q = ops.ask(task, question())
    assert status(ops, sup, task) == ("need", "Question")
    ops.close(task, "waiting", "vendor")
    assert status(ops, sup, task) == ("need", "Question")  # still in the queue
    ops.answer(q, "a")
    assert status(ops, sup, task) == ("working", "Sending")
    ops.runner.down = True
    ops.store.set("message", ops.store.pending()[0]["id"], error="ao is down")
    assert status(ops, sup, task) == ("undelivered", "Not delivered, retrying")
    ops.runner.down = False
    ops.store.db.execute("UPDATE message SET delivered_at = 'x'")
    ops.close(task, "blocked", "window", force=True)
    assert status(ops, sup, task) == ("blocked", "Blocked: window")
    ops.done(task)
    assert status(ops, sup, task) == ("done", "Done")


def test_working_time_counts_only_turns_cabana_started(ops, task, sup):
    def since():
        return view(ops, sup)["tasks"][0]["working_since"]

    assert since() is None
    ops.start(task)
    s = ops.store.session(task)
    assert since() == s["turn_at"]
    ops.store.end_turn(task)
    ops.store.set("session", s["id"], status=SessionStatus.WORKING)
    assert view(ops, sup)["tasks"][0]["line"] == "Working" and since() is None


def test_an_agent_answering_a_follow_up_shows_beside_the_card(ops, task, sup):
    def agent():
        return view(ops, sup)["tasks"][0]["agent"]

    ops.start(task)
    assert agent() is None  # the task's own line says it
    q = ops.ask(task, question())
    ops.runner.sessions["s1"] = SessionStatus.WORKING
    sup.tick()
    assert agent() is None  # it only writes its last words
    ops.runner.sessions["s1"] = SessionStatus.IDLE
    ops.followup(q, "Why?")
    assert agent() == {"status": "working", "line": "Sending"}
    sup.tick()
    assert agent() == {"status": "working", "line": "Working"}
    ops.reply(q, "Because.")
    assert agent() is None
    ops.store.db.execute("UPDATE item SET created_at = '2026-01-01T00:00:00+00:00'")
    ops.store.db.execute("UPDATE message SET created_at = '2026-01-01T00:00:00+00:00'")
    ops.runner.sessions["s1"] = SessionStatus.WORKING  # you wrote in the chat itself
    sup.tick()
    assert agent() == {"status": "working", "line": "Working"}


def test_subagents_show_on_the_task_that_started_them(ops, task, sup):
    other = ops.store.new_task("other", "app", name="Other")
    ops.start(task), ops.start(other)
    ops.runner.helpers = [
        Subagent("x1", "s1", "Researcher: reading the docs", "grok", "working"),
        Subagent("x2", "elsewhere", "Builder: y", "opus", "done"),
    ]
    sup.tick()
    state = view(ops, sup, task)
    expected = {
        "role": "Researcher",
        "doing": "reading the docs",
        "model": "grok",
        "state": "working",
        "started_at": None,
        "done_at": None,
    }
    assert [[s["agent"] for s in t["steps"] if s["agent"]] for t in state["tasks"]] == [
        [expected],
        [],
    ]
    assert state["detail"]["steps"][0] == {
        "name": "Research",
        "state": "now",
        "agent": expected,
        "time": None,
        "model": None,
        "part": None,
        "note": None,
    }


def test_when_a_subagent_finished_outlives_its_chat(ops, task, sup):
    def seen(state, active):
        ops.runner.helpers = [Subagent("x1", "s1", "Builder: y", "opus", state, "t0", active)]
        sup.tick()
        return view(ops, sup, task)["detail"]["steps"][0]["agent"]["done_at"]

    ops.start(task)
    assert seen("working", "t1") is None
    assert seen("done", "t2") == "t2"
    assert seen("working", "t3") == "t2" and seen("done", "t4") == "t4"
    assert seen("ended", "t9") == "t4"  # closing the chat counts as activity


def test_failing_subagent_list_does_not_block_answers(ops, task, sup):
    ops.start(task)
    ops.answer(ops.ask(task, question()), "a")
    ops.runner.subagents = lambda: (_ for _ in ()).throw(CabanaError("no such command"))
    sup.tick()
    assert len(ops.runner.sent) == 1


def test_real_subagent_output(ao):  # noqa: F811
    [a] = ao("subagent_ls_working").subagents()
    assert (a.parent, a.name, a.state) == ("myapp-10", "Researcher: count scripts", "working")
    assert (a.model, a.started_at) == ("grok-4.7-high", "2026-12-24T21:20:24.224292Z")
    [a] = ao("subagent_ls_done").subagents()
    assert (a.model, a.active_at) == ("claude-opus-5-6@medium", "2026-12-24T21:32:28.72502Z")


def test_task_page_actions(ops, web, sup):
    new = {"title": "Do it", "project": "app", "links": ["https://example.com/x"]}
    assert web.post("/api/tasks", json=new | {"links": ["nope"]}).status_code == 409
    assert web.post("/api/tasks", json=new | {"project": "z"}).status_code == 409
    assert ops.store.tasks() == []
    t = web.post("/api/tasks", json=new).json()["created"]
    out = web.post(f"/api/tasks/{t}/start?task={t}").json()
    assert out["detail"]["chat"] == "open" and out["detail"]["links"][0]["url"] == new["links"][0]
    assert web.post(f"/api/tasks/{t}/start").status_code == 409
    web.post(f"/api/tasks/{t}/links", json={"url": "https://example.com/y", "note": "why"})
    assert len(ops.store.links(t)) == 2
    ops.runner.sessions["s1"] = SessionStatus.WORKING
    assert web.post(f"/api/tasks/{t}/close", json={}).status_code == 409
    assert web.post(f"/api/tasks/{t}/close", json={"wake": "2030-01-01"}).status_code == 409
    body = {"state": "waiting", "reason": "vendor", "wake": "2030-01-01", "force": True}
    detail = web.post(f"/api/tasks/{t}/close?task={t}", json=body).json()["detail"]
    assert (detail["chat"], detail["waiting"]) == ("closed", "Waiting: vendor")
    assert web.post(f"/api/tasks/{t}/resume?task={t}").json()["detail"]["chat"] == "open"
    ops.store.event(t, "decided", "kept it")
    detail = web.post(f"/api/tasks/{t}/done?task={t}", json={"force": True}).json()["detail"]
    assert detail["decisions"] == [{"point": {"code": "D1", "html": "kept it"}, "card": None}]
    assert ops.store.task(t)["state"] == "done"


def test_answered_cards_stay_on_the_task(ops, task, sup):
    ops.start(task)
    ops.answer(ops.ask(task, question()), "a")
    ops.answer(ops.ask(task, question()), "Something else")
    ops.done(task, force=True)
    cards = [d["card"] for d in view(ops, sup, task)["detail"]["decisions"]]
    assert [c["picked"] for c in cards] == [None, "a"]
    assert cards[0]["answer"] == "Something else" and cards[1]["options"] and cards[1]["brief"]


def test_a_decision_on_a_card_is_not_listed_again(ops, task, sup):
    def listed():
        rows = view(ops, sup, task)["detail"]["decisions"]
        return [r["point"]["code"] if r["point"] else r["card"]["id"] for r in rows]

    ops.start(task)
    ops.store.event(task, "decided", "one")
    ops.store.event(task, "decided", "two")
    assert listed() == ["D2", "D1"]
    q = ops.ask(task, question())
    assert listed() == []
    ops.answer(q, "a")
    assert listed() == [q]
    ops.store.db.execute("UPDATE item SET answered_at = '2999-01-01' WHERE id = ?", (q,))
    ops.store.db.execute("UPDATE event SET created_at = '2999-01-02' WHERE body = 'two'")
    assert listed() == ["D2", q]


def test_cards_from_before_the_lists_have_no_risks(ops, task, sup):
    ops.start(task)
    ops.store.add_item(task, "push", "Old", "x", payload=json.dumps(OLD_PUSH))
    ops.store.add_item(task, "stopped", "Stopped", "x")
    push, stopped = sorted(view(ops, sup)["items"], key=lambda i: i["id"])
    assert (push["risks"], push["decided"]) == (None, [])
    assert (stopped["risks"], stopped["decided"]) == (None, None)


def test_retry_now_skips_the_wait(ops, task, sup, web):
    ops.start(task)
    ops.answer(ops.ask(task, question()), "a")
    ops.runner.send = lambda *a: (_ for _ in ()).throw(RunnerError("network"))
    sup.tick()
    del ops.runner.send
    web.post(f"/api/tasks/{task}/retry")
    sup.tick()
    assert len(ops.runner.sent) == 1


def test_links_page_covers_every_task(ops, task, sup):
    old = ops.store.new_task("Rotate deploy keys", "app", name="Deploy keys")
    ops.store.add_link(old, "https://example.com/keys")
    ops.done(old)
    ops.store.add_link(task, "https://example.com/spec", "Auth spec")
    links = all_links(ops.store)["links"]
    assert [(x["task"], x["name"]) for x in links] == [(task, "Login"), (old, "Deploy keys")]


@pytest.mark.parametrize(
    ("text", "found"),
    [("", 1), ("LOGIN spec", 1), ("spec auth app", 1), ("t1", 1), ("spec nope", 0), ("%", 0)],
)
def test_link_search_needs_every_word(ops, task, text, found):
    ops.store.add_link(task, "https://example.com/spec", "Auth")
    assert len(ops.store.find_links(text)) == found


@pytest.mark.parametrize(
    ("data", "body"), [({}, ""), ({"mockup": "on"}, "mockup before you build")]
)
def test_new_task_can_ask_for_a_mockup(ops, web, data, body):
    out = web.post("/api/tasks", json={"title": "x", "project": "app"} | data).json()
    said = ops.store.task(out["created"])["body"]
    assert body in said and bool(said) is bool(body)


def test_new_task_splits_a_long_request_and_saves_its_links(ops, web):
    urls = ["https://example.com/a", "https://example.com/b"]
    data = {"title": "Fix it\n\nMore\nabout it", "project": "app", "mockup": True, "links": urls}
    t = ops.store.task(web.post("/api/tasks", json=data).json()["created"])
    assert t["title"] == "Fix it"
    assert t["body"] == "More\nabout it\n\nShow me a mockup before you build."
    assert [x["url"] for x in ops.store.links(t["id"])] == urls


@pytest.mark.parametrize("level", ["quick", "simple", "complex"])
def test_your_level_wins_over_the_leads(ops, web, level):
    data = {"title": "x", "project": "app", "workflow": level}
    created = web.post("/api/tasks", json=data).json()["created"]
    ops.start(created)
    assert f"Workflow: {level}, chosen by the user." in ops.runner.started[0][1]
    with pytest.raises(CabanaError, match=f"set T{created} to {level}"):
        ops.choose_workflow(created, "simple")
    t = ops.store.task(created)
    assert (t["workflow"], t["workflow_by"]) == (level, "user")


def test_the_lead_chooses_without_your_level(ops, web, sup):
    created = web.post("/api/tasks", json={"title": "x", "project": "app"}).json()["created"]
    ops.start(created)
    [(_, prompt, _)] = ops.runner.started
    assert "Workflow:" not in prompt and "- simple: One clear change" in prompt
    assert "- quick:" not in prompt
    for level in ("simple", "complex"):  # it may move up
        ops.choose_workflow(created, level)
        detail = view(ops, sup, created)["detail"]
        assert (detail["workflow"], detail["workflow_by"]) == (level, "lead")


def test_a_task_starts_on_the_lead_you_picked(ops, web, sup):
    pick = {"agent": "cursor", "model": "big"}
    data = {"title": "x", "project": "app", "lead": pick}
    created = web.post("/api/tasks", json=data).json()["created"]
    assert view(ops, sup, created)["detail"]["lead"] == pick
    ops.start(created)
    other = ops.store.new_task("y", "app")
    ops.start(other)
    assert ops.runner.agents == [("cursor", "big"), ("cursor", "m-lead")]
    assert view(ops, sup, created)["detail"]["lead"] is None
    r = web.post(f"/api/tasks/{created}/lead", json=pick | {"model": "small"})
    assert r.status_code == 409 and "has started" in r.json()["detail"]
    # A chat that is lost is replaced on the same model.
    ops.runner.lost.add("s1")
    ops.resume(created)
    assert ops.runner.agents[-1] == ("cursor", "big")


def test_delete_a_task_that_has_not_started(ops, web, task):
    other = ops.store.new_task("Other", "app")
    for t in (task, other):
        ops.store.add_link(t, "https://example.com/a")
        ops.store.add_item(t, "reminder", "Look again", "")
        ops.store.event(t, "x", "y")
    out = web.post(f"/api/tasks/{task}/delete?task={task}").json()
    assert [t["id"] for t in out["tasks"]] == [other] and out["detail"] is None
    for table in ("link", "item", "event"):
        assert [r["task_id"] for r in ops.store.all(f"SELECT task_id FROM {table}")] == [other]
    assert web.post(f"/api/tasks/{task}/delete").status_code == 409


def test_a_started_or_done_task_cannot_be_deleted(ops, web, task):
    done = ops.store.new_task("Other", "app")
    ops.done(done)
    ops.start(task)
    ops.close(task)
    for t in (task, done):
        assert web.post(f"/api/tasks/{t}/delete").status_code == 409
        assert ops.store.task(t)


def test_change_the_lead_of_a_saved_task(ops, web, sup, task):
    def pick(model, agent="cursor"):
        body = {"agent": agent, "model": model}
        return web.post(f"/api/tasks/{task}/lead?task={task}", json=body)

    assert pick("big").json()["detail"]["lead"] == {"agent": "cursor", "model": "big"}
    assert pick("m-lead").status_code == 200  # the standard one follows the settings again
    assert ops.store.task(task)["lead"] is None
    assert pick("opus", "nope").status_code == 409
    assert pick(" ").status_code == 409
    ops.done(task)
    assert pick("big").status_code == 409


CLAUDE = {"lead": "opus@low", "cheap": "sonnet", "strong": "opus@high", "review": "opus"}


def test_a_task_on_another_agent_runs_all_of_it_there(ops, web, sup, task):
    ops.cfg.now = replace(ops.cfg.now, agents={"claude-code": CLAUDE})
    body = {"agent": "claude-code", "model": "opus@low"}
    out = web.post(f"/api/tasks/{task}/lead?task={task}", json=body).json()
    assert out["detail"]["lead"] == body
    want = {"cursor": "m-lead", "claude-code": "opus@low"}
    want["codex"] = config.STANDARD["codex"]["lead"]
    assert out["standards"]["lead"]["app"] == want
    assert ops.store.task(task)["lead"] is None  # it follows Claude's standard lead
    ops.start(task)
    for role in ("researcher", "planner", "reviewer"):
        ops.subagent(task, role, "x", "job", "s1")
    assert ops.runner.agents == [
        ("claude-code", m) for m in ("opus@low", "sonnet", "opus@high", "opus")
    ]


def test_a_started_task_keeps_its_agent(ops, task):
    ops.start(task)
    before = ops.cfg.now
    ops.cfg.now = replace(
        before, harness="claude-code", models=CLAUDE, agents={"cursor": before.models}
    )
    ops.subagent(task, "planner", "x", "job", "s1")
    ops.runner.lost.add("s1")
    ops.resume(task)
    assert ops.runner.agents == [("cursor", m) for m in ("m-lead", "m-strong", "m-lead")]


def test_a_picked_model_keeps_its_agent(ops, web, sup, task):
    web.post(f"/api/tasks/{task}/lead", json={"agent": "cursor", "model": "big"})
    before = ops.cfg.now
    ops.cfg.now = replace(
        before, harness="claude-code", models=CLAUDE, agents={"cursor": before.models}
    )
    assert view(ops, sup, task)["detail"]["lead"] == {"agent": "cursor", "model": "big"}
    ops.start(task)
    ops.subagent(task, "planner", "x", "job", "s1")
    assert ops.runner.agents == [("cursor", "big"), ("cursor", "m-strong")]


def test_an_agent_without_models_is_refused_and_creates_no_task(ops, web):
    before = len(ops.store.tasks())
    ops.cfg.now = replace(ops.cfg.now, harness="claude-code", models=CLAUDE)
    for agent in ("cursor", "nope"):
        data = {"title": "x", "project": "app", "lead": {"agent": agent, "model": "opus"}}
        assert web.post("/api/tasks", json=data).status_code == 409
    assert len(ops.store.tasks()) == before


def test_an_unknown_level_is_refused(ops, web):
    data = {"title": "x", "project": "app", "workflow": "medium"}
    assert web.post("/api/tasks", json=data).status_code == 409
    assert not ops.store.tasks()


def test_a_bad_link_creates_no_task(ops, web):
    data = {"title": "x", "project": "app", "links": ["ftp://x"]}
    before = len(ops.store.tasks())
    assert web.post("/api/tasks", json=data).status_code == 409
    assert len(ops.store.tasks()) == before


def test_a_task_without_a_project_waits_for_one(ops, web):
    created = web.post("/api/tasks", json={"title": "x", "project": ""}).json()["created"]
    url = f"/api/tasks/{created}"
    assert "has no project" in web.post(f"{url}/start").json()["detail"]
    assert web.post(f"{url}/project", json={"project": "nope"}).status_code == 409
    assert ops.store.task(created)["project"] == ""
    assert web.post(f"{url}/project", json={"project": "app"}).status_code == 200
    assert ops.store.task(created)["project"] == "app"
    assert not ops.runner.started
    again = web.post(f"{url}/project", json={"project": "app"})
    assert "already in app" in again.json()["detail"]
    assert web.post(f"{url}/start").status_code == 200


def test_assign_drops_a_workflow_that_does_not_fit(ops, web):
    home = ops.cfg.home / "workflows"
    home.mkdir(parents=True, exist_ok=True)
    (home / "lock-audit.md").write_text(
        "---\ndescription: Audit\nprojects:\n  - web\n---\nDo it.\n"
    )
    dropped = ops.store.new_task("x", "", workflow="lock-audit")
    out = web.post(f"/api/tasks/{dropped}/project", json={"project": "app"}).json()
    assert out["dropped"] == "Lock audit"
    t = ops.store.task(dropped)
    assert t["project"] == "app" and t["workflow"] is None and t["workflow_by"] is None
    (home / "for-app.md").write_text("---\ndescription: App\nprojects:\n  - app\n---\nDo it.\n")
    kept = ops.store.new_task("y", "", workflow="for-app")
    out = web.post(f"/api/tasks/{kept}/project", json={"project": "app"}).json()
    assert out["dropped"] is None
    assert ops.store.task(kept)["workflow"] == "for-app"


def test_a_done_task_gets_no_project(ops):
    t = ops.store.new_task("x", "")
    ops.done(t)
    with pytest.raises(CabanaError, match="is done"):
        ops.assign(t, "app")


def push_item(ops, t, title, answer=None, state="answered", **payload):
    q = ops.store.add_item(t, "push", title, f"**{title}**", payload=json.dumps(OLD_PUSH | payload))
    ops.store.set("item", q, state=state, answer=answer)
    return q


def test_completed_tasks_show_their_last_approved_push(ops, task, web):
    titles = ("Merged here", "Research", "Still open")
    merged, plain, unfinished = (ops.store.new_task(x, "app") for x in titles)
    push_item(ops, task, "First", "Approved. https://example.com/pull/1")
    q = push_item(ops, task, "Second", "Approved. https://example.com/pull/2", try_it="Open `/a`")
    ops.store.set("item", q, visual="Q2.png")
    push_item(ops, task, "Rejected", "Make it blue")
    push_item(ops, task, "Withdrawn", state="withdrawn")
    push_item(ops, merged, "Local", "Merged into main as abc1234.")  # from before try_it
    push_item(ops, plain, "Never shipped", "Not needed")
    push_item(ops, unfinished, "Open", "Approved. https://example.com/pull/3")
    ops.store.set("task", task, summary="A handoff note")
    for t in (task, merged, plain):
        ops.done(t)
    r = web.get("/api/completed")
    assert "handoff" not in r.text
    assert r.json() == [
        {
            "id": task,
            "title": "Second",
            "brief": "<p><strong>Second</strong></p>\n",
            "text": "**Second**",
            "try_it": "Open <code>/a</code>",
            "visual": f"/files/T{task}/Q2.png",
            "pr_url": "https://example.com/pull/2",
            "can_revert": False,
        },
        {
            "id": merged,
            "title": "Local",
            "brief": "<p><strong>Local</strong></p>\n",
            "text": "**Local**",
            "try_it": None,
            "visual": None,
            "pr_url": None,
            "can_revert": True,
        },
        {
            "id": plain,
            "title": "Research",
            "brief": None,
            "text": "",
            "try_it": None,
            "visual": None,
            "pr_url": None,
            "can_revert": False,
        },
    ]


def test_a_done_task_always_has_a_time(ops, task, sup):
    ops.store.set("task", task, state="done")
    t = ops.store.task(task)
    assert view(ops, sup)["tasks"][0]["done_at"] == t["updated_at"]


def test_cost_of_the_lead_and_each_subagent(ops, task, sup):
    def cost(spent):
        ops.runner.spent = spent
        sup.tick()
        return view(ops, sup, task)["detail"]["cost"]

    assert cost({"s1": Cost(9, True)}) is None  # not started
    ops.start(task)
    ops.runner.helpers = [
        Subagent("x1", "s1", "Planner: the plan", "opus", "done"),
        Subagent("x2", "elsewhere", "Builder: y", "opus", "done"),
    ]
    assert cost({"x2": Cost(9, True)}) is None  # an agent that reports nothing
    part = cost({"s1": Cost(1.5, True), "x2": Cost(9, True)})
    assert (part["usd"], part["complete"], part["chats"][1]["usd"]) == (1.5, False, None)
    assert not cost({"s1": Cost(1.5, False), "x1": Cost(2, True)})["complete"]
    assert cost({"s1": Cost(1.5, True), "x1": Cost(2, True)}) == {
        "usd": 3.5,
        "complete": True,
        "chats": [
            {"role": "Lead", "doing": "", "model": "m-lead", "usd": 1.5},
            {"role": "Planner", "doing": "the plan", "model": "opus", "usd": 2},
        ],
    }


def test_the_list_has_the_cost_of_done_tasks_only(ops, task, sup):
    ops.start(task)
    ops.runner.spent = {"s1": Cost(1.5, True)}
    sup.tick()
    assert view(ops, sup)["tasks"][0]["cost"] is None
    ops.done(task)
    assert view(ops, sup)["tasks"][0]["cost"] == {"usd": 1.5, "complete": True}


def test_failing_costs_keep_the_last_ones_and_do_not_block_answers(ops, task, sup, capsys):
    ops.start(task)
    ops.runner.spent = {"s1": Cost(1, True)}
    sup.tick()
    ops.answer(ops.ask(task, question()), "a")
    ops.runner.costs = lambda: (_ for _ in ()).throw(RunnerError("ao usage: gone"))
    sup.tick()
    sup.tick()
    assert len(ops.runner.sent) == 1 and sup.costs == {"s1": Cost(1, True)}
    assert capsys.readouterr().err.count("ao usage: gone") == 1


def test_real_costs(ao, monkeypatch):  # noqa: F811
    reply = {"body": (FIXTURES / "usage_sessions.json").read_bytes()}

    class Usage(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if self.path == "/api/v1/usage/sessions" else 404)
            self.end_headers()
            self.wfile.write(reply["body"])

        def log_message(self, *args): ...

    runner = ao("subagent_ls_done")
    with ThreadingHTTPServer(("127.0.0.1", 0), Usage) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        monkeypatch.setattr(runner, "_ao", lambda *args: {"port": server.server_port})
        monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")  # must not be used
        assert runner.costs() == {"myapp-10": Cost(1.1437756, True), "myapp-12": Cost(0.5, False)}
        for body in (b"<html>", b"[]", b'{"sessions": null}'):
            reply["body"] = body
            with pytest.raises(RunnerError, match="ao usage"):
                runner.costs()
        server.shutdown()
    with pytest.raises(RunnerError, match="ao usage"):
        runner.costs()  # nothing listens there now
