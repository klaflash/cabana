"""Take back an answer: Undo until the agent's next card, Change decision after that."""

import json

import pytest
from test_cabana import question
from test_push import PR, host, remote, request, tree  # noqa: F401
from test_web import web  # noqa: F401

from cabana import prompts, undo
from cabana.config import CabanaError
from cabana.runner.base import RunnerError, SessionStatus
from cabana.store import now
from cabana.web.app import view
from cabana.web.steps import where
from cabana.workflows import Step

FIRST, SECOND = "a. SQLite: simple", "b. Postgres: bigger"


@pytest.fixture
def started(ops, task):
    ops.start(task)
    return task


def chat(ops, task):
    return ops.store.session(task)


def item(ops, item_id):
    return ops.store.item(item_id)


def payload(ops, item_id):
    return json.loads(item(ops, item_id)["payload"] or "{}")


def texts(ops):
    return [text for _, text in ops.runner.sent]


def deliver(ops, sup):
    """What waits goes to an idle agent, which then works on it."""
    ops.runner.sessions["s1"] = SessionStatus.IDLE
    sup.tick()
    ops.runner.sessions["s1"] = SessionStatus.WORKING


def answered(ops, sup, task, option="a", **card):
    """A question that the agent asked, that you answered, and that has reached it."""
    q = ops.ask(task, question(**card))
    ops.answer(q, option)
    deliver(ops, sup)
    return q


def offered(ops, item_id):
    return undo.offers(ops.store, item(ops, item_id))


# Undo


def test_an_answer_that_has_not_left_is_just_taken_back(ops, started, sup):
    q = ops.ask(started, question())
    ops.answer(q, "a")
    undo.undo(ops, q)
    i = item(ops, q)
    assert (i["state"], i["answer"], i["answered_at"]) == ("open", None, None)
    assert "was" not in payload(ops, q) and not ops.store.pending(started)
    assert not ops.runner.interrupted and not chat(ops, started)["stopped"]
    assert [x["id"] for x in view(ops, sup)["items"]] == [q]
    sup.tick()
    assert not ops.runner.sent
    ops.answer(q, "b")
    deliver(ops, sup)
    assert texts(ops)[0].startswith("Answer to Q1")


@pytest.mark.parametrize("how", ["delivered", "on its way", "failed", "in the chat"])
def test_an_agent_that_has_the_answer_is_stopped(ops, started, sup, how):
    q = ops.ask(started, question())
    if how == "in the chat":
        ops.answered(q, "a")
    else:
        ops.answer(q, "a")
    if how == "delivered":
        deliver(ops, sup)
    elif how == "on its way":
        [m] = ops.store.pending(started)
        ops.store.set("message", m["id"], tried_at="2000-01-01T00:00:00+00:00")
    elif how == "failed":
        ops.runner.send = lambda *a: (_ for _ in ()).throw(RunnerError("network"))
        sup.tick()
        del ops.runner.send
    ops.runner.sessions["s1"] = SessionStatus.WORKING
    ops.store.add_message(started, "note", "Older note")
    undo.undo(ops, q)
    s = chat(ops, started)
    assert (s["stopped"], s["turn_open"]) == (1, 0) and s["held_at"]
    assert ops.runner.interrupted == ["s1"] and payload(ops, q)["was"] == FIRST
    assert [m["body"] for m in ops.store.pending(started)] == ["Older note"]
    sent = len(ops.runner.sent)
    sup.tick()
    assert len(ops.runner.sent) == sent  # nothing until you answer again
    ops.answer(q, "b")
    deliver(ops, sup)
    text = texts(ops)[-1]
    assert f"The user changed the answer to Q{q} (Which store?). Before, it was:\n{FIRST}" in text
    assert f"It is now:\n{SECOND}" in text and "ignore this" not in text
    assert text.index("changed the answer") < text.index("Older note")


def test_the_same_answer_again_says_so(ops, started, sup):
    q = answered(ops, sup, started)
    undo.undo(ops, q)
    ops.answer(q, "a")
    deliver(ops, sup)
    assert f"reopened Q{q} (Which store?) and chose the same again:\n{FIRST}" in texts(ops)[-1]


def test_undo_twice_keeps_what_the_agent_acted_on(ops, started, sup):
    q = answered(ops, sup, started)
    undo.undo(ops, q)
    ops.answer(q, "b")
    undo.undo(ops, q)  # before it left
    assert payload(ops, q)["was"] == FIRST and chat(ops, started)["held_at"]
    assert not ops.store.pending(started)
    sent = len(ops.runner.sent)
    sup.tick()
    assert len(ops.runner.sent) == sent
    ops.answer(q, "b")
    deliver(ops, sup)
    assert f"Before, it was:\n{FIRST}" in texts(ops)[-1]


