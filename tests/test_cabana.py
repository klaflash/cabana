import io
import json
import plistlib
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

import pytest
from conftest import sh

from cabana import cli, config, prompts, service
from cabana.config import CabanaError, Project
from cabana.notify import notify, open_item
from cabana.runner.ao import AoRunner, to_status
from cabana.runner.base import RunnerError, SessionLost, SessionStatus, Tail, tail_of
from cabana.runner.network import PROVIDER_HOST
from cabana.store import Store
from cabana.supervisor import IDLE_POLLS, OFFLINE_POLLS, Supervisor
from cabana.web.app import view_item

FIXTURES = Path(__file__).parent / "fixtures/ao"


def question(**changes):
    q = {
        "title": "Which store?",
        "brief": "Pick one.",
        "options": [
            {"key": "a", "label": "SQLite", "detail": "simple"},
            {"key": "b", "label": "Postgres", "detail": "bigger"},
        ],
        "recommend": "a",
        "undo": "Easy to undo.",
        "risks": [],
        "decided": [],
        "summary": "Half done.",
    }
    return json.dumps(q | changes)


def age(ops, seconds):
    """Pretend the current turn and last delivery attempt happened earlier."""
    then = (datetime.now(UTC) - timedelta(seconds=seconds)).isoformat()
    ops.store.db.execute("UPDATE session SET turn_at = ?", (then,))
    ops.store.db.execute("UPDATE message SET tried_at = ? WHERE tried_at IS NOT NULL", (then,))


# questions


@pytest.mark.parametrize(
    "changes",
    [
        {"title": "x" * 61},
        {"brief": "word " * 41},
        {"undo": " "},
        {"undo": "word " * 13},
        {"undo": None},
        {"risks": None},
        {"risks": "one"},
        {"risks": ["word " * 21]},
        {"major_risks": ["x", "y", "z"]},
        {"major_risks": "one"},
        {"decided": [" "]},
        {"decided": ["x"] * 5},
        {"risks": ["a", "b", "c"], "major_risks": ["d", "e"]},
        {"options": [{"key": "a", "label": "x " * 7}, {"key": "b", "label": "y"}]},
        {"options": [{"key": "a", "label": "x", "detail": "y " * 16}, {"key": "b", "label": "y"}]},
        {"options": []},
        {"options": [{"key": "a", "label": "one"}]},
        {"options": [{"key": "a", "label": "x"}, {"key": "A", "label": "y"}]},
        {"options": [{"key": "b", "label": "x"}, {"key": "a", "label": "y"}]},
        {"recommend": "z"},
        {"summary": " "},
        {"brief": 5},
        {"visual": "/nope.html"},
    ],
)
def test_bad_question_is_rejected_and_saves_nothing(ops, task, changes):
    with pytest.raises(CabanaError):
        ops.ask(task, question(**changes))
    assert ops.store.open_items() == []
    assert ops.store.task(task)["summary"] == ""


def test_risks_and_decisions_keep_their_codes(ops, task):
    assert ops.decided(task, "Kept  the form") == "D1"
    with pytest.raises(CabanaError, match="21 words"):
        ops.decided(task, "word " * 21)
    q = ops.ask(task, question(risks=["Slow", "Untested"], decided=["Kept the form", "No cache"]))
    card = ops.store.card_points(ops.store.item(q))
    assert [(p["code"], p["text"]) for p in card["risks"]] == [("R1", "Slow"), ("R2", "Untested")]
    assert [p["code"] for p in card["decided"]] == ["D1", "D2"]
    ops.store.db.execute("UPDATE event SET created_at = '2000-01-01'")  # well before the answer
    ops.answer(q, "a")
    later = ops.ask(task, question(risks=["Costly", "Untested"]))
    card = ops.store.card_points(ops.store.item(later))
    assert [p["code"] for p in card["risks"]] == ["R3", "R2"]
    assert card["decided"] == []  # you saw them on the first card
    ops.decided(task, "Sorted by date")
    assert [p["code"] for p in ops.store.card_points(ops.store.item(later))["decided"]] == ["D3"]
    first = ops.store.card_points(ops.store.item(q))["decided"]
    assert [p["code"] for p in first] == ["D1", "D2"]
    text = prompts.context(ops.store, task)
    assert "- D2 No cache" in text and "- R1 Slow" in text and "- R3 Costly" in text


