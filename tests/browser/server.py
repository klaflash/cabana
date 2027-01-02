"""cabana with a fake runner and a fake GitHub, for the browser tests and for working on the UI.

Run it by hand with `uv run python tests/browser/server.py [--port N] [--static FOLDER] [--new]`. It uses a
temporary folder and never touches ~/.cabana or a real repository.
"""

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from conftest import FakeRunner, sh

from cabana import cloud, config, forge, onboard, prompts, robot, scan
from cabana.config import CabanaError
from cabana.ops import Ops
from cabana.runner.base import Cost, Model, SessionStatus, Subagent
from cabana.runner.cursor_cloud import CursorCloud, KeyRefused
from cabana.store import Store
from cabana.supervisor import Supervisor
from cabana.web import app as web
from cabana.workflows import Step

DEV_PORT = 4399  # ui/vite.config.ts sends its API requests here
PR = "https://example.com/pull/7"
CONFIG = """\
# kept by every save
[server]
port = {port}

[runner]
harness = "cursor"

[models]
lead = "m-lead"
cheap = "m-cheap"
strong = "m-strong"
review = "m-review"

[projects.app]
path = {repo}
test = ["true"]

[projects.website]
path = {repo}
"""
# A computer without any agent, GitHub or GitLab. Each tool notes its login in a file.
FAKE_TOOLS = {
    "brew": """for last; do :; done
case $last in claude-code) last=claude ;; cursor-cli) last=cursor-agent ;; esac
cp "$FAKES/spare/$last" "$FAKES/bin/$last"
[ $last != node ] || cp "$FAKES/spare/npm" "$FAKES/bin/npm"
""",
    "node": "echo v22.1.0",
    "npm": """mkdir -p node_modules/.bin
touch node_modules/.bin/claude-agent-acp node_modules/.bin/codex-acp""",
    "open": 'echo "$*" >>"$FAKES/opened"',
    "cursor-agent": """case $1 in
status) [ -e "$FAKES/cursor" ] && echo "Logged in as me" || echo "Not logged in" ;;
login) echo "Open a browser and navigate to this link: https://cursor.example/login"
  wait_for_you; touch "$FAKES/cursor" ;;
esac""",
    "claude": """case $2 in
status) [ -e "$FAKES/claude" ] && echo '{"loggedIn": true}' || echo '{"loggedIn": false}' ;;
login) echo "If the browser didn't open, visit: https://claude.example/login"
  wait_for_you; touch "$FAKES/claude" ;;
esac""",
    "codex": """[ "$2" != status ] || { [ -e "$FAKES/codex" ]; exit; }
echo "The account has no plan" >&2; exit 1""",
    "gh": """case "$1 $2" in
"auth status") [ -e "$FAKES/gh" ] ;;
"auth login") echo "! First copy your one-time code: AB12-CD34"
  echo "Open this URL to continue in your web browser: https://github.example/login/device"
  wait_for_you; touch "$FAKES/gh" ;;
"api user") echo '{"id": 7, "login": "sam", "name": "Sam Lee"}' ;;
"api --hostname") echo '[{"full_name": "sam/recipes"}, {"full_name": "team/site"}]' ;;
"repo clone") [ "$3" != team/site ] || { echo "Repository not found" >&2; exit 1; }
  git init -q -b main "$4"
  git -C "$4" -c user.name=t -c user.email=t@example.com commit -q --allow-empty -m x
  git -C "$4" remote add origin "https://github.com/$3.git" ;;
esac""",
    "glab": """case "$1 $2" in
"auth status") [ ! -e "$FAKES/glab" ] || sed "s/.*/Logged in to & as sam/" "$FAKES/glab" ;;
"auth login") read -r token; [ "$token" != good ] || echo "$4" >>"$FAKES/glab" ;;
"api --hostname") echo '[{"path_with_namespace": "kitchen/menu"}]' ;;
esac""",
}
WAIT = 'wait_for_you() { sleep "${FAKE_SLEEP:-0}"; until [ -e "$FAKES/go" ]; do sleep .05; done; }'


