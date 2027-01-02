"""The task record. All SQL lives here."""

import json
import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cabana import config
from cabana.config import CabanaError
from cabana.runner.base import plan_model
from cabana.worktree import git

SCHEMA = """
CREATE TABLE task (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  name TEXT NOT NULL DEFAULT '',
  body TEXT NOT NULL DEFAULT '',
  project TEXT NOT NULL,
  workflow TEXT,
  workflow_by TEXT CHECK (workflow_by IN ('user','lead')),
  lead TEXT,
  lead_agent TEXT,
  state TEXT NOT NULL DEFAULT 'active' CHECK (state IN ('active','waiting','blocked','done')),
  waiting_on TEXT,
  wake_at TEXT,
  branch TEXT,
  pr_url TEXT,
  pr TEXT,
  done_at TEXT,
  cancelled INTEGER NOT NULL DEFAULT 0,
  cloud INTEGER NOT NULL DEFAULT 0,
  automerge INTEGER,
  starts_after INTEGER,
  starts_at TEXT,
  repeats TEXT,
  scan TEXT,
  settling INTEGER NOT NULL DEFAULT 0,
  summary TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE link (
  id INTEGER PRIMARY KEY,
  task_id INTEGER NOT NULL REFERENCES task(id),
  url TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  UNIQUE (task_id, url)
);
CREATE TABLE session (
  id INTEGER PRIMARY KEY,
  task_id INTEGER NOT NULL REFERENCES task(id),
  runner_id TEXT NOT NULL UNIQUE,
  model TEXT NOT NULL,
  status TEXT NOT NULL,
  status_at TEXT NOT NULL,
  turn_open INTEGER NOT NULL DEFAULT 0,
  turn_at TEXT,
  turn_seen INTEGER NOT NULL DEFAULT 0,
  turn_nudged INTEGER NOT NULL DEFAULT 0,
  idle_polls INTEGER NOT NULL DEFAULT 0,
  closed_at TEXT,
  checks_pid INTEGER,
  agent TEXT,
  run_id TEXT,
  rejected INTEGER NOT NULL DEFAULT 0,
  cost REAL,
  stopped INTEGER NOT NULL DEFAULT 0,
  held_at TEXT,
  stops INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE item (
  id INTEGER PRIMARY KEY,
  task_id INTEGER NOT NULL REFERENCES task(id),
  kind TEXT NOT NULL CHECK (kind IN ('decision','push','finished','stopped','reminder')),
  title TEXT NOT NULL,
  brief TEXT NOT NULL,
  visual TEXT,
  options TEXT NOT NULL DEFAULT '[]',
  payload TEXT,
  state TEXT NOT NULL DEFAULT 'open' CHECK (state IN ('open','answered','withdrawn')),
  answer TEXT,
  model TEXT,
  created_at TEXT NOT NULL,
  answered_at TEXT,
  notified_at TEXT
);
CREATE UNIQUE INDEX one_open_decision ON item(task_id) WHERE state = 'open' AND kind = 'decision';
CREATE TABLE message (
  id INTEGER PRIMARY KEY,
  task_id INTEGER NOT NULL REFERENCES task(id),
  item_id INTEGER REFERENCES item(id),
  kind TEXT NOT NULL CHECK (kind IN ('answer','followup','reply','nudge','note')),
  body TEXT NOT NULL,
  created_at TEXT NOT NULL,
  tried_at TEXT,
  delivered_at TEXT,
  error TEXT,
  unsent INTEGER NOT NULL DEFAULT 0,
  question INTEGER
);
CREATE TABLE event (
  id INTEGER PRIMARY KEY,
  task_id INTEGER NOT NULL REFERENCES task(id),
  kind TEXT NOT NULL,
  body TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE subagent (
  runner_id TEXT PRIMARY KEY,
  done_at TEXT NOT NULL
);
CREATE TABLE repo (
  id INTEGER PRIMARY KEY,
  task_id INTEGER NOT NULL REFERENCES task(id),
  project TEXT NOT NULL,
  branch TEXT NOT NULL,
  folder TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE (task_id, project)
);
CREATE TABLE plan_limit (
  agent TEXT NOT NULL,
  model TEXT NOT NULL,
  since TEXT NOT NULL,
  resets_at TEXT,
  PRIMARY KEY (agent, model)
);
CREATE TABLE file (
  id INTEGER PRIMARY KEY,
  task_id INTEGER NOT NULL REFERENCES task(id),
  path TEXT NOT NULL,
  UNIQUE (task_id, path)
);
PRAGMA user_version = 25;
"""
# One entry per version: MIGRATIONS[1] turns version 1 into 2.
MIGRATIONS = {
    1: ["ALTER TABLE task ADD COLUMN name TEXT NOT NULL DEFAULT ''"],
    2: [
        "ALTER TABLE item ADD COLUMN model TEXT",
        (
            "UPDATE item SET model = (SELECT model FROM session s WHERE s.task_id = item.task_id "
            "ORDER BY s.id DESC) WHERE kind != 'reminder'"
        ),
    ],
    3: ["ALTER TABLE task ADD COLUMN pr TEXT"],  # JSON, as last read from GitHub or GitLab
    4: [  # SQLite cannot change a CHECK, so this rebuilds the table to allow 'note'
        """CREATE TABLE new_message (
  id INTEGER PRIMARY KEY,
  task_id INTEGER NOT NULL REFERENCES task(id),
  item_id INTEGER REFERENCES item(id),
  kind TEXT NOT NULL CHECK (kind IN ('answer','followup','reply','nudge','note')),
  body TEXT NOT NULL,
  created_at TEXT NOT NULL,
  tried_at TEXT,
  delivered_at TEXT,
  error TEXT
)""",
        "INSERT INTO new_message SELECT * FROM message",
        "DROP TABLE message",
        "ALTER TABLE new_message RENAME TO message",
    ],
    5: [
        "ALTER TABLE task ADD COLUMN done_at TEXT",
        "UPDATE task SET done_at = updated_at WHERE state = 'done'",
    ],
    6: [
        "ALTER TABLE task ADD COLUMN level TEXT CHECK (level IN ('simple','complex'))",
        "ALTER TABLE task ADD COLUMN level_by TEXT CHECK (level_by IN ('user','lead'))",
    ],
    7: ["CREATE TABLE subagent (runner_id TEXT PRIMARY KEY, done_at TEXT NOT NULL)"],
    8: ["ALTER TABLE session ADD COLUMN checks_pid INTEGER"],  # the push request running the tests
    9: [  # the lead model you picked for this task, and the agent it belongs to
        "ALTER TABLE task ADD COLUMN lead TEXT",
        "ALTER TABLE task ADD COLUMN lead_agent TEXT",
    ],
    10: ["ALTER TABLE session ADD COLUMN agent TEXT"],  # unknown for older chats
    11: ["ALTER TABLE task ADD COLUMN cancelled INTEGER NOT NULL DEFAULT 0"],  # its state is done
    12: [  # a CHECK cannot change, and other tables point at this one, so replace only the column
        "ALTER TABLE task ADD COLUMN level_new TEXT CHECK (level_new IN ('quick','simple','complex'))",
        "UPDATE task SET level_new = level",
        "ALTER TABLE task DROP COLUMN level",
        "ALTER TABLE task RENAME COLUMN level_new TO level",
    ],
    13: [  # the level became the workflow, which can be any file. Until now all had the same one
        "ALTER TABLE task ADD COLUMN workflow_new TEXT",
        "UPDATE task SET workflow_new = level",
        "ALTER TABLE task DROP COLUMN workflow",
        "ALTER TABLE task DROP COLUMN level",
        "ALTER TABLE task RENAME COLUMN workflow_new TO workflow",
        "ALTER TABLE task RENAME COLUMN level_by TO workflow_by",
    ],
    14: [  # tasks on Cursor's servers: their agent's current turn, its rejected reports in a row, its cost
        "ALTER TABLE task ADD COLUMN cloud INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE session ADD COLUMN run_id TEXT",
        "ALTER TABLE session ADD COLUMN rejected INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE session ADD COLUMN cost REAL",
    ],
    15: [  # the other repositories that a task changes. Its own is in `task`
        """CREATE TABLE repo (
  id INTEGER PRIMARY KEY,
  task_id INTEGER NOT NULL REFERENCES task(id),
  project TEXT NOT NULL,
  branch TEXT NOT NULL,
  folder TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE (task_id, project)
)"""
    ],
    # 1: routine pushes merge without asking you. 0: they ask. NULL: as the settings say.
    16: ["ALTER TABLE task ADD COLUMN automerge INTEGER"],
    17: [  # stopping a turn, and taking a message back
        # You stopped its turn and nothing was sent since.
        "ALTER TABLE session ADD COLUMN stopped INTEGER NOT NULL DEFAULT 0",
        # When you stopped it, while what was sent before still waits.
        "ALTER TABLE session ADD COLUMN held_at TEXT",
        "ALTER TABLE session ADD COLUMN stops INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE message ADD COLUMN unsent INTEGER NOT NULL DEFAULT 0",
    ],
    # The models that an agent's plan had no usage left for, until a turn on one works again.
    18: [
        """CREATE TABLE plan_limit (
  agent TEXT NOT NULL,
  model TEXT NOT NULL,
  since TEXT NOT NULL,
  PRIMARY KEY (agent, model)
)"""
    ],
    # When the plan has usage left again. Empty if the runner did not say.
    19: ["ALTER TABLE plan_limit ADD COLUMN resets_at TEXT"],
    # Which question of its card a follow-up or reply is about, if the card has several.
    20: ["ALTER TABLE message ADD COLUMN question INTEGER"],
    # The task that one which has not started waits for. NULL: you start it.
    21: ["ALTER TABLE task ADD COLUMN starts_after INTEGER"],
    # When a task that has not started does by itself, and how it repeats, like "daily 09:00".
    22: [
        "ALTER TABLE task ADD COLUMN starts_at TEXT",
        "ALTER TABLE task ADD COLUMN repeats TEXT",
    ],
    # Files and folders on this computer that you added to the task.
    23: [
        """CREATE TABLE file (
  id INTEGER PRIMARY KEY,
  task_id INTEGER NOT NULL REFERENCES task(id),
  path TEXT NOT NULL,
  UNIQUE (task_id, path)
)"""
    ],
    24: [
        # What the light scan found in the text of a saved task (scan.py), as JSON.
        "ALTER TABLE task ADD COLUMN scan TEXT",
        # You chose "Answer questions". 1: its chat asks them. 2: all are answered, so it goes back
        # to the backlog.
        "ALTER TABLE task ADD COLUMN settling INTEGER NOT NULL DEFAULT 0",
    ],
}
VERSION = 25
BACKUPS = 3  # copies of the database to keep
NAME_LIMIT = 28
POINTS = {"risk": "R", "decided": "D"}  # event kinds that get a code on the cards


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def older_than(stamp: str | None, age: timedelta) -> bool:
    return stamp is None or datetime.now(UTC) - datetime.fromisoformat(stamp) > age


