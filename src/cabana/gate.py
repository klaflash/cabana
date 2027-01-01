"""What cabana knows about the checks of a task's workflow: which passed, failed or were skipped. A step
with a check holds the lead until its command passes. This only reads, `Ops.check` runs them."""

import json
import shlex
from sqlite3 import Row

from cabana.config import CabanaError
from cabana.store import Store
from cabana.workflows import Step, Workflow


class CheckFailed(CabanaError):
    """`item` is the card that asks you, after the last try."""

    def __init__(self, text: str, item: int | None = None):
        super().__init__(text)
        self.item = item


def checked(flow: Workflow | None) -> tuple[Step, ...]:
    """The steps with a check."""
    return tuple(s for s in flow.steps if s.check) if flow else ()


def runs(store: Store, task_id: int, step: Step) -> list[dict]:
    """Each finished run of this step's command, oldest first. A killed one saved nothing."""
    found = [
        json.loads(e["body"]) | {"at": e["created_at"]} for e in store.events(task_id, "check")
    ]
    return [r for r in found if (r["step"], r["command"]) == (step.name, step.check)]


def passed(store: Store, task_id: int, step: Step, commits: dict | None = None) -> bool:
    """Whether it ever passed, or with `commits`, whether its last run passed at exactly those."""
    ran = runs(store, task_id, step)
    if commits is None:
        return any(r["passed"] for r in ran)
    return bool(ran) and ran[-1]["passed"] and ran[-1]["commits"] == commits


def cards(store: Store, task_id: int, step: Step) -> list[Row]:
    """The cards that asked you about this check, whatever their state."""
    about = {"step": step.name, "command": step.check}
    items = store.all("SELECT * FROM item WHERE task_id = ? ORDER BY id", task_id)
    return [i for i in items if json.loads(i["payload"] or "{}").get("check") == about]


def option_text(option: dict) -> str:
    """An option as your answer names it."""
    return f"{option['key']}. {option['label']}: {option['detail']}"


def picked(item: Row) -> str | None:
    """The key of the option you chose, also with a note below it. None for your own words."""
    said = (item["answer"] or "").partition("\n\n")[0]
    return next((o["key"] for o in json.loads(item["options"]) if option_text(o) == said), None)


def skipped(store: Store, task_id: int, step: Step) -> bool:
    asked = cards(store, task_id, step)
    return any(i["state"] == "answered" and picked(i) == "b" for i in asked)


def settled(store: Store, task_id: int, step: Step, commits: dict | None = None) -> bool:
    """It no longer holds the lead."""
    return passed(store, task_id, step, commits) or skipped(store, task_id, step)


def failures(store: Store, task_id: int, step: Step) -> int:
    """The failed runs in a row, counted from your last answer about them."""
    asked = cards(store, task_id, step)
    since = max((i["answered_at"] for i in asked if i["state"] == "answered"), default="")
    count = 0
    for r in runs(store, task_id, step):
        count = 0 if r["passed"] or r["at"] <= since else count + 1
    return count


def waiting(store: Store, task_id: int) -> Row | None:
    """The open card about a check, or about skipping a step."""
    items = store.open_items(task_id)
    about = {"check", "needed"}
    return next((i for i in items if about & json.loads(i["payload"] or "{}").keys()), None)


def first_unsettled(store: Store, task_id: int, flow: Workflow | None) -> int | None:
    """The position of the first step that holds the lead. A pass at an older commit counts."""
    for n, s in enumerate(flow.steps if flow else ()):
        if s.check and not settled(store, task_id, s):
            return n
    return None


def command(task_id: int, step: Step) -> str:
    """What the lead runs for it."""
    return f"cabana check T{task_id} {shlex.quote(step.name)}"
