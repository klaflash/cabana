"""What a proving role, such as the verifier, found when it tested a change against what you asked for.
It saves a checklist with evidence. A push request needs one for its commit, and the card shows it."""

import json
from pathlib import Path

from cabana import prompts
from cabana.config import CabanaError
from cabana.store import Store
from cabana.workflows import Role

RESULTS = (
    "fail",
    "untested",
    "yours",
    "pass",
)  # as the card lists them. yours: only you can judge it
EVIDENCE = 1000  # characters to keep, from the end
TRIES = 2  # without a result at one commit. Then a push goes to you unchecked
UNFINISHED = "The verifier did not finish, so nothing was checked"


def runs(store: Store, task_id: int) -> list[dict]:
    """Each start: its number `n`, `kind` (full or recheck), the full one it is `of`, and the commit of
    each folder."""
    return [json.loads(e["body"]) | {"at": e["created_at"]} for e in store.events(task_id, "proof")]


def path(folder: Path, n: int) -> Path:
    """`folder` is the task's work folder."""
    return folder / f"proof-{n}.json"


def read(file: Path) -> list[dict]:
    """One result file. Raises if it cannot be used."""
    try:
        items = json.loads(file.read_text())["items"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise CabanaError(f"{file.name} is missing or not the JSON it must be.") from e
    if not isinstance(items, list) or not items:
        raise CabanaError(f"{file.name} has no items.")
    out: dict[int, dict] = {}
    for i in items:
        texts = ("from", "asked", "result", "evidence")
        if (
            not isinstance(i, dict)
            or type(i.get("n")) is not int
            or not all(isinstance(i.get(k), str) and i[k].strip() for k in texts)
            or i["result"] not in RESULTS
            or i["n"] in out
        ):
            raise CabanaError(f"{file.name} has an item that is not complete: {str(i)[:200]}")
        shot = i.get("screenshot")
        shown = isinstance(shot, str) and shot.endswith(".png") and Path(shot).is_file()
        out[i["n"]] = {
            "n": i["n"],
            "from": i["from"].strip(),
            "asked": i["asked"].strip(),
            "result": i["result"],
            "evidence": i["evidence"].strip()[-EVIDENCE:],
            "screenshot": shot if shown else None,
        }
    return list(out.values())


def result(folder: Path, run: dict) -> list[dict]:
    """All items as they stand after this run. A failed one that a recheck leaves out stays failed."""
    items = read(path(folder, run["n"]))
    if run["kind"] == "full":
        return items
    again = {i["n"]: i for i in items}
    before = read(path(folder, run["of"]))
    return [again.get(i["n"], i) if i["result"] == "fail" else i for i in before]


def last_valid(folder: Path, ran: list[dict]) -> tuple[dict, list[dict]] | None:
    for run in reversed(ran):
        try:
            return run, result(folder, run)
        except CabanaError:
            continue
    return None


def next_run(store: Store, task_id: int, folder: Path, commits: dict) -> tuple[dict, list[dict]]:
    """What to check now, and the failed items if it is a recheck. Raises if there is nothing to."""
    ran = runs(store, task_id)
    run = {"n": len(ran) + 1, "kind": "full", "commits": commits}
    if not (last := last_valid(folder, ran)):
        return run, []
    before, items = last
    if before["commits"] == commits:
        raise CabanaError("This commit has been checked. Request the push.")
    failed = [i for i in items if i["result"] == "fail"]
    # What you said since then can ask for more than the failed items.
    answered = [i for i in store.answered(task_id) if not prompts.only_an_option(i)]
    said = [i["answered_at"] or "" for i in answered]
    said += [m["created_at"] for m in store.notes(task_id)]
    if before["kind"] == "recheck" or not failed or max(said, default="") > before["at"]:
        return run, []
    return run | {"kind": "recheck", "of": before["n"]}, failed


def of_push(
    store: Store, t, folder: Path, project: str, commit: str, role: Role, busy: bool
) -> dict:
    """What the push card shows. Raises if the lead must have its work checked first. One check is
    enough for a task, plus one of what it found wrong. `checked` is the commit that was tested, if
    it is an older one."""
    ran = [r for r in runs(store, t["id"]) if project in r["commits"]]
    here = [r for r in ran if r["commits"][project] == commit]

    def shown(items: list[dict]) -> dict:
        return {"items": sorted(items, key=lambda i: RESULTS.index(i["result"]))}

    if last := last_valid(folder, here):
        return shown(last[1])
    if busy:
        raise CabanaError(f"The {role.name} is still running. End your turn and wait for it.")
    if last := last_valid(folder, ran):
        run, items = last
        # A fix of what failed is checked once more. Nothing else is.
        if run["kind"] == "recheck" or all(i["result"] != "fail" for i in items):
            return shown(items) | {"checked": run["commits"][project]}
    if len(here) >= TRIES:
        return {"items": [], "problem": UNFINISHED}
    why = "left no usable result" if here else "has not checked your fix" if last else ""
    raise CabanaError(
        f"Push request rejected: the {role.name} {why or 'has not checked this work'}. Start it with "
        f"`cabana subagent T{t['id']} "
        f'{role.name} "checking the result"` and how to reach the change on stdin, then end your turn.'
    )


def unconfirmed(proof: dict | None) -> str | None:
    """Why you have to look at it yourself, if you do."""
    if not proof:
        return None
    if proof.get("problem"):
        return f"{proof['problem']}."
    if n := sum(i["result"] != "pass" for i in proof["items"]):
        are = "is" if n == 1 else "are"
        return f"{n} of {len(proof['items'])} items {are} not confirmed."
    if proof.get("checked"):
        return f"The work changed after it was checked at {proof['checked'][:7]}."
    return None