def test_major_risks_come_first_and_are_marked(ops, task):
    q = ops.ask(task, question(major_risks=["Opens all tasks"], risks=["Slow", "Opens all tasks"]))
    item = ops.store.item(q)
    risks = ops.store.card_points(item)["risks"]
    assert [(p["code"], p["major"]) for p in risks] == [("R1", True), ("R2", False)]
    assert "R1 (major) Opens all tasks\n    R2 Slow" in cli.point_lines(ops.store, item)
    ops.answer(q, "a")
    later = ops.ask(task, question(risks=["Opens all tasks"]))
    [risk] = ops.store.card_points(ops.store.item(later))["risks"]
    assert (risk["code"], risk["major"]) == ("R1", False)


def test_the_agent_is_told_the_codes(ops, task, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(question(risks=["Slow"])))
    args = cli.parser().parse_args(["ask", f"T{task}"])
    cli.agent(ops.store, ops, args)
    assert capsys.readouterr().out.startswith(
        "  If wrong: Easy to undo.\n  Risks:\n    R1 Slow\n  Decided: none\nAsked Q1."
    )


def test_question_answer_round_trip(ops, task, sup):
    ops.start(task)
    q = ops.ask(task, question())
    assert ops.store.session(task)["turn_open"] == 0
    with pytest.raises(CabanaError):
        ops.ask(task, question())
    ops.answer(q, "B")
    with pytest.raises(CabanaError):
        ops.answer(q, "a")
    sup.tick()
    sup.tick()
    [(rid, text)] = ops.runner.sent
    assert rid == "s1"
    assert "b. Postgres: bigger" in text
    assert ops.store.session(task)["turn_open"] == 1


def test_visual_is_copied(ops, task, tmp_path):
    f = tmp_path / "m.html"
    f.write_text("<p>hi")
    q = ops.ask(task, question(visual=str(f)))
    saved = ops.cfg.home / "files" / f"T{task}" / ops.store.item(q)["visual"]
    assert saved.read_text() == "<p>hi"


def test_answer_given_in_the_chat(ops, task, sup):
    ops.start(task)
    q = ops.ask(task, question())
    ops.close(task, "waiting", "vendor")
    ops.runner.sessions["s1"] = SessionStatus.WORKING
    ops.answered(q, "a")
    sup.tick()
    assert ops.store.item(q)["answer"] == "a. SQLite: simple"
    assert ops.runner.sent == []
    assert ops.store.task(task)["state"] == "active"
    s = ops.store.session(task)
    assert (s["closed_at"], s["turn_open"]) == (None, 1)


def test_agent_cannot_record_approval_of_a_push(ops, task):
    q = ops.store.add_item(task, "push", "Push?", "x")
    with pytest.raises(CabanaError, match="Only the user"):
        ops.answered(q, "yes")


def test_finishing_clears_a_question_answered_in_chat(ops, task):
    ops.start(task)
    ops.ask(task, question())
    ops.done_step(task, "Done.")
    assert [i["kind"] for i in ops.store.open_items()] == ["finished"]


def test_followup_keeps_question_open(ops, task, sup):
    ops.start(task)
    q = ops.ask(task, question())
    ops.followup(q, "Why?")
    sup.tick()
    assert "Change nothing" in ops.runner.sent[0][1]
    ops.reply(q, "Because.")
    assert ops.store.item(q)["state"] == "open"
    assert [m["body"] for m in ops.store.thread(q)] == ["Why?", "Because."]
    assert ops.store.session(task)["turn_open"] == 0


def test_two_tasks_keep_answers_apart(ops, sup):
    t1, t2 = (ops.store.new_task(x, "app", name=x) for x in ("one", "two"))
    ops.start(t1), ops.start(t2)
    q1, q2 = ops.ask(t1, question()), ops.ask(t2, question())
    ops.answer(q2, "for two"), ops.answer(q1, "for one")
    sup.tick()
    assert {(r, "for one" in t) for r, t in ops.runner.sent} == {("s1", True), ("s2", False)}


def test_failed_delivery_keeps_the_answer_and_retries(ops, task, sup):
    ops.start(task)
    ops.answer(ops.ask(task, question()), "a")
    ops.runner.send = lambda *a: (_ for _ in ()).throw(RunnerError("network"))
    sup.tick()
    assert "network" in ops.store.pending()[0]["error"]
    del ops.runner.send
    sup.tick()
    assert ops.runner.sent == []  # waits before retrying
    age(ops, 60)
    sup.tick()
    assert len(ops.runner.sent) == 1
    assert ops.store.pending() == []


