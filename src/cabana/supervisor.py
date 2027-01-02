"""One loop: read chat status, notice stalled turns, deliver answers, raise reminders."""

import json
import socket
import sys
import threading
import time
from collections.abc import Callable
from datetime import timedelta

from cabana import after, cloud, forge, prompts, scan, suite, update
from cabana.config import AGENTS, CabanaError, lock, locked
from cabana.hosted import Site
from cabana.notify import notify
from cabana.ops import Ops
from cabana.runner.base import (
    FINISHED,
    NO_USAGE,
    Cost,
    SessionStatus,
    Subagent,
    Tail,
)
from cabana.store import Store, automatic, now, older_than

POLL_SECONDS = 5
PR_SECONDS = 5  # between looks at a pull request that changed in the last FRESH_SECONDS
FRESH_SECONDS = 2 * 60
RUNNING_SECONDS = 15  # while its checks run for longer than that
QUIET_SECONDS = 30  # while it waits for you
CLOUD_SECONDS = 10
SCAN_SECONDS = 5  # between looks for a saved task to scan
START_SECONDS = 5  # between looks for a task whose wait for another one is over
TEST_SECONDS = 1  # between looks for a push request to test
CHECK_SECONDS = 15  # between looks at which projects can run in the cloud
PRUNE_SECONDS = 60 * 60  # between looks for old tool details to delete
VERSION_SECONDS = 60 * 60  # between looks for a new version of cabana, with time asleep
OFFLINE_SECONDS = 60  # before the next look if that one failed, as right after the computer wakes
RETRY = timedelta(seconds=30)
START_GRACE = timedelta(minutes=2)  # new chats read idle until the agent starts
IDLE_POLLS = 4  # about 20s: a lead reads idle for 5s between a subagent's end and its wake-up
OFFLINE_POLLS = 120  # about 10 minutes, then retry anyway
ENDED = {SessionStatus.IDLE, SessionStatus.STOPPED, SessionStatus.GONE}