def test_an_answer_in_the_chat_counts_after_an_undo(ops, started, sup):
    q = ops.ask(started, question())
    ops.answer(q, "a")
    undo.undo(ops, q)  # it never left
    ops.answered(q, "b")  # you then told the agent yourself
    undo.undo(ops, q)
    assert ops.runner.interrupted == ["s1"] and payload(ops, q)["was"] == SECOND


def test_follow_ups_written_since_your_stop_still_go_out(ops, started, sup):
    q = answered(ops, sup, started)
    ops.stop(started)
    held = chat(ops, started)["held_at"]
    ops.store.add_message(started, "followup", "And now?", q)
    undo.undo(ops, q)
    assert chat(ops, started)["held_at"] == held
    assert [m["body"] for m in ops.store.due(started)] == ["And now?"]


@pytest.mark.parametrize("state", ["open", "answered", "withdrawn"])
def test_no_undo_after_the_next_card(ops, started, sup, state):
    q = answered(ops, sup, started)
    later = ops.ask(started, question())
    if state == "answered":
        ops.answer(later, "a")
    elif state == "withdrawn":
        ops.store.set("item", later, state="withdrawn")
    with pytest.raises(CabanaError, match="has moved on. Use Change decision"):
        undo.undo(ops, q)
    assert item(ops, q)["state"] == "answered" and offered(ops, q) == "change"


def test_a_reply_is_a_next_card(ops, started, sup):
    q = ops.done_step(started, "Done.")
    ops.answer(q, "Add tests.")
    deliver(ops, sup)
    ops.tell(started, "They are there.")
    assert offered(ops, q) is None
    with pytest.raises(CabanaError, match="has moved on. Send it a message"):
        undo.undo(ops, q)


def test_cabana_s_own_cards_do_not_count(ops, started, sup):
    q = answered(ops, sup, started)
    stopped = ops.store.add_item(started, "stopped", "Stopped early", "x")
    reminder = ops.store.add_item(started, "reminder", "Reminder", "x")
    undo.undo(ops, q)
    assert item(ops, stopped)["state"] == "withdrawn"
    assert [i["id"] for i in ops.store.open_items(started)] == [q, reminder]


def test_only_an_answer_on_a_task_that_is_not_done(ops, started, sup):
    q = ops.ask(started, question())
    with pytest.raises(CabanaError, match="is open, not answered"):
        undo.undo(ops, q)
    ops.answer(q, "a")
    ops.done(started)
    assert offered(ops, q) is None
    with pytest.raises(CabanaError, match="is done"):
        undo.undo(ops, q)


def test_a_failed_stop_leaves_the_card_open(ops, started, sup):
    q = answered(ops, sup, started)
    ops.runner.down = True
    with pytest.raises(CabanaError, match="is open again, .* the runner is down. Press Stop"):
        undo.undo(ops, q)
    assert item(ops, q)["state"] == "open" and chat(ops, started)["stopped"]


def test_finished_work_you_sent_back_can_be_reopened(ops, started, sup):
    q = ops.done_step(started, "Done.")
    ops.answer(q, "Add tests.")
    deliver(ops, sup)
    undo.undo(ops, q)
    assert [(i["kind"], i["state"]) for i in ops.store.open_items(started)] == [
        ("finished", "open")
    ]


@pytest.mark.parametrize("automatic", [False, True])
def test_a_push_you_sent_back_can_be_reopened(ops, task, tree, sup, automatic):  # noqa: F811
    ops.store.set("task", task, automerge=int(automatic))
    q = ops.request_push(task, request())
    assert payload(ops, q).get("automatic", False) is automatic
    ops.answer(q, "Rename the file.")
    deliver(ops, sup)
    undo.undo(ops, q)
    assert item(ops, q)["state"] == "open" and "automatic" not in payload(ops, q)
    ops.approve_routine()
    assert item(ops, q)["state"] == "open" and not ops.store.task(task)["pr_url"]
    ops.answer(q, "Rename the folder.")
    deliver(ops, sup)
    text = texts(ops)[-1]
    assert (
        f"was not pushed. The user changed the answer to Q{q}. Before, it was:\nRename the file."
        in text
    )
    assert "The user wants changes first:\nRename the folder." in text


# Change decision


