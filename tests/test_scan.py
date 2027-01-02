"""The light scan of saved tasks, and "Answer questions"."""

import json
from dataclasses import replace
from datetime import timedelta

import pytest
from conftest import sh

from cabana import prompts, scan
from cabana.config import CabanaError, Project
from cabana.runner.base import Offline, RunnerError, SessionStatus
from cabana.web.app import view

BODY = "Weeks, not days. Look at src/streak.py."
GOOD = {
    "decided": [{"text": "It counts weeks.", "quote": "weeks,  not **days**"}],
    "open": ["What breaks a streak?"],
    "waits": ["The new cards"],
}


@pytest.fixture(autouse=True)
def at_once(monkeypatch):
    monkeypatch.setattr(scan, "SETTLED", timedelta(seconds=-1))


@pytest.fixture
def model(ops):
    """Answers each scan with `said`, after `meanwhile`."""

    class Model:
        said, meanwhile, calls = GOOD, None, []

        def ask_once(self, project, name, prompt, model, seconds, wanted):
            self.calls.append((project.harness, model, prompt))
            if self.meanwhile:
                self.meanwhile()
            if isinstance(self.said, Exception):
                raise self.said
            if not wanted():
                return None
            return self.said if isinstance(self.said, str) else f"Here:\n{json.dumps(self.said)}"

    m = Model()
    m.calls = []
    ops.runner.ask_once = m.ask_once
    return m


@pytest.fixture
def saved(ops):
    return ops.store.new_task("Show a streak", "app", BODY, name="Streak")


def found(ops, task):
    return scan.lists(ops.store, ops.store.task(task))


def shown(ops, sup, task):
    return next(t for t in view(ops, sup, task)["tasks"] if t["id"] == task)["questions"]


def test_a_saved_task_gets_its_lists(ops, sup, model, saved):
    assert shown(ops, sup, saved) is None
    scanner = scan.Scanner()
    assert scanner.round(ops)
    assert found(ops, saved) == {
        "open": [{"text": "What breaks a streak?"}],
        "decided": [
            {"text": "It counts weeks.", "quote": "weeks, not **days**", "from": "Your text"}
        ],
        "waits": [{"text": "The new cards"}],
    }
    assert shown(ops, sup, saved) == 1
    assert model.calls[0][:2] == ("cursor", "m-cheap")
    assert ops.store.task(saved)["body"] == BODY
    assert not ops.store.open_items()
    assert not ops.runner.started
    assert not scanner.round(ops)  # once is enough


def test_ready_without_questions(ops, sup, model, saved):
    model.said = {"decided": [], "open": [], "waits": []}
    scan.Scanner().round(ops)
    assert shown(ops, sup, saved) == 0


@pytest.mark.parametrize("quote", ["it must be green", "", "days", None])
def test_decided_needs_a_real_quote(ops, model, saved, quote):
    model.said = GOOD | {"decided": [{"text": "It is green.", "quote": quote}]}
    scan.Scanner().round(ops)
    lists = found(ops, saved)
    assert lists["decided"] == []
    assert lists["open"][0] == {"text": "Not confirmed yet: It is green."}


def test_it_reads_decisions_and_named_files_up_to_a_limit(ops, model, saved, repo):
    (repo / "src").mkdir()
    (repo / "src/streak.py").write_text("def streak(): ...\n")
    (repo / "src/other.py").write_text("OTHER = 1\n")
    (repo / ".env").write_text("SECRET=1\n")
    sh("git", "add", "src", cwd=repo)
    long = "\n".join(f"- D{n} Nothing about it, really {n}." for n in range(5000))
    (repo / "PLAN.md").write_text(f"{long}\n- D9999 A streak is green.\n")
    ops.describe(saved, body=f"{BODY} And .env")
    model.said = GOOD | {"decided": [{"text": "Green", "quote": "a streak is green"}]}
    scan.Scanner().round(ops)
    prompt = model.calls[0][2]
    assert "def streak()" in prompt
    assert "D9999" in prompt
    assert "OTHER" not in prompt and "SECRET" not in prompt and "D4000 " not in prompt
    assert len(prompt) < scan.TEXT + scan.DECISIONS + scan.FILES * scan.FILE + 4000
    assert found(ops, saved)["decided"][0]["from"] == "PLAN.md"


