"""Several questions on one card, answered together."""

import json

import pytest
from test_cabana import question
from test_undo import deliver, item, offered, payload, started, texts  # noqa: F401
from test_web import web  # noqa: F401

from cabana import cli, prompts, questions, undo
from cabana.config import CabanaError
from cabana.web.app import view, view_answered

STORE = {"title": "Which store?", "risks": ["Slow"]}
NAME = {"title": "What is it called?", "recommend": "b"}
COLOR = {"title": "Which color?", "major_risks": ["Costs money"]}


def several(*changes, **card):
    """The JSON of a card with these questions."""
    changes = changes or (STORE, NAME, COLOR)
    asked = [json.loads(question(**c)) for c in changes]
    for q in asked:
        del q["decided"], q["summary"]
    top = {"title": "How should sessions work?", "decided": ["No cache"], "summary": "Half done."}
    return json.dumps(top | {"questions": asked} | card)


ANSWER = (
    "1. Which store?\nb. Postgres: bigger\n\n"
    "2. What is it called?\nCall it Hut\n\n"
    "3. Which color?\na. SQLite: simple\n\nbut darker"
)


def test_one_card_and_one_message_with_all_answers(ops, started, sup):  # noqa: F811
    q = ops.ask(started, several())
    told = []
    sup.notify = lambda i, *_: told.append(i["title"])
    sup.tick()
    sup.tick()
    assert told == ["How should sessions work?"]
    assert [i["id"] for i in ops.store.open_items(started)] == [q]
    with pytest.raises(CabanaError, match="already has an open question"):
        ops.ask(started, several())
    ops.answer(q, "1b\n2 Call it Hut\n3a\nbut darker")
    assert item(ops, q)["answer"] == ANSWER
    deliver(ops, sup)
    [text] = texts(ops)
    assert f"Answer to Q{q} (How should sessions work?):\n{ANSWER}" in text


def test_each_question_keeps_its_own_risks(ops, task):
    q = ops.ask(task, several())
    codes = [(x["risks"], x["major"]) for x in payload(ops, q)["questions"]]
    assert codes == [(["R1"], []), ([], []), (["R2"], ["R2"])]
    card = ops.store.card_points(item(ops, q))
    assert card["risks"] is None and [p["code"] for p in card["decided"]] == ["D1"]


@pytest.mark.parametrize(
    ("card", "why"),
    [
        (several(STORE), "at least 2"),
        (several(questions=[]), "at least 2"),
        (several(questions="x"), "Invalid question"),
        (several(title="x" * 61), "title is 61"),
        (several(STORE, {"recommend": "z"}), "question 2: recommend"),
        (several(STORE, {"brief": "word " * 41}), "question 2: brief is 41 words"),
        (several(STORE, {"brief": 5}), "must be text"),
        (several(STORE, {"visual": "/nope.html"}), "visual must be"),
        (several(decided=["word " * 21]), "decided 1 is 21 words"),
        (several(summary=" "), "summary is empty"),
    ],
)
def test_a_bad_card_saves_nothing(ops, task, card, why):
    with pytest.raises(CabanaError, match=why):
        ops.ask(task, card)
    assert not ops.store.open_items() and not ops.store.points(task, "risk")


def test_many_questions_fit(ops, task):
    q = ops.ask(task, several(*[{"title": f"Question {n}?"} for n in range(12)]))
    ops.answer(q, " ".join(f"{n}a" for n in range(1, 13)))
    assert len(questions.answers(item(ops, q))) == 12


@pytest.mark.parametrize(
    ("text", "picked"),
    [
        ("1a 2b 3a", "aba"),
        ("1 a, 2 B, 3 a", "aba"),
        ("1. a\n2. b\n3. a", "aba"),
        ("3a\n1b\n2a", "baa"),
    ],
)
def test_answers_by_number(ops, task, text, picked):
    given = questions.parse(item(ops, ops.ask(task, several())), text)
    assert given == [{"option": key, "text": ""} for key in picked]


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("a", "several questions"),
        ("1a 2b", "Missing: 3"),
        ("1a 2b 3d", "no option d"),
        ("1a 2b 3a 4a", "no question 4"),
        ("1a 1b 2a 3a", "two answers"),
        ("1a\n2\n3a", "Missing: 2"),
    ],
)
def test_nothing_is_saved_until_all_are_answered(ops, started, text, why):  # noqa: F811
    q = ops.ask(started, several())
    for answer in (ops.answer, ops.answered):
        with pytest.raises(CabanaError, match=why):
            answer(q, text)
    assert item(ops, q)["state"] == "open" and not ops.store.pending(started)


def test_answered_in_the_chat(ops, started):  # noqa: F811
    q = ops.ask(started, several())
    args = ["answered", f"Q{q}", "1b", "2 Call it Hut", "3a\nbut darker"]
    cli.agent(ops.store, ops, cli.parser().parse_args(args))
    assert item(ops, q)["answer"] == ANSWER and not ops.store.pending(started)


def test_a_single_question_takes_one_answer(ops, started):  # noqa: F811
    q = ops.ask(started, question())
    with pytest.raises(CabanaError, match="in quotes"):
        cli.answer_text(ops.store, cli.parser().parse_args(["answer", f"Q{q}", "use", "files"]))
    with pytest.raises(CabanaError, match="only one question"):
        ops.answer(q, "", [{"option": "a"}])
    with pytest.raises(CabanaError, match="no question 1"):
        ops.followup(q, "Why?", 1)


