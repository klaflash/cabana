"""Steps that a sub-agent must have done before the lead goes on: each one that names a role which does
not edit, unless it is optional. A role that edits is not needed, since the lead may build by itself, and
one that proves the result has rules of its own (proof.py). This only reads."""

import json
from collections.abc import Iterable
from sqlite3 import Row

from cabana import gate
from cabana.runner.base import FINISHED, RUNNING, Subagent
from cabana.store import Store
from cabana.workflows import Catalog, Step, Workflow

# On a card: what `cabana` asked itself, which is no answer about a sub-agent's result.
OWN = {"project", "check", "needed", "reverses"}


def steps(flow: Workflow | None, files: Catalog) -> tuple[Step, ...]:
    def needs(s: Step) -> bool:
        role = files.roles.get(s.role or "")
        return bool(role) and not (s.optional or role.edits or role.proves)

    return tuple(s for s in flow.steps if needs(s)) if flow else ()


def helpers(store: Store, task_id: int, found: Iterable[Subagent]) -> list[dict]:
    """The task's sub-agents, also of its earlier chats: role, start and whether it finished."""
    chats = {s["runner_id"] for s in store.sessions(task_id)}
    over = store.subagents_done()
    cancelled = {e["body"] for e in store.events(task_id, "cancelled")}
    out = []
    for a in found:
        if a.parent in chats:
            # In a closed chat the runner no longer says how it ended.
            unknown = a.state not in FINISHED | RUNNING
            done = a.state == "done" or (unknown and a.id in over and a.id not in cancelled)
            role = a.name.partition(": ")[0].lower()
            out.append({"role": role, "at": a.started_at or "", "done": done})
    for e in store.events(task_id, "helper"):  # in the cloud, which reports them once they ended
        h = json.loads(e["body"])
        out.append({"role": h["role"].lower(), "at": h["started_at"] or "", "done": True})
    return out


def asked_since(store: Store, task_id: int, at: str) -> bool:
    """You answered a question of the lead after that moment."""
    return any(
        i["kind"] == "decision"
        and i["answered_at"] > at
        and not OWN & json.loads(i["payload"] or "{}").keys()
        for i in store.answered(task_id)
    )


def cards(store: Store, task_id: int, step: Step) -> list[Row]:
    """The cards that asked you whether to skip this step."""
    items = store.all("SELECT * FROM item WHERE task_id = ? ORDER BY id", task_id)
    return [i for i in items if json.loads(i["payload"] or "{}").get("needed") == step.name]


def skipped(store: Store, task_id: int, step: Step) -> bool:
    asked = cards(store, task_id, step)
    return any(i["state"] == "answered" and gate.picked(i) == "b" for i in asked)


def lacks(
    store: Store, task_id: int, flow: Workflow, files: Catalog, step: Step, ran: list[dict]
) -> str | None:
    """What this step still needs, or None."""
    if skipped(store, task_id, step):
        return None
    before = flow.steps[: flow.steps.index(step)]
    editors = {s.role for s in before if s.role and files.roles[s.role].edits}
    # What looked at the work before any of it was built does not count.
    built = min((r["at"] for r in ran if r["role"] in editors), default="")
    done = [r["at"] for r in ran if r["role"] == step.role and r["done"] and r["at"] >= built]
    if not done:
        return f"no {step.role} has finished" + (" since the build began" if built else "")
    if step.ask and not asked_since(store, task_id, min(done)):
        return f"the user has not answered your question about what the {step.role} found"
    return None
