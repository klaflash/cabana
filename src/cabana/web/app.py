"""The UI's server: one live stream of what needs you, and the actions you can take on it."""

import asyncio
import hashlib
import json
import re
import socket
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext, suppress
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import Literal

import uvicorn
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from markdown_it import MarkdownIt
from markdown_it.renderer import RendererHTML
from pydantic import BaseModel, StrictBool

from cabana import (
    after,
    attached,
    automerge,
    cloud,
    config,
    earned,
    notify,
    onboard,
    projects,
    prompts,
    questions,
    revert,
    scan,
    schedule,
    takeover,
    undo,
    update,
    workflows,
)
from cabana.config import (
    QUICK_AGENT,
    ROLES,
    CabanaError,
    Settings,
    agents_known,
    locked,
    save_all,
    save_automerge,
    save_models,
)
from cabana.ops import Ops
from cabana.phone import Phone
from cabana.runner import chats
from cabana.runner.base import FINISHED, RUNNING, SessionStatus
from cabana.store import Store, automatic, older_than, testing
from cabana.supervisor import Supervisor
from cabana.visuals import framed
from cabana.web.commands import bare, explain
from cabana.web.steps import plan_of, stage_of, steps_of

STATIC = Path(__file__).parent / "static"
STREAM_SECONDS = 1
NOT_IN_CLOUD = "A task in the cloud cannot read files on this computer."
KEEPALIVE_TICKS = 15
RANK = {"decision": 0, "push": 0, "stopped": 1, "reminder": 1, "finished": 2}
SHORT = 40  # characters of a command in the status line
DOING_CHARS = 2000  # of one that is shown whole
LAST_WORDS = timedelta(minutes=1)  # an agent still writes a little after its report
EXITED = (SessionStatus.STOPPED, SessionStatus.GONE)
# The status a task shows while it has an open item.
ITEM_STATUS = {
    "decision": ("need", "Question"),
    "push": ("need", "Approve push"),
    "stopped": ("stopped", "Stopped early"),
    "reminder": ("waiting", "Reminder"),
    "finished": ("finished", "Finished"),
}
TYPES = {".html": "text/html; charset=utf-8", ".png": "image/png", ".svg": "image/svg+xml"}
DELETED = "deleted"  # a file in a task's folder, once whatever hosts cabana deleted its pictures
DELETED_TEXT = ("This picture was deleted", "to save space.")
DELETED_STYLE = "font:13px system-ui,sans-serif;fill:#8b8b8b;color:#8b8b8b;text-align:center"

# Images may come from any site, for the icons of saved links.
PAGE_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' https: http:; font-src 'self'; connect-src 'self'; manifest-src 'self'; frame-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
    "form-action 'none'"
)
# An agent wrote this file. The sandbox gives it no origin, so it cannot call our API even when
# opened in its own tab, and nothing in it can reach the network.
VISUAL_CSP = (
    "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; "
    "style-src 'unsafe-inline'; img-src data:; font-src data:; frame-ancestors 'self'"
)

# html=False escapes raw HTML. Images are off because they would load from the network.
markdown = MarkdownIt("commonmark", {"html": False}).enable("table").disable("image")
# What you typed keeps its line breaks.
typed = MarkdownIt("commonmark", {"html": False, "breaks": True}).enable("table").disable("image")


def with_copy(rule):
    """Leave a place beside a code block, where the page puts its copy button."""

    def block(self, *args):
        return f'<div class="code">{rule(self, *args).rstrip()}<span data-copy></span></div>\n'

    return block


LONG = 24  # characters in a table cell, from which its column needs room


def table_open(self, tokens, n, options, env):
    """Leave a place above a table, where the page puts a button that opens a wide one."""
    start = self.renderToken(tokens, n, options, env)
    return f'<div class="table-box"><span data-larger></span><div>{start}'


def table_close(self, tokens, n, options, env):
    return f"{self.renderToken(tokens, n, options, env).rstrip()}</div></div>\n"


def cell(self, tokens, n, options, env):
    if sum(len(x.content) for x in tokens[n + 1].children or []) > LONG:
        tokens[n].attrSet("data-long", "")
    return self.renderToken(tokens, n, options, env)


for md in (markdown, typed):
    for name, rule in (
        ("table_open", table_open),
        ("table_close", table_close),
        ("th_open", cell),
        ("td_open", cell),
    ):
        md.add_render_rule(name, rule)
    md.add_render_rule("fence", with_copy(RendererHTML.fence))
    md.add_render_rule("code_block", with_copy(RendererHTML.code_block))


@lru_cache(maxsize=512)
def render(text: str) -> str:
    return markdown.render(text)


def visual_url(task_id: int, name: str | None) -> str | None:
    return f"/files/T{task_id}/{name}" if name else None


def deleted(folder: Path, name: str) -> Response | None:
    """What shows in place of a picture that was deleted to save space."""
    if not (folder / DELETED).exists():
        return None
    if name.endswith(".html"):
        kind, body = ".html", framed(f'<p style="{DELETED_STYLE}">{" ".join(DELETED_TEXT)}</p>')
    else:  # also for a .png, because a browser goes by the type
        first, second = DELETED_TEXT
        kind, body = (
            ".svg",
            (
                '<svg xmlns="http://www.w3.org/2000/svg" width="420" height="72">'
                f'<text y="50%" text-anchor="middle" style="{DELETED_STYLE}">'
                f'<tspan x="50%" dy="-.3em">{first}</tspan><tspan x="50%" dy="1.4em">{second}</tspan>'
                "</text></svg>"
            ),
        )
    return Response(body, media_type=TYPES[kind], headers={"Content-Security-Policy": VISUAL_CSP})


def is_reply(i) -> bool:
    return "reply" in json.loads(i["payload"] or "{}")


def failure(i) -> str | None:
    """What went wrong with a push or its pipeline, if anything."""
    p = json.loads(i["payload"] or "{}")
    if "label" in p:
        return p["label"] if "failed" in p or i["kind"] != "reminder" else None
    if not p.get("error"):
        return None
    if p.get("pushed"):
        return "PR failed"
    return "Merge failed" if p.get("local") else "Push failed"


def message_state(store: Store, m) -> str | None:
    """Where a message of yours is. None once the agent has it."""
    if m["delivered_at"]:
        return None
    if Ops.held(store.session(m["task_id"]), m):
        return "held"
    if m["error"]:
        return "failed"
    return "sending" if m["tried_at"] else "queued"


def needs_you(store: Store, task_id: int | None = None) -> list:
    """The open items that need you."""
    return [i for i in store.open_items(task_id) if not automatic(i)]


