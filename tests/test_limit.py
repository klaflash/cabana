"""A plan without usage left: no retry, and a warning before the next start."""

import json
import re

import pytest
from fastapi.testclient import TestClient
from test_cabana import age, question
from test_cloud import ASK, world  # noqa: F401

from cabana import cli, store
from cabana.runner import chats
from cabana.runner.acp import AcpRunner
from cabana.runner.ao import AoRunner
from cabana.runner.base import RunnerError, SessionStatus, Tail, plan_model
from cabana.supervisor import IDLE_POLLS
from cabana.web.app import create_app, view

HOST = "http://127.0.0.1:4317"
LIMIT = "Upgrade your plan to continue"
OUT = Tail("Round 1 is running.", LIMIT, True)


def ends(ops, sup, tail=OUT):
    """The agent's turn ends without a report."""
    ops.runner.last = tail
    age(ops, 121)
    for _ in range(IDLE_POLLS):
        sup.tick()


def limits(ops):
    return [(x["agent"], x["model"]) for x in ops.store.limits()]


def test_a_plan_without_usage_left_gets_no_retry(ops, task, sup):
    ops.start(task)
    ends(ops, sup)
    [item] = ops.store.open_items(task)
    assert (item["kind"], item["title"]) == ("stopped", "Cursor's plan has no usage left")
    assert item["brief"] == "Round 1 is running."
    assert json.loads(item["payload"]) == {"problem": LIMIT}
    assert ops.runner.sent == [] and not ops.store.session(task)["turn_open"]
    assert limits(ops) == [("cursor", "m-lead")]


def test_any_other_stop_still_gets_its_retry(ops, task, sup):
    ops.start(task)
    ends(ops, sup, Tail("last words", "no network"))
    assert len(ops.runner.sent) == 1 and limits(ops) == []


def test_a_limit_after_the_retry_also_counts(ops, task, sup):
    ops.start(task)
    ends(ops, sup, Tail("last words"))
    assert len(ops.runner.sent) == 1
    ends(ops, sup)
    assert limits(ops) == [("cursor", "m-lead")]


def test_it_works_for_every_agent(ops, task, sup):
    ops.start(task)
    ops.store.set("session", ops.store.session(task)["id"], agent="codex")
    ends(ops, sup)
    [item] = ops.store.open_items(task)
    assert item["title"] == "Codex's plan has no usage left"
    assert ops.runner.sent == [] and limits(ops) == [("codex", "m-lead")]


# As `ao` 0.16.2 returned it for a real limit.
CODEX = (
    "You’ve hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro), visit "
    "https://chatgpt.com/settings/usage to purchase more credits or try again at 12:13 AM."
)
RESETS = {"usageLimit": {"autoResume": False, "resetsAt": "2026-12-28T05:13:50Z"}}


@pytest.mark.parametrize(
    ("error", "mark", "limit"),
    [
        (CODEX, RESETS, True),
        (CODEX, {}, True),  # without a time when it resets
        ("You’ve hit your usage limit for m-lead. Switch to another model now", {}, True),
        ("Some other wording", RESETS, True),
        ("The model is not supported", {}, False),
    ],
)
def test_ao_tells_a_limit_from_another_error(monkeypatch, error, mark, limit):
    entries = [
        {"kind": "message", "role": "user", "text": "Go"},
        {"kind": "message", "role": "assistant", "text": "Round 1 is running."},
        {"kind": "activity", "activityKind": "error", "status": "failed", "summary": error},
        {"kind": "activity", "activityKind": "ao_action", "summary": "Terminated an agent"},
    ]
    turns = [{"state": "failed", "errorMessage": error, **mark}]
    ao = AoRunner.__new__(AoRunner)
    monkeypatch.setattr(ao, "_ao", lambda *a: {"transcript": {"entries": entries, "turns": turns}})
    resets = "2026-12-28T05:13:50Z" if mark else ""
    assert ao.tail("x") == Tail("Round 1 is running.", error, limit, resets, error == CODEX)
    entries.append({"kind": "message", "role": "user", "text": "Go on"})
    turns.append({"state": "running"})
    assert ao.tail("x") == Tail("Round 1 is running.")


def test_an_agent_that_quotes_the_message_has_no_limit(monkeypatch):
    entries = [{"kind": "message", "role": "assistant", "text": CODEX}]
    ao = AoRunner.__new__(AoRunner)
    monkeypatch.setattr(ao, "_ao", lambda *a: {"transcript": {"entries": entries}})
    assert ao.tail("x") == Tail(CODEX)


def test_the_warning_ends_with_the_next_turn_that_works(ops, task, sup):
    ops.start(task)
    ends(ops, sup)
    ops.resume(task)
    assert limits(ops)  # the start of a turn says nothing yet
    ops.ask(task, question())
    assert limits(ops) == []


def test_a_turn_on_another_model_or_agent_leaves_the_warning(ops, task, sup):
    ops.store.add_limit("cursor", "grok-4.7-high")
    ops.store.add_limit("codex", "m-lead")
    ops.start(task)
    ops.ask(task, question())
    assert limits(ops) == [("codex", "m-lead"), ("cursor", "grok-4.7")]


