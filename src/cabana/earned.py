"""Automerge that a workflow earns in a project: after enough push requests that you approved without
changes, the next card and the settings offer it. Sending one back, or reverting one, ends it."""

import json
from typing import TYPE_CHECKING

from cabana import automerge, local
from cabana.config import CabanaError, save_earned
from cabana.store import automatic
from cabana.workflows import Catalog

if TYPE_CHECKING:
    from cabana.ops import Ops

OFFER = "automerge_offer"  # the event that holds your answer. The count starts again after it


def _pair(ops: "Ops", item) -> tuple[str, str | None]:
    """The project that a push request is for, and the workflow that made it."""
    t = ops.store.task(item["task_id"])
    return json.loads(item["payload"] or "{}").get("repo") or t["project"], t["workflow"]


def _ready(ops: "Ops", name: str, workflow: str | None, local: bool) -> int | None:
    """How many pushes in a row you approved, if that is enough. Not if a setting of yours already
    decides, or if automerge would ask about every push there anyway."""
    now = ops.cfg.now
    project = now.projects.get(name)
    if not project or not workflow:
        return None
    if project.automerge is not None or now.automerge_for(name, workflow):
        return None
    rules = automerge.load(ops.cfg.home)
    if rules.problem or (local and "no_remote" in rules.asks):
        return None
    count = ops.store.approved_in_a_row(name, workflow)
    return count if count >= now.automerge_after else None


def offered(ops: "Ops", item) -> int | None:
    """The same for a card that waits for you, which then offers automerge."""
    if item["kind"] != "push" or item["state"] != "open" or automatic(item):
        return None
    if ops.store.task(item["task_id"])["automerge"] is not None:
        return None
    return _ready(ops, *_pair(ops, item), bool(json.loads(item["payload"]).get("local")))


def reached(ops: "Ops", item_id: int) -> dict[str, str] | None:
    """The project and workflow, if approving this push request was the last one it took."""
    item = ops.store.item(item_id)
    if item["state"] != "answered":  # its tests still run
        return None
    name, workflow = _pair(ops, item)
    count = _ready(ops, name, workflow, bool(json.loads(item["payload"]).get("local")))
    return {"project": name, "workflow": workflow} if count == ops.cfg.now.automerge_after else None


def available(ops: "Ops") -> dict[str, dict[str, int]]:
    """By project, the workflows you can turn automerge on for, each with its approvals in a row."""
    out = {}
    files = Catalog(ops.cfg.home).workflows
    for name, p in sorted(ops.cfg.now.projects.items()):
        flows = [w for w in ops.store.pushed_by(name) if w in files and files[w].fits(name)]
        alone = bool(flows) and not p.repo and local.no_remote(p.path)
        counts = {w: _ready(ops, name, w, alone) for w in flows}
        out[name] = {w: n for w, n in counts.items() if n}
    return out


def answer(ops: "Ops", item_id: int, accept: bool) -> None:
    """Your answer to a card's offer. The card itself still waits for you."""
    with ops.store.tx():
        item = ops.store.item(item_id)
        if not offered(ops, item):
            raise CabanaError(f"Q{item_id} no longer offers automerge.")
        _answer(ops, item["task_id"], *_pair(ops, item), accept)
    ops.cfg.reload()


def accept(ops: "Ops", project: str, workflow: str) -> None:
    """Turn it on from the settings."""
    with ops.store.tx():
        if workflow not in available(ops).get(project, {}):
            raise CabanaError(f"{workflow} has not earned automerge in {project}.")
        _answer(ops, ops.store.pushed_by(project)[workflow], project, workflow, True)
    ops.cfg.reload()


def _answer(ops: "Ops", task_id: int, project: str, workflow: str, accept: bool) -> None:
    said = {"project": project, "workflow": workflow, "accept": accept}
    ops.store.event(task_id, OFFER, json.dumps(said))
    if accept:
        save_earned(ops.cfg.home, project, workflow, True)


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
