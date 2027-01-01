"""Take back an answer: Undo until the agent's next card, Change decision after that."""

import json
from contextlib import ExitStack
from typing import TYPE_CHECKING

from cabana import earned, forge, prompts, questions, revert
from cabana.config import CabanaError, locked
from cabana.store import Store, now

if TYPE_CHECKING:
    from cabana.ops import Ops

MERGED = "The pull request is already merged. Use Revert once the task is done."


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


def _is_approval(item) -> bool:
    """An approved push that has a pull request."""
    return item["kind"] == "push" and (item["answer"] or "").startswith("Approved. ")


def _pr_merged(t) -> bool:
    return json.loads(t["pr"] or "{}").get("state") == "merged"


def offers(store: Store, item) -> str | None:
    """What you can do with your answer: "undo", "change" or nothing."""
    if item["state"] != "answered" or (t := store.task(item["task_id"]))["state"] == "done":
        return None
    if item["kind"] == "push" and item["answer"].startswith("Merged into "):
        return None
    if changed_in(store, item):
        return None
    payload = _payload(item)
    if _is_approval(item):  # only while its pull request is what is left to merge
        last = store.shipped(t["id"])
        if not last or last["id"] != item["id"] or payload.get("over") or _pr_merged(t):
            return None
    if "reverses" not in payload and not any(_next_card(i) for i in store.later(item)):
        return "undo"
    fixed = {"project", "check", "needed"} & payload.keys()  # cabana's own cards
    if item["kind"] == "decision" and not fixed and not revert.running(store, t):
        return "change"
    return None


def _answered(store: Store, item_id: int):
    item = store.item(item_id)
    if item["state"] != "answered":
        raise CabanaError(f"Q{item_id} is {item['state']}, not answered.")
    if store.task(item["task_id"])["state"] == "done":
        raise CabanaError(f"T{item['task_id']} is done.")
    return item


def _open_again(store: Store, item_id: int, payload: dict) -> None:
    values = {"state": "open", "answer": None, "answered_at": None}
    store.set("item", item_id, payload=json.dumps(payload), **values)


def _halt(store: Store, task_id: int) -> None:
    """Stop the agent until you answer again. Call it in a transaction, for a task with a chat."""
    s = store.session(task_id)
    store.halt(task_id)
    if s["held_at"]:  # what you asked since then still goes out
        store.set("session", s["id"], held_at=s["held_at"])


def _cut_off(ops: "Ops", item_id: int, task_id: int) -> None:
    try:
        ops.cut_off(task_id)
    except CabanaError as e:
        raise CabanaError(
            f"Q{item_id} is open again, but the agent could not be stopped: "
            f"{str(e).rstrip('.')}. Press Stop to try again."
        ) from e


def undo(ops: "Ops", item_id: int) -> None:
    """Open the card again. If the agent has your answer, stop it until you answer again."""
    store, halted = ops.store, False
    if _is_approval(store.item(item_id)):
        _undo_push(ops, item_id)
        return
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
        payload.pop("answers", None)
        payload.pop("by_cabana", None)
        lost = payload.pop("lost", None)
        payload.pop("automatic", None)  # or `cabana` would approve it again by itself
        if heard:
            payload["was"] = item["answer"]  # else it still goes by an older one
        _open_again(store, item_id, payload)
        if not store.pipeline_item(task_id):
            store.withdraw(task_id, "stopped")
        s = store.session(task_id)
        if s and (heard or s["stopped"]):
            _halt(store, task_id)
            halted = True
        if lost:
            earned.give_back(ops, lost)
    if halted:
        _cut_off(ops, item_id, task_id)


def _approval_to_undo(store: Store, item_id: int):
    """The approved push that Undo can still take back. Raises if it no longer can."""
    item = _answered(store, item_id)
    if offers(store, item) != "undo":
        if _pr_merged(store.task(item["task_id"])):
            raise CabanaError(MERGED)
        raise CabanaError("The agent has moved on. Send it a message.")
    return item


