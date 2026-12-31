"""Stop the agent, then deliver: what waits, what goes out together, and what a stopped agent can
no longer do."""

import threading
import time
from dataclasses import replace

import pytest
from test_cabana import age, question
from test_push import remote, request, tree  # noqa: F401

from cabana import prompts
from cabana.config import CabanaError
from cabana.ops import SEND_BYTES, Ops
from cabana.runner.ao import AoRunner
from cabana.runner.base import RunnerError, SessionLost, SessionStatus, Subagent
from cabana.store import Store
from cabana.web.app import view

STOPPED = "The user stopped you"


@pytest.fixture
def started(ops, task):
    ops.start(task)
    return task


def chat(ops, task):
    return ops.store.session(task)


def texts(ops):
    return [text for _, text in ops.runner.sent]


def queue(ops, task, *notes):
    """Messages that wait, because the agent is at work."""
    ops.runner.sessions["s1"] = SessionStatus.WORKING
    for text in notes:
        ops.note(task, text)


def quiet(ops, sup, ticks=8):
    """The agent stays idle for long enough to be nudged."""
    ops.runner.sessions["s1"] = SessionStatus.IDLE
    for _ in range(ticks):
        age(ops, 600)
        sup.tick()


def other(ops):
    """The same for another thread, which needs its own connection."""
    return Ops(ops.cfg, Store(ops.cfg.home / "cabana.db"), ops.runner, ops.cloud)


# what the stop records


def test_a_stop_ends_the_turn_without_a_nudge(ops, started, sup):
    ops.store.add_message(started, "nudge", "Continue.")
    ops.runner.sessions["s1"] = SessionStatus.WORKING
    ops.stop(started)
    s = chat(ops, started)
    assert (s["turn_open"], s["status"], s["stopped"], s["stops"]) == (0, "idle", 1, 1)
    assert s["held_at"] and ops.runner.interrupted == ["s1"]
    assert not ops.store.pending(started) and not ops.store.busy(started)
    quiet(ops, sup)
    assert not ops.runner.sent and not ops.store.open_items(started)


def test_only_a_started_task_that_is_not_done_can_be_stopped(ops, task):
    with pytest.raises(CabanaError, match="no chat"):
        ops.stop(task)
    ops.start(task)
    ops.done(task)
    with pytest.raises(CabanaError, match="done"):
        ops.stop(task)
    assert not ops.runner.interrupted


# what goes out afterwards


def test_held_messages_go_out_together_with_the_next_one(ops, started, sup):
    queue(ops, started, "First", "Second")
    ops.stop(started)
    sup.tick()
    assert not ops.runner.sent and len(ops.store.pending(started)) == 2
    ops.note(started, "Third")
    sup.tick()
    [text] = texts(ops)
    assert text.startswith(prompts.AFTER_STOP)
    assert text.index("First") < text.index("Second") < text.index("Third")
    s = chat(ops, started)
    assert (s["turn_open"], s["stopped"], s["held_at"]) == (1, 0, None)
    assert not ops.store.pending(started)


def test_a_new_answer_goes_before_held_messages(ops, started, sup):
    queue(ops, started, "Older note")
    q = ops.ask(started, question())
    ops.stop(started)
    ops.answer(q, "a")
    sup.tick()
    [text] = texts(ops)
    assert text.index("Answer to Q1") < text.index("Older note")


def test_a_later_follow_up_goes_alone(ops, started, sup):
    queue(ops, started, "Older note")
    q = ops.ask(started, question())
    ops.followup(q, "Asked before the stop")
    ops.stop(started)
    ops.followup(q, "Why this one?")
    sup.tick()
    [text] = texts(ops)
    assert "Why this one?" in text and "before the stop" not in text and "Older" not in text
    assert prompts.AFTER_STOP not in text  # it says to carry on, and a follow-up changes nothing
    s = chat(ops, started)
    assert s["turn_open"] and not s["stopped"] and s["held_at"]
    # It ends without a reply. A nudge would be held with the rest, and added again and again.
    quiet(ops, sup)
    assert not chat(ops, started)["turn_open"] and len(texts(ops)) == 1
    assert [m["kind"] for m in ops.store.pending(started)] == ["note", "followup"]
    assert not ops.store.open_items(started)[1:]


