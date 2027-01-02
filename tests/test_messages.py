"""Your messages that wait: taking one back, sending one at once, and what the page says of them."""

import threading

import pytest
from fastapi.testclient import TestClient
from test_cabana import question
from test_stop import chat, other, queue, texts

from cabana import prompts
from cabana.config import CabanaError
from cabana.runner.base import RunnerError, SessionStatus
from cabana.web.app import create_app, view

HOST = "http://127.0.0.1:4317"


@pytest.fixture
def started(ops, task):
    ops.start(task)
    return task


def waiting(ops):
    return [m["body"] for m in ops.store.pending()]


def fail(ops):
    ops.runner.send = lambda *a: (_ for _ in ()).throw(RunnerError("network"))


def page(ops, sup, task):
    return view(ops, sup, task)


def line(ops, sup, task):
    [t] = page(ops, sup, task)["tasks"]
    return t["line"]


def states(ops, sup, task):
    return [(m["text"], m["state"]) for m in page(ops, sup, task)["detail"]["unsent"]]


# unsend


def test_a_message_can_be_taken_back_before_it_goes_out(ops, started, sup):
    queue(ops, started, "First", "Second")
    [first, _] = ops.store.pending(started)
    ops.unsend(first["id"])
    assert waiting(ops) == ["Second"] and states(ops, sup, started) == [("Second", "queued")]
    with pytest.raises(CabanaError, match="Already sent"):
        ops.unsend(first["id"])
    ops.runner.sessions["s1"] = SessionStatus.IDLE
    sup.tick()
    assert "First" not in texts(ops)[0]
    with pytest.raises(CabanaError, match="Already sent"):
        ops.unsend(first["id"] + 1)


def test_only_what_you_wrote_can_be_taken_back(ops, started):
    q = ops.ask(started, question())
    ops.answer(q, "a")
    [answer] = ops.store.pending(started)
    for call in (ops.unsend, ops.send_now):
        with pytest.raises(CabanaError, match="No such message"):
            call(answer["id"])


def test_a_tried_message_stays_unless_it_is_held(ops, started, sup):
    fail(ops)
    ops.note(started, "Go")
    sup.tick()
    [m] = ops.store.pending(started)
    with pytest.raises(CabanaError, match="may already have reached"):
        ops.unsend(m["id"])
    ops.stop(started)
    ops.unsend(m["id"])
    assert not ops.store.pending(started)


def test_a_follow_up_since_the_stop_is_not_held(ops, started, sup):
    q = ops.ask(started, question())
    ops.stop(started)
    fail(ops)
    ops.followup(q, "Why?")
    sup.tick()
    [m] = ops.store.pending(started)
    with pytest.raises(CabanaError, match="may already have reached"):
        ops.unsend(m["id"])


def test_taking_back_a_held_message_waits_for_its_delivery(ops, started):
    ops.note(started, "Go")
    [m] = ops.store.pending(started)
    reached, go = threading.Event(), threading.Event()
    send = ops.runner.send

    def slow(rid, text):
        reached.set()
        assert go.wait(10)
        send(rid, text)

    ops.runner.send = slow
    delivery = threading.Thread(target=lambda: other(ops).send(started))
    delivery.start()
    assert reached.wait(10)
    with ops.store.tx():
        ops.store.halt(started)  # you press Stop while it is on its way
    timer = threading.Timer(0.2, go.set)
    timer.start()
    with pytest.raises(CabanaError, match="Already sent"):
        ops.unsend(m["id"])
    delivery.join(10)


# send immediately


def test_send_now_takes_the_older_ones_along(ops, started):
    queue(ops, started, "First", "Second", "Third")
    [_, second, _] = ops.store.pending(started)
    ops.send_now(second["id"])
    assert ops.runner.interrupted == ["s1"]
    [text] = texts(ops)
    assert text.startswith(prompts.AFTER_STOP)
    assert text.index("First") < text.index("Second") and "Third" not in text
    assert waiting(ops) == ["Third"]
    s = chat(ops, started)
    assert (s["turn_open"], s["stopped"], s["held_at"]) == (1, 0, None)


def test_send_now_releases_what_is_held(ops, started):
    queue(ops, started, "First", "Second")
    ops.stop(started)
    [_, second] = ops.store.pending(started)
    ops.send_now(second["id"])
    assert "First" in texts(ops)[0] and "Second" in texts(ops)[0]
    assert not ops.store.pending(started) and chat(ops, started)["held_at"] is None


@pytest.mark.parametrize("held", [False, True])
def test_send_now_on_a_follow_up_sends_only_that(ops, started, held):
    queue(ops, started, "A note")
    q = ops.ask(started, question())
    if held:
        ops.stop(started)
    ops.followup(q, "Why this one?")
    was = chat(ops, started)["held_at"]
    ops.send_now(ops.store.pending(started)[-1]["id"])
    [text] = texts(ops)
    assert "Why this one?" in text and "A note" not in text
    assert (prompts.AFTER_STOP in text) is not held
    assert waiting(ops) == ["A note"] and chat(ops, started)["held_at"] == was


def test_send_now_does_not_pass_an_open_card(ops, started):
    queue(ops, started, "A note")
    ops.ask(started, question())
    [m] = ops.store.pending(started)
    with pytest.raises(CabanaError, match="Q1 is waiting for you. Write it there."):
        ops.send_now(m["id"])
    assert not ops.runner.interrupted and not chat(ops, started)["stops"]