def test_the_page_answers_all_at_once(ops, started, sup, web):  # noqa: F811
    q = ops.ask(started, several())
    [card] = view(ops, sup)["items"]
    assert [x["title"] for x in card["questions"]] == [x["title"] for x in (STORE, NAME, COLOR)]
    assert card["options"] == [] and card["questions"][1]["options"][1]["recommended"]
    assert card["questions"][2]["risks"][0]["major"]
    given = [{"option": "b"}, {"text": "Call it Hut"}, {"option": "a", "text": "but darker"}]
    url = f"/api/items/{q}/answer"
    for bad in (given[:2], [*given[:2], {}], [*given[:2], {"option": "z"}], []):
        assert web.post(url, json={"answers": bad}).status_code == 409
    assert web.post(url, json={"answers": given}).json()["items"] == []
    past = view_answered(ops, item(ops, q))
    assert past["answer"] == ANSWER
    assert [(x["picked"], x["typed"]) for x in past["questions"]] == [
        ("b", ""),
        (None, "Call it Hut"),
        ("a", "but darker"),
    ]


def test_a_follow_up_on_one_question(ops, started, sup, web, tmp_path):  # noqa: F811
    q = ops.ask(started, several())
    web.post(f"/api/items/{q}/followup", json={"text": "Why?", "question": 2})
    assert (
        web.post(f"/api/items/{q}/followup", json={"text": "x", "question": 4}).status_code == 409
    )
    [card] = view(ops, sup)["items"]
    assert [x["waiting"] for x in card["questions"]] == [None, "sending", None]
    deliver(ops, sup)
    [text] = texts(ops)
    assert f"Follow-up on Q{q}.2 (What is it called?):\nWhy?" in text
    assert f"`cabana reply Q{q}.2`" in text
    picture = tmp_path / "a.svg"
    picture.write_text("<svg/>")
    ops.reply(q, "Because.", str(picture))  # without the number
    ops.reply(q, "Three too.", question=3)
    ops.reply(q, "All of them.")
    [card] = view(ops, sup)["items"]
    shown = [
        ["".join(m.values()) if "html" in m else m["text"] for m in x["thread"]]
        for x in card["questions"]
    ]
    assert [len(x) for x in shown] == [1, 3, 2]
    assert card["questions"][1]["visual"] and not card["visual"]
    assert item(ops, q)["state"] == "open"


def test_follow_up_from_the_command_line(ops, started, monkeypatch):  # noqa: F811
    q = ops.ask(started, several())
    monkeypatch.setattr("sys.stdin.read", lambda: "Because.", raising=False)
    ops.followup(q, "Why?", 1)
    cli.agent(ops.store, ops, cli.parser().parse_args(["reply", f"Q{q}.3"]))
    assert [m["question"] for m in ops.store.thread(q)] == [1, 3]


def test_undo_opens_the_whole_card_again(ops, started, sup):  # noqa: F811
    q = ops.ask(started, several())
    ops.answer(q, "1a 2b 3a")
    deliver(ops, sup)
    undo.undo(ops, q)
    assert item(ops, q)["state"] == "open" and "answers" not in payload(ops, q)
    ops.answer(q, "1b 2b 3a")
    sup.tick()
    assert "The user changed the answer" in texts(ops)[-1]


def test_change_one_of_the_answers_later(ops, started, sup, web):  # noqa: F811
    q = ops.ask(started, several())
    ops.answer(q, "1a\n2 Call it Hut\n3a\nbut darker")
    deliver(ops, sup)
    ops.ask(started, question())
    assert offered(ops, q) == "change"
    for bad in ({"option": "b"}, {"options": ["b"]}, {"options": ["z", None, None]}):
        assert web.post(f"/api/items/{q}/change", json=bad).status_code == 409
    with pytest.raises(CabanaError, match="already your answers"):
        undo.change(ops, q, options=["a", None, None])
    assert web.post(f"/api/items/{q}/change", json={"options": ["b", None, "a"]}).status_code == 200
    new = undo.changed_in(ops.store, item(ops, q))
    assert item(ops, new)["answer"] == ANSWER  # the others stay as they were
    assert ANSWER in prompts.context(ops.store, started)
    assert offered(ops, new) == "change"


def test_context_and_the_verifier_know_every_question(ops, task):
    q = ops.ask(task, several())
    assert "2. What is it called?\nPick one." in prompts.context(ops.store, task)
    ops.answer(q, "1a 2b 3a")
    asked = prompts.asked(ops.store, task)
    assert "1. Which store?\nPick one." in asked and "a. SQLite: simple" in asked


def test_it_shows_in_the_terminal(ops, task, capsys):
    q = ops.ask(task, several())
    ops.followup(q, "Why?", 2)
    cli.list_tasks(ops.store, False)
    out = capsys.readouterr().out
    for text in ("2. What is it called?", "b. Postgres (recommended)", "R1 Slow", "1a 2b"):
        assert text in out
    assert "you (question 2): Why?" in out


def test_pictures_of_each_question(ops, task, tmp_path, sup, web):  # noqa: F811
    for name in ("a", "b"):
        (tmp_path / f"{name}.html").write_text(f"<p>{name}</p>")
    drawn = [{"key": k, "label": k, "visual": str(tmp_path / f"{k}.html")} for k in ("a", "b")]
    wide = str(tmp_path / "a.html")
    q = ops.ask(task, several({"options": drawn}, {"visual": wide, "options": drawn}))
    first, second = payload(ops, q)["questions"]
    names = [first["options"][0]["visual"], second["options"][0]["visual"], second["visual"]]
    folder = ops.cfg.home / "files" / f"T{task}"
    assert len(set(names)) == 3 and all((folder / n).is_file() for n in names)
    [card] = view(ops, sup)["items"]
    for x in card["questions"]:
        for url in (x["visual"], *(o["visual"] for o in x["options"])):
            assert url is None or web.get(url).status_code == 200
    ops.show(q)
    assert ops.runner.shown[-1][1].count("<iframe") == 5