class Supervisor:
    def __init__(self, ops: Ops, notify: Callable | None = None, site: Site | None = None):
        self.notify = notify  # called with an item, its task and the port
        self.site = site  # None: the page is only for this computer
        self.ops, self.store, self.runner = ops, ops.store, ops.runner
        self.starting = after.Starting()
        self.error: str | None = None  # why the last status check failed, shown in the UI
        self.checked_at: str | None = None
        self.cloud_errors: dict[int, str] = {}  # by task in the cloud: why its check failed
        self.cloud_checks: dict[str, dict] = {}  # by project: what `cloud.Checks` found
        self.cost_error: str | None = None  # only for the log
        self.subagents: list[Subagent] = []  # only shown in the UI, so not stored
        self.costs: dict[str, Cost] = {}  # by chat, likewise
        self.doing: dict[str, dict] = {}  # by chat that works right now, likewise
        self.repo_urls: dict[str, str | None] = {}  # by project, shown in the UI

    def refresh(self) -> None:
        """Pick up changes to config.toml."""
        self.ops.cfg.reload()
        now = self.ops.cfg.now
        self.repo_urls = {name: forge.repo_url(p) for name, p in now.projects.items()}

    def tick(self) -> None:
        self._reminders()
        self._notify()
        turns = {t["id"]: self.ops.turn(t["id"]) for t in self.store.tasks()}
        try:
            statuses = self.runner.status()
        except CabanaError as e:  # old statuses stay and show their age
            self.error = str(e)
            raise
        self.checked_at = now()
        self.error = None
        try:
            self.subagents = self.runner.subagents()
        except CabanaError as e:  # nothing depends on these, so carry on with the old list
            print(e, file=sys.stderr, flush=True)
        try:
            self.costs = self.runner.costs()
            self.cost_error = None
        except CabanaError as e:
            if str(e) != self.cost_error:  # an outage repeats, and this log is never trimmed
                print(e, file=sys.stderr, flush=True)
            self.cost_error = str(e)
        try:
            self.doing = self.runner.doing()
        except CabanaError:  # the status check says what is wrong
            self.doing = {}
        for a in self.subagents:  # closing the chat makes the runner forget when it finished
            if a.state in FINISHED and a.active_at:
                self.store.subagent_done(a.id, a.active_at)
        for s in self.store.open_sessions():
            status = statuses.get(s["runner_id"], SessionStatus.GONE)
            self.store.set("session", s["id"], status=status, status_at=now())
            if s["turn_open"] and not self.store.due(s["task_id"]):
                self._check_turn(s, status)
        self._deliver(statuses, turns)
        self._put_back(statuses)

    def stages(self) -> None:
        """Save which step each task is at, for the times on its page."""
        if self.checked_at is None:
            return  # without its sub-agents, their work would count as the lead's
        from cabana.web.app import save_stages  # only `cabana serve` needs the web packages

        save_stages(self.ops, self)

    def _check_turn(self, s, status: SessionStatus) -> None:
        if status in (SessionStatus.WORKING, SessionStatus.STARTING):
            self.store.set("session", s["id"], turn_seen=1, idle_polls=0)
        elif status in ENDED and (s["turn_seen"] or older_than(s["turn_at"], START_GRACE)):
            polls = s["idle_polls"] + 1
            self.store.set("session", s["id"], idle_polls=polls)
            if polls < IDLE_POLLS:
                return
            if s["turn_nudged"]:
                self._gave_up(s, self._tail(s))
                return
            if polls < OFFLINE_POLLS and not self.runner.online(s["runner_id"]):
                return  # keep the one retry until it can work
            if (tail := self._tail(s)).limit:  # a retry would end the same way
                self._gave_up(s, tail)
                return
            with self.store.tx():
                # The agent may have reported since this row was read.
                current = self.store.session(s["task_id"])
                if current["turn_open"] and current["held_at"]:
                    self.store.end_turn(s["task_id"])  # a nudge would be held, and added again
                elif current["turn_open"]:
                    self.store.add_message(s["task_id"], "nudge", prompts.nudge(s["task_id"]))

    def _tail(self, s) -> Tail:
        try:
            tail = self.runner.tail(s["runner_id"])
            return tail if tail.said or tail.error else Tail("No transcript.")
        except CabanaError as e:
            return Tail(f"No transcript: {e}")

    def _gave_up(self, s, tail: Tail) -> None:
        agent = AGENTS.get(s["agent"], "The agent")
        title = NO_USAGE.format(agent) if tail.limit else "Stopped early twice"
        self._stopped(s, title, tail.said, tail.error, tail if tail.limit else None)

    def _stopped(
        self, s, title: str, brief: str, problem: str = "", limit: Tail | None = None
    ) -> None:
        with self.store.tx():
            current = self.store.session(s["task_id"])
            if current["id"] == s["id"] and current["turn_open"]:
                extra = {"payload": json.dumps({"problem": problem})} if problem else {}
                self.store.add_item(s["task_id"], "stopped", title, brief, **extra)
                self.store.end_turn(s["task_id"])
                if limit:  # the page warns before the next start on this model
                    model = "" if limit.every else s["model"]
                    self.store.add_limit(s["agent"], model, limit.resets)

    def _deliver(self, statuses: dict[str, SessionStatus], turns: dict[int, tuple | None]) -> None:
        """`turns` are from before `statuses`, so a turn that began since is not taken as over."""
        for task_id in dict.fromkeys(m["task_id"] for m in self.store.pending()):
            if self.store.task(task_id)["cloud"]:
                continue  # `cloud_loop` sends these
            s = self.store.session(task_id)
            busy = s and statuses.get(s["runner_id"]) in (
                SessionStatus.WORKING,
                SessionStatus.STARTING,
            )
            due = self.store.due(task_id)
            tried = due and due[0]["tried_at"]
            if busy or not due or (tried and not older_than(tried, RETRY)):
                continue
            try:
                self.ops.send(task_id, seen=turns.get(task_id))
            except CabanaError as e:
                print(f"T{task_id}: not delivered: {e}", file=sys.stderr, flush=True)

    def _put_back(self, statuses: dict[str, SessionStatus]) -> None:
        """Return each task whose questions are all answered to the backlog, once its chat is quiet."""
        busy = (SessionStatus.WORKING, SessionStatus.STARTING)
        for t in self.store.tasks():
            if t["settling"] != 2 or self.store.pending(t["id"]):
                continue
            if any(i["kind"] == "decision" for i in self.store.open_items(t["id"])):
                continue  # you changed an answer, which led to a new question
            s = self.store.session(t["id"])
            if s and not s["turn_open"] and statuses.get(s["runner_id"]) not in busy:
                try:
                    self.ops.put_back(t["id"])
                except CabanaError as e:
                    print(f"T{t['id']}: not put back: {e}", file=sys.stderr, flush=True)

    def _notify(self) -> None:
        for i in self.store.open_items() if self.notify else []:
            if i["notified_at"] is None and not automatic(i):
                self.store.set("item", i["id"], notified_at=now())  # first, so it never repeats
                self.notify(i, self.store.task(i["task_id"]), self.ops.cfg.port)

    def _reminders(self) -> None:
        for t in self.store.tasks():
            if t["wake_at"] and older_than(t["wake_at"], timedelta()):
                with self.store.tx():
                    reason = t["waiting_on"] or "No reason was given."
                    title = f"Reminder: {t['name'] or t['title']}"
                    self.store.add_item(t["id"], "reminder", title, reason)
                    self.store.set("task", t["id"], wake_at=None)


