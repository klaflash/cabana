"""A task's steps: what is done, what is happening now and what is still to come.

The workflow's file names the first ones. cabana works out where the lead is from what it already
knows, so the lead reports only what cabana cannot see (`cabana step`).
"""

import json
import os
import re
from datetime import datetime
from itertools import zip_longest

from cabana import earned, gate, needed, revert
from cabana.config import Settings
from cabana.ops import Ops, checks_name
from cabana.store import Store, testing
from cabana.workflows import Catalog, Step, Workflow, listed

UNSIZED = (Step("Build", "builder"),)  # until the workflow is known, or if its file is gone
YOURS = "Your approval"
TESTED = "Run tests"  # after the card appeared
BY_ITSELF = "Automatic approval"  # of a routine push
SETTLING = "Find open questions"  # you chose "Answer questions", so nothing is built
CHANGES = ("Make changes", "Next part")  # after a push request
# Seconds. A shorter return to a step gets no row: the lead only passed on a result, like starting
# the tests after a sub-agent. The time counts at the step's row before.
BRIEF = 20
# What follows the workflow's own steps, counted from its last one.
FIX, TESTS, APPROVAL, OVER = range(4)


def plan_of(
    flow: Workflow, files: Catalog, now: Settings, asks_all: bool, counts: earned.Streaks
) -> list[dict]:
    """The steps of a workflow before any task: its own, then what cabana adds in the projects it is
    for. `asks_all`: the automerge rules cannot be read, so every push asks you. `counts`: your
    approvals in a row."""

    def box(name: str, who: str, note: str | None = None, s: Step | None = None) -> dict:
        marks = {k: getattr(s, k, None) for k in ("ask", "optional", "parts", "check", "skill")}
        return {"name": name, "who": who, "note": note, "added": s is None, "loop": None, **marks}

    def some(names: list[str]) -> str:
        return listed(names) if len(names) < 3 else f"{len(names)} of {len(projects)} projects"

    projects = {n: p for n, p in sorted(now.projects.items()) if flow.fits(n)}
    out = [
        box(s.name, files.roles[s.role].label if s.role else "Lead", None, s) for s in flow.steps
    ]
    for n, loop in loops_of(flow).items():
        out[n]["loop"] = loop
    gated = any(s.check for s in flow.steps)
    if name := checks_name(projects.values(), gated):
        tested = [n for n, p in projects.items() if gated or p.test or p.lint]
        only = len(tested) < len(projects)
        out.append(box(name, "Cabana", f"Only in {some(tested)}" if only else None))
    alone = [n for n in projects if earned.merges(now, counts, n, flow.name) and not asks_all]
    if alone and len(alone) == len(projects):
        out.append(box(BY_ITSELF, "Cabana", "Asks you if the work is not routine"))
    else:
        yours = box(YOURS, "You", f"Automatic in {some(alone)}" if alone else None)
        out.append(yours | {"ask": True})
    return out


def loops_of(flow: Workflow) -> dict[int, dict]:
    """Where a workflow can go back, by the number of the step it goes back from: the number of the
    step it repeats, and when. Only what cabana itself knows of, not what the text asks for."""
    out = {}
    for n, s in enumerate(flow.steps):
        if s.role and s.role == flow.proves:
            # The lead fixes what failed in the step after it, if there is one.
            fixes = n + 1 < len(flow.steps) and not flow.steps[n + 1].role
            out[n + fixes] = {"to": n, "says": "once, if something failed"}
        elif s.check and s.tries > 1:
            out[n] = {
                "to": n,
                "says": f"until its check passes, {s.tries} tries before it asks you",
            }
        elif s.parts:
            out[n] = {"to": n, "says": "until every part is done"}
    return out


def progress(agent: dict) -> str:
    """The state of a sub-agent's step. In a closed chat the runner no longer says how it ended."""
    known = {"working": "now", "done": "done"}
    known |= {"stopped": "failed", "failed": "failed", "cancelled": "cancelled"}
    return known.get(agent["state"]) or ("done" if agent["done_at"] else "now")