def parse_id(text: str, prefix: str) -> int:
    m = re.fullmatch(rf"{prefix}?(\d+)", text.strip(), re.IGNORECASE)
    if not m:
        raise CabanaError(f"'{text}' is not an ID like {prefix}12.")
    return int(m[1])


def parse_part(text: str) -> tuple[int, int | None]:
    """Q31, or Q31.2 for the second question on that card."""
    item, dot, part = text.strip().partition(".")
    if dot and not part.isdecimal():
        raise CabanaError(f"'{text}' is not an ID like Q12.2.")
    return parse_id(item, "Q"), int(part) if dot else None


def check_name(name: str) -> str:
    name = " ".join(name.split())
    if not 0 < len(name) <= NAME_LIMIT:
        raise CabanaError(f"The name is {len(name)} characters. Use 1 to {NAME_LIMIT}.")
    return name


# A push request that you approved, not one you answered with changes.
SHIPPED = (
    "kind = 'push' AND state = 'answered' "
    "AND (answer GLOB 'Approved. http*' OR answer GLOB 'Merged into * as *') "
    "AND json_extract(payload, '$.dropped') IS NULL"  # its revert or pull request never merged
)


def automatic(item) -> bool:
    """A push request that no longer waits for you: a routine one, or one that you approved while
    its tests still ran."""
    p = json.loads(item["payload"] or "{}")
    return item["kind"] == "push" and bool(p.get("automatic") or p.get("approved"))