def test_answer_waits_while_agent_is_working(ops, task, sup):
    ops.start(task)
    ops.answer(ops.ask(task, question()), "a")
    ops.runner.sessions["s1"] = SessionStatus.WORKING
    sup.tick()
    assert ops.runner.sent == []


# messages from the task page


def test_message_reopens_the_chat_and_the_reply_is_a_card(ops, task, sup):
    ops.start(task)
    ops.store.end_turn(task)
    ops.close(task, "waiting", "vendor")
    ops.note(task, "Look at https://example.com/pipelines/9")
    assert ops.store.task(task)["state"] == "active"
    sup.tick()
    [(_, text)] = ops.runner.sent
    assert "pipelines/9" in text and f"cabana tell T{task}" in text
    assert ops.store.session(task)["turn_open"] == 1  # a stall is noticed
    item = ops.store.item(ops.tell(task, "It timed out."))
    assert item["title"] == "Look at https://example.com/pipelines/9"
    assert item["brief"] == "It timed out."
    assert ops.store.session(task)["turn_open"] == 0
    ops.note(task, "Fix it")
    assert ops.store.open_items() == []


def test_message_waits_for_the_turn_and_mentions_a_question_asked_meanwhile(ops, task, sup):
    ops.start(task)
    ops.runner.sessions["s1"] = SessionStatus.WORKING
    ops.note(task, "The API changed")
    sup.tick()
    assert ops.runner.sent == []
    q = ops.ask(task, question())
    ops.runner.sessions["s1"] = SessionStatus.IDLE
    sup.tick()
    assert f"cabana reply Q{q}" in ops.runner.sent[0][1]


def test_message_is_refused_where_it_would_get_lost(ops, task):
    with pytest.raises(CabanaError, match="Start it"):
        ops.note(task, "hi")
    ops.start(task)
    with pytest.raises(CabanaError, match="empty"):
        ops.note(task, " ")
    q = ops.ask(task, question())
    with pytest.raises(CabanaError, match=f"Q{q}"):
        ops.note(task, "hi")
    ops.done(task)
    with pytest.raises(CabanaError, match="done"):
        ops.note(task, "hi")


# close and resume


def test_close_changes_nothing_else(ops, task):
    ops.start(task)
    ops.store.add_link(task, "https://example.com/a")
    q = ops.ask(task, question())
    before = dict(ops.store.task(task))
    ops.close(task)
    assert dict(ops.store.task(task)) == before
    assert ops.store.item(q)["state"] == "open"
    assert ops.runner.sessions["s1"] is SessionStatus.STOPPED


def test_close_waiting_then_answer_reopens(ops, task, sup):
    ops.start(task)
    q = ops.ask(task, question())
    ops.close(task, "waiting", "vendor")
    assert ops.store.task(task)["waiting_on"] == "vendor"
    ops.answer(q, "a")
    sup.tick()
    assert len(ops.runner.sent) == 1
    assert ops.store.task(task)["state"] == "active"
    assert ops.store.session(task)["closed_at"] is None


def test_close_does_not_interrupt_work_unless_forced(ops, task):
    ops.start(task)
    ops.runner.sessions["s1"] = SessionStatus.WORKING
    with pytest.raises(CabanaError, match="--force"):
        ops.close(task)
    ops.close(task, force=True)
    assert ops.store.session(task)["closed_at"]


def test_resume_tells_agent_to_continue_only_without_open_question(ops, task):
    ops.start(task)
    ops.close(task)
    ops.resume(task)
    assert len(ops.runner.sent) == 1
    ops.ask(task, question())
    ops.close(task)
    ops.resume(task)
    assert len(ops.runner.sent) == 1