def test_an_edit_scans_again(ops, model, saved):
    scanner = scan.Scanner()
    scanner.round(ops)
    ops.describe(saved, body="Days after all.")
    assert found(ops, saved) is None
    assert scanner.round(ops)
    assert found(ops, saved)["decided"] == []  # the quote is gone


def test_an_edit_meanwhile_drops_the_result(ops, model, saved):
    model.meanwhile = lambda: ops.describe(saved, body="Something else")
    scan.Scanner().round(ops)
    assert ops.store.task(saved)["scan"] is None


@pytest.mark.parametrize("what", ["start", "delete"])
def test_a_start_or_delete_meanwhile_drops_the_result(ops, model, saved, what):
    model.meanwhile = lambda: getattr(ops, what)(saved)
    scan.Scanner().round(ops)
    assert not ops.store.all("SELECT 1 FROM task WHERE scan IS NOT NULL")


def test_what_is_not_scanned(ops, model):
    store = ops.store
    store.new_task("No project yet", "")
    ops.start(store.new_task("Started", "app"))
    store.set("task", store.new_task("Each day", "app"), repeats="daily 09:00")
    store.set("task", store.new_task("Over", "app"), state="done")
    assert not scan.Scanner().round(ops)


def test_a_cloud_task_is_scanned_by_the_projects_agent(ops, model):
    ops.store.new_task("In the cloud", "app", cloud=True)
    scan.Scanner().round(ops)
    assert model.calls[0][:2] == ("cursor", "m-cheap")


def test_a_project_elsewhere_has_no_files(ops, model):
    now = ops.cfg.now
    away = Project("away", repo="o/away", path=ops.cfg.home / "none")
    ops.cfg.now = replace(now, projects={**now.projects, "away": away})
    task = ops.store.new_task("Weeks, not days", "away")
    scan.Scanner().round(ops)
    assert found(ops, task)["decided"]


def test_a_failed_scan_waits_before_the_next_try(ops, model, saved, monkeypatch, capsys):
    at = [0.0]
    monkeypatch.setattr(scan.time, "monotonic", lambda: at[0])
    scanner = scan.Scanner()
    model.said = "no lists"
    assert scanner.round(ops) and not scanner.round(ops)
    assert "not scanned" in capsys.readouterr().err
    at[0] = 61
    assert scanner.round(ops)
    at[0] = 130
    assert not scanner.round(ops)  # the wait grows
    at[0] = 1000
    model.said = Offline("no network")
    assert scanner.round(ops)
    at[0] = 1061
    model.said = GOOD
    assert scanner.round(ops)
    assert found(ops, saved)


def test_the_start_checks_the_lists_again(ops, model, saved):
    scan.Scanner().round(ops)
    ops.start(saved)
    first = ops.runner.started[0][1]
    assert prompts.CHECK_SCAN in first and "What breaks a streak?" in first
    other = ops.store.new_task("Not scanned", "app")
    ops.start(other)
    assert prompts.CHECK_SCAN not in ops.runner.started[1][1]


def question(ops, task):
    option = {"key": "a", "label": "A missed week", "detail": "Simple."}
    q = {"title": "What breaks a streak?", "brief": "Pick.", "recommend": "a", "undo": "Easy."}
    q |= {"options": [option, option | {"key": "b", "label": "Two"}], "risks": [], "decided": []}
    return ops.ask(task, json.dumps(q | {"summary": "Half"}))


def test_answer_questions_and_back_to_the_backlog(ops, sup, model, saved, repo):
    scan.Scanner().round(ops)
    ops.start(saved, settle=True)
    chat, prompt, branch = ops.runner.started[0]
    sh("git", "worktree", "add", "-b", branch, str(repo.parent / "tree"), cwd=repo)
    assert "cabana settled T1" in prompt and "# Workflows" not in prompt
    for refused in (lambda: ops.done_step(saved, "x"), lambda: ops.request_push(saved, PUSH)):
        with pytest.raises(CabanaError, match="has not started"):
            refused()
    item = question(ops, saved)
    with pytest.raises(CabanaError, match="open question"):
        ops.settled(saved, "x")
    ops.answer(item, "a")
    sup.tick()
    ops.settled(saved, "Weeks start on Monday in the code.")
    ops.runner.sessions[chat] = SessionStatus.WORKING
    sup.tick()
    assert ops.store.session(saved)  # it still says goodbye
    ops.runner.sessions[chat] = SessionStatus.IDLE
    sup.tick()

    t = ops.store.task(saved)
    assert not ops.store.session(saved) and not t["branch"] and not t["settling"]
    assert not (repo.parent / "tree").exists()
    assert ops.runner.sessions[chat] is SessionStatus.GONE
    assert shown(ops, sup, saved) == 0
    assert found(ops, saved)["decided"][-1]["from"] == f"Q{item}"
    assert not scan.Scanner().round(ops)
    assert not view(ops, sup, saved)["detail"]["decisions"][0]["card"]["can_undo"]

    ops.start(saved)
    first = ops.runner.started[1][1]
    assert "A missed week" in first and "Monday" in first and "# Workflows" in first