def testing(item) -> bool:
    """A push request whose tests have not ended. It cannot be pushed or merged yet."""
    tests = json.loads(item["payload"] or "{}").get("tests") or {}
    return item["kind"] == "push" and tests.get("state") in ("waiting", "running")


def in_a_row(pushes: list, reverted: set[tuple[int, str]]) -> int:
    """How many of these pushes you approved since one was sent back or reverted, oldest first."""
    tasks = {p["task_id"] for p in pushes}
    since = max((at for task, at in reverted if task in tasks), default="")
    count = 0
    for p in pushes:
        if p["shipped"]:
            count += p["at"] > since and not p["skip"]
        # Older requests do not say that `cabana` itself sent them back, so those count too.
        elif not p["by_cabana"] and not p["answer"].startswith("Approved. http"):
            count = 0
    return count


def check_merged(path: Path) -> None:
    """Refuse to upgrade your own database with code that is not merged. `cabana` runs straight from
    its folder, so any command would do it, and the running service cannot read the result."""
    if path.parent.resolve() != (Path.home() / ".cabana").resolve():
        return  # a test, or a folder set with CABANA_HOME
    if not (config.REPO / ".git").exists():
        return
    file = "src/cabana/store.py"
    here = git(config.REPO, "hash-object", file)
    for branch in ("main", "release", "origin/main", "origin/release"):
        try:
            if git(config.REPO, "rev-parse", "--verify", f"{branch}:{file}") == here:
                return
        except CabanaError:
            pass  # not every copy has all of these
    raise CabanaError(
        f"{config.REPO} has database changes that are not merged, so cabana did not upgrade {path}. "
        "Merge them, or move them to a worktree. To try them, set CABANA_HOME to another folder."
    )