def _undo_push(ops: "Ops", item_id: int) -> None:
    """Stop the merge of an approved push, leave its pull request open and open the card again."""
    store, halted = ops.store, False
    task_id = store.item(item_id)["task_id"]
    with ops._merge_lock(task_id):
        with store.tx():
            payload = _payload(_approval_to_undo(store, item_id))
            # From here `cabana` merges nothing by itself, also if the rest fails.
            store.set("item", item_id, payload=json.dumps(payload | {"auto": False}))
            store.set("task", task_id, pr=None)  # so the next check reads it again
        t = store.task(task_id)
        try:
            project, _ = ops._pushed_to(t, payload)
            pr = forge.forge_for(project).status(t["pr_url"])
        except CabanaError as e:
            raise CabanaError(
                "cabana will not merge it by itself any more, but could not check the pull "
                f"request: {str(e).rstrip('.')}. Try again."
            ) from e
        if pr.state == "merged":
            raise CabanaError(MERGED)
        with store.tx():
            # The check took a while, and you can merge on the website meanwhile.
            payload = _payload(_approval_to_undo(store, item_id))
            # Without `pushed`, the next approval pushes again. `was` is from before this approval.
            for key in (
                "automatic",
                "approved",
                "auto",
                "pushed",
                "error",
                "was",
                "resolving",
                "keeps",
            ):
                payload.pop(key, None)
            _open_again(store, item_id, payload | {"undone": True})
            store.withdraw_ready(task_id)
            store.withdraw(task_id, "stopped")
            store.drop_answers(item_id)
            if store.session(task_id):
                _halt(store, task_id)
                halted = True
    if halted:
        _cut_off(ops, item_id, task_id)


def _new_choice(item, option: str | None, options: list[str | None] | None) -> tuple[str, dict]:
    """The new answer in full, and what the new card must remember of it."""
    if found := questions.of(item):
        if options is None or len(options) != len(found):
            raise CabanaError(f"Q{item['id']} needs one choice for each of its questions.")
        was = questions.answers(item)
        given = [
            {"option": key, "text": ""} if key and key != a["option"] else a
            for key, a in zip(options, was, strict=True)
        ]
        given = questions.check(item, given)
        if given == was:
            raise CabanaError("Those are already your answers.")
        return questions.together(item, given), {"questions": found, "answers": given}
    keys = [o["key"].lower() for o in json.loads(item["options"])]
    if (key := (option or "").strip().lower()) not in keys:
        raise CabanaError(f"Q{item['id']} has no option {option}.")
    text = prompts.option_text(item, key)
    if text == item["answer"].partition("\n\n")[0]:
        raise CabanaError("That is already your answer.")
    return text, {}


def change(
    ops: "Ops", item_id: int, option: str | None = None, options: list[str | None] | None = None
) -> int:
    """Decide an older question again, on a new card. A working agent is stopped and told at once.
    `options` is for a card with several questions: one key for each, or None to keep that answer.
    Returns the new card's ID."""
    store, halted = ops.store, False
    task_id = store.item(item_id)["task_id"]
    with ExitStack() as merging:
        # A merge under way finishes first, and none starts before the change is recorded.
        merging.enter_context(ops._merge_lock(task_id))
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
                text, saved = _new_choice(item, option, options)
                new = store.add_item(
                    task_id,
                    "decision",
                    item["title"],
                    item["brief"],
                    visual=item["visual"],
                    options=json.loads(item["options"]),
                    payload=json.dumps(
                        {"reverses": item_id, "undo": _payload(item).get("undo", "")} | saved
                    ),
                    state="answered",
                    answer=text,
                    answered_at=now(),
                )
                store.set("item", new, model=item["model"])  # who asked, not who works now

                opened = store.open_items(task_id)
                # Finished work and a push request rest on the old choice. A question stays.
                withdrawn = [i["id"] for i in opened if i["kind"] in ("push", "finished")]
                open_ = {i["id"]: _payload(i).get("was") for i in opened if i["kind"] == "decision"}
                undone = any(i["kind"] == "push" and _payload(i).get("undone") for i in opened)
                store.withdraw(task_id, "push", "finished")
                t = store.task(task_id)
                merged = json.loads(t["pr"] or "{}").get("state") == "merged"
                left = undone or store.pr_open(task_id)
                url = t["pr_url"] if left and not merged else None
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
            merging.close()  # the cut can take a while, and no merge depends on it
            if halted:
                try:
                    ops._cut(task_id)
                except CabanaError as e:
                    raise CabanaError(
                        f"Q{new} is recorded, but the agent could not be stopped: "
                        f"{str(e).rstrip('.')}. It gets the new choice when its turn ends."
                    ) from e
    return new