def test_lost_chat_continues_in_new_one_on_same_branch(ops, task, repo, tmp_path, sup):
    ops.start(task)
    branch = ops.store.task(task)["branch"]
    tree = tmp_path / "tree"
    sh("git", "worktree", "add", "-b", branch, str(tree), cwd=repo)
    q = ops.ask(task, question())
    ops.close(task)
    ops.runner.lost.add("s1")
    ops.answer(q, "a")

    (tree / "wip.txt").write_text("unsaved")
    sup.tick()
    assert "uncommitted" in ops.store.pending()[0]["error"]
    assert (tree / "wip.txt").exists()

    (tree / "wip.txt").unlink()
    age(ops, 60)
    sup.tick()
    rid, prompt, new_branch = ops.runner.started[-1]
    assert (rid, new_branch) == ("s2", branch)
    assert "Half done." in prompt and "a. SQLite: simple" in prompt
    assert ops.store.session(task)["runner_id"] == "s2"
    assert ops.store.pending() == []


def test_runner_outage_never_starts_a_new_chat(ops, task):
    ops.start(task)
    ops.close(task)
    ops.runner.down = True
    with pytest.raises(RunnerError):
        ops.resume(task)
    assert len(ops.runner.started) == 1


def test_done_clears_the_queue(ops, task, sup):
    ops.start(task)
    ops.answer(ops.ask(task, question()), "a")
    ops.ask(task, question())
    ops.done(task)
    sup.tick()
    assert ops.store.open_items() == [] and ops.runner.sent == []
    with pytest.raises(CabanaError):
        ops.ask(task, question())


# stalled turns


def test_one_nudge_then_an_item(ops, task, sup):
    ops.start(task)
    ops.runner.sessions["s1"] = SessionStatus.WORKING
    sup.tick()
    ops.runner.sessions["s1"] = SessionStatus.IDLE
    for _ in range(IDLE_POLLS):
        sup.tick()
    assert len(ops.runner.sent) == 1
    ops.runner.sessions["s1"] = SessionStatus.WORKING
    sup.tick()
    ops.runner.sessions["s1"] = SessionStatus.IDLE
    for _ in range(5):
        sup.tick()
    assert len(ops.runner.sent) == 1
    [item] = ops.store.open_items(task)
    assert (item["kind"], item["brief"]) == ("stopped", "last words")


LIMIT = "Upgrade your plan to continue"


@pytest.mark.parametrize(
    ("entries", "tail"),
    [
        ([], Tail("")),
        ([("one", False), ("two", False)], Tail("one\n\ntwo")),
        ([("one", False), ("no network", True)], Tail("one", "no network")),
        ([("no network", True), ("back", False)], Tail("back")),
        ([("one", False), (LIMIT, False), (LIMIT, False)], Tail("one", LIMIT, True)),
        ([(LIMIT, False), ("back", False)], Tail("back")),
        ([("one", False), (LIMIT, False), (None, False)], Tail("one")),
        ([(LIMIT, False), (None, False), (LIMIT, False)], Tail("", LIMIT, True)),
        ([("no network", True), (None, False)], Tail("")),
        ([(f"The text is: {LIMIT}", False)], Tail(f"The text is: {LIMIT}")),
    ],
)
def test_an_error_is_apart_from_what_the_agent_said(entries, tail):
    assert tail_of(entries) == tail


def test_a_plan_without_usage_left_is_named_on_the_card(ops, task, sup, capsys):
    ops.start(task)
    ops.runner.last = Tail("Round 1 is running.", LIMIT, True)
    ops.store.set("session", ops.store.session(task)["id"], turn_seen=1, turn_nudged=1)
    for _ in range(IDLE_POLLS):
        sup.tick()
    [item] = ops.store.open_items(task)
    assert item["title"] == "Cursor's plan has no usage left"
    assert item["brief"] == "Round 1 is running."
    assert view_item(ops, item)["problem"] == LIMIT
    cli.show_item(ops.store, item)
    assert f"Error: {LIMIT}" in capsys.readouterr().out


def test_gap_before_a_subagent_result_wakes_the_lead_is_not_a_stop(ops, task, sup):
    ops.start(task)
    for status in (SessionStatus.WORKING, *[SessionStatus.IDLE] * 3, SessionStatus.WORKING):
        ops.runner.sessions["s1"] = status
        sup.tick()
    assert ops.runner.sent == [] and ops.store.open_items() == []


def test_retry_waits_for_the_network(ops, task, sup):
    ops.start(task)
    age(ops, 121)
    ops.runner.net = False
    for _ in range(10):
        sup.tick()
    assert ops.runner.sent == [] and ops.store.open_items() == []
    ops.runner.net = True
    sup.tick()
    assert len(ops.runner.sent) == 1


