"""A task's steps: what is done, what is happening now and what is still to come.

The workflow's file names the first ones. cabana works out where the lead is from what it already
knows, so the lead reports only what cabana cannot see (`cabana step`).
"""

import json
import os
import re
from datetime import datetime
from itertools import zip_longest

from cabana import gate, revert
from cabana.ops import Ops
from cabana.store import Store, automatic
from cabana.workflows import Catalog, Step

UNSIZED = (Step("Build", "builder"),)  # until the workflow is known, or if its file is gone
YOURS = "Your approval"
BY_ITSELF = "Automatic approval"  # of a routine push
# What follows the workflow's own steps, counted from its last one.
FIX, TESTS, APPROVAL, OVER = range(4)


def progress(agent: dict) -> str:
    """The state of a sub-agent's step. In a closed chat the runner no longer says how it ended."""
    known = {"working": "now", "needs_input": "now", "done": "done"}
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
    if steps[reached].ask and not any(
        i["kind"] == "decision"
        and i["answered_at"] > (last["started_at"] or "")
        # Neither was it about the result if it added a project, was about a check, or changed an
        # older decision.
        and not {"project", "check", "reverses"} & json.loads(i["payload"] or "{}").keys()
        for i in store.answered(t["id"])
    ):
        return max(told, reached)  # the lead reads the result and asks you about it
    return max(told, reached + 1)


def stage_of(steps: list[dict], line: str) -> str:
    """The step whose time runs now: the lead's while it works, or yours while a push waits. Empty
    while a sub-agent works, which has its own times, or while nobody does."""
    now = next((s["name"] for s in steps if s["state"] == "now" and not s["agent"]), "")
    return now if now == YOURS or line == "Working" else ""


def times(store: Store, task_id: int) -> dict[str, dict]:
    """For each step the lead or you were at: the seconds so far, and since when it runs again."""
    out: dict[str, dict] = {}
    log = store.events(task_id, "stage")
    for e, after in zip_longest(log, log[1:]):
        if not e["body"]:
            continue
        spent = out.setdefault(e["body"], {"spent": 0, "since": None})
        if after:
            ran = datetime.fromisoformat(after["created_at"]) - datetime.fromisoformat(
                e["created_at"]
            )
            spent["spent"] += ran.total_seconds()
        else:
            spent["since"] = e["created_at"]
    return out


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
    """Each step's name, state (done, now, next, failed or cancelled) and the sub-agent that does it, and
    the part of the plan it is, if the lead split the step. No sub-agent: nobody has begun that part.
    The note is about its check. It is not in the name, by which the times are saved.
    A step without one has its own time, or None if cabana did not record it."""
    store = ops.store
    session = store.session(t["id"])
    if not session:
        return []
    files: Catalog = ops.files(t["id"])
    timed = times(store, t["id"])
    tests = ops.checks_step(t)

    def step(name: str, state: str, agent: dict | None = None) -> dict:
        time = None if agent or state == "next" else timed.get(name)
        # What the lead ran on. cabana runs the tests, and the approval is yours or automatic.
        leads = not agent and state != "next" and name not in (YOURS, BY_ITSELF, tests)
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

    pushes = [i for i in store.answered(t["id"]) if i["kind"] == "push"]
    if shipped:  # a later request never shipped
        pushes = [i for i in pushes if i["id"] <= shipped["id"]]
    checking = running_checks(session)
    working = line in ("Working", "Sending", "Not delivered, retrying")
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
    elif any(i["kind"] == "push" for i in items):
        at = end + APPROVAL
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
    for name, note in notes.items():
        rows = [x for x in out if x["name"] == name and x["state"] != "next"]
        if rows:
            rows[-1]["note"] = note
    if changing:
        landed = json.loads(pushes[-1]["payload"] or "{}").get("over")
        out.append(by_lead(end + FIX, "Next part" if landed else "Make changes"))
    if tests:
        out.append(by_lead(end + TESTS, tests))
    alone = any(automatic(i) for i in items) or (over and pushes and automatic(pushes[-1]))
    out.append(by_lead(end + APPROVAL, BY_ITSELF if alone else YOURS))
    return out