def running_checks(session) -> bool:
    """`cabana request-push` is running the tests. A killed one leaves its ID, so look for it."""
    if not session or not session["checks_pid"]:
        return False
    try:
        os.kill(session["checks_pid"], 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass  # it exists
    return True


def where(store: Store, t, steps: tuple[Step, ...], agents: list[dict]) -> int:
    """The workflow's step the lead is at, or waits at while a sub-agent runs. After the last one,
    the number of steps. Never past a check that has not passed or been skipped, whatever it says."""
    reached = _reached(store, t, steps, agents)
    for n, s in enumerate(steps[:reached]):
        # A pass at an older commit counts, or the page would jump back after each commit.
        if s.check and not gate.settled(store, t["id"], s) and not revert.running(store, t):
            return n
    return reached


def _reached(store: Store, t, steps: tuple[Step, ...], agents: list[dict]) -> int:
    names = [s.name for s in steps]
    said = [e["body"] for e in store.events(t["id"], "step") if e["body"] in names]
    told = names.index(said[-1]) if said else 0
    ran = {n: a for n, s in enumerate(steps) for a in agents if s.role == a["role"].lower()}
    if not ran:
        return told
    reached = max(ran)
    last = ran[reached]
    if progress(last) != "done":
        return max(told, reached)  # it runs, or the lead tries again
    if steps[reached].parts:
        return max(told, reached)  # only the lead knows if another part follows
    if steps[reached].ask and not needed.asked_since(store, t["id"], last["started_at"] or ""):
        return max(told, reached)  # the lead reads the result and asks you about it
    return max(told, reached + 1)


def stage_of(steps: list[dict], line: str) -> str:
    """The step whose time runs now: the lead's while it works, or yours while a push waits. Empty
    while a sub-agent works, which has its own times, or while nobody does."""
    here = [s["name"] for s in steps if s["state"] == "now" and not s["agent"]]
    # The tests run meanwhile, and have times of their own.
    now = YOURS if YOURS in here else here[0] if here else ""
    return now if now == YOURS or line == "Working" else ""


def stints(store: Store, task_id: int) -> list[tuple[str, str, dict]]:
    """Each time the lead or you were at a step, oldest first: the step, when that began, and its
    time: the seconds, and since when it runs if it still does."""
    out = []
    log = store.events(task_id, "stage")
    for e, after in zip_longest(log, log[1:]):
        if not e["body"]:
            continue
        time = {"spent": 0, "since": None if after else e["created_at"]}
        if after:
            ran = datetime.fromisoformat(after["created_at"]) - datetime.fromisoformat(
                e["created_at"]
            )
            time["spent"] = ran.total_seconds()
        out.append((e["body"], e["created_at"], time))
    return out


def added(a: dict | None, b: dict | None) -> dict | None:
    """Two times of one step as one. The second is the later one."""
    if not a or not b:
        return a or b
    return {"spent": a["spent"] + b["spent"], "since": b["since"]}


def in_order(rows: list[dict], log: list[tuple[str, str, dict]], past) -> list[dict]:
    """The rows by when they happened, and what is still to come after them. What the lead or you
    came back to gets a row each time. `rows` has each step once, in the workflow's order, and
    `past(name, time)` makes a row of the lead or you. The rows of a split step stay together."""
    split = {r["name"] for r in rows if r["part"]}
    begun = {r["name"] for r in rows if r["name"] in split and r["state"] != "next"}
    first: dict[str, str] = {}  # when each step's first sub-agent started
    for r in rows:
        if r["agent"] and (at := r["agent"]["started_at"]):
            first[r["name"]] = min(at, first.get(r["name"], at))
    own = {r["name"] for r in rows if not r["agent"]} | {YOURS, *CHANGES}
    # What the lead did before a step's sub-agent started was to prepare it.
    log = [x for x in log if x[0] in own and x[0] not in split and x[1] >= first.get(x[0], "")]
    logged = {name for name, _, _ in log}

    found = [(at, past(name, time)) for name, at, time in log]
    now, to_come = [], []
    at = ""  # a row whose time is not known follows the one before it
    for r in rows:
        name = r["name"]
        if r.get("at"):
            at = r.pop("at")
        elif name in begun:
            at = first.get(name) or at
        elif r["state"] == "next":
            to_come.append(r)
            continue
        elif r["agent"]:
            at = r["agent"]["started_at"] or at
        elif r["state"] == "now":
            now.append(r | {"time": None})  # its time is in the log
            continue
        elif name in logged:
            at = max(x[1] for x in log if x[0] == name)
            continue
        found.append((at, r))
    found.sort(key=lambda x: x[0])

    out: list[dict] = []
    for r in [r for _, r in found] + now:
        if r["agent"] or r["name"] in split:
            out.append(r)
            continue
        same = [x for x in out if x["name"] == r["name"] and not x["agent"]]
        time = r["time"]
        brief = r["model"] and time and not time["since"] and time["spent"] < BRIEF
        if same and (same[-1] is out[-1] or (brief and r["state"] == "done")):
            same[-1]["time"] = added(same[-1]["time"], time)
            if same[-1] is out[-1]:
                same[-1] |= {"state": r["state"], "note": r["note"] or same[-1]["note"]}
        else:
            out.append(r)
    return out + to_come


def tested_pushes(store: Store, task_id: int, shipped) -> list:
    """The push requests whose tests cabana ran, or will, after their card appeared."""
    found = store.all("SELECT * FROM item WHERE task_id = ? AND kind = 'push' ORDER BY id", task_id)
    return [
        i
        for i in found
        if (tests := json.loads(i["payload"] or "{}").get("tests"))
        and (i["state"] == "open" or tests.get("started_at"))
        and (not shipped or i["id"] <= shipped["id"])
    ]


def test_row(item, step) -> dict:
    """The test run of one push request, as a row that has a place in time."""
    p = json.loads(item["payload"])["tests"]
    states = {"passed": "done", "failed": "failed", "stopped": "cancelled"}
    state = (
        "now" if item["state"] == "open" and testing(item) else states.get(p["state"], "cancelled")
    )
    note, time = None, None
    if p["state"] == "waiting":
        note = "waits for its turn"
    elif p.get("before"):
        note = "what failed also fails without this change"
    elif p.get("flaky"):
        note = "passed on the second try"
    if (began := p.get("started_at")) and (ended := p.get("ended_at")):
        took = datetime.fromisoformat(ended) - datetime.fromisoformat(began)
        time = {"spent": took.total_seconds(), "since": None}
    elif began and state == "now":
        time = {"spent": 0, "since": began}
    row = step(TESTED, state)
    return row | {"time": time, "note": note, "at": item["created_at"]}


def note_of(store: Store, task_id: int, step: Step, at: bool) -> str | None:
    """What to add about the step's check. `at`: the lead is at this step, else it is past it."""
    if not at:
        return "skipped" if gate.skipped(store, task_id, step) else None
    if gate.settled(store, task_id, step):
        return None
    failed = gate.failures(store, task_id, step)
    card = gate.waiting(store, task_id)
    if card and card["id"] in [i["id"] for i in gate.cards(store, task_id, step)]:
        return f"failed {failed} times" if failed > 1 else "failed"
    return f"try {failed + 1} of {step.tries}" if 0 < failed < step.tries else None


def part_of(agent: dict) -> int:
    """The number of the part it builds. The lead names it "part 2: the settings page"."""
    m = re.match(r"part (\d+)\b", agent["doing"], re.IGNORECASE)
    return int(m[1]) if m else 0


def steps_of(ops: Ops, t, agents: list[dict], line: str) -> list[dict]:
    """What happened, in that order, and what is still to come. Each step's name, state (done, now, next, failed or cancelled) and the sub-agent that does it, and
    the part of the plan it is, if the lead split the step. No sub-agent: nobody has begun that part.
    The note is about its check. It is not in the name, by which the times are saved.
    A step without one has its own time, or None if cabana did not record it."""
    store = ops.store
    session = store.session(t["id"])
    if not session:
        return []
    files: Catalog = ops.files(t["id"])
    log = stints(store, t["id"])
    timed: dict[str, dict | None] = {}
    for name, _, time in log:
        timed[name] = added(timed.get(name), time)
    tests = ops.checks_step(t)

    def step(name: str, state: str, agent: dict | None = None) -> dict:
        time = None if agent or state == "next" else timed.get(name)
        # What the lead ran on. cabana runs the tests, and the approval is yours or automatic.
        leads = not agent and state != "next" and name not in (YOURS, BY_ITSELF, TESTED, tests)
        out = {"name": name, "state": state, "agent": agent, "time": time}
        return out | {"model": session["model"] if leads else None, "part": None, "note": None}

    def of_agent(a: dict, name: str | None = None) -> dict:
        role = files.roles.get(a["role"].lower())
        return step(name or (role.step if role else a["role"]), progress(a), a)

    items = store.open_items(t["id"])
    finished = t["state"] == "done" or any(i["kind"] == "finished" for i in items)
    shipped = store.shipped(t["id"]) if finished else None
    if finished and not shipped:
        return [of_agent(a) for a in agents]  # without a push, others may not have run

    tested = tested_pushes(store, t["id"], shipped)
    pushes = [i for i in store.answered(t["id"]) if i["kind"] == "push"]
    if shipped:  # a later request never shipped
        pushes = [i for i in pushes if i["id"] <= shipped["id"]]
    checking = running_checks(session)
    working = line in ("Working", "Sending", "Not delivered, retrying")
    if t["settling"]:
        now = [step(SETTLING, "now")] if working else []
        return [*(of_agent(a) for a in agents), *now]
    if not (t["workflow"] or agents or pushes or checking or items):
        return [step("Choose the workflow", "now")] if working else []

    flow = files.workflows.get(t["workflow"])
    steps = flow.steps if flow else UNSIZED
    end = len(steps)
    # You approved, and the agent has not been asked for anything since.
    over = finished or (store.pr_open(t["id"]) and not working)
    changing = len(pushes) > over
    if over:
        at = end + OVER
    elif waiting := [i for i in items if i["kind"] == "push"]:
        early = json.loads(waiting[-1]["payload"] or "{}").get("approved")
        at = end + (OVER if early else APPROVAL)
    elif checking:
        at = end + TESTS
    elif changing:
        at = end + FIX
    else:  # past the last step, the lead is still finishing it, until it requests the push
        at = min(where(store, t, steps, agents), end - 1)
    waits = any(progress(a) == "now" for a in agents)

    def by_lead(n: int, name: str) -> dict:
        now = "next" if waits else "now"
        return step(name, "done" if n < at else now if n == at else "next")

    said = {e["body"] for e in store.events(t["id"], "step")}
    out = [of_agent(a) for a in agents if a["role"].lower() not in {s.role for s in steps}]
    split = store.events(t["id"], "parts")
    split_in = {
        number: {"number": number, **part}
        for number, part in enumerate(json.loads(split[-1]["body"]) if split else [], 1)
    }
    notes = {}
    if any(s.check for s in steps) and not revert.running(store, t):
        for n, s in enumerate(steps[: at + 1]):
            if s.check and (note := note_of(store, t["id"], s, n == at)):
                notes[s.name] = note
    for s in steps:
        if s.role and needed.skipped(store, t["id"], s):
            notes[s.name] = "skipped"
    skipped = False  # the last step before this one
    for n, s in enumerate(steps):
        own = [of_agent(a, s.name) for a in agents if s.role == a["role"].lower()]
        if s.parts:
            for x in own:
                x["part"] = split_in.get(part_of(x["agent"]))
        begun = {part_of(s["agent"]) for s in own}
        # While a part is built, the lead's own work on the step still counts in its time.
        between = [step(s.name, "done")] if s.parts and split_in and s.name in timed else []
        to_come = [
            step(s.name, "next") | {"part": part}
            for number, part in split_in.items()
            if s.parts and n >= at and number not in begun
        ]
        # Parts of a round start in any order. What is not a part comes after them.
        last = len(split_in) + 1
        out += sorted(own, key=lambda x: part_of(x["agent"]) or last) if split_in else own
        if own and own[-1]["state"] not in ("failed", "cancelled"):
            skipped = False
            if n == at and not waits:
                if s.parts:  # those parts are done, and the lead joins them or prepares the next
                    out.append(by_lead(n, s.name))
                else:
                    own[-1]["state"] = "now"
            else:
                out += between
            out += to_come
            continue
        seen = own or n >= at or s.name in said or s.check  # which cannot be skipped unseen
        # What the lead does after a skipped step, like fixing what a review found, went with it.
        skipped = not seen and (s.optional or (skipped and not s.role))
        lead = by_lead(n, s.name)
        if own and lead["state"] == "next" and between:
            out += between
        elif not skipped and not (to_come and lead["state"] == "next"):
            out.append(lead)
        out += to_come
    if changing:
        landed = json.loads(pushes[-1]["payload"] or "{}").get("over")
        out.append(by_lead(end + FIX, CHANGES[bool(landed)]))
    if tests:
        out += [test_row(i, step) for i in tested]
        if not tested or at <= end + TESTS:
            out.append(by_lead(end + TESTS, tests))
    asked = [i for i in items if i["kind"] == "push"] or (pushes[-1:] if over else [])
    alone = any(json.loads(i["payload"] or "{}").get("automatic") for i in asked)
    out.append(by_lead(end + APPROVAL, BY_ITSELF if alone else YOURS))
    out = in_order(out, log, lambda name, time: step(name, "done") | {"time": time})
    for name, note in notes.items():
        rows = [x for x in out if x["name"] == name and x["state"] != "next"]
        if rows:
            rows[-1]["note"] = note
    return out