def new_computer(folder: Path) -> dict[str, str]:
    """Writes the tools and returns the environment to find them in. Logins wait for a file `go`."""
    for name in ("bin", "spare", "me"):
        (folder / name).mkdir(parents=True)
    for name, body in FAKE_TOOLS.items():
        path = folder / ("bin" if name in ("brew", "open") else "spare") / name
        path.write_text(f"#!/bin/bash\n{WAIT}\n{body}\n")
        path.chmod(0o755)
    path = f"{folder / 'bin'}:/usr/bin:/bin"
    return {"PATH": path, "HOME": str(folder / "me"), "FAKES": str(folder)}


EFFORTS = {"low": "Low", "medium": "Medium", "high": "High", "xhigh": "Extra High", "max": "Max"}
CATALOG = {
    "cursor": [
        Model("auto", "Auto", []),  # first, like Cursor's own list
        *(Model(f"m-{r}", f"Fake {r}", []) for r in config.ROLES),
        *(
            Model(f"claude-{name}-5-6-{e}", f"Claude {name.capitalize()} 5.6 {label}", [])
            for name in ("opus", "sonnet")
            for e, label in EFFORTS.items()
        ),
        *(Model(f"grok-4.7-{e}", f"Grok 4.7 {EFFORTS[e]}", []) for e in ("low", "high")),
        *(Model(f"other-{n}", f"Other model {n}", []) for n in range(400)),  # as many as Cursor
    ],
    "claude-code": [
        Model("claude-haiku-4-5", "Claude Haiku 4.5", []),
        Model("claude-opus-5-6", "Claude Opus 5.6", list(EFFORTS)),
        Model("claude-sonnet-5-6", "Claude Sonnet 5.6", list(EFFORTS)),
        Model("claude-sonnet-4-6", "Claude Sonnet 4.6", ["low", "medium", "high"]),
    ],
    "codex": [
        Model("gpt-6.2-astra", "GPT-6.2-Astra", [*EFFORTS, "ultra"]),
        Model("gpt-6.2-sol", "GPT-6.2-Sol", [*EFFORTS, "ultra"]),
    ],
}


def ago(**kw) -> str:
    return (datetime.now(UTC) - timedelta(**kw)).isoformat()


class FakeForge:
    """Set `error` to make the next calls fail."""

    def __init__(self):
        self.error, self.state, self.checks, self.merged = None, "open", "running", []
        self.conflict = False

    def _up(self):
        if self.error:
            raise CabanaError(self.error)

    def find_pr(self, branch):
        return None

    def create_pr(self, branch, base, title, body):
        self._up()
        return PR

    def update_pr(self, url, title, body):
        self._up()

    def status(self, url):
        at = ago() if self.merged else None
        return forge.PrStatus(self.state, "", self.checks, at, conflict=self.conflict)

    def merge(self, url, commit):
        self._up()
        self.merged.append(commit)
        self.state = "merged"

    def failed_logs(self, name, url):
        return []


class FakeCloud(CursorCloud):
    """Cursor's cloud, without its key, its agents or the Keychain."""

    def __init__(self):
        super().__init__(lambda: self.saved)
        self.saved = None

    def check(self, key):
        if not key.startswith("good"):
            raise KeyRefused("Cursor does not accept this API key.")

    def models(self):
        return [
            Model("grok-4.7", "Grok 4.7", ["low", "medium", "high"], "medium"),
            Model("composer-3", "Composer 3", []),
        ]

    def connect(self, key):
        self.check(key)
        self.saved = self.known = key

    def disconnect(self):
        self.saved = self.known = None

    def stop(self, agent_id):
        pass

    def cost(self, agent_id):
        return Cost(0.63, True)