def test_long_outage_uses_the_retry_then_reaches_the_queue(ops, task, sup):
    ops.start(task)
    age(ops, 121)
    ops.runner.net = False
    for _ in range(OFFLINE_POLLS):
        sup.tick()
    assert len(ops.runner.sent) == 1
    age(ops, 121)
    for _ in range(IDLE_POLLS):
        sup.tick()
    [item] = ops.store.open_items()
    assert item["kind"] == "stopped" and len(ops.runner.sent) == 1


def test_new_chat_gets_time_to_start(ops, task, sup):
    ops.start(task)
    for _ in range(4):
        sup.tick()
    assert ops.runner.sent == []
    age(ops, 121)
    for _ in range(IDLE_POLLS):
        sup.tick()
    assert len(ops.runner.sent) == 1


@pytest.mark.parametrize("status", [SessionStatus.UNKNOWN, SessionStatus.WORKING])
def test_unknown_or_working_is_never_stopped(ops, task, sup, status):
    ops.start(task)
    ops.runner.sessions["s1"] = status
    age(ops, 9999)
    for _ in range(5):
        sup.tick()
    assert ops.store.open_items() == [] and ops.runner.sent == []


def test_outage_keeps_old_status(ops, task, sup):
    ops.start(task)
    sup.tick()
    ops.runner.down = True
    with pytest.raises(CabanaError):
        sup.tick()
    assert ops.store.session(task)["status"] == "idle"


def test_reminder_fires_once(ops, task, sup):
    ops.close(task, "waiting", "vendor", "2020-01-01")
    sup.tick(), sup.tick()
    [item] = ops.store.open_items()
    assert (item["kind"], item["brief"]) == ("reminder", "vendor")


# ao adapter, against real captured output


def fixture(name):
    return json.loads((FIXTURES / f"{name}.json").read_text())


def test_failed_start_is_gone():
    assert to_status({"provisionState": "failed", "activity": "idle"}) is SessionStatus.GONE


def test_real_statuses():
    assert to_status(fixture("session_ls_working")["data"][0]) is SessionStatus.WORKING
    assert to_status(fixture("session_ls_terminated")["data"][0]) is SessionStatus.GONE


@pytest.mark.parametrize(
    ("activity", "expected"),
    [
        ("idle", "idle"),
        ("exited", "stopped"),
        ("waiting_input", "needs_runner"),
        ("blocked", "needs_runner"),
        ("brand_new_state", "unknown"),
        (None, "unknown"),
    ],
)
def test_activity_mapping(activity, expected):
    assert to_status({"activity": activity}) == expected


@pytest.fixture
def ao(ops, tmp_path, monkeypatch):
    """An `ao` command that prints a fixture and records its arguments."""

    def install(name, code=0):
        exe = tmp_path / "bin/ao"
        exe.parent.mkdir(exist_ok=True)
        out = f"cat '{FIXTURES / name}.json'" + (" >&2" if code else "")
        exe.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{tmp_path}/args"\n{out}\nexit {code}\n')
        exe.chmod(0o755)
        monkeypatch.setenv("PATH", f"{exe.parent}:/usr/bin:/bin")
        return AoRunner(ops.cfg)

    install.args = lambda: (tmp_path / "args").read_text().splitlines()
    return install


def test_spawn_arguments(ao, ops):
    rid = ao("spawn").start(ops.cfg.projects["app"], "T1 x", "--steer me", "m", "cabana/T1-x")
    assert rid == "myapp-2"
    assert "--prompt=--steer me" in ao.args() and "--branch=cabana/T1-x" in ao.args()


def test_a_fast_start_goes_through_the_action(ao, ops):
    project = replace(ops.cfg.projects["app"], harness="codex")
    assert ao("spawn").start(project, "T1 x", "go", "gpt@low", "b", fast=True) == "myapp-2"
    _, call, action, given = ao.args()
    assert (call, action) == ("call", "session.spawn")
    assert json.loads(given.removeprefix("--input=")) == {
        "projectId": "app",
        "displayName": "T1 x",
        "displayNameExplicit": True,
        "harness": "codex",
        "mode": "chat",
        "approvalMode": "auto",
        "model": "gpt",
        "effort": "low",
        "fastMode": True,
        "branch": "b",
        "prompt": "go",
    }


