"""Starting a task at a set time, once or again and again. A late start asks you first."""

from datetime import UTC, datetime, time, timedelta
from typing import TYPE_CHECKING

from cabana.config import CabanaError

if TYPE_CHECKING:
    from cabana.ops import Ops

REPEATS = {"daily": "every day", "weekdays": "every weekday", "weekly": "every week"}
LATE = timedelta(minutes=10)  # after that it missed its time, and you are asked


def clock() -> datetime:
    return datetime.now(UTC)


def choose(ops: "Ops", task_id: int, at: str | None, repeats: str | None = None) -> None:
    """Have a task that has not started start at this time. None: you start it. Call it in a
    transaction."""
    store, t = ops.store, ops._editable(task_id)
    if at is None:
        store.set("task", task_id, starts_at=None, repeats=None)
        return
    if not t["project"]:
        raise CabanaError(f"T{task_id} has no project. Pick one on its page first.")
    if repeats and repeats not in REPEATS:
        raise CabanaError(f"A task repeats {', '.join(REPEATS)} or not at all.")
    try:
        when = datetime.fromisoformat(at).astimezone()  # without a zone, it is local
    except (ValueError, OverflowError) as e:
        raise CabanaError("The start needs a time like 2027-01-05T09:00.") from e
    if len(at.strip()) <= len("2027-01-05"):
        raise CabanaError("The start needs a time too, like 2027-01-05T09:00.")
    if when <= clock():
        raise CabanaError("That time has passed. Pick a later one.")
    if repeats:
        # With the time on the clock, because the hours between two runs change with daylight saving.
        repeats = f"{repeats} {when:%H:%M}"
        when = _following(when, repeats)
    store.withdraw_start(task_id)
    store.set("task", task_id, starts_at=stamp(when), repeats=repeats or None, starts_after=None)


def stamp(when: datetime) -> str:
    return when.astimezone(UTC).isoformat(timespec="microseconds")


def _following(when: datetime, repeats: str) -> datetime:
    """The first run that is still to come, from `when` on."""
    how, at = repeats.split()
    day, at = when.astimezone().date(), time.fromisoformat(at)
    while True:
        run = datetime.combine(day, at).astimezone()
        if run > clock() and not (how == "weekdays" and day.weekday() > 4):
            return run
        day += timedelta(days=7 if how == "weekly" else 1)


def carry_on(ops: "Ops", t) -> int | None:
    """A repeating task is over with its run, so a copy waits for the next one. Call it in a
    transaction."""
    if not t["repeats"]:
        return None
    store = ops.store
    yours = t["workflow"] if t["workflow_by"] == "user" else None
    copy = store.new_task(
        *(t["title"], t["project"], t["body"]),
        workflow=yours,
        cloud=bool(t["cloud"]),
        automerge=None if t["automerge"] is None else bool(t["automerge"]),
    )
    at = _following(datetime.fromisoformat(t["starts_at"]), t["repeats"])
    store.set(
        *("task", copy),
        name=t["name"],
        lead=t["lead"],
        lead_agent=t["lead_agent"],
        starts_at=stamp(at),
        repeats=t["repeats"],
    )
    for x in store.links(t["id"]):
        store.add_link(copy, x["url"], x["note"])
    for path in store.added(t["id"]):
        store.add_file(copy, path)
    store.set("task", t["id"], repeats=None)
    return copy


def missed(t) -> bool:
    return clock() - datetime.fromisoformat(t["starts_at"]) > LATE


def time_text(at: str) -> str:
    """Like "at 9:00 AM", or "on Jan 3 at 9:00 AM" on another day."""
    when = datetime.fromisoformat(at).astimezone()
    text = f"at {when:%I:%M %p}".replace("at 0", "at ")
    if when.date() == clock().astimezone().date():
        return text
    return f"on {when:%b} {when.day} {text}"


def text(t) -> str:
    """Like "at 9:00 AM, every day"."""
    how = f", {REPEATS[t['repeats'].split()[0]]}" if t["repeats"] else ""
    return time_text(t["starts_at"]) + how