def view_push(ops: Ops, t, p: dict) -> dict:
    now = ops.cfg.now
    name = p.get("repo") or t["project"]
    project = now.projects.get(name)
    enabled = (
        bool(t["automerge"])
        if t["automerge"] is not None
        else bool(project and earned.merges(now, earned.streaks(ops), name, t["workflow"]))
    )
    reason = p.get("review_reason")
    # Older requests recorded only the agent's ruling.
    if not reason and (rule := p.get("ruling")) and rule["says"] == "ask":
        reason = rule["why"]
    tests = p.get("tests") or {}  # not in older requests, or if the project has none
    return {k: p[k] for k in ("checks", "files", "added", "removed")} | {
        "base": p.get("local") or (project.base if project else None),
        "automerge": enabled,
        "review_reason": reason if enabled and not p.get("automatic") else None,
        "approved_as": p.get("approved_as"),
        "commit": p["commit"][:7],
        "pushed": p.get("pushed", False),
        "local": p.get("local"),
        "testing": s if (s := tests.get("state")) in ("waiting", "running") else None,
        "flaky": tests.get("flaky") or [],
        "failed_before": tests.get("before") or [],
        "repo": p.get("repo"),
        "more": p.get("more", False),
        "automatic": p.get("automatic", False),
        "error": p.get("error"),
        "ruling": rule if (rule := p.get("ruling")) and rule["says"] != "none" else None,
        "undone": p.get("undone", False),
        "before_merge": render(p["before_merge"]) if p.get("before_merge") else None,
        "description_extra": p.get("description_extra"),
        "proof": view_proof(t["id"], p.get("proof")),
        # Older requests have none of these.
        **{
            k: p.get(k) or []
            for k in ("steps_checked", "skipped", "tests_changed", "pipeline_changed")
        },
        "partial": p.get("partial", False),
        "lost": p.get("lost"),
    }


def view_proof(task_id: int, proof: dict | None) -> dict | None:
    if not proof:
        return None
    items = [i | {"screenshot": visual_url(task_id, i["screenshot"])} for i in proof["items"]]
    checked = proof.get("checked")
    return {
        "problem": proof.get("problem"),
        "items": items,
        "checked": checked[:7] if checked else None,
    }


def view_points(points: list[dict] | None) -> list[dict] | None:
    if points is None:
        return None
    return [
        {"code": p["code"], "html": markdown.renderInline(p["text"])}
        | ({"major": True} if p.get("major") else {})
        for p in points
    ]


def view_thread(store: Store, s, thread: list) -> dict:
    """What you asked about a card, or about one of its questions, and what came back."""
    waiting = None
    if thread and thread[-1]["kind"] == "followup":
        if not thread[-1]["delivered_at"]:
            waiting = "failed" if thread[-1]["error"] else "sending"
        elif s and s["turn_open"]:
            waiting = "replying"
    return {
        "thread": [
            {"by": "agent", "html": render(m["body"])}
            if m["kind"] == "reply"
            else {"by": "you", "text": m["body"], "id": m["id"], "state": message_state(store, m)}
            for m in thread
        ],
        "waiting": waiting,
        "error": thread[-1]["error"] if waiting == "failed" else None,
    }


def view_options(task_id: int, options: list[dict]) -> list[dict]:
    return [{**o, "visual": visual_url(task_id, o.get("visual"))} for o in options]


def view_questions(store: Store, i, s, thread: list) -> list[dict]:
    """The questions of a card with several, each with your answer once there is one."""
    said = questions.answers(i)
    out = []
    for n, q in enumerate(questions.of(i), 1):
        # What is about no question shows on each.
        own = [m for m in thread if m["question"] in (n, None)]
        out.append(
            {
                "title": q["title"],
                "brief": render(q["brief"]),
                "visual": visual_url(i["task_id"], q["visual"]),
                "options": view_options(i["task_id"], q["options"]),
                "undo": markdown.renderInline(q["undo"]) or None,
                "risks": view_points(store.risks_in(i["task_id"], q)),
                "picked": said[n - 1]["option"] if said else None,
                "typed": said[n - 1]["text"] if said else "",
            }
            | view_thread(store, s, own)
        )
    return out


def title_of(i, t) -> str:
    """Cards from before they used the task's short name have all that you typed as their title."""
    if t["name"] and i["title"] in (f"Finished: {t['title']}", f"Reminder: {t['title']}"):
        return f"{i['title'].partition(': ')[0]}: {t['name']}"
    return i["title"]


def view_item(ops: Ops, i) -> dict:
    store = ops.store
    payload = json.loads(i["payload"] or "{}")
    t = store.task(i["task_id"])
    s = store.session(t["id"])
    thread = store.thread(i["id"])
    return {
        "id": i["id"],
        "task": t["id"],
        "project": t["project"],
        "name": t["name"] or t["title"],
        "kind": i["kind"],
        "title": title_of(i, t),
        "brief": render(i["brief"]),
        "visual": visual_url(t["id"], i["visual"]),
        "options": view_options(t["id"], json.loads(i["options"])),
        "questions": view_questions(store, i, s, thread),
        "push": view_push(ops, t, payload) if i["kind"] == "push" else None,
        "adds": "project" in payload,
        "check": payload["check"]["step"] if "check" in payload else payload.get("needed"),
        "undo": markdown.renderInline(json.loads(i["payload"] or "{}").get("undo") or "") or None,
        **{name: view_points(points) for name, points in store.card_points(i).items()},
        "failed": failure(i),
        "problem": payload.get("problem"),
        "reply": is_reply(i),
        "ready": payload.get("ready"),
        "start": "start" in payload,
        "manual": payload.get("manual"),
        "approval": payload.get("approval"),
        "pipeline": None if "conflict" in payload else payload.get("url"),
        "conflict": payload.get("url") if "conflict" in payload else None,
        "created_at": i["created_at"],
        "model": i["model"],
        "agent": store.agent_of(i),
        "workflow": t["workflow"],
        "workflow_by": t["workflow_by"],
        **view_thread(store, s, thread),
        # The other agents a stopped task can go on with, by the lead model each would get.
        "others": takeover.offers(ops, t) if i["kind"] == "stopped" else {},
        "has_chat": s is not None,
        "cloud": bool(t["cloud"]),
        "chat_url": ops.chat_url(t, s) if s else None,
    }


def view_answered(ops: Ops, i) -> dict:
    """A card you answered, to read again."""
    keys = [o["key"] for o in json.loads(i["options"])]
    said = i["answer"].partition("\n\n")[0]  # anything you typed is below the option's text
    offered = undo.offers(ops.store, i)
    return view_item(ops, i) | {
        "answer": i["answer"],
        "answered_at": i["answered_at"],
        "picked": next((k for k in keys if prompts.option_text(i, k) == said), None),
        "can_undo": offered == "undo",
        "can_change": offered == "change",
        "changed_in": undo.changed_in(ops.store, i),
        "changes": json.loads(i["payload"] or "{}").get("reverses"),
    }


def subagents_of(store: Store, supervisor: Supervisor, task_id: int) -> list[dict]:
    chats = {s["runner_id"] for s in store.sessions(task_id)}
    done = store.subagents_done()
    cancelled = {e["body"] for e in store.events(task_id, "cancelled")}
    out = []
    for a in supervisor.subagents:
        if a.parent in chats:
            # The lead names them "Researcher: what it is doing".
            role, _, doing = a.name.partition(": ")
            out.append(
                {
                    "role": role,
                    "doing": doing,
                    "model": a.model,
                    "state": "cancelled"
                    if a.id in cancelled and a.state not in RUNNING
                    else a.state,
                    "started_at": a.started_at or None,
                    "done_at": done.get(a.id),
                }
            )
    return out + cloud.subagents(store, task_id)