FLAKY = (
    "session cabana-{n} failed to start: spawn cabana-{n}: chat controller: ACP session/new: "
    '{{"data":{{"message":"Failed to initialize session services"}}}}'
)


@pytest.mark.parametrize(
    ("fails", "error", "starts", "ok"),
    [(2, FLAKY, 3, True), (9, FLAKY, 3, False), (9, "branch is taken", 1, False)],
)
def test_a_flaky_start_is_tried_again(ops, monkeypatch, fails, error, starts, ok):
    calls = []

    def fake(self, *args, timeout=60):
        calls.append(args)
        n = sum(c[0] == "spawn" for c in calls)
        if args[0] == "spawn" and n <= fails:
            raise RunnerError("ao spawn: " + error.format(n=n))
        return {"session": {"id": f"cabana-{n}"}}

    monkeypatch.setattr(AoRunner, "_ao", fake)
    monkeypatch.setattr("cabana.runner.ao.RETRY_SECONDS", 0)
    start = partial(AoRunner(ops.cfg).start, ops.cfg.projects["app"], "T1 x", "go", "m", "b")
    if ok:
        assert start() == "cabana-3"
    else:
        with pytest.raises(RunnerError):
            start()
    assert len({c for c in calls if c[0] == "spawn"}) == 1  # always the same request
    assert sum(c[0] == "spawn" for c in calls) == starts
    killed = [c[-1] for c in calls if c[:2] == ("session", "kill")]
    assert killed == [f"cabana-{n}" for n in range(1, starts)]


@pytest.mark.parametrize(
    "name", ["error_unknown_session", "error_resume_terminated", "error_restore_terminated"]
)
def test_lost_errors(ao, name):
    with pytest.raises(SessionLost):
        ao(name, 1).resume("x")


def test_other_errors_are_not_lost(ao):
    with pytest.raises(RunnerError) as e:
        ao("error_send_while_exited", 1).send("x", "hi")
    assert not isinstance(e.value, SessionLost)


def test_proxy_skips_the_direct_connection_check(ops, monkeypatch):
    monkeypatch.setitem(PROVIDER_HOST, "cursor", "nope.invalid")
    monkeypatch.setattr("cabana.runner.network.getproxies", dict)
    runner = AoRunner(ops.cfg)
    runner.harnesses = {"s1": "cursor", "s2": "claude-code", "s3": None}
    assert not runner.online("s1")
    assert runner.online("s3") and runner.online("unknown")
    monkeypatch.setattr("cabana.runner.network.getproxies", lambda: {"https": "http://proxy:80"})
    assert runner.online("s1")


def test_tail(ao):
    text = ao("session_get_idle_transcript").tail("x").said
    assert "probe command" in text
    assert "connection test" not in text  # that was our own message


# store, config, CLI


def test_links_are_kept_and_searchable(ops, task):
    ops.store.add_link(task, "https://example.com/Spec", "auth spec")
    ops.store.add_link(task, "https://example.com/Spec")
    [link] = ops.store.find_links("SPEC")
    assert link["note"] == "auth spec"
    with pytest.raises(CabanaError):
        ops.store.add_link(task, "javascript:alert(1)")


def test_store_reopens(ops, task):
    assert Store(ops.cfg.home / "cabana.db").task(task)["title"] == "Add login"


def test_project_config_round_trip(tmp_path):
    cfg = config.load(tmp_path)
    p = Project("my-app", tmp_path / 'we"ird', "app", test=["npm test -- 'a b'"])
    config.append_project(cfg.home, p)
    assert config.load(tmp_path).projects == {"my-app": p}


CLAUDE = """
[projects.app]
path = "/x"
runner_project = "app"
harness = "claude-code"
[projects.app.models]
lead = "opus@low"
cheap = "sonnet"
strong = "opus@medium"
"""