PUSH = json.dumps(
    {"title": "x", "brief": "x", "try_it": "", "risks": [], "decided": [], "summary": "x"}
)


def test_an_edit_after_the_answers_keeps_them(ops, sup, model, saved):
    ops.start(saved, settle=True)
    item = question(ops, saved)
    ops.answer(item, "a")
    sup.tick()
    ops.settled(saved, "x")
    ops.put_back(saved)
    ops.describe(saved, body="Something else")
    model.said = {
        "decided": [{"text": "Breaks", "quote": "a missed week"}],
        "open": [],
        "waits": [],
    }
    scan.Scanner().round(ops)
    assert "A missed week" in model.calls[0][2]
    assert found(ops, saved)["decided"][0]["from"] == f"Q{item}"


def test_work_in_the_folder_is_kept(ops, sup, saved, repo):
    ops.start(saved, settle=True)
    branch = ops.store.task(saved)["branch"]
    tree = repo.parent / "tree"
    sh("git", "worktree", "add", "-b", branch, str(tree), cwd=repo)
    (tree / "new.txt").write_text("x")
    ops.settled(saved, "Nothing to ask.")
    sup.tick()
    assert (tree / "new.txt").exists()
    assert ops.store.events(saved, "kept")
    assert ops.store.task(saved)["branch"] == f"{branch}-next"


def test_a_schedule_survives_the_questions(ops, saved):
    other = ops.store.new_task("First", "app")
    ops.store.set("task", saved, starts_after=other)
    ops.start(saved, settle=True)
    assert ops.store.task(saved)["starts_after"] == other


def test_a_failed_start_is_not_settling(ops, saved):
    ops.runner.down = True
    with pytest.raises(RunnerError):
        ops.start(saved, settle=True)
    assert not ops.store.task(saved)["settling"]


def test_settled_is_refused_once_it_builds(ops, saved):
    ops.start(saved)
    with pytest.raises(CabanaError, match="has started"):
        ops.settled(saved, "x")


def test_a_new_question_keeps_it_from_going_back(ops, sup, saved):
    ops.start(saved, settle=True)
    ops.settled(saved, "x")
    question(ops, saved)
    sup.tick()
    assert ops.store.session(saved)


def test_an_edit_while_its_questions_are_asked(ops, sup, saved):
    ops.start(saved, settle=True)
    item = question(ops, saved)
    ops.describe(saved, body=BODY)  # nothing changed
    assert ops.store.item(item)["state"] == "open"
    ops.describe(saved, body="Days after all.")
    assert ops.store.item(item)["state"] == "withdrawn"
    sup.tick()
    assert "edited T1" in ops.runner.sent[-1][1]
    ops.describe(saved, body="Or months.")  # during its turn
    for report in (lambda: question(ops, saved), lambda: None):
        try:
            report()
        except CabanaError as e:
            assert "edited T1" in str(e)
    assert not ops.store.open_items(saved)
    question(ops, saved)  # it has read the new text
    sup.tick()
    assert len(ops.runner.sent) == 1


def test_an_edit_after_the_last_answer_asks_again(ops, sup, saved):
    ops.start(saved, settle=True)
    ops.settled(saved, "x")
    ops.describe(saved, body="Days after all.")
    sup.tick()
    assert ops.store.session(saved) and ops.store.task(saved)["settling"] == 1


def test_no_edit_once_it_builds(ops, saved):
    ops.start(saved)
    with pytest.raises(CabanaError, match="has started"):
        ops.describe(saved, body="x")