def doing_line(does: dict, project) -> str:
    """What an agent does right now, in a few words. No model writes them."""
    what, kind = does["for"], does["kind"]
    if kind == "execute":
        if not what:
            return "Running a command"
        if says := does.get("says"):  # a host from before an update leaves it out
            return says
        command = bare(what)
        for name, commands in (("tests", project.test), ("lint", project.lint)):
            if any(c in command for c in commands):
                return f"Running {name}"
        if says := explain(what):
            return says
        first = " ".join(what.split())
        return f"Running {first if len(first) <= SHORT else first[: SHORT - 1].rstrip() + '…'}"
    if kind in ("read", "edit") and "/" in what:
        return f"{'Reading' if kind == 'read' else 'Editing'} {what.rsplit('/', 1)[1]}"
    return {"search": "Searching", "fetch": "Reading the web"}.get(kind, "Working")


def view_doing(ops: Ops, supervisor: Supervisor, t, s) -> list[dict]:
    """What the lead and its sub-agents do right now. Empty if the runner cannot tell."""
    project = ops.cfg.now.projects.get(t["project"])
    if not s or not project:
        return []
    rows = [("", s["runner_id"])]
    rows += [
        (a.name.partition(": ")[0], a.id)
        for a in supervisor.subagents
        if a.parent == s["runner_id"] and a.state not in FINISHED
    ]
    return [
        {
            "role": role,
            "line": doing_line(does, project),
            "since": does["since"],
            "command": does["for"][:DOING_CHARS] or None if does["kind"] == "execute" else None,
            "recent": [
                {
                    "text": (x.get("text") or x.get("for") or "")[:DOING_CHARS],
                    "command": x.get("kind") == "execute",
                    "line": doing_line(x, project) if x.get("kind") == "execute" else None,
                }
                for x in does["recent"]
            ],
        }
        for role, rid in rows
        if (does := supervisor.doing.get(rid))
    ]


def view_cost(store: Store, supervisor: Supervisor, task_id: int) -> dict | None:
    """What the task's chats cost: the lead first, then each sub-agent. None if none is known."""
    leads = store.sessions(task_id)
    if store.task(task_id)["cloud"]:  # Cursor counts the sub-agents with the lead
        known = [s["cost"] for s in leads if s["cost"] is not None]
        rows = [("Lead", "", s["model"], s["cost"]) for s in leads]
        chats = [dict(zip(("role", "doing", "model", "usd"), r, strict=True)) for r in rows]
        complete = len(known) == len(leads)
        return {"usd": sum(known), "complete": complete, "chats": chats} if known else None
    chats = {s["runner_id"] for s in leads}
    rows = [("Lead", "", s["model"], s["runner_id"]) for s in leads]
    for a in supervisor.subagents:
        if a.parent in chats:
            role, _, doing = a.name.partition(": ")
            rows.append((role, doing, a.model, a.id))
    known = [c for *_, rid in rows if (c := supervisor.costs.get(rid))]
    if not known:
        return None
    return {
        "usd": sum(c.usd for c in known),
        "complete": len(known) == len(rows) and all(c.complete for c in known),
        "chats": [
            {
                "role": role,
                "doing": doing,
                "model": model,
                "usd": c.usd if (c := supervisor.costs.get(rid)) else None,
            }
            for role, doing, model, rid in rows
        ],
    }


def pr_status(t) -> tuple[str, str]:
    """The line for a task whose pull request is what is left."""
    pr = json.loads(t["pr"] or "{}")
    if pr.get("waiting"):  # none is running, but more may still appear
        return "working", "Waiting for checks"
    if "manual" in pr:
        return "waiting", "Pipeline needs a click"
    if "approval" in pr:
        return "waiting", "Needs approval"
    if pr.get("state") == "merged":
        return "working", "Pipeline running"
    if pr.get("state") == "closed":
        return "stopped", "PR closed"
    if pr.get("conflict"):
        return "stopped", "PR conflicts"
    return {
        "running": ("working", "PR checks running"),
        "failed": ("stopped", "PR checks failed"),
        "passed": ("waiting", "Ready to merge"),
        "none": ("waiting", "Ready to merge"),
    }.get(pr.get("checks"), ("working", "PR open"))  # cabana looks at it within half a minute


def agent_status(store: Store, t, items: list) -> tuple[str, str] | None:
    """What the agent does while the task's own line is about an open card."""
    due = store.due(t["id"])
    if any(m["error"] for m in due):
        return "undelivered", "Not delivered, retrying"
    if due:
        return "working", "Sending"
    if not store.busy(t["id"]):
        return None
    # cabana did not start this turn: you wrote in the chat, or the agent is writing its last words.
    if not store.session(t["id"])["turn_open"]:
        said = [m["created_at"] for i in items for m in store.thread(i["id"])]
        said += [i["created_at"] for i in items if i["kind"] != "reminder" or is_reply(i)]
        if said and not older_than(max(said), LAST_WORDS):
            return None
    return "working", "Working"


def working_since(store: Store, t, line: str) -> str | None:
    """When the agent's turn began. None if you started it in the chat itself."""
    s = store.session(t["id"]) if line == "Working" else None
    return s["turn_at"] if s and s["turn_open"] else None


def task_status(store: Store, t, items: list, starting: bool) -> tuple[str, str]:
    """What to show for a task: a status code the page has an icon for, and one line."""
    if t["cancelled"]:
        return "cancelled", "Cancelled"
    if t["state"] == "done":
        return "done", "Done"
    if items:
        if failed := failure(items[0]):
            return "stopped", failed
        if items[0]["kind"] == "push" and json.loads(items[0]["payload"]).get("local"):
            return "need", "Approve merge"
        if items[0]["kind"] == "reminder" and items[0]["payload"]:
            return "need", json.loads(items[0]["payload"])["label"]
        return ITEM_STATUS[items[0]["kind"]]
    due = store.due(t["id"])
    if any(m["error"] for m in due):
        return "undelivered", "Not delivered, retrying"
    if t["state"] in ("waiting", "blocked"):
        reason = f": {t['waiting_on']}" if t["waiting_on"] else ""
        return t["state"], t["state"].capitalize() + reason
    if starting:
        return "working", "Starting"
    if going := [i for i in store.open_items(t["id"]) if automatic(i)]:
        return "working", "Running tests" if testing(going[0]) else "Pushing"
    s = store.session(t["id"])
    if s is None:
        if t["starts_after"]:
            return "waiting", f"Starts after T{t['starts_after']}"
        if t["starts_at"]:
            return "waiting", f"Starts {schedule.text(t)}"
        return "idle", "Not started"
    working = s["turn_open"] or s["status"] == SessionStatus.WORKING
    if due and not working:
        return "working", "Sending"
    if store.pr_open(t["id"]) and (s["closed_at"] or not working):
        return pr_status(t)
    if s["held_at"] and not s["turn_open"]:
        return "idle", "Stopped"
    if s["closed_at"]:
        return "idle", "Chat closed"
    if working:
        return "working", "Working"
    if s["status"] == SessionStatus.UNKNOWN:
        return "idle", "Status unknown"
    return "idle", "Idle"


def open_questions(store: Store, t, line: str) -> int | None:
    """How many the scan of a saved task found. None: it has started, or was not scanned yet."""
    found = scan.lists(store, t) if line == "Not started" else None
    return None if found is None else len(found["open"])