def test_send_now_after_it_went_out_leaves_the_agent_alone(ops, started):
    ops.note(started, "Go")
    [m] = ops.store.pending(started)
    ops.send(started)
    ops.send_now(m["id"])
    ops.note(started, "Not this")
    [n] = ops.store.pending(started)
    ops.unsend(n["id"])
    ops.send_now(n["id"])
    assert not ops.runner.interrupted and len(ops.runner.sent) == 1
    assert chat(ops, started)["turn_open"]


# resume


def test_resuming_a_stopped_agent_says_what_it_lost(ops, started):
    ops.stop(started)
    ops.resume(started)
    [text] = texts(ops)
    assert text.startswith(prompts.AFTER_STOP) and prompts.resume(started) in text
    ops.resume(started)
    assert prompts.AFTER_STOP not in texts(ops)[1]


# what the page shows


def test_the_states_of_a_message(ops, started, sup):
    queue(ops, started, "Go")
    assert states(ops, sup, started) == [("Go", "queued")]
    ops.store.db.execute("UPDATE message SET tried_at = 'x'")
    assert states(ops, sup, started) == [("Go", "sending")]
    ops.store.db.execute("UPDATE message SET error = 'no runner'")
    assert states(ops, sup, started) == [("Go", "failed")]
    assert line(ops, sup, started) == "Not delivered, retrying"
    assert page(ops, sup, started)["undelivered"][0]["error"] == "no runner"
    ops.stop(started)
    assert states(ops, sup, started) == [("Go", "held")]
    assert line(ops, sup, started) == "Stopped" and not page(ops, sup, started)["undelivered"]


def test_a_follow_up_carries_its_state_until_it_arrives(ops, started, sup):
    q = ops.ask(started, question())
    ops.followup(q, "Why?")
    [m] = page(ops, sup, started)["items"][0]["thread"]
    assert (m["id"], m["state"]) == (ops.store.pending(started)[0]["id"], "queued")
    sup.tick()
    ops.reply(q, "Because.")
    [you, agent] = page(ops, sup, started)["items"][0]["thread"]
    assert you["state"] is None and agent["by"] == "agent"


def test_busy_is_whether_there_is_something_to_stop(ops, started, sup):
    def busy():
        return page(ops, sup, started)["detail"]["busy"]

    assert busy()  # its first turn is open
    ops.stop(started)
    assert not busy() and line(ops, sup, started) == "Stopped"
    ops.store.db.execute("UPDATE session SET status = 'working'")  # you wrote in the chat
    assert busy()
    ops.store.db.execute("UPDATE session SET closed_at = 'x'")
    assert not busy() and line(ops, sup, started) == "Stopped"


# the page's actions


def test_the_endpoints(ops, started, sup):
    web = TestClient(create_app(sup), base_url=HOST, headers={"Origin": HOST})
    url = f"/api/tasks/{started}/message?task={started}"
    ops.runner.sessions["s1"] = SessionStatus.WORKING

    out = web.post(url, json={"text": "First"}).json()
    [first] = out["detail"]["unsent"]
    assert first["state"] == "queued" and out["detail"]["busy"] and not ops.runner.interrupted

    out = web.post(f"/api/messages/{first['id']}/unsend?task={started}").json()
    assert not out["detail"]["unsent"]
    refused = web.post(f"/api/messages/{first['id']}/unsend")
    assert refused.status_code == 409 and refused.json()["detail"] == "Already sent."

    out = web.post(url, json={"text": "Second"}).json()
    [second] = out["detail"]["unsent"]
    assert web.post(f"/api/messages/{second['id']}/now").status_code == 200
    assert "Second" in texts(ops)[0] and ops.runner.interrupted == ["s1"]

    assert web.post(f"/api/tasks/{started}/stop").status_code == 200
    assert line(ops, sup, started) == "Stopped"

    web.post(url, json={"text": "Third", "now": True})
    assert "Third" in texts(ops)[1] and not ops.store.pending(started)


def test_a_message_that_cannot_go_at_once_is_still_saved(ops, started, sup):
    web = TestClient(create_app(sup), base_url=HOST, headers={"Origin": HOST})
    fail(ops)
    url = f"/api/tasks/{started}/message?task={started}"
    r = web.post(url, json={"text": "Go", "now": True})
    assert r.status_code == 200
    assert [(m["text"], m["state"]) for m in r.json()["detail"]["unsent"]] == [("Go", "failed")]


def test_send_now_to_an_idle_agent_does_not_say_it_was_stopped(ops, started):
    ops.store.end_turn(started)
    ops.store.set("session", ops.store.session(started)["id"], status=SessionStatus.IDLE)
    ops.note(started, "Go")
    [m] = ops.store.pending(started)
    ops.send_now(m["id"])
    assert ops.runner.interrupted == []
    assert "Go" in texts(ops)[-1] and "stopped" not in texts(ops)[-1]


def test_a_queued_message_leaves_the_task_at_work(ops, started, sup):
    ops.note(started, "Go")
    assert line(ops, sup, started) == "Working"
    ops.store.end_turn(started)
    ops.store.set("session", ops.store.session(started)["id"], status=SessionStatus.IDLE)
    assert line(ops, sup, started) == "Sending"


def test_the_next_message_does_not_join_a_turn_that_just_began(ops, started, sup):
    queue(ops, started, "First", "Second")
    [first, _] = ops.store.pending(started)
    status = ops.runner.status

    def meanwhile():
        ops.runner.sessions["s1"] = SessionStatus.IDLE
        seen = status()
        ops.runner.status = status
        ops.send_now(first["id"])  # you press it after the agent was seen idle
        return seen

    ops.runner.status = meanwhile
    sup.tick()
    assert waiting(ops) == ["Second"] and len(ops.runner.sent) == 1