def test_an_answer_after_that_releases_the_rest(ops, started, sup):
    queue(ops, started, "Older note")
    q = ops.ask(started, question())
    ops.stop(started)
    ops.followup(q, "Why?")
    sup.tick()
    ops.reply(q, "Because.")  # it may, because this message began a new turn
    ops.answer(q, "a")
    sup.tick()
    assert "Older note" in texts(ops)[1] and texts(ops)[1].startswith(prompts.AFTER_STOP)


def test_a_new_chat_keeps_what_is_held(ops, started, sup):
    queue(ops, started, "Older note")
    q = ops.ask(started, question())
    ops.stop(started)
    held = chat(ops, started)["held_at"]
    ops.followup(q, "Why?")
    ops.runner.sessions["s1"] = SessionStatus.GONE
    sup.tick()
    assert chat(ops, started)["runner_id"] == "s2" and chat(ops, started)["held_at"] == held
    assert [m["body"] for m in ops.store.pending(started)] == ["Older note"]


def test_what_is_due_up_to_a_message(ops, started):
    store = ops.store
    q = store.add_item(started, "reminder", "Card", "x")
    note = store.add_message(started, "note", "n")
    asked = store.add_message(started, "followup", "f", q)
    answer = store.add_message(started, "answer", "a")
    again = store.add_message(started, "followup", "g", q)
    store.add_message(started, "note", "later")
    assert [m["id"] for m in store.due(started)] == [note]
    assert [m["id"] for m in store.due(started, answer)] == [answer, note, asked]
    assert [m["id"] for m in store.due(started, again)] == [asked, again]  # only its own card
    assert [m["id"] for m in store.due(started, asked)] == [asked]
    store.db.execute("UPDATE message SET unsent = 1 WHERE id = ?", (note,))
    assert not store.due(started, note) and note not in [m["id"] for m in store.pending()]
    assert "n" not in [m["body"] for m in store.notes(started)]


def test_no_more_goes_out_at_once_than_ao_takes(ops, started, sup):
    ops.stop(started)
    for n in range(3):
        ops.store.add_message(started, "answer", f"{n}" + "é" * 900)  # two bytes each
    ops.store.release(started)
    sup.tick()
    [text] = texts(ops)
    assert len(text.encode()) <= SEND_BYTES and "0é" in text and "1é" in text and "2é" not in text
    assert len(ops.store.pending(started)) == 1
    ops.runner.sessions["s1"] = SessionStatus.IDLE
    sup.tick()
    assert texts(ops)[1].startswith("2é") and not ops.store.pending(started)
    ops.store.add_message(started, "answer", "x" * 2 * SEND_BYTES)  # alone, it goes anyway
    ops.send(started)
    assert len(texts(ops)[2]) == 2 * SEND_BYTES


def test_a_failed_send_keeps_all_of_them(ops, started, sup):
    queue(ops, started, "First")
    ops.stop(started)
    ops.note(started, "Second")
    ops.runner.send = lambda *a: (_ for _ in ()).throw(RunnerError("network"))
    sup.tick()
    assert ["network" in m["error"] for m in ops.store.pending(started)] == [True, True]
    ops.store.retry_now(started)
    assert all(m["tried_at"].startswith("1970") for m in ops.store.pending(started))
    del ops.runner.send
    sup.tick()
    assert "First" in texts(ops)[0] and "Second" in texts(ops)[0]
    assert not ops.store.pending(started)


# a stop while something is on its way


def test_a_stop_during_a_delivery_keeps_the_turn_closed(ops, started, sup):
    ops.note(started, "Go")
    send, stop = ops.runner.send, threading.Thread(target=lambda: other(ops).stop(started))

    def slow(rid, text):
        send(rid, text)
        stop.start()
        while not chat(ops, started)["stops"]:
            time.sleep(0.01)
        assert not ops.runner.interrupted  # it waits for this delivery

    ops.runner.send = slow
    ops.send(started)
    stop.join(10)
    s = chat(ops, started)
    assert (s["turn_open"], s["stopped"]) == (0, 1) and s["held_at"]
    assert ops.runner.interrupted == ["s1"] and not ops.store.pending(started)