def test_project_agent_and_models(tmp_path, ao):
    path = config.load(tmp_path).home / "config.toml"
    base = path.read_text()
    path.write_text(base + CLAUDE)
    with pytest.raises(CabanaError, match="app.models for review"):
        config.load(tmp_path)
    path.write_text(base + CLAUDE + 'review = "opus"\nreveiw = "opus"\n')
    with pytest.raises(CabanaError, match="unknown roles: reveiw"):
        config.load(tmp_path)
    path.write_text(base + CLAUDE + 'review = "opus"\n')
    cfg = config.load(tmp_path)
    assert (cfg.harness_for("app"), cfg.model("app", "lead")) == ("claude-code", "opus@low")
    assert (cfg.harness_for("gone"), cfg.model("gone", "lead")) == ("cursor", cfg.models["lead"])

    app = cfg.projects["app"]
    runner = ao("spawn")
    runner.cfg = cfg
    runner.start(app, "T1 x", "go", cfg.model("app", "lead"), "b")
    assert {"--harness=claude-code", "--model=opus", "--effort=low"} <= set(ao.args())
    runner.start_subagent(app, "Researcher: x", "brief", cfg.model("app", "cheap"))
    assert {"--agent=claude-code", "--model=sonnet"} <= set(ao.args())
    assert not [a for a in ao.args() if a.startswith("--effort")]


def test_a_project_can_replace_one_model(tmp_path):
    path = config.load(tmp_path).home / "config.toml"
    one = '\n[projects.app]\npath = "/x"\nrunner_project = "app"\nmodels = {lead = "m"}\n'
    path.write_text(path.read_text() + one)
    cfg = config.load(tmp_path)
    assert cfg.model("app", "lead") == "m" and cfg.model("app", "cheap") == cfg.models["cheap"]


def test_agent_cannot_answer_or_touch_another_task(ops, task, monkeypatch, capsys):
    other = ops.store.new_task("other", "app")
    ops.start(task)
    monkeypatch.setenv("CABANA_HOME", str(ops.cfg.home))
    monkeypatch.setenv("AO_SESSION_ID", "s1")
    for args in (["answer", "Q1", "a"], ["decided", f"T{other}", "x"]):
        with pytest.raises(CabanaError):
            cli.run(cli.parser().parse_args(args))
    cli.run(cli.parser().parse_args(["decided", f"T{task}", "kept it simple"]))
    assert ops.store.events(task, "decided")[0]["body"] == "kept it simple"
    cli.run(cli.parser().parse_args(["level", f"T{task}", "complex"]))
    cli.run(cli.parser().parse_args(["show", f"T{task}"]))
    assert "Workflow: complex, the lead's choice" in capsys.readouterr().out


# notifications and the login service


def test_each_item_notifies_once_even_when_ao_is_down(ops, task):
    seen = []
    sup = Supervisor(ops, lambda item, t, port: seen.append((item["id"], t["name"], port)))
    q = ops.ask(task, question())
    ops.runner.down = True
    for _ in range(2):
        with pytest.raises(CabanaError):
            sup.tick()
    assert seen == [(q, "Login", 4317)]
    ops.answer(q, "a")
    Supervisor(ops, lambda *a: seen.append(a))._notify()  # a restart
    assert len(seen) == 1


@pytest.mark.parametrize("installed", [True, False])
def test_notification_opens_its_item_or_falls_back(
    tmp_path, monkeypatch, ops, task, capsys, installed
):
    for name, code in (("terminal-notifier", 3), ("osascript", 0), ("cabana", 0)):
        if name != "terminal-notifier" or installed:
            exe = tmp_path / name
            exe.write_text(
                f'#!/bin/sh\nprintf "%s\\n" "$@" > "{tmp_path}/{name}.args"\nexit {code}\n'
            )
            exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    q = ops.ask(task, question(title="[draft] Which?"))
    notify(ops.store.item(q), ops.store.task(task), 4317)
    if installed:
        args = (tmp_path / "terminal-notifier.args").read_text().splitlines()
        assert args[args.index("-execute") + 1] == f"{tmp_path}/cabana open Q{q}"
        assert args[args.index("-message") + 1] == "\u200b[draft] Which?"
    assert (tmp_path / "osascript.args").read_text().splitlines()[-3] == "[draft] Which?"
    assert ("exit 3" if installed else "not installed") in capsys.readouterr().err


@pytest.mark.parametrize(("found", "opens"), [("found", False), ("none", True)])
def test_click_reuses_the_open_tab(tmp_path, monkeypatch, found, opens):
    for name in ("osascript", "open"):
        exe = tmp_path / name
        exe.write_text(f'#!/bin/sh\necho {found}\necho "$@" > "{tmp_path}/{name}.args"\n')
        exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    monkeypatch.setenv("HOME", str(tmp_path))
    open_item(7, 4317)
    assert "http://127.0.0.1:4317/#item/7" in (tmp_path / "osascript.args").read_text()
    assert (tmp_path / "open.args").exists() is opens