def start_in_cloud(ops: Ops, task_id: int, text: str | None = None) -> str:
    """Like the real one, without GitHub."""
    agent = f"bc-{task_id}"
    model = ops.lead(ops.store.task(task_id))["model"]
    s = ops.store.add_session(task_id, agent, model, ops.cloud.agent)
    ops.store.set("session", s, run_id="run-1", status=SessionStatus.WORKING)
    ops.store.set("task", task_id, branch=ops.branch_name(ops.store.task(task_id)))
    return agent


class World:
    """One cabana with its own folder, database and port."""

    def __init__(self, folder: Path, port: int = 0, projects=True):
        self.sock = socket.create_server(("127.0.0.1", port))
        self.port = self.sock.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.folder, self.repo = folder, folder / "repo"
        self.repo.mkdir()
        sh("git", "init", "-b", "main", cwd=self.repo)
        sh(
            *("git", "-c", "user.email=t@example.com", "-c", "user.name=t"),
            *("commit", "--allow-empty", "-m", "x"),
            cwd=self.repo,
        )
        # Only its presence matters. Without a remote, approving merges into the local branch.
        sh("git", "remote", "add", "origin", str(folder / "remote.git"), cwd=self.repo)
        home = folder / "home"
        home.mkdir()
        text = CONFIG.format(port=self.port, repo=json.dumps(str(self.repo)))
        (home / "config.toml").write_text(text if projects else text.split("[projects.")[0])
        cfg = config.load(home)
        self.store = Store(cfg.home / "cabana.db")
        self.runner, self.forge = FakeRunner(), FakeForge()
        self.runner.catalog = dict(CATALOG)
        self.cloud = FakeCloud()
        self.ops = Ops(cfg, self.store, self.runner, self.cloud)
        self.sup = Supervisor(self.ops)
        self.server = None

    def use_fakes(self, replace) -> None:
        """`replace(object, name, value)` puts the fake forge in place, like monkeypatch.setattr."""
        replace(config, "has_cursor", lambda: True)  # also run by hand, without conftest.py
        replace(config, "check_cursor", lambda: None)
        replace(cloud, "start", start_in_cloud)
        replace(cloud, "address", lambda project: "https://github.com/me/app")
        replace(forge, "forge_for", lambda project: self.forge)
        replace(forge, "push", lambda repo, commit, branch: self.forge._up())
        if self.ops.cfg.now.projects:  # never this computer's own accounts
            none = {"repositories": [], "accounts": [], "problems": []}
            replace(onboard, "repositories", lambda cfg: none)
        if folder := os.environ.get("CABANA_STATIC"):
            replace(web, "STATIC", Path(folder).resolve())

    def serve(self) -> None:
        if self.sock is None:
            self.sock = socket.create_server(("127.0.0.1", self.port))
        server = uvicorn.Config(
            web.create_app(self.sup), log_level="critical", timeout_graceful_shutdown=0
        )
        self.server = uvicorn.Server(server)
        self.thread = threading.Thread(
            target=self.server.run, kwargs={"sockets": [self.sock]}, daemon=True
        )
        self.thread.start()
        while not self.server.started:
            time.sleep(0.01)

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(10)
        self.sock.close()
        self.sock = None

    def beside(self, name: str, origin: str | None = None, branch="main") -> Path:
        """A repository beside the project's own, which "Add project" offers."""
        path = self.folder / name
        path.mkdir()
        sh("git", "init", "-b", branch, cwd=path)
        who = ("-c", "user.email=t@example.com", "-c", "user.name=t")
        sh("git", *who, "commit", "--allow-empty", "-m", "x", cwd=path)
        if origin:
            sh("git", "remote", "add", "origin", origin, cwd=path)
        return path

    # what an agent would do

    def task(self, title="Add login", name="Login", project="app", start=True, **kw) -> int:
        t = self.store.new_task(title, project, name=name, **kw)
        if start:
            self.ops.start(t)
        return t

    def scanned(self, task: int, open=(), decided=(), waits=()) -> int:
        """What the light scan found in a saved task."""
        found = {"open": [{"text": x} for x in open], "decided": list(decided)}
        with self.store.tx():
            scan.save(
                self.store, self.store.task(task), found | {"waits": [{"text": x} for x in waits]}
            )
        return task

    def ask(
        self, task: int, title="Which store?", labels=("SQLite", "Postgres"), visuals=(), **changes
    ) -> int:
        options = [
            {"key": k, "label": x, "detail": f"About {k}"}
            for k, x in zip("abcd", labels, strict=False)
        ]
        for o, html in zip(options, visuals, strict=False):
            path = self.folder / f"{o['key']}.html"
            path.write_text(html)
            o["visual"] = str(path)
        q = {
            "title": title,
            "brief": "Pick **one**.",
            "options": options,
            "recommend": "a",
            "undo": "Easy to undo.",
            "risks": [],
            "decided": [],
            "summary": "Half done.",
        }
        return self.ops.ask(task, json.dumps(q | changes))

    def ask_several(self, task: int, *questions: dict, title="How should sessions work?") -> int:
        """One card with several questions. Each has two options, and `a` is recommended."""
        options = [
            {"key": k, "label": x, "detail": f"About {k}"} for k, x in (("a", "Yes"), ("b", "No"))
        ]
        one = {"brief": "Pick **one**.", "options": options, "recommend": "a", "undo": "Easy."}
        asked = [one | {"risks": []} | q for q in questions]
        card = {"title": title, "questions": asked, "decided": [], "summary": "Half done."}
        return self.ops.ask(task, json.dumps(card))

    def request_push(self, task: int, title="feat: add login", risks=(), **payload) -> int:
        """Like `cabana request-push`, without a worktree and its test run."""
        branch = self.store.task(task)["branch"]
        sh("git", "branch", "--force", branch, "main", cwd=self.repo)
        commit = subprocess.check_output(
            ["git", "rev-parse", "main"], cwd=self.repo, text=True
        ).strip()
        facts = {"commit": commit, "checks": ["Tests", "Lint"], "files": 3, "added": 40}
        payload["risks"] = [self.store.add_point(task, "risk", r) for r in risks]
        self.store.end_turn(task)
        return self.store.add_item(
            task,
            "push",
            title,
            "Adds a login page.",
            payload=json.dumps(facts | {"removed": 2, "before_merge": ""} | payload),
        )

    def workflow(self, name: str, *steps: str, projects=(), text="Check the lock files") -> None:
        """A workflow file of your own. Write it before the page opens or the task starts."""
        folder = self.ops.cfg.home / "workflows"
        folder.mkdir(exist_ok=True)
        lines = [f"description: {text}"]
        for key, values in (("projects", projects), ("steps", steps)):
            lines += [f"{key}:", *(f"  - {v}" for v in values)] if values else []
        header = "\n".join(lines)
        (folder / f"{name}.md").write_text(f"---\n{header}\n---\nDo it.\n")

    def ran(self, task: int, step: str, command: str, passed: bool) -> None:
        """Like `cabana check`, without a worktree and the command."""
        run = {"step": step, "command": command, "passed": passed, "commits": {}, "output": ""}
        self.store.event(task, "check", json.dumps(run))

    def failed_check(self, task: int, step: str, command: str, output: str) -> int:
        """The card after the last of three tries."""
        for _ in range(3):
            self.ran(task, step, command, False)
        self.store.end_turn(task)
        return self.store.add_item(
            task,
            "decision",
            f"{step} failed 3 times",
            prompts.check_brief(command, output),
            payload=json.dumps({"check": {"step": step, "command": command}}),
            options=prompts.check_options(Step(step, check=command)),
        )

    def ready(self, task: int, before_merge="Run the migration.") -> None:
        """Approved, and waiting for your click because there are steps to do first."""
        self.ops.approve(self.request_push(task, before_merge=before_merge))
        self.forge.checks = "passed"
        self.store.db.execute("UPDATE item SET answered_at = ?", (ago(hours=1),))
        self.ops.watch_pr(task)

    def conflict(self, task: int) -> None:
        """The pull request conflicts, and the agent stopped without resolving it."""
        self.forge.conflict = True
        self.ready(task)
        self.store.drop_pending(task, "delivered")
        self.store.end_turn(task)
        self.ops.watch_pr(task)

    def completed(
        self,
        title: str,
        project="app",
        push: str | None = None,
        brief="Adds it.",
        try_it="",
        visual: str | None = None,
        answer=f"Approved. {PR}",
        **past,
    ) -> int:
        """A task that finished this long ago. `push` is the title of its approved push request."""
        t = self.store.new_task(title, project, name=title[:28])
        if push:
            q = self.store.add_item(t, "push", push, brief, payload=json.dumps({"try_it": try_it}))
            if visual:
                folder = self.folder / "home" / "files" / f"T{t}"
                folder.mkdir(parents=True)
                (folder / f"Q{q}.html").write_text(visual)
                self.store.set("item", q, visual=f"Q{q}.html")
            self.store.set("item", q, state="answered", answer=answer, answered_at=ago(**past))
        self.ops.done(t)
        self.store.set("task", t, done_at=ago(**past))
        return t

    def stopped(self, task: int) -> int:
        self.store.end_turn(task)
        return self.store.add_item(task, "stopped", "Stopped early twice", "last words")

    def failed(self, task: int) -> int:
        payload = {"label": "Pipeline failed", "failed": [["build", PR]], "url": PR}
        self.store.end_turn(task)
        return self.store.add_item(
            task, "stopped", "The pipeline failed", f"- build {PR}", payload=json.dumps(payload)
        )

    def manual(self, task: int) -> int:
        payload = {"label": "Pipeline needs a click", "manual": PR}
        self.store.end_turn(task)
        title, brief = "The pipeline after the merge waits for you", "Start `deploy` on GitLab."
        return self.store.add_item(task, "reminder", title, brief, payload=json.dumps(payload))

    def approval(self, task: int) -> int:
        payload = {"label": "Needs approval", "approval": PR}
        self.store.end_turn(task)
        title, brief = "The pull request needs someone else's approval", "It needs 1 more approval."
        return self.store.add_item(task, "reminder", title, brief, payload=json.dumps(payload))

    def working(self, task: int) -> None:
        self.runner.sessions[self.store.session(task)["runner_id"]] = SessionStatus.WORKING
        self.sup.tick()

    def helper(self, task: int, name: str, model: str, state="done", minutes=0, ended=0) -> None:
        end = datetime.now(UTC) - timedelta(minutes=ended)
        start = end - timedelta(minutes=minutes, seconds=5)
        times = (start.isoformat(), end.isoformat())
        chat = self.store.session(task)["runner_id"]
        self.runner.helpers.append(Subagent(f"x{name}", chat, name, model, state, *times))
        self.sup.tick()