def test_a_message_goes_out_once(ops, started):
    ops.note(started, "Go")
    [m] = ops.store.pending(started)
    send, reached, go = ops.runner.send, threading.Event(), threading.Event()

    def slow(rid, text):
        reached.set()
        assert go.wait(10)
        send(rid, text)

    ops.runner.send = slow
    first = threading.Thread(target=lambda: other(ops).send(started))
    first.start()
    assert reached.wait(10)
    ops.send(started)  # gives way, and does not wait
    now = threading.Thread(target=lambda: other(ops).send(started, m["id"]))  # waits its turn
    now.start()
    go.set()
    first.join(10)
    now.join(10)
    assert len(ops.runner.sent) == 1


def test_resuming_releases_what_is_held(ops, started, sup):
    queue(ops, started, "Older note")
    ops.stop(started)
    ops.runner.sessions["s1"] = SessionStatus.IDLE
    ops.resume(started)
    assert not ops.runner.sent  # the held message says what there is to do
    sup.tick()
    assert "Older note" in texts(ops)[0] and texts(ops)[0].startswith(prompts.AFTER_STOP)


@pytest.mark.parametrize("asked", [False, True])
def test_after_resuming_the_agent_can_report_again(ops, started, asked):
    if asked:
        ops.ask(started, question())  # nothing to tell it, so you write in its chat
    ops.stop(started)
    ops.resume(started)
    s = chat(ops, started)
    assert (s["stopped"], s["held_at"], s["turn_open"]) == (0, None, int(not asked))
    ops.done_step(started, "Done.")


def test_a_stop_while_the_chat_loads_stands(ops, started):
    ops.runner.sessions["s1"] = SessionStatus.STOPPED

    def resume(rid):
        ops.runner.sessions[rid] = SessionStatus.IDLE
        with ops.store.tx():
            ops.store.halt(started)

    ops.runner.resume = resume
    ops.resume(started)
    s = chat(ops, started)
    assert (s["turn_open"], s["stopped"]) == (0, 1) and s["held_at"]


# the runner's part


def helper(ops, rid="a1"):
    ops.runner.helpers = [Subagent(rid, "s1", "Builder: x", "m", "working")]
    ops.runner.sessions[rid] = SessionStatus.WORKING


@pytest.mark.parametrize("how", ["stubborn", "refused"])
def test_an_agent_that_does_not_stop_loses_its_process(ops, started, monkeypatch, how):
    monkeypatch.setattr("cabana.ops.INTERRUPT_SECONDS", 0)
    helper(ops)
    ops.runner.sessions["s1"] = SessionStatus.WORKING
    ops.runner.stubborn = True
    if how == "refused":
        ops.runner.interrupt = lambda rid: (_ for _ in ()).throw(RunnerError("no"))
    ops.stop(started)
    assert ops.runner.sessions == {"s1": SessionStatus.STOPPED, "a1": SessionStatus.STOPPED}


def test_an_interrupt_gets_time_to_take(ops, started, monkeypatch):
    waits = []
    monkeypatch.setattr("cabana.ops.time.sleep", waits.append)
    ops.runner.stubborn = True
    ops.stop(started)
    assert len(waits) == 10 and ops.runner.sessions["s1"] is SessionStatus.STOPPED


def test_an_agent_that_is_not_loaded_still_loses_its_helpers(ops, started):
    helper(ops)
    ops.runner.sessions["s1"] = SessionStatus.STOPPED
    ops.stop(started)
    assert ops.runner.sessions["a1"] is SessionStatus.STOPPED


@pytest.mark.parametrize("how", ["stop", "stubborn", "close"])
def test_a_subagent_you_stopped_shows_as_cancelled(ops, started, sup, monkeypatch, how):
    monkeypatch.setattr("cabana.ops.INTERRUPT_SECONDS", 0)
    ops.store.set("task", started, workflow="complex")
    old = Subagent("a0", "s1", "Builder: old", "m", "ended", "t0")  # it had finished
    running = Subagent("a1", "s1", "Builder: x", "m", "working", "t1")
    ops.runner.helpers = [old, running]
    ops.runner.sessions |= {"s1": SessionStatus.WORKING, "a1": SessionStatus.WORKING}
    ops.store.subagent_done("a0", "t")
    ops.runner.stubborn = how == "stubborn"
    ops.close(started, force=True) if how == "close" else ops.stop(started)
    for said in ("done", "stopped", "ended"):  # depends on the agent
        ops.runner.helpers = [old, replace(running, state=said)]
        sup.tick()
        steps = view(ops, sup, started)["detail"]["steps"]
        shown = [s["state"] for s in steps if s["agent"]]
        assert shown == ["done", "cancelled"]
        assert [s["state"] for s in steps if s["name"] == "Build"][-1] == "now"  # not done