def back_up(path: Path, version: int) -> None:
    """Copy the database before an upgrade, because older code cannot open it afterwards. Named after
    its version, so an upgrade that fails and runs again does not push out the older copies."""
    folder = path.parent / "backups"
    copy = folder / f"{path.stem}-v{version}.db"
    part = copy.with_suffix(".part")
    try:
        folder.mkdir(exist_ok=True)
        part.unlink(missing_ok=True)
        # Not a file copy: the newest changes can still be in the `-wal` file.
        with closing(sqlite3.connect(path)) as source, closing(sqlite3.connect(part)) as target:
            source.backup(target)
        part.replace(copy)
        copies = sorted(folder.glob(f"{path.stem}-v*.db"), key=lambda f: f.stat().st_mtime)
        for extra in copies[:-BACKUPS]:
            extra.unlink()
    except (OSError, sqlite3.Error) as e:
        raise CabanaError(
            f"Could not back up {path} to {folder}, so it was not upgraded: {e}"
        ) from e


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        # The web app may open and use a store on different worker threads, one at a time.
        self.db = sqlite3.connect(path, isolation_level=None, timeout=5, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.execute("PRAGMA foreign_keys = ON")
        if self._version() != VERSION:
            with self.tx():
                self._migrate(path)

    def _version(self) -> int:
        return self.db.execute("PRAGMA user_version").fetchone()[0]

    def _migrate(self, path: Path) -> None:
        version = self._version()  # another process may have migrated while we waited
        if version == 0:
            for statement in SCHEMA.split(";\n"):
                self.db.execute(statement)
        elif version > VERSION:
            raise CabanaError(f"{path} was made by a newer cabana (version {version}).")
        elif version < VERSION:
            check_merged(path)
            back_up(path, version)
            for v in range(version, VERSION):
                for statement in MIGRATIONS[v]:
                    self.db.execute(statement)
                self.db.execute(f"PRAGMA user_version = {v + 1}")

    @contextmanager
    def tx(self) -> Iterator[None]:
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    # generic helpers: table and column names always come from code, never from input
    def _add(self, table: str, **v) -> int:
        cols = ", ".join(v)
        marks = ", ".join("?" * len(v))
        cur = self.db.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", (*v.values(),))
        return cur.lastrowid

    def set(self, table: str, row_id: int, **v) -> None:
        if table == "task":
            v["updated_at"] = now()
        cols = ", ".join(f"{k} = ?" for k in v)
        self.db.execute(f"UPDATE {table} SET {cols} WHERE id = ?", (*v.values(), row_id))

    def all(self, sql: str, *args) -> list[sqlite3.Row]:
        return self.db.execute(sql, args).fetchall()

    def one(self, sql: str, *args) -> sqlite3.Row | None:
        return self.db.execute(sql, args).fetchone()

    # tasks
    def new_task(
        self,
        title: str,
        project: str,
        body: str = "",
        name: str = "",
        workflow: str | None = None,
        cloud: bool = False,
        automerge: bool | None = None,
    ) -> int:
        """Without a workflow, the lead chooses it. An empty project waits until you pick one."""
        if not title.strip():
            raise CabanaError("A task needs a title.")
        t = now()
        return self._add(
            "task",
            title=title.strip(),
            name=check_name(name) if name else "",
            body=body,
            project=project,
            workflow=workflow,
            workflow_by="user" if workflow else None,
            cloud=int(cloud),
            automerge=None if automerge is None else int(automerge),
            created_at=t,
            updated_at=t,
        )

    def task(self, task_id: int) -> sqlite3.Row:
        row = self.one("SELECT * FROM task WHERE id = ?", task_id)
        if not row:
            raise CabanaError(f"No task T{task_id}.")
        return row

    def rename(self, task_id: int, name: str) -> None:
        self.task(task_id)
        self.set("task", task_id, name=check_name(name))

    def choose_workflow(self, task_id: int, name: str) -> None:
        """The lead's own choice, which never replaces yours."""
        t = self.task(task_id)
        if t["workflow_by"] == "user":
            raise CabanaError(f"The user set T{task_id} to {t['workflow']}. Follow that.")
        self.set("task", task_id, workflow=name, workflow_by="lead")

    def delete_task(self, task_id: int) -> None:
        """Only for a task without a chat."""
        for table in ("message", "item", "link", "event", "repo", "file"):
            self.db.execute(f"DELETE FROM {table} WHERE task_id = ?", (task_id,))
        self.db.execute("DELETE FROM task WHERE id = ?", (task_id,))

    def tasks(self, include_done: bool = False) -> list[sqlite3.Row]:
        where = "" if include_done else "WHERE state != 'done'"
        return self.all(f"SELECT * FROM task {where} ORDER BY id")

    def waiting_to_start(self, first: int | None = None) -> list[sqlite3.Row]:
        """The tasks that start by themselves after another one, or only after `first`."""
        return self.all(
            "SELECT * FROM task t WHERE state != 'done' AND starts_after IS NOT NULL "
            "AND (?1 IS NULL OR starts_after = ?1) "
            "AND NOT EXISTS (SELECT 1 FROM session WHERE task_id = t.id) ORDER BY id",
            first,
        )

    def saved(self) -> list[sqlite3.Row]:
        """The tasks that have not started and can be scanned. Each run of a repeated task is the
        same text again, so those are left out."""
        return self.all(
            "SELECT * FROM task t WHERE state != 'done' AND project != '' AND repeats IS NULL "
            "AND NOT EXISTS (SELECT 1 FROM session WHERE task_id = t.id) ORDER BY id DESC"
        )

    def due_to_start(self, at: str) -> list[sqlite3.Row]:
        """The tasks whose set time has come."""
        return self.all(
            "SELECT * FROM task t WHERE state != 'done' AND starts_at <= ? "
            "AND NOT EXISTS (SELECT 1 FROM session WHERE task_id = t.id) ORDER BY starts_at, id",
            at,
        )

    def event(self, task_id: int, kind: str, body: str) -> None:
        self._add("event", task_id=task_id, kind=kind, body=body, created_at=now())

    def events(self, task_id: int, kind: str) -> list[sqlite3.Row]:
        return self.all(
            "SELECT * FROM event WHERE task_id = ? AND kind = ? ORDER BY id", task_id, kind
        )

    def branches_in_use(self) -> list[sqlite3.Row]:
        """The merged branches of done tasks that could not be deleted yet. What came of each is a
        later event."""
        return self.all(
            "SELECT * FROM event e WHERE kind = 'in_use' "
            "AND task_id IN (SELECT id FROM task WHERE state = 'done') "
            "AND NOT EXISTS (SELECT 1 FROM event WHERE task_id = e.task_id "
            "AND kind IN ('branch', 'in_use') AND id > e.id) ORDER BY id"
        )

    def stage(self, task_id: int, name: str) -> None:
        """The step the lead or you are at from now on. Empty: neither, so no time counts."""
        with self.tx():
            if name and self.task(task_id)["state"] == "done":
                return  # it ended while the caller worked this out
            last = self.events(task_id, "stage")
            if name != (last[-1]["body"] if last else ""):
                self.event(task_id, "stage", name)

    def points(self, task_id: int, kind: str) -> list[dict]:
        """The task's risks or decisions. Events are never deleted, so a code never changes."""
        return [
            {"code": f"{POINTS[kind]}{n}", "text": e["body"], "at": e["created_at"]}
            for n, e in enumerate(self.events(task_id, kind), 1)
        ]

    def add_point(self, task_id: int, kind: str, text: str) -> str:
        """Number a risk or decision. The same words again keep their code."""
        text = " ".join(text.split())
        for p in self.points(task_id, kind):
            if p["text"] == text:
                return p["code"]
        self.event(task_id, kind, text)
        return self.points(task_id, kind)[-1]["code"]

    def card_points(self, item) -> dict[str, list[dict] | None]:
        """The two lists on every question and push request. None if the card has no such list."""
        payload = json.loads(item["payload"] or "{}")
        # A changed decision is your card, not the agent's, so it lists nothing.
        if item["kind"] not in ("decision", "push") or "reverses" in payload:
            return {"risks": None, "decided": None}
        # A decision shows on one card only: the first you answer after it was made.
        last = self.one(
            "SELECT max(answered_at) AS at FROM item WHERE task_id = ? AND id < ? "
            "AND state = 'answered' AND kind IN ('decision', 'push') "
            "AND json_extract(payload, '$.reverses') IS NULL",
            item["task_id"],
            item["id"],
        )
        since, until = last["at"] or "", item["answered_at"]
        return {
            "risks": self.risks_in(item["task_id"], payload),
            "decided": [
                p
                for p in self.points(item["task_id"], "decided")
                if since < p["at"] and (not until or p["at"] <= until)
            ],
        }

    def risks_in(self, task_id: int, saved: dict) -> list[dict] | None:
        """The risks that a card, or one of its questions, has saved by code."""
        if (codes := saved.get("risks")) is None:
            return None
        risks = {p["code"]: p for p in self.points(task_id, "risk")}
        return [risks[c] | {"major": c in saved.get("major", [])} for c in codes]

    # other repositories
    def add_repo(self, task_id: int, project: str, branch: str, folder: Path) -> None:
        values = {"project": project, "branch": branch, "folder": str(folder)}
        self._add("repo", task_id=task_id, created_at=now(), **values)

    def repos(self, task_id: int) -> list[sqlite3.Row]:
        return self.all("SELECT * FROM repo WHERE task_id = ? ORDER BY id", task_id)

    def drop_repo(self, repo_id: int) -> None:
        self.db.execute("DELETE FROM repo WHERE id = ?", (repo_id,))

    # sub-agents
    def subagent_done(self, runner_id: str, at: str) -> None:
        self.db.execute(
            "INSERT INTO subagent VALUES (?, ?) ON CONFLICT DO UPDATE SET done_at = excluded.done_at "
            "WHERE done_at != excluded.done_at",
            (runner_id, at),
        )

    def subagents_done(self) -> dict[str, str]:
        return {r["runner_id"]: r["done_at"] for r in self.all("SELECT * FROM subagent")}

    # links
    def add_link(self, task_id: int, url: str, note: str = "") -> None:
        self.task(task_id)
        if not re.match(r"https?://\S+$", url):
            raise CabanaError(f"'{url}' is not an http(s) link.")
        self.db.execute(
            "INSERT INTO link (task_id, url, note, created_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (task_id, url) DO UPDATE SET note = excluded.note "
            "WHERE excluded.note != ''",
            (task_id, url, note, now()),
        )

    def links(self, task_id: int) -> list[sqlite3.Row]:
        return self.all("SELECT * FROM link WHERE task_id = ? ORDER BY id", task_id)

    # files and folders you added
    def add_file(self, task_id: int, path: str) -> None:
        self.db.execute("INSERT OR IGNORE INTO file (task_id, path) VALUES (?, ?)", (task_id, path))

    def remove_file(self, task_id: int, path: str) -> None:
        self.db.execute("DELETE FROM file WHERE task_id = ? AND path = ?", (task_id, path))

    def added(self, task_id: int) -> list[str]:
        rows = self.all("SELECT path FROM file WHERE task_id = ? ORDER BY id", task_id)
        return [r["path"] for r in rows]

    def find_links(self, text: str = "") -> list[sqlite3.Row]:
        """Links whose address, note or task contains every word. The Links page matches the same."""
        words = text.split()
        about = (
            "url || ' ' || note || ' ' || name || ' ' || title || ' ' || project || ' T' || task_id"
        )
        where = " AND ".join([f"instr(lower({about}), lower(?))"] * len(words)) or "1"
        return self.all(
            "SELECT link.*, task.title, task.name, task.project FROM link "
            f"JOIN task ON task.id = task_id WHERE {where} ORDER BY link.id DESC",
            *words,
        )

    # sessions
    def add_session(
        self, task_id: int, runner_id: str, model: str, agent: str | None = None
    ) -> int:
        t = now()
        return self._add(
            "session",
            task_id=task_id,
            runner_id=runner_id,
            model=model,
            agent=agent,
            status="starting",
            status_at=t,
            turn_open=1,
            turn_at=t,
        )

    def session(self, task_id: int) -> sqlite3.Row | None:
        """The task's current chat. Older ones are replaced, never reused."""
        return self.one("SELECT * FROM session WHERE task_id = ? ORDER BY id DESC", task_id)

    def chat(self, session_id: int) -> sqlite3.Row:
        """One chat, also after another replaced it."""
        return self.one("SELECT * FROM session WHERE id = ?", session_id)

    def agent_of(self, item) -> str | None:
        """The agent whose model wrote this item. None if cabana did not record it."""
        s = self.one(
            "SELECT agent FROM session WHERE task_id = ? AND model = ? ORDER BY id DESC",
            item["task_id"],
            item["model"],
        )
        return s and s["agent"]

    def sessions(self, task_id: int) -> list[sqlite3.Row]:
        return self.all("SELECT * FROM session WHERE task_id = ? ORDER BY id", task_id)

    def forget_sessions(self, task_id: int) -> None:
        """The task counts as not started again."""
        self.db.execute("DELETE FROM session WHERE task_id = ?", (task_id,))

    def open_sessions(self, cloud: bool = False) -> list[sqlite3.Row]:
        """On this computer, or in the cloud."""
        return self.all(
            "SELECT * FROM session WHERE closed_at IS NULL "
            "AND id IN (SELECT max(id) FROM session GROUP BY task_id) "
            "AND task_id IN (SELECT id FROM task WHERE cloud = ?)",
            int(cloud),
        )

    def busy(self, task_id: int) -> bool:
        """The agent is working, or something you sent is on its way to it."""
        s = self.session(task_id)
        working = s and not s["closed_at"] and (s["turn_open"] or s["status"] == "working")
        return bool(working or self.due(task_id))

    def open_turn(self, session_id: int, nudged: bool = False) -> None:
        self.set(
            "session",
            session_id,
            turn_open=1,
            turn_at=now(),
            turn_seen=0,
            idle_polls=0,
            turn_nudged=int(nudged),
            checks_pid=None,
            stopped=0,
        )

    def halt(self, task_id: int, hold: bool = True) -> None:
        """You stopped the agent's turn, so record that before it is cut off (`Ops.cut_off`). With
        `hold`, what waits for the agent stays until you write or answer again. Call it in a
        transaction, for a task with a chat."""
        t = now()
        self.db.execute(
            "UPDATE session SET turn_open = 0, checks_pid = NULL, status = 'idle', status_at = ?, "
            "stopped = 1, stops = stops + 1, held_at = ? WHERE id = ?",
            (t, t if hold else None, self.session(task_id)["id"]),
        )
        self.db.execute(  # a nudge would tell it to carry on
            "UPDATE message SET unsent = 1 "
            "WHERE task_id = ? AND kind = 'nudge' AND delivered_at IS NULL",
            (task_id,),
        )

    def release(self, task_id: int) -> None:
        """You wrote or answered, so what was held goes out, all as one message. Call it in a
        transaction."""
        if (s := self.session(task_id)) and s["held_at"]:
            self.set("session", s["id"], held_at=None, stopped=1)

    def end_turn(self, task_id: int) -> None:
        self.db.execute("UPDATE session SET turn_open = 0 WHERE task_id = ?", (task_id,))

    def turn_worked(self, task_id: int) -> None:
        """The agent reported, so its turn is over and its plan has usage left for its model."""
        self.end_turn(task_id)
        if (s := self.session(task_id)) and s["agent"]:
            self.drop_limit(s["agent"], s["model"])
            self.drop_limit(s["agent"], "")

    # plans without usage left
    def add_limit(self, agent: str, model: str, resets: str = "") -> None:
        """Without a model, it is for every model of the agent."""
        at = resets and datetime.fromisoformat(resets).astimezone(UTC)
        self.db.execute(
            "INSERT OR REPLACE INTO plan_limit (agent, model, since, resets_at) VALUES (?, ?, ?, ?)",
            (
                agent,
                plan_model(model),
                now(),
                at.isoformat(timespec="microseconds") if at else None,
            ),
        )

    def drop_limit(self, agent: str, model: str) -> None:
        """A turn on it worked, or you dismissed the warning."""
        self.db.execute(
            "DELETE FROM plan_limit WHERE agent = ? AND model = ?", (agent, plan_model(model))
        )

    def limits(self) -> list[sqlite3.Row]:
        """Without those that have reset since."""
        return self.all(
            "SELECT * FROM plan_limit WHERE resets_at IS NULL OR resets_at > ? "
            "ORDER BY agent, model",
            now(),
        )

    def limit_on(self, agent: str, model: str) -> sqlite3.Row | None:
        name = plan_model(model)
        return next(
            (x for x in self.limits() if x["agent"] == agent and x["model"] in ("", name)), None
        )

    # items
    def add_item(self, task_id: int, kind: str, title: str, brief: str, **extra) -> int:
        if "options" in extra:
            extra["options"] = json.dumps(extra["options"])
        # A reminder comes from cabana, everything else from the task's chat.
        s = None if kind == "reminder" else self.session(task_id)
        return self._add(
            "item",
            task_id=task_id,
            kind=kind,
            title=title,
            brief=brief,
            model=s and s["model"],
            created_at=now(),
            **extra,
        )

    def fill_model(self, task_id: int, model: str) -> None:
        """For items reported before the chat's first session row existed."""
        self.db.execute(
            "UPDATE item SET model = ? WHERE task_id = ? AND model IS NULL AND kind != 'reminder'",
            (model, task_id),
        )

    def item(self, item_id: int) -> sqlite3.Row:
        row = self.one("SELECT * FROM item WHERE id = ?", item_id)
        if not row:
            raise CabanaError(f"No item Q{item_id}.")
        return row

    def open_items(self, task_id: int | None = None) -> list[sqlite3.Row]:
        return self.all(
            "SELECT * FROM item WHERE state = 'open' AND (?1 IS NULL OR task_id = ?1) ORDER BY id",
            task_id,
        )

    def later(self, item) -> list[sqlite3.Row]:
        """The task's items after this one, whatever their state."""
        return self.all(
            "SELECT * FROM item WHERE task_id = ? AND id > ? ORDER BY id",
            item["task_id"],
            item["id"],
        )

    def answered(self, task_id: int) -> list[sqlite3.Row]:
        return self.all(
            "SELECT * FROM item WHERE task_id = ? AND state = 'answered' ORDER BY id", task_id
        )

    def completed(self) -> list[sqlite3.Row]:
        """Every done task that was not cancelled, with its last approved push. A later rejected or
        withdrawn one never shipped."""
        return self.all(
            "SELECT t.id, t.name, t.title AS task_title, i.title, i.brief, i.visual, i.payload, i.answer "
            "FROM task t LEFT JOIN ("
            f"SELECT task_id, max(id) AS last FROM item WHERE {SHIPPED} "
            "GROUP BY task_id) p ON p.task_id = t.id "
            "LEFT JOIN item i ON i.id = p.last WHERE t.state = 'done' AND NOT t.cancelled "
            "ORDER BY t.id"
        )

    def shipped(self, task_id: int) -> sqlite3.Row | None:
        """The last push you approved."""
        return self.one(
            f"SELECT * FROM item WHERE task_id = ? AND {SHIPPED} ORDER BY id DESC", task_id
        )

    def streaks(self) -> dict[tuple[str, str | None], int]:
        """How many push requests you approved in a row, by project and workflow: since you last
        sent one back or reverted one."""
        pushes = self.all(
            "SELECT task_id, answer, answered_at AS at, workflow, shipped, "
            "coalesce(json_extract(payload, '$.repo'), project) AS project, "
            "json_extract(payload, '$.by_cabana') AS by_cabana, "
            # A fix for a conflict is approved a second time, but is the same work.
            "coalesce(json_extract(payload, '$.automatic'), json_extract(payload, '$.approved_as'), "
            "json_extract(payload, '$.reverts'), 0) AS skip "
            f"FROM (SELECT *, {SHIPPED} AS shipped FROM item WHERE kind = 'push' "
            "AND state = 'answered') AS push JOIN task ON task.id = push.task_id"
        )
        reverts = self.all("SELECT task_id, created_at AS at FROM event WHERE kind = 'revert'")
        reverted = {(r["task_id"], r["at"]) for r in reverts}
        out = {}
        for p in sorted(pushes, key=lambda p: p["at"]):
            pair = (p["project"], p["workflow"])
            out.setdefault(pair, []).append(p)
        return {pair: in_a_row(of, reverted) for pair, of in out.items()}

    def merges(self) -> int:
        """How many push requests are merged, by the rule of `revert.merged_pushes`."""
        last = f"SELECT max(id) FROM item WHERE task_id = task.id AND {SHIPPED}"
        row = self.one(
            f"SELECT count(*) AS n FROM (SELECT * FROM item WHERE {SHIPPED}) AS push "
            "JOIN task ON task.id = push.task_id WHERE push.answer GLOB 'Merged into *' "
            "OR json_extract(push.payload, '$.over') "
            f"OR (json_extract(task.pr, '$.state') = 'merged' AND push.id = ({last}))"
        )
        return row["n"]

    def pr_open(self, task_id: int) -> bool:
        """The last thing that happened is that you approved a push, so its PR is what is left. Not
        if the task went on after it, which `over` says. A changed decision is not the agent going
        on."""
        last = self.one(
            "SELECT * FROM item WHERE task_id = ? AND kind != 'reminder' "
            "AND json_extract(payload, '$.reverses') IS NULL ORDER BY id DESC",
            task_id,
        )
        return bool(
            last
            and last["kind"] == "push"
            and (last["answer"] or "").startswith("Approved. ")
            and not json.loads(last["payload"] or "{}").get("over")
        )

    def pipeline_item(self, task_id: int) -> sqlite3.Row | None:
        """The open item about failed checks or a conflict, on the pull request or after the merge."""
        for i in self.open_items(task_id):
            if "failed" in json.loads(i["payload"] or "{}"):
                return i
        return None

    def ready_item(self, task_id: int) -> sqlite3.Row | None:
        """The open item that says a pull request can be merged."""
        for i in self.open_items(task_id):
            if i["kind"] == "reminder" and "ready" in json.loads(i["payload"] or "{}"):
                return i
        return None

    def withdraw_replies(self, task_id: int) -> None:
        for i in self.open_items(task_id):
            if "reply" in json.loads(i["payload"] or "{}"):
                self.set("item", i["id"], state="withdrawn")

    def notes(self, task_id: int) -> list[sqlite3.Row]:
        """What you sent to the agent from the task page."""
        return self.all(
            "SELECT * FROM message WHERE task_id = ? AND kind = 'note' AND NOT unsent ORDER BY id",
            task_id,
        )

    def withdraw_ready(self, task_id: int) -> None:
        """Drop what was said about a pull request, because its state changed."""
        for i in self.open_items(task_id):
            payload = json.loads(i["payload"] or "{}")
            if (
                i["kind"] == "reminder"
                and {"ready", "failed", "manual", "approval"} & payload.keys()
            ):
                self.set("item", i["id"], state="withdrawn")

    def withdraw_start(self, task_id: int) -> None:
        """Drop the card that asks whether to start the task."""
        for i in self.open_items(task_id):
            if "start" in json.loads(i["payload"] or "{}"):
                self.set("item", i["id"], state="withdrawn")

    def withdraw(self, task_id: int, *kinds: str) -> None:
        for item in self.open_items(task_id):
            if item["kind"] in kinds:
                self.set("item", item["id"], state="withdrawn")

    # messages
    def add_message(
        self,
        task_id: int,
        kind: str,
        body: str,
        item_id: int | None = None,
        question: int | None = None,
    ) -> int:
        return self._add(
            "message",
            task_id=task_id,
            item_id=item_id,
            kind=kind,
            body=body,
            created_at=now(),
            question=question,
        )

    def pending(self, task_id: int | None = None) -> list[sqlite3.Row]:
        return self.all(
            "SELECT * FROM message WHERE delivered_at IS NULL AND kind != 'reply' AND NOT unsent "
            "AND (?1 IS NULL OR task_id = ?1) ORDER BY id",
            task_id,
        )

    def due(self, task_id: int, upto: int | None = None) -> list[sqlite3.Row]:
        """The messages that go out next, together. `upto` is one that you send now: it goes with
        all before it, but a follow-up only with those on its own card."""
        waiting = self.pending(task_id)
        if upto is not None:
            last = next((m for m in waiting if m["id"] == upto), None)
            if last is None:
                return []
            waiting = [m for m in waiting if m["id"] <= upto]
            if last["kind"] == "followup":
                same = ("followup", last["item_id"])
                return [m for m in waiting if (m["kind"], m["item_id"]) == same]
        else:
            s = self.session(task_id)
            if s and s["held_at"]:  # only what you asked since goes out, or what came of that
                new = [m for m in waiting if m["created_at"] > s["held_at"]]
                return [m for m in new if m["kind"] in ("followup", "nudge")][:1]
            if not (s and s["stopped"]):
                return waiting[:1]
        return sorted(waiting, key=lambda m: (m["kind"] != "answer", m["id"]))

    def answer_messages(self, item) -> list[sqlite3.Row]:
        """What carries the item's current answer to the agent. None if you answered in the chat."""
        return self.all(
            "SELECT * FROM message WHERE item_id = ? AND kind = 'answer' AND created_at >= ? "
            "ORDER BY id",
            item["id"],
            item["answered_at"],
        )

    def drop_answers(self, item_id: int) -> None:
        """Take back what was answered to this item and has not arrived."""
        self.db.execute(
            "UPDATE message SET unsent = 1 "
            "WHERE item_id = ? AND kind = 'answer' AND delivered_at IS NULL",
            (item_id,),
        )

    def drop_pending(self, task_id: int, why: str) -> None:
        self.db.execute(
            "UPDATE message SET delivered_at = ?, error = ? "
            "WHERE task_id = ? AND delivered_at IS NULL",
            (now(), why, task_id),
        )

    def retry_now(self, task_id: int) -> None:
        self.db.execute(
            "UPDATE message SET tried_at = '1970-01-01T00:00:00+00:00' "  # it may have arrived
            "WHERE task_id = ? AND delivered_at IS NULL AND tried_at IS NOT NULL",
            (task_id,),
        )

    def thread(self, item_id: int) -> list[sqlite3.Row]:
        return self.all(
            "SELECT * FROM message WHERE item_id = ? AND kind IN ('followup','reply') "
            "AND NOT unsent ORDER BY id",
            item_id,
        )