BAR = (
    "<body style='margin:0;font:14px system-ui'><div style='padding:12px'>Habit"
    "<div style='height:10px;background:#ddd;border-radius:9px'>"
    "<div style='width:60%;height:10px;background:#2468b4;border-radius:9px'></div></div></div>"
)
CHART = (
    "<body style='margin:0;font:16px system-ui;background:#fff;color:#222'>"
    "<div style='padding:24px;width:640px'><b>Spending this month</b>"
    + "".join(
        f"<div style='margin-top:14px'>{name}<div style='width:{w}%;height:14px;"
        "background:#2468b4;border-radius:4px'></div></div>"
        for name, w in (("Rent", 90), ("Food", 55), ("Travel", 30))
    )
    + "</div>"
)
DOTS = (
    "<body style='margin:0;font:14px system-ui'><div style='padding:12px'>Habit"
    "<div style='letter-spacing:6px;font-size:22px;color:#2468b4'>●●●●○○○</div></div>"
)
BRIEF = (
    "The streak can show as **dots** or a **bar**.\n\n- Dots show each day\n- A bar is shorter\n\n"
    "```sh\nnpm test -- streak\n```\n\n| | Dots | Bar |\n|---|---|---|\n| Width | 120px | any |"
)

POINTS = {
    "risks": ["Streaks older than a year load slowly", "Not tried on a real phone"],
    "decided": ["A streak of 0 is hidden"],
}