def save_stages(ops: Ops, supervisor: Supervisor) -> None:
    """Note the step each task is at. It is worked out as for the page, so they always agree."""
    store = ops.store
    for t in store.tasks():
        if not store.session(t["id"]):
            continue
        items = sorted(needs_you(store, t["id"]), key=lambda i: (RANK[i["kind"]], i["id"]))
        agent = agent_status(store, t, items) if items else None
        line = (agent or task_status(store, t, items, starting=False))[1]
        steps = steps_of(ops, t, subagents_of(store, supervisor, t["id"]), line)
        store.stage(t["id"], stage_of(steps, line))


def view_task(ops: Ops, supervisor: Supervisor, t, line: str) -> dict:
    """Everything on the task's own page."""
    store = ops.store
    s = store.session(t["id"])
    loaded = s is not None and not s["closed_at"] and s["status"] not in EXITED
    kept = store.events(t["id"], "kept")
    gone = t["cancelled"] and not kept  # its chat was deleted too
    answered = store.answered(t["id"])
    on_cards = {
        p["code"]
        for i in [*answered, *store.open_items(t["id"])]
        for p in store.card_points(i)["decided"] or []
    }
    decisions = [
        (p["at"], {"point": view_points([p])[0], "card": None})
        for p in store.points(t["id"], "decided")
        if p["code"] not in on_cards
    ]
    decisions += [
        (i["answered_at"], {"point": None, "card": view_answered(ops, i)}) for i in answered
    ]
    decisions.sort(key=lambda d: d[0])
    return {
        "id": t["id"],
        "scan": scan.lists(store, t),
        "body": typed.render(t["body"]),
        "text": "\n\n".join(x for x in (t["title"], t["body"]) if x)
        if s is None and t["state"] != "done"
        else None,
        "workflow": t["workflow"],
        "workflow_by": t["workflow_by"],
        "automerge": None if t["automerge"] is None else bool(t["automerge"]),
        "summary": render(t["summary"]) if t["summary"] else "",
        "links": [{"url": x["url"], "note": x["note"]} for x in store.links(t["id"])],
        "files": [attached.about(p) for p in store.added(t["id"])],
        "unsent": [
            {"id": m["id"], "text": m["body"], "state": message_state(store, m)}
            for m in store.notes(t["id"])
            if not m["delivered_at"]
        ],
        "decisions": [d for _, d in reversed(decisions)],  # newest first
        "branch": t["branch"],
        "pr_url": t["pr_url"],
        "merged": ops.merged(t),
        "can_revert": revert.offered(ops, t),
        "kept": kept[-1]["body"] if kept else None,
        "wake_at": t["wake_at"],
        "waiting": f"{t['state'].capitalize()}: {t['waiting_on'] or 'no reason given'}"
        if t["state"] in ("waiting", "blocked")
        else None,
        "chat": None if s is None else "open" if loaded else "closed",
        "chat_url": ops.chat_url(t, s) if s and not gone else None,
        # Where cabana stores this chat. None: it is in the cloud.
        "chat_path": str(chats.folder(ops.cfg.home) / s["runner_id"])
        if s and not t["cloud"]
        else None,
        "doing": view_doing(ops, supervisor, t, s),
        "working": loaded and s["status"] in (SessionStatus.WORKING, SessionStatus.STARTING),
        # There is something to stop: its turn is open, or it works on its own.
        "busy": s is not None
        and not s["closed_at"]
        and (
            bool(s["turn_open"]) or s["status"] in (SessionStatus.WORKING, SessionStatus.STARTING)
        ),
        "model": s and s["model"],
        "agent": s and s["agent"],
        "lead": None if s or t["state"] == "done" else ops.lead(t),
        "steps": steps_of(ops, t, subagents_of(store, supervisor, t["id"]), line),
        "cost": view_cost(store, supervisor, t["id"]),
    }


def all_links(store: Store) -> dict:
    keys = ("id", "url", "note", "title", "project", "created_at")
    return {
        "links": [
            {k: x[k] for k in keys} | {"task": x["task_id"], "name": x["name"] or x["title"]}
            for x in store.find_links()
        ]
    }


def view_completed(ops: Ops, t) -> dict:
    """What a done task shipped. The task's own summary is a note for agents, so it is not here."""
    payload = json.loads(t["payload"] or "{}")
    return {
        "id": t["id"],
        "title": t["title"] or t["name"] or t["task_title"],
        "brief": None if t["brief"] is None else render(t["brief"]),
        "text": t["brief"] or "",  # for search
        "try_it": markdown.renderInline(payload.get("try_it") or "") or None,
        "visual": visual_url(t["id"], t["visual"]),
        "pr_url": url
        if (url := (t["answer"] or "").removeprefix("Approved. ")).startswith("http")
        else None,
        "can_revert": revert.offered(ops, ops.store.task(t["id"])),
    }


def view_settings(now: Settings, home: Path) -> dict:
    """The agent and models of all projects, and of each one."""
    names = agents_known(now)
    rules = automerge.load(home)
    return {
        "agents": [{"id": k, "label": label} for k, label in names.items()],
        "quick": now.quick,  # of every project, by agent
        "cloud": now.cloud,  # by role, and "quick"
        # Whether routine pushes merge without asking. A project without its own has null.
        "automerge": {
            "all": now.automerge,
            "after": now.automerge_after,  # approvals in a row
            "projects": {name: p.automerge for name, p in sorted(now.projects.items())},
            "asks": [says for rule, says in automerge.RULES.items() if rule in rules.asks],
            "own": bool(rules.text),
            "problem": rules.problem,
        },
        "all": {"agent": now.harness, "models": {r: now.models[r] for r in ROLES}},
        # The other agents, for tasks that you switch to one. null: not set yet.
        "others": {a: now.models_on(a) for a in names if a != now.harness},
        "projects": {
            name: {
                "agent": now.harness_for(name),
                "models": now.models_for(name),
                "own": bool(p.harness or p.models),
            }
            for name, p in sorted(now.projects.items())
        },
    }


def settings_of(ops: Ops) -> dict:
    """The settings, and by workflow and project how many pushes you approved in a row."""
    out = view_settings(ops.cfg.now, ops.cfg.home)
    counts = out["automerge"]["counts"] = {}
    for (project, workflow), n in ops.store.streaks().items():
        if workflow and n:
            counts.setdefault(workflow, {})[project] = n
    return out