def test_an_older_decision_gets_a_new_card(ops, started, sup):
    q1 = answered(ops, sup, started, decided=["Kept the form"])
    ops.decided(started, "Made between the cards")
    q2 = answered(ops, sup, started, option="b")
    before = [dict(item(ops, q)) for q in (q1, q2)]
    points = {q: ops.store.card_points(item(ops, q)) for q in (q1, q2)}
    ops.decided(started, "Before the change")
    new = undo.change(ops, q1, "b")
    assert [dict(item(ops, q)) for q in (q1, q2)] == before
    made = item(ops, new)
    assert (made["state"], made["answer"], made["model"]) == (
        "answered",
        SECOND,
        before[0]["model"],
    )
    assert payload(ops, new) == {"reverses": q1, "undo": "Easy to undo."}
    assert made["title"] == before[0]["title"] and made["options"] == before[0]["options"]
    assert undo.changed_in(ops.store, item(ops, q1)) == new and offered(ops, q1) is None
    assert offered(ops, new) == "change"  # never Undo
    assert offered(ops, q2) == "undo"  # the new card is not the agent going on
    assert ops.store.card_points(made) == {"risks": None, "decided": None}
    assert {q: ops.store.card_points(item(ops, q)) for q in (q1, q2)} == points
    # The next card still lists what was decided before it.
    ops.decided(started, "After the change")
    q3 = ops.store.add_item(started, "decision", "x", "x", payload=json.dumps({"risks": []}))
    listed = ops.store.card_points(item(ops, q3))["decided"]
    assert [p["text"] for p in listed] == ["Before the change", "After the change"]
    assert f"- Q{q1} " not in prompts.context(ops.store, started)
    assert f"- Q{new} Which store?: {SECOND}" in prompts.context(ops.store, started)


def test_a_chain_of_changes(ops, started, sup):
    q1 = answered(ops, sup, started)
    answered(ops, sup, started)
    second = undo.change(ops, q1, "b")
    third = undo.change(ops, second, "a")
    assert undo.changed_in(ops.store, item(ops, second)) == third
    assert [offered(ops, q) for q in (q1, second, third)] == [None, None, "change"]
    with pytest.raises(CabanaError, match=f"Q{second} already changed Q{q1}"):
        undo.change(ops, q1, "b")


def test_only_another_of_the_card_s_options(ops, started, sup):
    q = ops.ask(started, question())
    ops.answer(q, "a. SQLite: simple\n\nWith a backup.")
    deliver(ops, sup)
    with pytest.raises(CabanaError, match="Use Undo"):
        undo.change(ops, q, "b")
    answered(ops, sup, started)
    with pytest.raises(CabanaError, match="already your answer"):
        undo.change(ops, q, "a")
    for own in ("c", "Use files"):
        with pytest.raises(CabanaError, match="no option"):
            undo.change(ops, q, own)
    assert len(ops.store.answered(started)) == 2 and not ops.runner.interrupted


def test_a_project_card_cannot_be_changed(ops, started, sup):
    add = ops.store.add_item(
        started,
        "decision",
        "Add api to cabana?",
        "x",
        options=prompts.PROJECT_OPTIONS,
        payload=json.dumps({"project": {}}),
        state="answered",
        answer="a. Add project",
        answered_at="2000-01-01T00:00:00+00:00",
    )
    answered(ops, sup, started)
    assert offered(ops, add) is None
    with pytest.raises(CabanaError, match="cannot be changed"):
        undo.change(ops, add, "b")


def test_a_working_agent_is_stopped_and_told_at_once(ops, started, sup):
    q = answered(ops, sup, started)
    answered(ops, sup, started)
    new = undo.change(ops, q, "b")
    s = chat(ops, started)
    assert ops.runner.interrupted == ["s1"] and (s["turn_open"], s["held_at"]) == (0, None)
    sup.tick()
    text = texts(ops)[-1]
    assert text.startswith(prompts.AFTER_STOP)
    assert f"Q{q} (Which store?), which is now decided by Q{new}. Before, it was:\n{FIRST}" in text
    assert f"It is now:\n{SECOND}" in text and "withdrawn" not in text and "still open" not in text


def test_the_new_choice_does_not_leave_before_the_agent_is_cut_off(ops, started, sup):
    q = answered(ops, sup, started)
    answered(ops, sup, started)
    sent, interrupt = len(ops.runner.sent), ops.runner.interrupt

    def meanwhile(rid):
        loaded = interrupt(rid)
        ops.send(started)  # as the supervisor would, on seeing the agent idle
        assert len(ops.runner.sent) == sent
        return loaded

    ops.runner.interrupt = meanwhile
    undo.change(ops, q, "b")
    sup.tick()
    assert len(ops.runner.sent) == sent + 1


def test_a_change_stands_if_the_agent_cannot_be_stopped(ops, started, sup):
    q = answered(ops, sup, started)
    answered(ops, sup, started)
    ops.runner.down = True
    with pytest.raises(CabanaError, match="is recorded, .* when its turn ends"):
        undo.change(ops, q, "b")
    assert undo.changed_in(ops.store, item(ops, q))
    assert [m["kind"] for m in ops.store.pending(started)] == ["answer"]