def test_the_warning_ends_when_the_limit_resets(ops, task, sup, monkeypatch):
    ops.start(task)
    ends(ops, sup, Tail("", CODEX, True, "2126-12-28T05:13:50Z"))
    [limit] = ops.store.limits()
    assert limit["resets_at"] == "2126-12-28T05:13:50.000000+00:00"
    assert ops.store.limit_on("cursor", "m-lead")
    monkeypatch.setattr(store, "now", lambda: "2126-12-28T05:13:50.000001+00:00")
    assert limits(ops) == [] and not ops.store.limit_on("cursor", "m-lead")
    ops.store.add_limit("cursor", "m-lead")  # a new one, without a time
    assert limits(ops) == [("cursor", "m-lead")]


def test_a_limit_of_the_whole_plan_is_for_every_model(ops, task, sup, capsys):
    ops.store.add_limit("codex", "m-strong")
    ops.start(task)
    ends(ops, sup, Tail("", CODEX, True, every=True))
    assert limits(ops) == [("codex", "m-strong"), ("cursor", "")]
    assert ops.store.limit_on("cursor", "any")["model"] == ""
    assert not ops.store.limit_on("codex", "any")
    other = ops.store.new_task("Another", "app")
    cli.warn_of_limit(ops, other)
    assert capsys.readouterr().err == "Warning: Cursor's plan had no usage left.\n"
    ops.resume(task)
    ops.ask(task, question())  # a turn on any model of it worked
    assert limits(ops) == [("codex", "m-strong")]


def test_stopping_a_turn_leaves_the_warning(ops, task, sup):
    ops.start(task)
    ops.store.add_limit("cursor", "m-lead")
    ops.stop(task)
    assert limits(ops)


@pytest.mark.parametrize(
    ("model", "plain"),
    [
        ("claude-opus-5-6@low", "claude-opus-5-6"),
        ("claude-opus-5-6-thinking-low-fast", "claude-opus-5-6"),
        ("claude-4.6-sonnet-thinking", "claude-4.6-sonnet"),
        ("cursor-grok-4.7-extra-high", "grok-4.7"),
        ("gpt-5.1-codex-max-high", "gpt-5.1-codex-max"),
        ("auto", "auto"),
    ],
)
def test_a_limit_is_for_every_effort_of_a_model(ops, model, plain):
    assert plan_model(model) == plain
    ops.store.add_limit("cursor", model)
    assert ops.store.limit_on("cursor", plain)
    ops.store.drop_limit("cursor", plain)
    assert limits(ops) == []


def test_the_page_can_dismiss_it(ops, task, sup):
    ops.store.add_limit("cursor", "m-lead")
    ops.store.add_limit("cursor", "m-strong")
    web = TestClient(create_app(sup), base_url=HOST, headers={"Origin": HOST})
    assert [x["model"] for x in view(ops, sup)["limits"]] == ["m-lead", "m-strong"]
    out = web.post("/api/limits/dismiss", json={"agent": "cursor", "model": "m-lead"}).json()
    assert [x["model"] for x in out["limits"]] == ["m-strong"]


def test_the_terminal_warns_and_starts_all_the_same(ops, task, monkeypatch, capsys):
    monkeypatch.setattr(cli.config, "load", lambda *a: ops.cfg)
    monkeypatch.setattr(cli, "BothRunners", lambda cfg: ops.runner)
    ops.store.add_limit("cursor", "m-lead")
    monkeypatch.setattr(cli.config, "own_chat", lambda: None)
    cli.run(cli.parser().parse_args(["start", f"T{task}"]))
    out = capsys.readouterr()
    assert out.err == "Warning: Cursor's plan had no usage left for m-lead.\n"
    assert out.out == "Started s1\n"


def test_the_terminal_says_when_it_resets(ops, task, capsys):
    ops.store.add_limit("cursor", "m-lead", "2126-12-28T12:13:50Z")
    cli.warn_of_limit(ops, task)
    assert re.search(
        r"m-lead\. Its limit resets on Dec 2\d at \d\d:\d\d\.\n$", capsys.readouterr().err
    )


def test_an_old_limit_says_nothing_about_a_new_turn(tmp_path, ops, monkeypatch):
    chat = chats.Chat.create(tmp_path, "acp-1")
    acp = AcpRunner.__new__(AcpRunner)
    acp.home = tmp_path
    chat.add(role="user", text="Go")
    chat.add(role="agent", text=LIMIT)
    assert acp.tail("acp-1").limit
    chat.add(role="user", text="Go on")
    assert acp.tail("acp-1") == Tail("")

    entries = [{"role": "user", "text": "Go"}, {"role": "assistant", "text": LIMIT}]
    ao = AoRunner.__new__(AoRunner)
    monkeypatch.setattr(ao, "_ao", lambda *a: {"transcript": {"entries": entries}})
    assert ao.tail("x").limit
    entries.append({"role": "user", "text": "Go on"})
    assert not ao.tail("x").limit


def test_the_cloud_does_not_retry_either(world):  # noqa: F811
    world.start()
    model = world.session["model"]
    world.end(LIMIT)
    [item] = world.store.open_items(world.task)
    assert item["title"] == "Cursor's plan has no usage left"
    assert len(world.agent.runs) == 1 and not world.store.pending(world.task)
    assert limits(world.ops) == [("cursor", plan_model(model))]
    world.ops.resume(world.task)
    world.watch.round()
    world.commit()
    world.end(ASK)
    assert limits(world.ops) == []


def test_an_outage_is_not_a_limit(ops, task, sup, monkeypatch):
    ops.start(task)

    def down(rid):
        raise RunnerError("ao is down")

    monkeypatch.setattr(ops.runner, "tail", down)
    ends(ops, sup)
    assert len(ops.runner.sent) == 1 and limits(ops) == []
    assert ops.runner.sessions["s1"] is SessionStatus.IDLE