def view(
    ops: Ops,
    supervisor: Supervisor,
    task_id: int | None = None,
    starting: frozenset[int] = frozenset(),
) -> dict:
    """The queue and the sidebar, plus one task's page when it is open."""
    store, now, site = ops.store, ops.cfg.now, supervisor.site
    agents = {ops.cloud.agent: ops.cloud.label} if site else agents_known(now)
    files = workflows.Catalog(ops.cfg.home)
    asks_all = bool(automerge.load(ops.cfg.home).problem)
    counts = earned.streaks(ops)
    items = sorted(needs_you(store), key=lambda i: (RANK[i["kind"]], i["id"]))
    undelivered = []
    for m in store.pending():
        # A follow-up shows its error in its own card, and a held message waits for you.
        if m["error"] and m["kind"] != "followup" and not Ops.held(store.session(m["task_id"]), m):
            t = store.task(m["task_id"])
            undelivered.append(
                {"task": t["id"], "name": t["name"] or t["title"], "error": m["error"]}
            )
    tasks, detail = [], None
    for t in store.tasks(include_done=True):
        done = t["state"] == "done"
        own = [] if done else [i for i in items if i["task_id"] == t["id"]]
        status, line = task_status(store, t, own, t["id"] in starting)
        agent = agent_status(store, t, own) if own else None
        doing = agent[1] if agent else line
        # Only once it is over, because a running one would send everything again all the time.
        cost = view_cost(store, supervisor, t["id"]) if done else None
        tasks.append(
            {
                "id": t["id"],
                "project": t["project"],
                "name": t["name"] or t["title"],
                "title": t["title"],
                "status": status,
                "line": line,
                "card": bool(own),
                "after": t["starts_after"],
                "at": t["starts_at"],
                "repeats": t["repeats"].split()[0] if t["repeats"] else None,
                "questions": open_questions(store, t, line),
                "agent": agent and {"status": agent[0], "line": agent[1]},
                "working_since": working_since(store, t, doing),
                "cloud": bool(t["cloud"]),
                # Why cabana cannot check on it right now. It tries again by itself.
                "away": supervisor.cloud_errors.get(t["id"]) if t["cloud"] else None,
                # For a moment, a done task has no time yet.
                "done_at": t["done_at"] or (t["updated_at"] if done else None),
                "steps": []
                if done
                else steps_of(ops, t, subagents_of(store, supervisor, t["id"]), doing),
                "cost": cost and {"usd": cost["usd"], "complete": cost["complete"]},
            }
        )
        if t["id"] == task_id:
            detail = view_task(ops, supervisor, t, doing)
    return {
        "runner": {"error": supervisor.error, "checked_at": supervisor.checked_at},
        "projects": sorted(now.projects),
        "agents": agents,
        # Each agent's standard model for each setting. "" is for a task without a project.
        "standards": {
            r: {
                p: {a: (now.models_on(a, p) or {r: ""})[r] for a in agents_known(now)}
                for p in ["", *now.projects]
            }
            for r in ROLES
        },
        "workflows": [
            {
                "name": w.name,
                "label": w.label,
                "description": w.description,
                "auto": w.auto,
                "model": w.model,
                "projects": list(w.projects),
                "steps": plan_of(w, files, now, asks_all, counts),
            }
            for w in files.workflows.values()
        ],
        "workflow_problems": [
            *files.problems,
            *files.unknown_projects(now.projects),
            *(workflows.newer(name) for name in workflows.outdated(ops.cfg.home)),
        ],
        "lead": {"agent": now.harness, "model": now.models["lead"]},
        "quick": {"agent": QUICK_AGENT if config.has_cursor() else None, "models": now.quick},
        "cloud_models": now.cloud,  # by role, and "quick"
        "leads": {
            p: {"agent": now.harness_for(p), "model": now.model(p, "lead")} for p in now.projects
        },
        "repos": {
            name: {"url": url, "forge": p.forge}
            for name, p in now.projects.items()
            if (url := supervisor.repo_urls.get(name))
        },
        "undelivered": undelivered,
        "limits": [dict(x) for x in store.limits()],
        "cloud": ops.cloud.connected(),
        "cloud_agent": {"id": ops.cloud.agent, "label": ops.cloud.label},
        "hosted": site
        and {"login": site.login, "account": site.account, "add_project": site.add_project},
        "cloud_checks": supervisor.cloud_checks,
        "items": [view_item(ops, i) for i in items],
        "tasks": tasks,
        "merges": store.merges(),
        "detail": detail,
    }


class OneAnswer(BaseModel):
    option: str | None = None
    text: str = ""
    files: list[str] = []  # paths on this computer


class Answer(OneAnswer):
    answers: list[OneAnswer] | None = None  # one for each question of a card with several


class Text(BaseModel):
    text: str


class Brief(Text):
    files: list[str] | None = None  # all that the task then has. None: as they are


class Followup(Text):
    question: int | None = None  # its number, on a card with several
    files: list[str] = []


class Note(BaseModel):
    text: str
    now: bool = False  # stop the agent first
    files: list[str] = []


class Lead(BaseModel):
    agent: str
    model: str


class NewTask(BaseModel):
    title: str
    project: str  # empty: saved without one
    name: str = ""
    links: list[str] = []
    files: list[str] = []  # paths on this computer
    mockup: bool = False
    cloud: bool = False  # on its provider's servers
    automerge: bool | None = None  # None: as the settings say
    workflow: str | None = None  # None: the lead chooses
    after: int | None = None  # it starts once this task is done
    at: str | None = None  # or at this time
    repeats: str | None = None  # a name in schedule.REPEATS
    lead: Lead | None = None  # None: the standard model


class Paths(BaseModel):
    paths: list[str]


class PickedAgent(BaseModel):
    agent: str


class PickedWorkflow(BaseModel):
    workflow: str | None  # None: the lead chooses


class After(BaseModel):
    task: int | None  # None: you start it


class At(BaseModel):
    at: str | None  # None: you start it
    repeats: str | None = None


class Assign(BaseModel):
    project: str


class Close(BaseModel):
    state: Literal["waiting", "blocked"] | None = None
    reason: str = ""
    wake: str = ""
    force: bool = False


class Done(BaseModel):
    force: bool = False


class Change(BaseModel):
    option: str | None = None
    options: list[str | None] | None = None  # for several questions. None: keep that answer


class Link(BaseModel):
    url: str
    note: str = ""


class ProjectModels(BaseModel):
    project: str
    agent: str | None = None  # without an agent and models, it uses the ones of all projects
    models: dict[str, str] | None = None


class AllModels(BaseModel):
    agent: str  # the default one
    models: dict[str, dict[str, str]] = {}  # by agent, only those that change
    quick: dict[str, str] = {}  # the same
    cloud: dict[str, str] | None = None


class Automerge(BaseModel):
    project: str | None = None  # None: all projects
    value: StrictBool | Literal["earned"] | None  # None: the project uses what all do


class WorkflowProjects(BaseModel):
    workflow: str
    projects: list[str]  # empty: all


class Repository(BaseModel):
    path: str


class Remote(BaseModel):
    forge: Literal["github", "gitlab"]
    host: str
    name: str


class Identity(BaseModel):
    name: str
    email: str


class GitLab(BaseModel):
    host: str
    token: str = ""


class Key(BaseModel):
    key: str


class NewProject(BaseModel):
    path: str
    name: str
    base: str
    forge: Literal["github", "gitlab"] | None = None  # without these, `origin` decides
    host: str | None = None
    test: list[str] = []
    lint: list[str] = []
    setup: list[str] = []


def split_text(text: str) -> tuple[str, str]:
    """A task's title and body. The first line names the task until it has a short name."""
    title, _, rest = text.strip().partition("\n")
    return title, rest.strip()


def version() -> str:
    """Changes with the built page, so an open one can tell that it is old."""
    built = b"".join((STATIC / name).read_bytes() for name in ("app.js", "style.css"))
    return hashlib.sha256(built).hexdigest()[:12]


