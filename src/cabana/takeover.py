"""Continue a stopped task on another agent: a new chat on the same branch. Only you start this,
because it spends another plan."""

import json
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from cabana import prompts
from cabana.config import CabanaError, agents_known, locked
from cabana.runner.base import SessionLost
from cabana.store import now
from cabana.worktree import git, worktree_for

WIP = "WIP: unfinished work of a stopped agent"  # also how the handoff finds these commits
COMMIT_SECONDS = 600  # a large folder


@dataclass(frozen=True)
class Part:
    """The branch of a sub-agent that had its own worktree."""

    branch: str
    name: str
    tip: str


def stop_card(store, task_id: int):
    """The open card that says the agent stopped. One about a failed pipeline is not about that."""
    for i in store.open_items(task_id):
        if i["kind"] == "stopped" and "failed" not in json.loads(i["payload"] or "{}"):
            return i
    return None


def offers(ops, t) -> dict[str, str]:
    """The other agents that a stopped task can go on with, each with the lead model it would get.
    No model: it has none set. Empty in the cloud, which has only one."""
    s, settings = ops.store.session(t["id"]), ops.cfg.now
    if t["cloud"] or not s or t["project"] not in settings.projects or t["state"] == "done":
        return {}
    setting = ops.files(t["id"]).setting(t["workflow"])
    current = s["agent"] or ops.lead(t)["agent"]
    return {
        agent: settings.standard(t["project"], setting, agent)["model"]
        for agent in agents_known(settings)
        if agent != current
    }


def start(ops, task_id: int, agent: str) -> str:
    """Returns the new chat. If it cannot start, the card stays and all work is on its branches, so
    you can try again or resume."""
    store = ops.store
    with locked(ops.cfg.home, f"task-{task_id}"):
        t, old = store.task(task_id), store.session(task_id)
        names = agents_known(ops.cfg.now)
        if agent not in names:
            raise CabanaError(f"Unknown agent '{agent}'. Known: {', '.join(names)}.")
        if t["cloud"]:
            raise CabanaError(f"A task in the cloud runs on {ops.cloud.label}.")
        if t["state"] == "done" or not stop_card(store, task_id):
            raise CabanaError(f"T{task_id} has not stopped early, so it stays on its agent.")
        models = offers(ops, t)
        if agent not in models:
            raise CabanaError(f"T{task_id} already runs on {names[agent]}.")
        if not models[agent]:
            raise CabanaError(f"No standard models for {names[agent]}. Set them under Models.")
        project = ops._setup(t, agent)
        folders = ops._folders(t)
        _check(project.path, t["branch"], folders)

        with suppress(SessionLost):  # nothing may edit the folder from here on
            ops._stop_subagents(task_id, old["runner_id"])
        with suppress(SessionLost):
            ops.runner.stop(old["runner_id"])
        parts = _parts(ops, t, project.path)
        for p in parts:
            if tree := worktree_for(project.path, p.branch):
                folders[p.branch] = tree
        for tree in folders.values():
            _save(tree, f"cabana committed this before T{task_id} went on with {names[agent]}.")
        parts = _parts(ops, t, project.path)

        ops.runner.discard(old["runner_id"])
        _free(project.path, t["branch"])
        _restore(project.path, parts)

        waiting = store.pending(task_id)
        found = _skills(ops, t, agent)
        prompt = prompts.takeover(
            *(store, task_id, ops.files(task_id), project, _left(ops, t), found),
            was=names.get(old["agent"], "another agent"),
            unfinished=_unfinished(ops, t, project.path),
            parts=[_line(project.path, t["branch"], p) for p in parts],
            notes=_notes(ops, task_id),
        )
        runner_id = ops._spawn(task_id, prompt, agent)
        with store.tx():
            for m in waiting:  # the prompt has them
                if m["kind"] == "nudge":
                    store.set("message", m["id"], unsent=1)
                else:
                    store.set("message", m["id"], delivered_at=now(), error=None)
            if card := stop_card(store, task_id):
                store.set("item", card["id"], state="withdrawn")
            ops._activate(task_id)
            ops._stop_auto_merge(task_id)  # the new agent may change what is in the pull request
            store.event(task_id, "chat", f"Went on with {names[agent]} in a new chat.")
    return runner_id


def _skills(ops, t, agent: str) -> dict:
    flow = ops.files(t["id"]).workflows.get(t["workflow"])
    return ops.found_skills(t["id"], flow.steps if flow else (), agent)