class Pace:
    """When to look at each pull request again. Only in memory: after a restart, all are new."""

    def __init__(self):
        self.known: dict[int, tuple] = {}  # by task: its state, since when, and the last look

    def due(self, t) -> bool:
        at, state = time.monotonic(), (t["state"], t["pr_url"], t["pr"])
        old, since, looked = self.known.get(t["id"], (None, at, float("-inf")))
        if state != old:
            since = at
        if at - since < FRESH_SECONDS:
            wait = PR_SECONDS
        else:
            pr = json.loads(t["pr"] or "{}")
            wait = RUNNING_SECONDS if pr.get("checks") == "running" else QUIET_SECONDS
        due = at - looked >= wait
        self.known[t["id"]] = state, since, at if due else looked
        return due


def watch_prs(ops: Ops, seen: dict[int, str], pace: Pace | None = None) -> None:
    """Check every pull request that is open or whose pipeline is running or may still start."""
    for t in ops.store.tasks(include_done=True):
        late = ops.may_be_late(t)
        if not late and not ops.watched(t):
            continue
        if pace and not pace.due(t):
            continue
        try:
            with locked(ops.cfg.home, "work", shared=True):
                ops.look_again(t["id"]) if late else ops.watch_pr(t["id"])
            seen.pop(t["id"], None)
        except CabanaError as e:
            if seen.get(t["id"]) != str(e):  # an outage repeats, and this log is never trimmed
                print(f"T{t['id']}: {e}", file=sys.stderr, flush=True)
            seen[t["id"]] = str(e)


