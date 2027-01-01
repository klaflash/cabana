"""Starting a task by itself: once another one is done, so also after its pipeline passed, or at a
set time (schedule.py)."""

import json
import threading
from contextlib import suppress
from datetime import datetime
from typing import TYPE_CHECKING

from cabana import cloud, forge, local, schedule
from cabana.config import CabanaError, locked

if TYPE_CHECKING:
    from cabana.ops import Ops

READY = "ready"


class Starting:
    """The tasks being started right now, by you or by `start_ready`. It can take minutes, and must
    not run twice."""

    def __init__(self):
        self.tasks: set[int] = set()
        self.lock = threading.Lock()

    def claim(self, task_id: int) -> bool:
        with self.lock:
            if task_id in self.tasks:
                return False
            self.tasks.add(task_id)
            return True

    def drop(self, task_id: int) -> None:
        self.tasks.discard(task_id)


def choose(ops: "Ops", task_id: int, first: int | None) -> None:
    """Have a task that has not started wait for `first`. None: you start it. Call it in a
    transaction."""
    store, t = ops.store, ops._editable(task_id)
    if first is not None:
        if not t["project"]:
            raise CabanaError(f"T{task_id} has no project. Pick one on its page first.")
        other = store.task(first)
        if other["cancelled"]:
            raise CabanaError(f"T{first} was cancelled, so nothing can wait for it.")
        if other["state"] == "done":
            raise CabanaError(f"T{first} is already done. Start T{task_id} now.")
        at = first
        while at is not None:
            if at == task_id:
                raise CabanaError(f"T{first} already waits for T{task_id}.")
            at = store.task(at)["starts_after"]
        store.withdraw_start(task_id)
        store.set("task", task_id, starts_at=None, repeats=None)
    store.set("task", task_id, starts_after=first)


def outcome(ops: "Ops", first: int) -> str | None:
    """READY, or why what waits for this task must not start. None: it is not over yet."""
    t = ops.store.task(first)
    if t["cancelled"]:
        return "was cancelled"
    if t["state"] != "done":
        return None
    if t["pr_url"] and json.loads(t["pr"] or "{}").get("state") != "merged":
        return "ended without merging its pull request"
    return READY


def start_ready(ops: "Ops", starting: Starting) -> None:
    """Start each task whose wait is over, or ask you if the other one did not work out."""
    for t in ops.store.waiting_to_start():
        said = outcome(ops, t["starts_after"])
        if said == READY:
            _start(ops, starting, t["id"])
        elif said:
            with ops.store.tx():
                # You may have started or changed it since.
                now = ops.store.task(t["id"])
                if now["starts_after"] == t["starts_after"] and not ops.store.session(t["id"]):
                    ask(ops, now, said)
    for t in ops.store.due_to_start(schedule.stamp(schedule.clock())):
        _start(ops, starting, t["id"])


def _start(ops: "Ops", starting: Starting, task_id: int) -> None:
    if not starting.claim(task_id):
        return
    try:
        with locked(ops.cfg.home, "work", shared=True):  # an update waits for it
            with ops.store.tx():
                t = ops.store.task(task_id)
                waits = t["starts_after"] is not None or t["starts_at"] is not None
                if not waits or t["state"] == "done" or ops.store.session(task_id):
                    return  # you changed it just now
                if t["starts_at"] and not _on_time(ops, t):
                    return
            try:
                project = ops.cfg.project(t["project"])
                if not local.no_remote(project.path):
                    cloud.fetch(project.path, project.base)  # it must have what was just merged
                ops.start(task_id)
            except Exception as e:  # noqa: BLE001 - it would fail again every few seconds
                _failed(
                    ops, t, str(e) if isinstance(e, CabanaError) else f"{type(e).__name__}: {e}"
                )
    finally:
        starting.drop(task_id)


def _on_time(ops: "Ops", t) -> bool:
    """False if it must not start now. If it missed its time, you are asked. In a transaction."""
    if datetime.fromisoformat(t["starts_at"]) > schedule.clock():
        return False  # you changed it just now
    following = schedule.carry_on(ops, t)  # first, so a start that is cut off does not end the row
    if not schedule.missed(t):
        return True
    brief = (
        f"It was due {schedule.time_text(t['starts_at'])}, but the computer was asleep or `cabana` "
        "was not running. Start it now, or dismiss this to keep it for later."
    )
    if following:
        at = schedule.time_text(ops.store.task(following)["starts_at"])
        brief += f" The next run is T{following}, {at}."
    _card(ops, t["id"], "It missed its start. Start it now?", brief)
    return False


def _failed(ops: "Ops", t, why: str) -> None:
    with ops.store.tx():
        if ops.store.session(t["id"]):
            return
        if t["starts_at"]:
            due = f"It was due {schedule.time_text(t['starts_at'])}"
        else:
            due = f"{_name(ops, t['starts_after'])} is finished"
        brief = f"{due}, but this task could not start: {forge.without_logins(why)}"
        _card(ops, t["id"], "This task could not start", brief)


def ask(ops: "Ops", t, why: str) -> None:
    """What it waited for did not work out, so you decide. Call it in a transaction."""
    brief = (
        f"{_name(ops, t['starts_after'])} {why}, so this task did not start. "
        "Start it anyway, or dismiss this to keep it for later."
    )
    _card(ops, t["id"], f"Start this without T{t['starts_after']}?", brief)


def _name(ops: "Ops", task_id: int) -> str:
    with suppress(CabanaError):
        t = ops.store.task(task_id)
        return f"T{task_id} ({t['name'] or t['title']})"
    return f"T{task_id}"


def _card(ops: "Ops", task_id: int, title: str, brief: str) -> None:
    payload = json.dumps({"label": "Did not start", "start": True})
    ops.store.withdraw_start(task_id)
    ops.store.add_item(task_id, "reminder", title, brief, payload=payload)
    ops.store.set("task", task_id, starts_after=None, starts_at=None)