def _check(repo: Path, branch: str, folders: dict[str, Path]) -> None:
    """Refuse, before anything is changed, where a commit or a new folder would do harm."""
    for tree in folders.values():
        if (tree / ".git").is_dir():
            raise CabanaError(f"The task's branch is checked out in your own folder: {tree}.")
    for line in git(repo, "worktree", "list", "--porcelain").splitlines():
        tree = Path(line.removeprefix("worktree "))
        if not line.startswith("worktree ") or not tree.exists():
            continue
        # During a rebase, Git lists the folder without its branch.
        for state in ("rebase-merge", "rebase-apply"):
            head = tree / git(tree, "rev-parse", "--git-path", f"{state}/head-name").strip()
            if head.exists() and head.read_text().strip() == f"refs/heads/{branch}":
                raise CabanaError(
                    f"A rebase is under way in {tree}. Finish it there, or run `git rebase --abort`."
                )


def _save(tree: Path, why: str) -> None:
    """Commit everything in this folder, if there is anything."""
    if not tree.exists() or not git(tree, "status", "--porcelain").strip():
        return
    conflicts = git(tree, "diff", "--name-only", "--diff-filter=U").split("\n")
    conflicts = [f"- {name}" for name in conflicts if name]
    body = "\n".join([why, *(["", "Unresolved conflicts:", *conflicts] if conflicts else [])])
    git(tree, "add", "--all", timeout=COMMIT_SECONDS)
    # Hooks would check work that is not done, and a signature can ask for a password.
    commit = ("-c", "commit.gpgsign=false", "commit", "--no-verify", "-m", WIP, "-m", body)
    git(tree, *commit, timeout=COMMIT_SECONDS)


def _tip(repo: Path, branch: str) -> str:
    return git(repo, "for-each-ref", "--format=%(objectname)", f"refs/heads/{branch}").strip()


def _parts(ops, t, repo: Path) -> list[Part]:
    """Of every chat the task had, because an earlier switch may have left some too."""
    chats = {s["runner_id"] for s in ops.store.sessions(t["id"])}
    return [
        Part(a.branch, a.name, tip)
        for a in ops.runner.subagents()
        if a.parent in chats
        and a.branch
        and a.branch != t["branch"]
        and (tip := _tip(repo, a.branch))
    ]


def _free(repo: Path, branch: str) -> None:
    """Remove the task's folder, so that the new chat can have the branch in its own."""
    tree = worktree_for(repo, branch)
    if not tree:
        return
    try:
        git(repo, "worktree", "remove", str(tree), timeout=COMMIT_SECONDS)
    except CabanaError:
        if tree.exists():
            raise
        git(repo, "worktree", "prune")  # the runner removed it meanwhile


def _restore(repo: Path, parts: list[Part]) -> None:
    """A runner can delete these with their chat."""
    for p in parts:
        if not _tip(repo, p.branch):
            git(repo, "branch", "--no-track", p.branch, p.tip)


def _subject(repo: Path, branch: str) -> str:
    return git(repo, "log", "-1", "--format=%s", f"refs/heads/{branch}").strip()


def _unfinished(ops, t, repo: Path) -> list[str]:
    """Where the last commit is such a WIP one, also from a try that failed."""
    places = [(t["project"], repo, t["branch"])]
    places += [
        (r["project"], ops.cfg.project(r["project"]).path, r["branch"])
        for r in ops.store.repos(t["id"])
    ]
    return [name for name, at, branch in places if _tip(at, branch) and _subject(at, branch) == WIP]


def _line(repo: Path, own: str, p: Part) -> str:
    listed = git(repo, "cherry", f"refs/heads/{own}", f"refs/heads/{p.branch}").splitlines()
    missing = sum(line.startswith("+") for line in listed)
    commits = f"{missing} commit{'' if missing == 1 else 's'} not on yours"
    line = f"- `{p.branch}` ({p.name}): {commits if missing else 'all of it is on yours'}"
    return line + (", the last one unfinished" if _subject(repo, p.branch) == WIP else "")


def _notes(ops, task_id: int) -> Path | None:
    folder = ops._work(task_id)
    return folder if folder.is_dir() and any(folder.iterdir()) else None


def _left(ops, t) -> str:
    """What the earlier agent was told since its last report, or still had to be told."""
    store, task_id = ops.store, t["id"]
    items = store.all("SELECT * FROM item WHERE task_id = ?", task_id)
    said = [
        i["created_at"]
        for i in items
        if i["kind"] in ("decision", "push", "finished")
        and "reverses" not in json.loads(i["payload"] or "{}")
    ]
    messages = store.all(
        "SELECT * FROM message WHERE task_id = ? AND NOT unsent ORDER BY id", task_id
    )
    last = max([*said, *(m["created_at"] for m in messages if m["kind"] == "reply")], default="")
    open_ = [
        ops._text(m)
        for m in messages
        if m["kind"] not in ("reply", "nudge")
        # With an error and a time, it was dropped and never sent.
        and (not m["delivered_at"] or m["delivered_at"] > last and not m["error"])
    ]
    url = t["pr_url"] if store.pr_open(task_id) else None
    return prompts.left(open_, url)