def test_a_lost_or_closed_chat_is_left_alone(ops, started):
    helper(ops)
    ops.runner.lost = {"s1"}
    ops.stop(started)
    assert ops.runner.sessions["a1"] is SessionStatus.WORKING
    ops.runner.lost = set()
    ops.store.db.execute("UPDATE session SET closed_at = 'x'")
    ops.cut_off(started)
    assert not ops.runner.interrupted


def refusal(code):
    e = RunnerError(code)
    e.code = code
    return e


@pytest.mark.parametrize(
    ("harness", "code", "loaded", "exits"),
    [
        ("cursor", None, True, False),
        ("claude-code", None, True, True),
        ("claude-code", "CHAT_NO_ACTIVE_TURN", True, True),  # a command may still run
        ("claude-code", "CHAT_CONTROLLER_NOT_READY", False, False),
        ("codex", None, True, True),
    ],
)
def test_interrupting_an_ao_chat(ops, monkeypatch, harness, code, loaded, exits):
    calls = []

    def ao(self, *args, timeout=60):
        calls.append(args[1:3])
        if args[1] == "interrupt" and code:
            raise refusal(code)
        if args[0] == "subagent":
            left = {"parentSessionId": "x", "state": "working"}
            done = {"id": "old", "parentSessionId": "x", "state": "done"}
            others = {"id": "other", "parentSessionId": "y", "state": "working"}
            return {"data": [{"id": "gone"} | left, {"id": "a1"} | left, done, others]}
        if args[1:] == ("exit-agent", "gone"):
            raise SessionLost("gone")
        return {"data": [{"id": "x", "harness": harness}]}

    monkeypatch.setattr(AoRunner, "_ao", ao)
    assert AoRunner(ops.cfg).interrupt("x") is loaded
    ended = [rid for what, rid in calls if what == "exit-agent"]
    assert ended == (["x", "gone", "a1"] if exits else [])


def test_an_interrupt_that_ao_refuses_raises(ops, monkeypatch):
    for error in (refusal("SOMETHING_ELSE"), SessionLost("gone")):
        monkeypatch.setattr(AoRunner, "_ao", lambda *a, e=error, **kw: (_ for _ in ()).throw(e))
        with pytest.raises(type(error)):
            AoRunner(ops.cfg).interrupt("x")


# the agent's side


def test_a_stopped_agent_cannot_report(ops, task, tree):  # noqa: F811
    started = task  # `tree` starts it
    card = ops.store.add_item(started, "reminder", "Card", "x")
    ops.stop(started)
    for command in (
        lambda: ops.ask(started, question()),
        lambda: ops.reply(card, "Yes."),
        lambda: ops.tell(started, "Yes."),
        lambda: ops.done_step(started, "Done."),
        lambda: ops.request_push(started, request()),
        lambda: ops.subagent(started, "builder", "x", "y", "s1"),
    ):
        with pytest.raises(CabanaError, match=STOPPED):
            command()
    assert [i["id"] for i in ops.store.open_items(started)] == [card]
    assert not ops.store.thread(card) and not ops.runner.briefs


def test_a_stopped_agent_cannot_record_an_answer(ops, started):
    q = ops.ask(started, question())
    ops.stop(started)
    with pytest.raises(CabanaError, match=STOPPED):
        ops.answered(q, "a")
    assert ops.store.item(q)["state"] == "open"


def test_a_push_request_does_not_outlive_a_stop(ops, task, tree, monkeypatch):  # noqa: F811
    started = task  # `tree` starts it

    def checks(*args, **kw):
        if not chat(ops, started)["stops"]:
            ops.stop(started)
            ops.note(started, "Use SQLite")
            ops.send(started)  # it is at work again, on something else

    monkeypatch.setattr("cabana.ops.run_check", checks)
    with pytest.raises(CabanaError, match=STOPPED):
        ops.request_push(started, request())
    assert not ops.store.open_items(started) and not chat(ops, started)["stopped"]
    ops.request_push(started, request())  # the new turn may ask
