"""Automerge that a workflow earns in a project, with "earned" as the setting: it asks you until you
have approved enough of its push requests in a row without changes. It is not stored anywhere, but
follows from your answers. So sending one back or reverting one ends it, and Undo restores it."""

import json
from typing import TYPE_CHECKING

from cabana.config import EARNED, Settings

if TYPE_CHECKING:
    from cabana.ops import Ops

Streaks = dict[tuple[str, str | None], int]  # approvals in a row, by project and workflow


def streaks(ops: "Ops") -> Streaks:
    """Empty if no setting needs them."""
    now = ops.cfg.now
    used = EARNED in (now.automerge, *(p.automerge for p in now.projects.values()))
    return ops.store.streaks() if used else {}


def merges(now: Settings, counts: Streaks, project: str, workflow: str | None) -> bool:
    """Whether routine pushes of a workflow merge by themselves in a project."""
    how = now.automerge_for(project)
    return counts.get((project, workflow), 0) >= now.automerge_after if how == EARNED else how


def _pair(ops: "Ops", item) -> tuple[str, str | None]:
    """The project that a push request is for, and the workflow that made it."""
    t = ops.store.task(item["task_id"])
    return json.loads(item["payload"] or "{}").get("repo") or t["project"], t["workflow"]


def _count(ops: "Ops", pair: tuple[str, str | None]) -> int | None:
    """None if automerge is not earned there."""
    now = ops.cfg.now
    if pair[0] not in now.projects or now.automerge_for(pair[0]) != EARNED:
        return None
    return ops.store.streaks().get(pair, 0)


def _named(pair: tuple[str, str | None]) -> dict[str, str]:
    return {"project": pair[0], "workflow": pair[1]}


def at_stake(ops: "Ops", items: list) -> list[dict[str, str]]:
    """Where automerge ends if you send these push requests back, or revert them."""
    pairs = dict.fromkeys(_pair(ops, i) for i in items)
    return [_named(p) for p in pairs if (_count(ops, p) or 0) >= ops.cfg.now.automerge_after]


def reached(ops: "Ops", item_id: int) -> dict[str, str] | None:
    """Where automerge starts, if approving this push request was the last one it took."""
    item = ops.store.item(item_id)
    if item["state"] != "answered":  # its tests still run
        return None
    pair = _pair(ops, item)
    return _named(pair) if _count(ops, pair) == ops.cfg.now.automerge_after else None