@pytest.mark.parametrize(
    ("start", "code", "shown", "tab"),
    [
        ("http://127.0.0.1:4317/", 0, True, False),  # its page moves by itself
        ("http://127.0.0.1:4317/", 0, False, False),
        ("http://127.0.0.1:4317/", 1, False, True),  # the app does not open
        ("https://example.com/", 0, False, True),  # another site's app
    ],
)
def test_click_prefers_the_dock_app(tmp_path, monkeypatch, start, code, shown, tab):
    app = tmp_path / "Applications/cabana.app"
    (app / "Contents").mkdir(parents=True)
    info = {"CFBundleIdentifier": "com.apple.Safari.WebApp.1", "Manifest": {"start_url": start}}
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
    for name, body in (("osascript", "echo found"), ("open", f"exit {code}")):
        exe = tmp_path / name
        exe.write_text(f'#!/bin/sh\necho "$@" > "{tmp_path}/{name}.args"\n{body}\n')
        exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr("cabana.notify.page_shows", lambda *_: shown)
    open_item(7, 4317)
    assert (tmp_path / "osascript.args").exists() is tab
    if not tab:
        opened = (tmp_path / "open.args").read_text().strip()
        assert opened == f"-a {app}" + ("" if shown else " http://127.0.0.1:4317/#item/7")


@pytest.mark.parametrize("running", [True, False])
def test_click_opens_the_app_from_chrome(tmp_path, monkeypatch, running):
    app = tmp_path / "Applications/Chrome Apps.localized/Cabana.app"
    (app / "Contents").mkdir(parents=True)
    info = {
        "CFBundleIdentifier": "com.google.Chrome.app.abc",
        "CrAppModeShortcutURL": "http://127.0.0.1:4317/",
    }
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
    done = []
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr("cabana.notify.attempt", lambda cmd: done.append(cmd))
    monkeypatch.setattr("cabana.notify.time.sleep", lambda _: None)

    def shows(*_):
        done.append("ask")
        return running or done.count("ask") == 3  # its page takes a moment to start

    monkeypatch.setattr("cabana.notify.page_shows", shows)
    open_item(7, 4317)
    # Never with the link: that opens one more window, on the wrong page.
    opened = ["open", "-a", str(app)]
    assert done == (["ask", opened] if running else ["ask", opened, "ask", "ask"])


def test_service_can_find_its_tools(tmp_path, monkeypatch):
    exe = tmp_path / "ao"
    exe.write_text("")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    d = service.definition(tmp_path / "home", "/x/cabana")
    assert d["EnvironmentVariables"]["PATH"].startswith(f"{tmp_path}:/opt/homebrew/bin")
    assert d["ProgramArguments"] == ["/x/cabana", "serve"] and d["KeepAlive"]


# visuals in the agent's own chat


def with_visuals(tmp_path):
    (tmp_path / "a.html").write_text('<p class="x">dots</p>')
    (tmp_path / "b.svg").write_text("<svg/>")
    return question(
        options=[
            {"key": "a", "label": "<Dots>", "visual": str(tmp_path / "a.html")},
            {"key": "b", "label": "Bar", "visual": str(tmp_path / "b.svg")},
        ]
    )


def test_visuals_show_in_the_chat_too(ops, task, tmp_path):
    q = ops.ask(task, with_visuals(tmp_path))
    assert "now show" in ops.show(q)
    [(title, page)] = ops.runner.shown
    assert title == f"Q{q} Which store?"
    assert "&lt;p class=&quot;x&quot;&gt;dots" in page and "data:image/svg+xml;base64," in page
    assert "a. &lt;Dots&gt;</b> (recommended)" in page and "default-src &#x27;none" in page


def test_chat_that_cannot_show_visuals_keeps_the_question(ops, task, tmp_path):
    q = ops.ask(task, with_visuals(tmp_path))
    ops.runner.down = True
    assert "not in this chat" in ops.show(q)
    assert ops.store.item(q)["state"] == "open"


def test_question_without_visuals_shows_nothing(ops, task):
    assert ops.show(ops.ask(task, question())) == ""
    assert ops.runner.shown == []
