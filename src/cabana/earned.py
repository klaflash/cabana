"""Automerge that a workflow earns in a project: after enough push requests that you approved without
changes, the next card offers it. Sending one back, or reverting one, ends it."""

import json
from typing import TYPE_CHECKING

from cabana import automerge
from cabana.config import CabanaError, save_earned
from cabana.store import automatic

if TYPE_CHECKING:
    from cabana.ops import Ops

NEEDED = 10  # approvals in a row
OFFER = "automerge_offer"  # the event that holds your answer. The count starts again after it


def _pair(ops: "Ops", item) -> tuple[str, str | None]:
    """The project that a push request is for, and the workflow that made it."""
    t = ops.store.task(item["task_id"])
    return json.loads(item["payload"] or "{}").get("repo") or t["project"], t["workflow"]


def offered(ops: "Ops", item) -> int | None:
    """How many pushes in a row you approved, if this card offers automerge. Not if a setting of
    yours already decides, or if automerge would ask about every push there anyway."""
    if item["kind"] != "push" or item["state"] != "open" or automatic(item):
        return None
    name, workflow = _pair(ops, item)
    now = ops.cfg.now
    project = now.projects.get(name)
    if not project or not workflow or ops.store.task(item["task_id"])["automerge"] is not None:
        return None
    if project.automerge is not None or now.automerge_for(name, workflow):
        return None
    rules = automerge.load(ops.cfg.home)
    local = json.loads(item["payload"]).get("local")
    if rules.problem or (local and "no_remote" in rules.asks):
        return None
    count = ops.store.approved_in_a_row(name, workflow)
    return count if count >= NEEDED else None


def answer(ops: "Ops", item_id: int, accept: bool) -> None:
    """Your answer to the offer. The card itself still waits for you."""
    with ops.store.tx():
        item = ops.store.item(item_id)
        if not offered(ops, item):
            raise CabanaError(f"Q{item_id} no longer offers automerge.")
        name, workflow = _pair(ops, item)
        said = {"project": name, "workflow": workflow, "accept": accept}
        ops.store.event(item["task_id"], OFFER, json.dumps(said))
        if accept:
            save_earned(ops.cfg.home, name, workflow, True)
    ops.cfg.reload()


def lose(ops: "Ops", item) -> dict[str, str] | None:
    """End it for the workflow and project of this push request. Returns both if it was on. Call it
    last in a transaction, which a file that cannot be changed then undoes."""
    name, workflow = _pair(ops, item)
    project = ops.cfg.now.projects.get(name)
    if not project or workflow not in project.automerge_workflows:
        return None
    save_earned(ops.cfg.home, name, workflow, False)
    ops.cfg.reload()
    return {"project": name, "workflow": workflow}


def give_back(ops: "Ops", lost: dict[str, str]) -> None:
    """You took back the answer that ended it."""
    if lost["project"] in ops.cfg.now.projects:
        save_earned(ops.cfg.home, lost["project"], lost["workflow"], True)
        ops.cfg.reload()