def test_an_open_question_stays(ops, started, sup):
    q = answered(ops, sup, started)
    later = ops.ask(started, question())
    reply = ops.store.add_item(
        started, "reminder", "Reply", "x", payload=json.dumps({"reply": True})
    )
    stopped = ops.store.add_item(started, "stopped", "Stopped early", "x")
    ops.store.set("task", started, state="waiting", waiting_on="vendor")
    undo.change(ops, q, "b")
    assert [i["id"] for i in ops.store.open_items(started)] == [later]
    assert [item(ops, i)["state"] for i in (reply, stopped)] == ["withdrawn", "withdrawn"]
    assert ops.store.task(started)["state"] == "active"
    assert not ops.runner.interrupted  # it had ended its turn
    deliver(ops, sup)
    text = texts(ops)[-1]
    assert (
        f"Q{later} is still open. If this changes it, say how with `cabana reply Q{later}`" in text
    )
    assert prompts.AFTER_STOP not in text


def test_a_push_that_waits_for_you_is_withdrawn(ops, task, tree, sup):  # noqa: F811
    q = answered(ops, sup, task)
    push = ops.request_push(task, request())
    undo.change(ops, q, "b")
    assert item(ops, push)["state"] == "withdrawn"
    deliver(ops, sup)
    assert f"Q{push} was withdrawn. Request again" in texts(ops)[-1]


def test_an_approved_pull_request_is_left_to_you(ops, task, tree, host, sup):  # noqa: F811
    q = answered(ops, sup, task)
    push = ops.request_push(task, request())
    ops.approve(push)
    assert ops.runner.sessions["s1"] is SessionStatus.STOPPED
    assert payload(ops, push)["auto"] is True
    undo.change(ops, q, "b")
    assert payload(ops, push)["auto"] is False
    assert ops.store.pr_open(task) and ops.watched(ops.store.task(task))
    sup.tick()  # wakes the closed chat
    assert ops.runner.sessions["s1"] is SessionStatus.IDLE
    assert f"The pull request {PR} is open and its automatic merge is off" in texts(ops)[-1]


def test_a_changed_decision_is_not_the_answer_a_step_waits_for(ops, started, sup):
    q = answered(ops, sup, started)
    answered(ops, sup, started)
    steps = (Step("Design", "designer", ask=True), Step("Build", "builder"))
    started_at = now()  # after both answers
    agent = {"role": "Designer", "state": "done", "done_at": None, "started_at": started_at}
    undo.change(ops, q, "b")
    assert where(ops.store, ops.store.task(started), steps, [agent]) == 0


# the page


def test_the_page_can_undo_and_change(ops, started, sup, web):  # noqa: F811
    q = answered(ops, sup, started)

    def shown():
        return {
            d["card"]["id"]: [
                d["card"][k] for k in ("can_undo", "can_change", "changed_in", "changes")
            ]
            for d in view(ops, sup, task_id=started)["detail"]["decisions"]
            if d["card"]
        }

    assert shown() == {q: [True, False, None, None]}
    state = web.post(f"/api/items/{q}/undo", params={"task": started}).json()
    assert [i["id"] for i in state["items"]] == [q] and state["detail"]["decisions"] == []
    assert web.post(f"/api/items/{q}/undo").status_code == 409
    ops.answer(q, "a")
    deliver(ops, sup)
    answered(ops, sup, started)
    assert shown()[q] == [False, True, None, None]
    assert web.post(f"/api/items/{q}/change", json={"option": "a"}).status_code == 409
    r = web.post(f"/api/items/{q}/change", json={"option": "b"}, params={"task": started})
    new = r.json()["detail"]["decisions"][0]["card"]
    assert (new["changes"], new["picked"], new["risks"]) == (q, "b", None)
    assert shown()[q] == [False, False, new["id"], None]
    assert shown()[new["id"]] == [False, True, None, q]


def test_change_says_that_a_reopened_answer_does_not_count(ops, started, sup):
    first = answered(ops, sup, started)
    second = answered(ops, sup, started, "b", title="Which cache?")
    undo.undo(ops, second)
    undo.change(ops, first, "b")
    deliver(ops, sup)
    said = texts(ops)[-1]
    assert f"reopened Q{second}" in said and "no longer counts" in said
    assert f"until Q{second} is answered" in said and f"Q{second} is still open" not in said


def test_a_running_revert_offers_no_change(ops, started, sup):
    q = answered(ops, sup, started)
    answered(ops, sup, started, title="Which cache?")
    assert offered(ops, q) == "change"
    ops.store.event(started, "revert", "{}")
    assert offered(ops, q) is None
