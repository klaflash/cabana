"""Take back what a finished task merged. The task is open again while its agent prepares the revert,
which asks you even with automerge on, unless automerge.md says otherwise."""

import json
from pathlib import Path
from typing import TYPE_CHECKING

from cabana import earned, prompts
from cabana.config import CabanaError
from cabana.store import Store

if TYPE_CHECKING:
    from cabana.ops import Ops


def merged_pushes(ops: "Ops", t) -> list:
    """The task's approved push requests that are merged, oldest first."""
    last = ops.store.shipped(t["id"]) if ops.merged(t) else None
    out = []
    for i in ops.store.answered(t["id"]):
        if i["kind"] != "push":
            continue
        p = json.loads(i["payload"] or "{}")
        # `landed` is also set right before a local merge, which can still fail.
        landed = i["answer"].startswith("Merged into ")
        landed = landed or p.get("over") or (last and i["id"] == last["id"])
        if landed and not p.get("dropped"):
            out.append(i)
    return out


def offered(ops: "Ops", t) -> bool:
    """A task can be reverted once, after it is done."""
    if t["state"] != "done" or t["cancelled"]:
        return False
    pushes = merged_pushes(ops, t)
    return bool(pushes) and not any(json.loads(i["payload"] or "{}").get("reverts") for i in pushes)


def running(store: Store, t) -> bool:
    return t["state"] != "done" and bool(store.events(t["id"], "revert"))


def revert(ops: "Ops", task_id: int) -> list[dict[str, str]]:
    """Open the task again and ask its agent for the revert. It is delivered like any message.
    Returns where its workflow lost automerge."""
    store = ops.store
    with store.tx():
        t = store.task(task_id)
        if not offered(ops, t):
            done = t["state"] == "done"
            raise CabanaError("Nothing to revert." if done else f"T{task_id} is not done.")
        pushes = merged_pushes(ops, t)
        text = _message(ops, t, pushes, _unsure(ops, t, pushes))
        pr = json.loads(t["pr"] or "{}")
        pr.pop("late", None)
        before = {"pr": json.dumps(pr) if pr else None, "pr_url": t["pr_url"]}
        store.event(task_id, "revert", json.dumps(before | {"done_at": t["done_at"]}))
        last = store.shipped(task_id)
        # The task goes on, so no pull request of before is what is left.
        _go_on(store, last, dropped=last["id"] not in [i["id"] for i in pushes])
        store.set(
            "task",
            task_id,
            state="active",
            done_at=None,
            pr=None,
            pr_url=None,
            waiting_on=None,
            wake_at=None,
        )
        for r in store.repos(task_id):
            if not Path(r["folder"]).exists():
                store.drop_repo(r["id"])  # or `cabana repo` would not make it again
        store.release(task_id)
        store.add_message(task_id, "answer", text)
        return [lost for i in pushes if (lost := earned.lose(ops, i))]


def restore(ops: "Ops", task_id: int) -> None:
    """You cancelled the revert, so the task is again as it was done. Call it in a transaction."""
    before = json.loads(ops.store.events(task_id, "revert")[-1]["body"])
    ops.store.set("task", task_id, **before)
    for i in ops.store.answered(task_id):
        p = json.loads(i["payload"] or "{}")
        # A revert that you approved and that never merged is not what the task shipped.
        if p.get("reverts") and not p.get("over") and i["answer"].startswith("Approved. "):
            _go_on(ops.store, i, dropped=True)


def _go_on(store: Store, push, dropped: bool) -> None:
    """`over`: its pull request is not what is left. `dropped`: it never merged."""
    p = json.loads(push["payload"] or "{}") | {"over": True}
    store.set("item", push["id"], payload=json.dumps(p | ({"dropped": True} if dropped else {})))


def _unsure(ops: "Ops", t, pushes: list) -> list:
    """Approved pushes with a pull request of their own that may have merged, which older versions of
    `cabana` did not record."""
    known, out = {i["answer"] for i in pushes}, []
    for i in ops.store.answered(t["id"]):
        if i["kind"] != "push" or not i["answer"].startswith("Approved. ") or i["answer"] in known:
            continue
        if not json.loads(i["payload"] or "{}").get("dropped"):
            out.append(i)
    return out


def _message(ops: "Ops", t, pushes: list, unsure: list) -> str:
    listed = []
    for i in sorted([*pushes, *unsure], key=lambda i: i["id"], reverse=True):
        p = json.loads(i["payload"])
        project, _ = ops._pushed_to(t, p)
        url = i["answer"].removeprefix("Approved. ")
        before, after = p.get("landed_on"), p.get("landed")
        listed.append(
            {
                "project": project.name,
                "base": project.base,
                "local": bool(p.get("local")),
                "title": i["title"],
                "merged": url if url.startswith("http") else url.rstrip("."),
                "commit": p["commit"],
                "unsure": i in unsure,
                "range": f"{before[:7]}..{after[:7]}" if before and before != after else None,
            }
        )
    return prompts.revert(t["id"], t["project"], t["branch"], listed, bool(t["cloud"]))