def create_app(supervisor: Supervisor) -> FastAPI:
    cfg, runner, site = supervisor.ops.cfg, supervisor.ops.runner, supervisor.site
    # Where the page is reached, by the host that its requests name.
    origins = {h: f"http://{h}" for h in (f"127.0.0.1:{cfg.port}", f"localhost:{cfg.port}")}
    if site:
        origins = {site.host: site.address}
    local = frozenset(origins)
    phone = None if site else Phone(cfg.home, cfg.port)
    starting, starting_lock = supervisor.starting.tasks, supervisor.starting.lock
    page = version()
    # Read only once, because a pull can change the checkout under this process.
    commit = None if site else update.commit()
    jobs = onboard.Jobs(cfg, runner)
    apps: list[list[int]] = []  # one per open Dock app page: the items it still has to show

    def working(request: Request) -> Iterator[None]:
        """An update restarts cabana only when no action is under way. Reading may be cut off."""
        if request.method in ("GET", "HEAD"):
            yield
            return
        with locked(cfg.home, "work", shared=True):
            yield

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, dependencies=[Depends(working)])

    def at_the_computer(request: Request) -> None:
        if request.headers.get("host") not in local:
            raise HTTPException(403, "You can do this only on the computer itself.")

    # What reads or changes this computer, so a hosted cabana has none of it. Your phone has only
    # what is in `near`.
    near = APIRouter()
    here = APIRouter(dependencies=[Depends(at_the_computer)])

    @contextmanager
    def opened() -> Iterator[Ops]:
        """Each request gets its own database connection. The supervisor's stays its own."""
        store = Store(cfg.home / "cabana.db")
        try:
            yield Ops(cfg, store, runner, supervisor.ops.cloud, supervisor.ops.pipeline)
        finally:
            store.db.close()

    def written(ops: Ops, task_id: int, body: OneAnswer | Followup | Note) -> str:
        """What you wrote, with the files you added to it."""
        if body.files and ops.store.task(task_id)["cloud"]:
            raise CabanaError(NOT_IN_CLOUD)
        return attached.below(body.text.strip(), body.files)

    @contextmanager
    def listed(shows: list[int]) -> Iterator[None]:
        apps.append(shows)
        try:
            yield
        finally:
            apps[:] = [s for s in apps if s is not shows]

    # `task` is the task page the browser has open, if any.
    def shown(ops: Ops, task: int | None) -> dict:
        state = view(ops, supervisor, task, frozenset(starting)) | all_links(ops.store)
        return state | {"update": update.state(cfg.home), "version": page}

    @app.middleware("http")
    async def only_this_page(request: Request, call_next):
        # A site you visit can send requests here, and with DNS rebinding can read replies.
        host = request.headers.get("host")
        access = phone and phone.access  # one reading, because it can be turned off meanwhile
        if host in origins:
            origin = origins[host]
        elif access and host == access.host:
            if problem := phone.refuses(request.headers):
                return JSONResponse({"detail": problem}, 403)
            origin = access.origin
        else:
            return JSONResponse({"detail": "Unknown host."}, 403)
        if request.method not in ("GET", "HEAD") and request.headers.get("origin") != origin:
            return JSONResponse({"detail": "Unknown origin."}, 403)
        response = await call_next(request)
        response.headers.setdefault("Content-Security-Policy", PAGE_CSP)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-cache"
        return response

    @app.exception_handler(CabanaError)
    async def refused(_: Request, e: CabanaError):
        return JSONResponse({"detail": str(e)}, 409)

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/files/{folder}/{name}")
    def visual(folder: str, name: str):
        if not re.fullmatch(r"T\d+", folder) or not re.fullmatch(
            r"Q\d+(-q\d+)?(-([a-d]|(proof-)?\d+))?\.(html|png|svg)", name
        ):
            raise HTTPException(404)
        path = cfg.home / "files" / folder / name
        if not path.is_file():
            if gone := deleted(path.parent, name):
                return gone
            raise HTTPException(404)
        if path.suffix == ".html":
            body = framed(path.read_text(errors="replace")).encode()
        else:
            body = path.read_bytes()
        return Response(
            body, media_type=TYPES[path.suffix], headers={"Content-Security-Policy": VISUAL_CSP}
        )

    @app.get("/api/stream")
    async def stream(request: Request, task: int | None = None, app: bool = False):
        away = phone and request.headers.get("host") not in local

        async def states():
            last, quiet = None, 0
            shows: list[int] = []
            with opened() as ops, listed(shows) if app else nullcontext():
                while not away or not phone.refuses(request.headers):  # it can be turned off
                    while shows:
                        yield f"event: show\ndata: {shows.pop(0)}\n\n"
                    state = json.dumps(shown(ops, task))
                    if state != last:
                        last, quiet = state, 0
                        yield f"data: {state}\n\n"
                    elif quiet >= KEEPALIVE_TICKS:
                        quiet = 0
                        yield ": still here\n\n"
                    quiet += 1
                    await asyncio.sleep(STREAM_SECONDS)

        return StreamingResponse(states(), media_type="text/event-stream")

    @app.post("/api/items/{item_id}/show")
    async def show(item_id: int):
        """A notification was clicked. Opening its address would reload the Dock app's page."""
        for shows in apps:
            shows.append(item_id)
        return {"shown": bool(apps)}

    # Not in the stream, which sends everything again on each change.
    @app.get("/api/completed")
    def completed():
        with opened() as ops:
            return [view_completed(ops, t) for t in ops.store.completed()]

    # Every action returns the new state, so the page does not wait for the stream.
    @app.post("/api/items/{item_id}/answer")
    def answer(item_id: int, body: Answer, task: int | None = None):
        with opened() as ops:
            item = ops.store.item(item_id)
            text = written(ops, item["task_id"], body)
            if body.option:
                if body.option not in [o["key"] for o in json.loads(item["options"])]:
                    raise CabanaError(f"Q{item_id} has no option {body.option}.")
                text = f"{prompts.option_text(item, body.option)}\n\n{text}".strip()
            each = (
                None
                if body.answers is None
                else [
                    {"option": a.option, "text": written(ops, item["task_id"], a)}
                    for a in body.answers
                ]
            )
            ops.answer(item_id, text, each)
            about = json.loads(ops.store.item(item_id)["payload"] or "{}")
            return shown(ops, task) | {"lost": [x] if (x := about.get("lost")) else []}

    @app.post("/api/items/{item_id}/followup")
    def followup(item_id: int, body: Followup, task: int | None = None):
        with opened() as ops:
            text = written(ops, ops.store.item(item_id)["task_id"], body)
            ops.followup(item_id, text, body.question)
            return shown(ops, task)

    @app.post("/api/items/{item_id}/dismiss")
    def dismiss(item_id: int, task: int | None = None):
        with opened() as ops:
            ops.dismiss(item_id)
            return shown(ops, task)

    @app.post("/api/items/{item_id}/undo")
    def undo_answer(item_id: int, task: int | None = None):
        with opened() as ops:
            undo.undo(ops, item_id)
            return shown(ops, task)

    @app.post("/api/items/{item_id}/change")
    def change_answer(item_id: int, body: Change, task: int | None = None):
        with opened() as ops:
            undo.change(ops, item_id, body.option, body.options)
            return shown(ops, task)

    @app.post("/api/tasks/{task_id}/resume")
    def resume(task_id: int, task: int | None = None):
        with opened() as ops:
            ops.resume(task_id)
            return shown(ops, task)

    @app.post("/api/tasks/{task_id}/continue")
    def continue_on(task_id: int, body: PickedAgent, task: int | None = None):
        with opened() as ops:
            takeover.start(ops, task_id, body.agent)
            return shown(ops, task)

    @app.post("/api/items/{item_id}/approve")
    def approve(item_id: int, task: int | None = None):
        with opened() as ops:
            ops.approve(item_id)
            return shown(ops, task) | {"reached": earned.reached(ops, item_id)}

    @app.post("/api/items/{item_id}/finish")
    def finish(item_id: int, task: int | None = None):
        with opened() as ops:
            item = ops.store.item(item_id)
            if item["state"] != "open" or item["kind"] != "finished":
                raise CabanaError(f"Q{item_id} is not open finished work.")
            # The agent has reported, so at most this cuts off its closing message.
            ops.done(item["task_id"], force=True)
            return shown(ops, task)

    @app.post("/api/tasks")
    def new(body: NewTask, task: int | None = None):
        body.cloud = body.cloud or site is not None
        with opened() as ops:
            if body.project:
                cfg.project(body.project)
            if body.workflow:
                files = workflows.Catalog(cfg.home)
                files.workflow(body.workflow)  # refuses an unknown one
                files.check_project(body.workflow, body.project)
            if body.cloud:
                if body.files:
                    raise CabanaError(NOT_IN_CLOUD)
                cloud.ready(ops, body.project)
                workflows.Catalog(cfg.home).check_cloud(body.workflow)
            with ops.store.tx():
                title, rest = split_text(body.title)
                extra = "Show me a mockup before you build." if body.mockup else ""
                text = "\n\n".join(x for x in (rest, extra) if x)
                task_id = ops.store.new_task(
                    *(title, body.project, text),
                    name=body.name,
                    workflow=body.workflow,
                    cloud=body.cloud,
                    automerge=body.automerge,
                )
                for url in body.links:
                    ops.store.add_link(task_id, url)
                attached.add(ops.store, task_id, body.files)
                if body.lead:
                    ops.pick_lead(task_id, body.lead.agent, body.lead.model)
                ops.check_skills(task_id)
                if body.after is not None:
                    after.choose(ops, task_id, body.after)
                elif body.at is not None:
                    schedule.choose(ops, task_id, body.at, body.repeats)
            return shown(ops, task) | {"created": task_id}

    @app.post("/api/tasks/{task_id}/lead")
    def lead(task_id: int, body: Lead, task: int | None = None):
        with opened() as ops, starting_lock:
            if task_id in starting:
                raise CabanaError(f"T{task_id} is already starting.")
            with ops.store.tx():
                ops.pick_lead(task_id, body.agent, body.model)
            return shown(ops, task)

    @app.post("/api/tasks/{task_id}/text")
    def edit_text(task_id: int, body: Brief, task: int | None = None):
        with opened() as ops, starting_lock:
            if task_id in starting:
                raise CabanaError(f"T{task_id} is already starting.")
            with ops.store.tx():
                ops.describe(task_id, *split_text(body.text))
                if body.files and ops.store.task(task_id)["cloud"]:
                    raise CabanaError(NOT_IN_CLOUD)
                if body.files is not None:
                    attached.replace(ops.store, task_id, body.files)
            return shown(ops, task)

    @app.post("/api/tasks/{task_id}/workflow")
    def pick_workflow(task_id: int, body: PickedWorkflow, task: int | None = None):
        with opened() as ops, starting_lock:
            if task_id in starting:
                raise CabanaError(f"T{task_id} is already starting.")
            with ops.store.tx():
                ops.pick_workflow(task_id, body.workflow)
            return shown(ops, task)

    @app.post("/api/tasks/{task_id}/after")
    def start_after(task_id: int, body: After, task: int | None = None):
        with opened() as ops, starting_lock:
            if task_id in starting:
                raise CabanaError(f"T{task_id} is already starting.")
            with ops.store.tx():
                after.choose(ops, task_id, body.task)
            return shown(ops, task)

    @app.post("/api/tasks/{task_id}/at")
    def start_at(task_id: int, body: At, task: int | None = None):
        with opened() as ops, starting_lock:
            if task_id in starting:
                raise CabanaError(f"T{task_id} is already starting.")
            with ops.store.tx():
                schedule.choose(ops, task_id, body.at, body.repeats)
            return shown(ops, task)

    @app.post("/api/tasks/{task_id}/project")
    def assign(task_id: int, body: Assign, task: int | None = None):
        with opened() as ops:
            dropped = ops.assign(task_id, body.project)
            return shown(ops, task) | {"dropped": dropped}

    @app.post("/api/tasks/{task_id}/questions")
    def ask_open(task_id: int, task: int | None = None):
        return start(task_id, task, settle=True)

    @app.post("/api/tasks/{task_id}/start")
    def start_now(task_id: int, task: int | None = None):
        return start(task_id, task)

    def start(task_id: int, task: int | None, settle: bool = False) -> dict:
        if not supervisor.starting.claim(task_id):
            raise CabanaError(f"T{task_id} is already starting.")
        try:
            with opened() as ops:
                ops.start(task_id, settle)
        finally:
            supervisor.starting.drop(task_id)
        with opened() as ops:
            return shown(ops, task)

    @app.post("/api/limits/dismiss")
    def dismiss_limit(body: Lead, task: int | None = None):
        with opened() as ops:
            ops.store.drop_limit(body.agent, body.model)
            return shown(ops, task)

    @app.post("/api/tasks/{task_id}/close")
    def close(task_id: int, body: Close, task: int | None = None):
        with opened() as ops:
            if body.wake and not body.state:
                raise CabanaError("A reminder needs a waiting or blocked task.")
            if task_id in starting:
                raise CabanaError(f"T{task_id} is still starting.")
            reason = body.reason.strip() or None
            ops.close(task_id, body.state, reason, body.wake or None, body.force)
            return shown(ops, task)

    @app.post("/api/tasks/{task_id}/done")
    def done(task_id: int, body: Done, task: int | None = None):
        with opened() as ops:
            if task_id in starting:
                raise CabanaError(f"T{task_id} is still starting.")
            ops.done(task_id, force=body.force)
            return shown(ops, task)

    @app.post("/api/tasks/{task_id}/delete")
    def delete(task_id: int, task: int | None = None):
        with opened() as ops, starting_lock:
            if task_id in starting:
                raise CabanaError(f"T{task_id} is already starting.")
            ops.delete(task_id)
            return shown(ops, task)

    @app.post("/api/tasks/{task_id}/cancel")
    def cancel(task_id: int, task: int | None = None):
        with opened() as ops:
            if task_id in starting:
                raise CabanaError(f"T{task_id} is still starting.")
            ops.cancel(task_id)
            return shown(ops, task)

    @app.post("/api/tasks/{task_id}/message")
    def message(task_id: int, body: Note, task: int | None = None):
        with opened() as ops:
            sent = ops.note(task_id, written(ops, task_id, body))
            if body.now:
                with suppress(CabanaError):  # it is saved, and the page shows what became of it
                    ops.send_now(sent)
            return shown(ops, task)

    @app.post("/api/tasks/{task_id}/stop")
    def stop(task_id: int, task: int | None = None):
        with opened() as ops:
            ops.stop(task_id)
            return shown(ops, task)

    @app.post("/api/messages/{message_id}/unsend")
    def unsend(message_id: int, task: int | None = None):
        with opened() as ops:
            ops.unsend(message_id)
            return shown(ops, task)

    @app.post("/api/messages/{message_id}/now")
    def send_now(message_id: int, task: int | None = None):
        with opened() as ops:
            ops.send_now(message_id)
            return shown(ops, task)

    @app.post("/api/tasks/{task_id}/merge")
    def merge(task_id: int, task: int | None = None):
        with opened() as ops:
            ops.merge(task_id)
            return shown(ops, task)

    @app.post("/api/tasks/{task_id}/revert")
    def take_back(task_id: int, task: int | None = None):
        with opened() as ops:
            lost = revert.revert(ops, task_id)
            return shown(ops, task) | {"lost": lost}

    @app.post("/api/tasks/{task_id}/retry")
    def retry(task_id: int, task: int | None = None):
        with opened() as ops:
            ops.store.retry_now(task_id)
            return shown(ops, task)

    @app.post("/api/tasks/{task_id}/links")
    def link(task_id: int, body: Link, task: int | None = None):
        with opened() as ops:
            ops.store.add_link(task_id, body.url.strip(), body.note.strip())
            return shown(ops, task)

    @app.get("/api/settings")
    def settings():
        cfg.reload()
        with opened() as ops:
            return settings_of(ops)

    # Before the next one, which would take "cloud" for an agent.
    @app.get("/api/models/cloud")
    def cloud_models():
        return supervisor.ops.cloud.models()

    @near.get("/api/version")
    def running():
        return {"commit": commit, "name": update.name(commit) if commit else None}

    @near.get("/api/models/{agent}")
    def models(agent: str):
        return runner.models(agent)

    @app.post("/api/settings")
    def save(body: AllModels, task: int | None = None):
        if site:  # no other models are used
            body = AllModels(agent=cfg.now.harness, cloud=body.cloud)
        save_all(cfg.home, body.agent, body.models, body.quick, body.cloud)
        cfg.reload()
        with opened() as ops:
            return shown(ops, task) | {"settings": settings_of(ops)}

    @app.post("/api/settings/automerge")
    def set_automerge(body: Automerge, task: int | None = None):
        save_automerge(cfg.home, body.project, body.value)
        cfg.reload()
        with opened() as ops:
            return shown(ops, task) | {"settings": settings_of(ops)}

    @app.post("/api/settings/workflow")
    def set_workflow(body: WorkflowProjects, task: int | None = None):
        cfg.reload()
        workflows.save_projects(cfg.home, body.workflow, body.projects, cfg.projects)
        with opened() as ops:
            return shown(ops, task)

    @here.post("/api/settings/workflows/open")
    def open_workflows(task: int | None = None):
        folder = cfg.home / "workflows"
        folder.mkdir(parents=True, exist_ok=True)
        if problem := notify.attempt(["open", str(folder)]):
            raise CabanaError(f"Could not open the folder. {problem}")
        with opened() as ops:
            return shown(ops, task)

    @near.post("/api/settings/project")
    def save_project(body: ProjectModels, task: int | None = None):
        save_models(cfg.home, body.project, body.agent, body.models)
        cfg.reload()
        with opened() as ops:
            return shown(ops, task) | {"settings": settings_of(ops)}

    # What you add to a new task. These return it, and the task is made with the paths.
    @near.post("/api/files")
    async def keep_file(name: str, request: Request):
        with opened() as ops:
            return await attached.save(cfg.home, ops.store, name, request.stream())

    @here.post("/api/files/find")
    def find_files(body: Paths):
        with opened() as ops:
            return attached.find(cfg.home, ops.store, body.paths)

    @here.post("/api/files/pick")
    def pick_files():
        picked = attached.pick()
        with opened() as ops:
            return attached.find(cfg.home, ops.store, picked)

    @here.get("/api/repositories")
    def repositories():
        cfg.reload()
        return projects.nearby(cfg)

    @here.get("/api/repositories/remote")
    def remote_repositories():
        return onboard.repositories(cfg)

    @here.post("/api/repositories/clone")
    def clone(body: Remote):
        return projects.clone(cfg, body.forge, body.host, body.name.strip())

    # The setup page. The first asks every tool, the second is quick enough to repeat.
    @here.get("/api/setup")
    def setup():
        cfg.reload()
        at_cursor = {"cloud": supervisor.ops.cloud.connected()}
        return onboard.state(cfg, runner) | at_cursor | {"jobs": jobs.view()}

    @here.get("/api/setup/jobs")
    def setup_jobs():
        return jobs.view()

    @here.post("/api/setup/agent/{agent}")
    def setup_agent(agent: str):
        jobs.agent(agent)
        return jobs.view()

    @here.post("/api/setup/github")
    def setup_github():
        jobs.github()
        return jobs.view()

    @here.post("/api/setup/gitlab")
    def setup_gitlab(body: GitLab):
        jobs.gitlab(body.host, body.token)
        return jobs.view()

    # Checked and saved at once. The page never gets it back.
    @here.post("/api/setup/cloud")
    def setup_cloud(body: Key):
        supervisor.ops.cloud.connect(body.key)
        return jobs.view()

    @here.post("/api/setup/cloud/remove")
    def setup_cloud_remove():
        supervisor.ops.cloud.disconnect()
        return jobs.view()

    @here.post("/api/setup/cancel/{step}")
    def setup_cancel(step: str):
        jobs.cancel(step)
        return jobs.view()

    @here.post("/api/setup/git")
    def setup_git(body: Identity):
        onboard.save_identity(body.name, body.email)
        return jobs.view()

    @here.post("/api/setup/notifications")
    def setup_notifications():
        onboard.allow_notifications()
        return jobs.view()

    @here.get("/api/phone")
    def phone_state():
        return phone.view()

    @here.post("/api/phone/on")
    def phone_on(again: bool = False):
        return phone.turn_on(again)

    @here.post("/api/phone/off")
    def phone_off():
        return phone.turn_off()

    # Changes nothing, but runs Git in the given folder, so other sites must not reach it.
    @here.post("/api/projects/check")
    def check_repository(body: Repository):
        return projects.check(cfg, body.path.strip())

    @here.post("/api/projects")
    def add_project(body: NewProject, task: int | None = None):
        projects.add(
            *(cfg, body.path, body.name.strip(), body.base.strip(), body.forge),
            (body.host or "").strip(),
            test=body.test,
            lint=body.lint,
            setup=body.setup,
        )
        with opened() as ops:
            return shown(ops, task)

    if not site:
        app.include_router(near)
        app.include_router(here)
    app.mount("/static", StaticFiles(directory=STATIC))
    return app


def run(supervisor: Supervisor, sock: socket.socket) -> None:
    config = uvicorn.Config(create_app(supervisor), log_level="warning")
    uvicorn.Server(config).run(sockets=[sock])