def watch_loop(ops: Ops, updates: bool = True) -> None:
    """In its own thread, so a slow network never holds up an answer. Without `updates`, something
    else decides which version runs."""
    ops = Ops(ops.cfg, Store(ops.cfg.home / "cabana.db"), ops.runner, ops.cloud, ops.pipeline)
    seen: dict[int, str] = {}
    pace = Pace()
    prune = looked = wait = 0.0
    offline = ""
    while True:
        try:
            ops.approve_routine()
            watch_prs(ops, seen, pace)
            ops.clear_branches()
            if time.monotonic() >= prune:
                prune = time.monotonic() + PRUNE_SECONDS
                ops.forget_details()
            if updates:
                update.start(ops)
            # An agent at work calls cabana, so a new version waits until all are done. Those in the
            # cloud do not.
            idle = not any(s["turn_open"] for s in ops.store.open_sessions())
            # `monotonic` stands still while a Mac sleeps. Below 0, the clock was set back.
            if updates and idle and not 0 <= time.time() - looked < wait:
                looked, wait = time.time(), VERSION_SECONDS
                try:
                    update.follow(ops)
                    offline = ""
                except CabanaError as e:
                    wait = OFFLINE_SECONDS
                    if offline != (offline := str(e)):  # an outage repeats, as above
                        print(f"Looking for a new version: {e}", file=sys.stderr, flush=True)
        except Exception as e:  # noqa: BLE001 - this thread must outlive any one bad reply
            print(f"Pull request check: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        time.sleep(PR_SECONDS)


def test_loop(ops: Ops) -> None:
    """In its own thread, because a project's tests can take minutes."""
    ops = Ops(ops.cfg, Store(ops.cfg.home / "cabana.db"), ops.runner, ops.cloud, ops.pipeline)
    last = ""
    while True:
        wait = TEST_SECONDS
        try:
            while suite.test_next(ops):
                last = ""
        except Exception as e:  # noqa: BLE001 - this thread must outlive any one bad run
            wait = CLOUD_SECONDS
            if last != (last := f"{type(e).__name__}: {e}"):  # an outage repeats
                print(f"Tests: {last}", file=sys.stderr, flush=True)
        time.sleep(wait)


def cloud_loop(supervisor: Supervisor) -> None:
    """In its own thread, because it waits for the network and for a project's tests."""
    ops = supervisor.ops
    watch = cloud.Watch(
        Ops(ops.cfg, Store(ops.cfg.home / "cabana.db"), ops.runner, ops.cloud, ops.pipeline)
    )
    while True:
        try:
            watch.round()
            supervisor.cloud_errors = dict(watch.seen)
        except Exception as e:  # noqa: BLE001 - this thread must outlive any one bad reply
            print(f"Cloud check: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        time.sleep(CLOUD_SECONDS)


def start_loop(supervisor: Supervisor) -> None:
    """In its own thread, because a start can take minutes."""
    ops = supervisor.ops
    ops = Ops(ops.cfg, Store(ops.cfg.home / "cabana.db"), ops.runner, ops.cloud, ops.pipeline)
    last = ""
    while True:
        try:
            after.start_ready(ops, supervisor.starting)
            last = ""
        except Exception as e:  # noqa: BLE001 - this thread must outlive any one bad start
            if last != (last := f"{type(e).__name__}: {e}"):
                print(f"Waiting tasks: {last}", file=sys.stderr, flush=True)
        time.sleep(START_SECONDS)


def scan_loop(ops: Ops) -> None:
    """In its own thread, because a model's answer can take minutes."""
    ops = Ops(ops.cfg, Store(ops.cfg.home / "cabana.db"), ops.runner, ops.cloud, ops.pipeline)
    scanner = scan.Scanner()
    cleared, last = False, ""
    while True:
        try:
            if not cleared:
                ops.runner.clear_once()
                cleared = True
            while scanner.round(ops):
                pass
            last = ""
        except Exception as e:  # noqa: BLE001 - this thread must outlive any one bad scan
            if last != (last := f"{type(e).__name__}: {e}"):
                print(f"Scans: {last}", file=sys.stderr, flush=True)
        time.sleep(SCAN_SECONDS)


def check_loop(supervisor: Supervisor) -> None:
    """In its own thread, because it waits for the network."""
    checks = cloud.Checks(supervisor.ops)
    last = ""
    while True:
        try:
            supervisor.cloud_checks = checks.round()
            last = ""
        except Exception as e:  # noqa: BLE001 - this thread must outlive any one bad reply
            if last != (last := f"{type(e).__name__}: {e}"):
                print(f"Cloud projects check: {last}", file=sys.stderr, flush=True)
        time.sleep(CHECK_SECONDS)


def attempt(step: Callable[[], None], last: dict[str, str]) -> None:
    """Run one step of the loop. `last` holds each step's error from the time before."""
    try:
        step()
        last.pop(step.__name__, None)
    except CabanaError as e:
        if last.get(step.__name__) != str(e):  # an outage repeats, and this log is never trimmed
            print(e, file=sys.stderr, flush=True)
        last[step.__name__] = str(e)


def serve(
    ops: Ops,
    sock: socket.socket | None = None,
    tell: Callable = notify,
    site: Site | None = None,
) -> None:
    """Runs until the process ends. What hosts cabana gives the `sock` to listen on, `tell` for each
    new item that needs you, and the `site`."""
    held = lock(ops.cfg.home)
    if held is None:
        raise CabanaError("cabana serve is already running.")
    try:
        sock = sock or socket.create_server(("127.0.0.1", ops.cfg.port))
    except OSError as e:
        raise CabanaError(f"Port {ops.cfg.port} is not free ({e.strerror}).") from e
    from cabana.web.app import run  # only this command needs the web packages

    supervisor = Supervisor(ops, tell, site)
    threading.Thread(target=run, args=(supervisor, sock), daemon=True).start()
    threading.Thread(target=watch_loop, args=(ops, False) if site else (ops,), daemon=True).start()
    threading.Thread(target=test_loop, args=(ops,), daemon=True).start()
    threading.Thread(target=cloud_loop, args=(supervisor,), daemon=True).start()
    threading.Thread(target=start_loop, args=(supervisor,), daemon=True).start()
    threading.Thread(target=check_loop, args=(supervisor,), daemon=True).start()
    if not ops.pipeline:  # there, no agent runs on this computer
        threading.Thread(target=scan_loop, args=(ops,), daemon=True).start()
    address = site.address if site else f"http://127.0.0.1:{ops.cfg.port}"
    print(f"cabana serve: running at {address}", flush=True)
    last: dict[str, str] = {}
    while True:
        with locked(ops.cfg.home, "work", shared=True):  # an update waits for a delivery
            attempt(supervisor.refresh, last)
            attempt(supervisor.tick, last)
            attempt(supervisor.stages, last)
        time.sleep(POLL_SECONDS)