def demo(w: World) -> None:
    """A bit of everything."""
    w.working(w.task("Import bank statements as CSV", "CSV import"))
    s = w.store.session(1)
    w.store.set("session", s["id"], turn_at=ago(minutes=12))
    w.helper(1, "Researcher: reading the format docs", "m-cheap", "working", 4)
    w.store.choose_workflow(1, "complex")
    fix = w.task("Export reports as PDF", "PDF export")
    w.working(fix)
    w.store.choose_workflow(fix, "complex")
    w.helper(fix, "Planner: comparing two libraries", "claude-opus-5-6@medium", "done", 6)
    w.ops.answer(w.ask(fix, "Build the export this way?"), "a")
    w.runner.sessions[w.store.session(fix)["runner_id"]] = SessionStatus.IDLE
    w.sup.tick()
    w.store.set("session", w.store.session(fix)["id"], turn_at=ago(minutes=23))
    w.helper(fix, "Builder: the export button", "claude-opus-5-6@medium", "done", 11)
    w.helper(fix, "Reviewer: checking the export", "m-review", "done", 4)
    chats = [w.store.session(fix)["runner_id"], *(a.id for a in w.runner.helpers[-3:])]
    w.runner.spent = {c: Cost(usd, True) for c, usd in zip(chats, (1.14, 2.35, 3.3, 1.32))}
    streak = w.task("Show a weekly streak on each habit card", "Weekly streak")
    w.ask(
        streak, "How should the streak look?", ("Dots", "Bar"), (DOTS, BAR), brief=BRIEF, **POINTS
    )
    w.store.add_link(streak, "https://example.com/design/streak", "Design notes")
    w.store.event(streak, "decided", "Weeks start on Monday, like the calendar")
    w.ask(w.task("Pick a database", "Database", "website"))
    w.ask_several(
        w.task("Share a habit with a friend", "Habit sharing"),
        {"title": "Who can open a shared habit?", "risks": ["A link can be passed on"]},
        {"title": "Can a friend tick it off?", "brief": "Ticks then show who made them."},
        {"title": "Does a shared link expire?"},
        title="How should sharing a habit work?",
    )
    login = w.task()
    w.store.event(login, "decided", "Used the existing form component")
    w.request_push(
        login,
        risks=["Anyone with the share link can read all tasks, not only the shared one", "Slow"],
        major=["R1"],
        before_merge="Add `SESSION_SECRET` to the server.",
    )
    w.stopped(w.task("Upgrade the build tools", "Build tools", "website"))
    w.failed(w.task("Cache images", "Image cache"))
    note = w.task("Look into slow page loads", "Slow pages", "website")
    w.ops.note(note, "Did you check the fonts?")
    w.sup.tick()
    w.ops.tell(note, "Yes. They load in **40 ms**, so they are not the cause.")
    w.ops.done_step(w.task("Compare chart libraries", "Charts"), "Recharts fits best.")
    vendor = w.task("Renew the certificate", "Certificate", start=False)
    w.ops.close(vendor, "waiting", "vendor reply", "2030-01-05")
    w.scanned(w.task("Rename the settings page", "Settings name", "website", start=False))
    w.scanned(
        w.task(
            "Show a weekly streak",
            "Weekly streak",
            start=False,
            body="I tick habits every evening. The streak counts weeks, not days.",
        ),
        open=["What breaks a streak?", "Where does the streak show?"],
        decided=[
            {
                "text": "The streak counts weeks.",
                "quote": "The streak counts weeks, not days.",
                "from": "Your text",
            }
        ],
        waits=["The new habit cards"],
    )
    for n in range(3):
        old = w.task(f"Old task {n}", f"Old {n}", start=False)
        w.store.add_link(old, f"https://example.com/old/{n}")
        w.ops.done(old)
        w.store.set("task", old, done_at=ago(days=n + 1))
    w.completed(
        "Show spending as a chart",
        push="Show this month's spending as a chart",
        brief="The budget page draws each category as a bar, the largest first. "
        "A click on a bar opens its payments.",
        try_it="Open **Budget** and click the bar for Food. Its payments show below the chart.",
        visual=CHART,
        hours=0,
    )
    w.completed("Compare map services", "website", hours=1)
    w.store.add_session(w.completed("Speed up the search", hours=3), "fast", "m-lead")
    w.runner.spent["fast"] = Cost(4.27, True)
    many = (
        ("budget-app", "Import bank statements as CSV"),
        ("notes", "Search inside notes"),
        ("team-site", "Add a contact page"),
        ("recipes", "Scale a recipe to more people"),
        ("photo-archive", "Find duplicate photos"),
        ("weather", "Show the next 24 hours"),
        ("home-lab", "Back up the server each night"),
        ("reading-list", "Mark an article as read"),
        ("travel", "Export a trip as PDF"),
        ("website", "Load pages without a flash"),
        ("app", "Remember the last tab"),
    )
    for n, (project, title) in enumerate(many):
        w.completed(title, project, title, f"{title}.", hours=20 * n + 2)
    w.beside("budget-app", "https://github.com/me/budget-app.git")
    w.beside("notes", "https://gitlab.example.com/me/notes.git")
    w.beside("scratch")
    w.beside("team-site", "https://git.example.com/team/site.git")
    opus, effort = "claude-opus-5-6", {"lead": "low", "strong": "medium", "review": "medium"}
    cursor = {"cheap": "grok-4.7-high"} | {r: f"{opus}-{e}" for r, e in effort.items()}
    claude = {"cheap": "claude-sonnet-5-6@high"} | {r: f"{opus}@{e}" for r, e in effort.items()}
    config.save_all(w.ops.cfg.home, "cursor", {"cursor": cursor})
    config.save_models(w.ops.cfg.home, "app", "claude-code", claude)


