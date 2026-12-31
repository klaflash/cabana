"""Take back an answer: Undo until the agent's next card, Change decision after that."""

import json
from typing import TYPE_CHECKING

from cabana import prompts
from cabana.config import CabanaError, locked
from cabana.store import Store, now

if TYPE_CHECKING:
    from cabana.ops import Ops


def _payload(item) -> dict:
    return json.loads(item["payload"] or "{}")


def _next_card(item) -> bool:
    """Whether the agent made this card, which shows that it went on. Not `cabana`'s own stopped and
    reminder cards, and not a decision that you changed."""
    payload = _payload(item)
    if "reverses" in payload:
        return False
    if item["kind"] == "reminder":
        return "reply" in payload
    return item["kind"] in ("decision", "push", "finished")


def changed_in(store: Store, item) -> int | None:
    """The later item that reverses this one."""
    later = store.later(item)
    return next((i["id"] for i in later if _payload(i).get("reverses") == item["id"]), None)


def offers(store: Store, item) -> str | None:
    """What you can do with your answer: "undo", "change" or nothing."""
    if item["state"] != "answered" or store.task(item["task_id"])["state"] == "done":
        return None
    if item["kind"] == "push" and item["answer"].startswith(("Approved. ", "Merged into ")):
        return None
    if changed_in(store, item):
        return None
    payload = _payload(item)
    if "reverses" not in payload and not any(_next_card(i) for i in store.later(item)):
        return "undo"
    if item["kind"] == "decision" and "project" not in payload:
        return "change"
    return None


def _answered(store: Store, item_id: int):
    item = store.item(item_id)
    if item["state"] != "answered":
        raise CabanaError(f"Q{item_id} is {item['state']}, not answered.")
    if store.task(item["task_id"])["state"] == "done":
        raise CabanaError(f"T{item['task_id']} is done.")
    return item


def undo(ops: "Ops", item_id: int) -> None:
    """Open the card again. If the agent has your answer, stop it until you answer again."""
    store, halted = ops.store, False
    with store.tx():
        item = _answered(store, item_id)
        if (offered := offers(store, item)) != "undo":
            way = "Use Change decision." if offered == "change" else "Send it a message."
            raise CabanaError(f"The agent has moved on. {way}")
        task_id = item["task_id"]
        sent = store.answer_messages(item)
        # Without a message you answered in the chat, so it has the answer too.
        heard = not sent or any(m["tried_at"] or m["delivered_at"] for m in sent)
        store.drop_answers(item_id)
        payload = _payload(item)
        payload.pop("automatic", None)  # or `cabana` would approve it again by itself
        if heard:
            payload["was"] = item["answer"]  # else it still goes by an older one
        values = {"state": "open", "answer": None, "answered_at": None}
        store.set("item", item_id, payload=json.dumps(payload), **values)
        if not store.pipeline_item(task_id):
            store.withdraw(task_id, "stopped")
        s = store.session(task_id)
        if s and (heard or s["stopped"]):
            store.halt(task_id)
            if s["held_at"]:  # what you asked since then still goes out
                store.set("session", s["id"], held_at=s["held_at"])
            halted = True
    if halted:
        try:
            ops.cut_off(task_id)
        except CabanaError as e:
            raise CabanaError(
                f"Q{item_id} is open again, but the agent could not be stopped: "
                f"{str(e).rstrip('.')}. Press Stop to try again."
            ) from e


def change(ops: "Ops", item_id: int, option: str) -> int:
    """Decide an older question again, on a new card. A working agent is stopped and told at once.
    Returns the new card's ID."""
    store, halted = ops.store, False
    task_id = store.item(item_id)["task_id"]
    # Held until the agent is cut off, or the new choice could go out and be cut off with it.
    with locked(ops.cfg.home, f"task-{task_id}"):
        with store.tx():
            item = _answered(store, item_id)
            if (offered := offers(store, item)) != "change":
                if offered == "undo":
                    raise CabanaError(f"The agent has not moved on from Q{item_id}. Use Undo.")
                if newer := changed_in(store, item):
                    raise CabanaError(f"Q{newer} already changed Q{item_id}.")
                raise CabanaError(f"Q{item_id} cannot be changed. Send the agent a message.")
            options = json.loads(item["options"])
            key = option.strip().lower()
            if key not in [o["key"].lower() for o in options]:
                raise CabanaError(f"Q{item_id} has no option {option}.")
            text = prompts.option_text(item, key)
            if text == item["answer"].partition("\n\n")[0]:
                raise CabanaError("That is already your answer.")
            new = store.add_item(
                task_id,
                "decision",
                item["title"],
                item["brief"],
                visual=item["visual"],
                options=options,
                payload=json.dumps({"reverses": item_id, "undo": _payload(item).get("undo", "")}),
                state="answered",
                answer=text,
                answered_at=now(),
            )
            store.set("item", new, model=item["model"])  # who asked, not who works now

            opened = store.open_items(task_id)
            # Finished work and a push request rest on the old choice. A question stays.
            withdrawn = [i["id"] for i in opened if i["kind"] in ("push", "finished")]
            open_ = [i["id"] for i in opened if i["kind"] == "decision"]
            store.withdraw(task_id, "push", "finished")
            t = store.task(task_id)
            merged = json.loads(t["pr"] or "{}").get("state") == "merged"
            url = t["pr_url"] if store.pr_open(task_id) and not merged else None
            ops._stop_auto_merge(task_id)
            ops._activate(task_id)
            if not store.pipeline_item(task_id):
                store.withdraw(task_id, "stopped")
            store.withdraw_replies(task_id)

            busy = store.session(task_id) and store.busy(task_id)
            told = prompts.changed(item, new, text, withdrawn, open_, url)
            store.add_message(task_id, "answer", told, new)
            if busy:
                store.halt(task_id, hold=False)
                halted = True
            else:
                store.release(task_id)
        if halted:
            try:
                ops._cut(task_id)
            except CabanaError as e:
                raise CabanaError(
                    f"Q{new} is recorded, but the agent could not be stopped: "
                    f"{str(e).rstrip('.')}. It gets the new choice when its turn ends."
                ) from e
    return new