def play_agent(w: World) -> None:
    """Deliver what you send, and answer follow-ups."""
    w.sup.refresh()
    w.sup.tick()
    for i in w.store.open_items():
        thread = w.store.thread(i["id"])
        if thread and thread[-1]["kind"] == "followup" and thread[-1]["delivered_at"]:
            w.ops.reply(i["id"], f"A **fake reply** to: {thread[-1]['body']}")
    for s in w.store.open_sessions():  # keep the demo from reporting stopped agents
        w.runner.sessions[s["runner_id"]] = (
            SessionStatus.WORKING if s["turn_open"] else SessionStatus.IDLE
        )


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--port", type=int, default=DEV_PORT)
    args.add_argument("--static", help="serve the page from this folder")
    args.add_argument("--empty", action="store_true", help="start with no tasks")
    args.add_argument("--new", action="store_true", help="a new computer, with nothing set up")
    given = args.parse_args()
    if given.static:
        os.environ["CABANA_STATIC"] = given.static
    with tempfile.TemporaryDirectory() as folder:
        world = World(Path(folder), given.port, projects=not given.new)
        world.use_fakes(setattr)
        # Also with projects, because /setup would install and log in for real.
        os.environ |= new_computer(Path(folder) / "computer") | {"FAKE_SLEEP": "4"}
        (Path(folder) / "computer/go").touch()
        robot.app = lambda: Path(folder) / "cabana.app"
        if not (given.new or given.empty):
            demo(world)
        world.serve()
        print(f"{world.url} (fake data, Ctrl-C to stop)", flush=True)
        try:
            while True:
                play_agent(world)
                time.sleep(2)
        except KeyboardInterrupt:
            world.stop()
