"""Tasks whose agent runs on the servers of its provider, such as Cursor. It cannot reach cabana, so it ends each turn with one
JSON report, which goes through the same checks as the `cabana` commands of an agent on this computer."""

import json
import shutil
import sys
import tempfile
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from cabana import away, forge, needed, prompts
from cabana.config import NOWHERE, REPO, CabanaError, Project, locked
from cabana.gate import CheckFailed
from cabana.runner.base import (
    NO_USAGE,
    KeyRefused,
    RunnerError,
    SessionLost,
    SessionStatus,
    is_limit,
)
from cabana.runner.cursor_cloud import Helper, Refused
from cabana.skills import Skill
from cabana.store import now, older_than, parse_part
from cabana.workflows import Catalog
from cabana.worktree import git

if TYPE_CHECKING:
    from cabana.ops import Ops

RETRY = timedelta(seconds=30)
REJECTIONS = 2  # reports in a row that go back to the agent before you hear of it
SHOWN = 1500  # of an agent's last message, on a card
KINDS = ("ask", "reply", "tell", "request-push", "done-step", "skip-step")

CONTRACT = """\
# You run in the cloud

You work on a server, not on the user's computer. The `cabana` command does not exist here. Never look for it or
try to install it. Where the instructions below say to run it, do this instead. This section wins over them.

- You report by ending your turn with ONE JSON object as your WHOLE last message: no other text, no code
  fence. Every turn ends with one. The user may be offline, and sees only this report.
- `"kind"` is the command: `"ask"`, `"reply"`, `"tell"`, `"request-push"`, `"done-step"` or `"skip-step"`.
- `ask` and `request-push` take the fields the cabana-protocol text shows for them, with the same limits.
- `reply` takes `"item": "Q31"`, or `"Q31.2"` as the follow-up names it, and `"text"`. `tell` and `done-step` take `"text"`.
  `skip-step` takes `"step"` and, as the reason, `"text"`.
- `request-push` also takes `"commit"`: the full hash of the pushed commit.
- A picture is HTML inside the report, not a file: `"visual_html"` with one self-contained page in place of
  `"visual"`, for `ask`, each of its questions and options, `reply` and `request-push`.
- If a report is rejected, you get the reason as the next message. Fix it and send the whole report again.

These commands become extra fields of the report:

- `cabana name`: `"name"`, in your first report if the task has no short name.
- `cabana workflow`: `"workflow"`, in the report that ends the turn you chose it in. All workflows you may choose are below.
- `cabana decided`: `"decided"`, a list, in any report.
- `cabana subagent`: start the custom sub-agent with the role's name and wait for it in the same turn. Do not end
  your turn for it. It knows the task as it was when you started, so pass on later answers. List each one in
  `"helpers"`: `[{"role": "builder", "doing": "a few words"}]`, once, in the report of the turn it ran in.
  There is no `--worktree` here, so run sub-agents that change files one after another.
- `cabana repo` and `cabana request-project`: not possible here. This task changes one repository. If another must
  change too, say so with `ask` or `tell`, so that the user can start a task for it.
- `cabana step`, `cabana check`, `cabana parts`, `cabana finds`, `cabana context` and `cabana answered`: leave them out.
  cabana runs the checks itself when you send `"request-push"`. If one fails, you get its output as the next message.

Work on the branch that is checked out. Never create or switch branches, never touch the base branch, never open
a pull request. Unlike the text below says, you DO push: commit, then push this branch before you end any turn in
which you changed something. cabana checks the pushed commit, runs all tests and opens the pull request itself."""


# starting

INTEGRATIONS = "https://grok.com/dashboard/integrations"
SITES = {("github", "github.com"): "GitHub", ("gitlab", "gitlab.com"): "GitLab"}
MODELS = "cloud_models"  # the event that keeps the models an agent started with


def _site(project: Project) -> str | None:
    """GitHub or GitLab. None for your own server, which Cursor links only for teams."""
    return SITES.get((project.forge, project.forge_host))


def address(project: Project) -> str:
    """The repository's address. Raises if a cloud agent cannot work on this project."""
    if not (site := _site(project)):
        raise CabanaError(
            f"{project.name} is not on github.com or gitlab.com, so it cannot run in the cloud."
        )
    if not (url := forge.repo_url(project)):
        raise CabanaError(
            f"{project.name} has no address on {site}, so it cannot run in the cloud."
        )
    return url


def _no_access(e: Refused, project: Project) -> bool:
    """For a branch on GitLab, Cursor names no reason."""
    said = str(e)
    vague = e.code == "validation_error" and said.endswith("[invalid_argument] Error")
    return "access to repository" in said or (project.forge == "gitlab" and vague)


def ready(ops: "Ops", project: str) -> None:
    """Raises if a task of this project cannot run in the cloud. Empty: it has none yet."""
    if not ops.cloud.key():
        raise CabanaError(
            f"Connect {ops.cloud.label}'s cloud on the {_plain_link(ops.cloud.key_page)} first."
        )
    if project:
        address(p := ops.cfg.project(project))
        if p.repo and (p.test or p.lint) and not ops.pipeline:
            raise CabanaError(
                f"Nothing can run the tests of {project}, which is not on this computer."
            )


def _plain_link(link: str) -> str:
    return link[1:].partition("]")[0]


class Checks:
    """Which projects can run in the cloud, so the page can say so before a task starts. What is not
    known, such as while offline, stops nothing."""

    BASE_SECONDS = 5 * 60  # between looks for a base branch that is missing
    LISTED_SECONDS = 30 * 60  # Cursor allows 30 requests an hour, and as few as one a minute
    UNLISTED_SECONDS = 3 * 60  # while a project is missing, because you may be allowing it now

    def __init__(self, ops: "Ops"):
        self.ops = ops
        self.key: str | None = None  # whose repositories these are
        self.listed: set[str] | None = None
        self.asked = float("-inf")
        self.bases: dict[tuple[Path | str, str], tuple[float, bool]] = {}  # if the server has it

    def round(self) -> dict[str, dict]:
        """By project: a `problem` that stops it, and `warnings` that do not."""
        if not self.ops.cloud.connected():
            return {}
        projects = self.ops.cfg.now.projects
        urls = {n: _plain(url) for n, p in projects.items() if (url := _address(p))}
        # Cursor's list leaves out GitLab, also what its agents can use. cabana itself gives the
        # agents access to a project without a folder here.
        listed = [n for n in urls if projects[n].forge == "github" and not projects[n].repo]
        self._list({urls[n] for n in listed})
        return {n: self._check(p, urls.get(n)) for n, p in projects.items()}

    def _check(self, project: Project, url: str | None) -> dict:
        out = {"problem": None, "warnings": []}
        if not (site := _site(project)):
            out["problem"] = "Not on github.com or gitlab.com"
        elif not url:
            out["problem"] = f"No {site} address"
        elif not self._has_base(project):
            out["problem"] = f"No {project.base} branch on {site}"
        else:
            ours = project.forge != "github" or project.repo
            listed = ours or self.listed is None or url in self.listed
            if not listed:
                text = f"Cursor may not have access to {url.partition('/')[2]}."
                out["warnings"].append({"text": text, "url": INTEGRATIONS})
            if n := _ahead(project):
                commits = "1 unpushed commit" if n == 1 else f"{n} unpushed commits"
                text = f"The cloud agent will not see your {commits} on {project.base}."
                out["warnings"].append({"text": text, "url": None})
        return out

    def _list(self, wanted: set[str]) -> None:
        key = self.ops.cloud.key()
        if key != self.key:
            self.key, self.listed, self.asked = key, None, float("-inf")
        complete = self.listed is not None and wanted <= self.listed
        wait = self.LISTED_SECONDS if complete else self.UNLISTED_SECONDS
        if not wanted or time.monotonic() - self.asked < wait:
            return
        self.asked = time.monotonic()
        with suppress(RunnerError):  # the old list stays
            self.listed = {_plain(url) for url in self.ops.cloud.repositories()}

    def _has_base(self, project: Project) -> bool:
        repo, base = project.repo or project.path, project.base
        if not project.repo and git(repo, "for-each-ref", f"refs/remotes/origin/{base}").strip():
            return True
        at, found = self.bases.get((repo, base), (float("-inf"), True))
        if time.monotonic() - at >= self.BASE_SECONDS:
            with suppress(RunnerError):
                found = tip(project, base) is not None
            self.bases[repo, base] = time.monotonic(), found
        return found


def _address(project: Project) -> str | None:
    try:
        return address(project)
    except CabanaError:
        return None


def _plain(url: str) -> str:
    """Without what does not matter. GitHub ignores case."""
    return url.lower().rpartition("://")[2].strip("/").removesuffix(".git")


def _remote(repo: Path, *args: str, timeout: int = 120) -> str:
    """Git on the server. A failure is the network's until proven otherwise, so it is tried again."""
    try:
        return forge.run(repo, "git", *args, timeout=timeout)
    except CabanaError as e:
        raise RunnerError(forge.without_logins(str(e))) from e


@contextmanager
def _asking() -> Iterator[None]:
    """The same for a request to GitHub or GitLab."""
    try:
        yield
    except CabanaError as e:
        raise RunnerError(forge.without_logins(str(e))) from e


def tip(project: Project, branch: str) -> str | None:
    """The branch's commit on the server."""
    with _asking():
        return forge.forge_for(project).tip(branch)


def fetch(repo: Path, *branches: str) -> None:
    if repo == NOWHERE:
        return  # everything about it comes from the server each time
    specs = [f"+refs/heads/{b}:refs/remotes/origin/{b}" for b in branches]
    for wait in (0.5, 1, None):
        try:
            _remote(repo, "fetch", "--no-tags", "origin", *specs)
            return
        except RunnerError as e:
            # Another fetch in this repository moved the same branch: a second task that starts, or
            # an agent in its worktree.
            if wait is None or "unable to update local ref" not in str(e):
                raise
            time.sleep(wait)


def _commits(repo: Path, tip: str, without: str) -> int:
    return int(git(repo, "rev-list", "--count", tip, "--not", without))


def prompt(
    ops: "Ops",
    task_id: int,
    files: Catalog,
    project: Project,
    text: str | None,
    found: dict[str, Skill],
) -> str:
    """The first message. It holds what an agent on this computer would load as it goes."""
    t = ops.store.task(task_id)
    flow = files.workflow(t["workflow"]) if t["workflow"] else None
    out = [CONTRACT, f"Task folder for notes, outside the repository: {folder(task_id)}"]
    if project.setup:
        listed = ", ".join(f"`{c}`" for c in project.setup)
        out.append(f"If packages are missing, this sets up a fresh copy: {listed}")
    names = (
        ["cabana-protocol"] if flow and not flow.skills else ["cabana-protocol", "cabana-feature"]
    )
    for name in names:
        body = (REPO / "skills" / name / "SKILL.md").read_text().split("\n---\n", 1)[1].strip()
        out.append(f"<skill name={name!r}>\n{body}\n</skill>")
    if not flow:
        for w in files.for_lead(project.name):
            must = needed.steps(w, files)
            steps = prompts.instructions(w, task_id, found, cloud=True, must=must)
            out.append(f"<workflow name={w.name!r}>\n{steps}\n</workflow>")
    out.append(
        prompts.start(ops.store, task_id, files, project, found)
        if text is None
        else prompts.handoff(ops.store, task_id, files, project, text, found)
    )
    return "\n\n".join(out)


def folder(task_id: int) -> Path:
    """On the server."""
    return Path(f"/tmp/cabana/T{task_id}")


def helpers(ops: "Ops", task_id: int, files: Catalog, project: Project) -> list[Helper]:
    job = "The message that started you says what to do."
    # The lead can choose the workflow later, so it names the skill's path itself.
    skilled = {s.role for w in files.workflows.values() for s in w.steps if s.skill}
    rules = prompts.helper_skill(None)
    return [
        Helper(
            r.name,
            r.description,
            prompts.subagent(
                *(ops.store, task_id, r, project, folder(task_id), job),
                skill=rules if r.name in skilled else "",
            ),
            project.models[r.model],
        )
        for r in files.roles.values()
    ]


def start(ops: "Ops", task_id: int, text: str | None = None) -> str:
    """Start the task's agent on the task's branch, which it creates on the server if needed. With text
    it continues for an agent that is gone. Safe to repeat: it never starts two."""
    store, t = ops.store, ops.store.task(task_id)
    ready(ops, t["project"])
    project = ops._setup(t)
    files = ops.files(task_id).for_cloud(project)
    url, repo, branch = address(project), project.path, ops.branch_name(t)
    model = t["lead"] or project.models[files.setting(t["workflow"])]
    fetch(repo, project.base)
    if text is None:
        ops.check_skills(task_id)
    found = ops.found_skills(task_id, [s for w in files.workflows.values() for s in w.steps])
    files = files.with_skills(found, t["workflow"])
    if project.repo:
        base = tip(project, project.base)
        if not base:
            raise CabanaError(f"{project.name} has no branch {project.base} on {_site(project)}.")
    else:
        base = git(repo, "rev-parse", f"refs/remotes/origin/{project.base}").strip()
    if new := tip(project, branch) is None:
        with _asking():
            forge.forge_for(project).create_branch(branch, base)
    # The same for each try, so that Cursor knows a repeated one.
    seed = f"{ops.cfg.home}/{t['created_at']}/{task_id}/{len(store.sessions(task_id))}"
    agent = f"bc-{uuid.uuid5(uuid.NAMESPACE_URL, seed)}"
    try:
        run = ops.cloud.create(
            agent,
            f"T{task_id} {t['name'] or t['title']}",
            prompt(ops, task_id, files, project, text, found),
            model,
            url,
            branch,
            helpers(ops, task_id, files, project),
        )
    except Refused as e:
        if new:  # nothing runs on it
            with suppress(CabanaError):
                forge.forge_for(project).delete_branch(branch, base)
        if _no_access(e, project):
            place = INTEGRATIONS.removeprefix("https://")
            how = f"Allow it under Integrations at {place}."
            if project.forge == "gitlab":
                how = f"Connect GitLab at {place}, then choose Manage > Sync Repos there."
            raise CabanaError(f"Cursor cannot use {url}. {how}") from e
        raise
    with store.tx():
        s = store.add_session(task_id, agent, model, project.harness)
        store.event(task_id, MODELS, json.dumps(project.models))
        store.set("session", s, run_id=run, status=SessionStatus.WORKING)
        store.set("task", task_id, branch=branch)
        if text is None:
            _unpushed(ops, task_id, project)
    return agent


def _ahead(project: Project) -> int:
    """How many commits of the base branch here the server does not have, as of the last fetch or push."""
    if project.repo:
        return 0
    here, there = (f"refs/{x}/{project.base}" for x in ("heads", "remotes/origin"))
    if not all(git(project.path, "for-each-ref", ref).strip() for ref in (here, there)):
        return 0
    return _commits(project.path, here, there)


def _unpushed(ops: "Ops", task_id: int, project: Project) -> None:
    if n := _ahead(project):
        ops.store.add_item(
            task_id,
            "reminder",
            f"Started without your unpushed commits on {project.base}",
            f"`{project.base}` on this computer has {n} that {_site(project)} does not. The cloud agent works "
            "without them.",
            payload=json.dumps({"label": "Unpushed commits"}),
        )


def deliver(ops: "Ops", messages: list, text: str) -> None:
    """Send the agent these messages as one text, which begins its next turn. One that was tried
    before may have arrived."""
    task_id, store = messages[0]["task_id"], ops.store
    s = before = store.session(task_id)
    if s is None:
        raise CabanaError(f"T{task_id} has no chat. Use `cabana start T{task_id}`.")
    text = f"{text}\n\nEnd your turn with one JSON report, as your first message describes."
    try:
        again = any(m["tried_at"] for m in messages)
        run = ops.cloud.send(s["runner_id"], text, s["run_id"], again=again)
    except SessionLost:
        start(ops, task_id, text)
        store.event(task_id, "chat", f"{s['runner_id']} is gone. Started a new cloud agent.")
        s = store.session(task_id)
        run = s["run_id"]
    with store.tx():
        values = {"rejected": 0} if any(m["kind"] != "nudge" for m in messages) else {}
        store.set(
            *("session", s["id"]),
            run_id=run,
            closed_at=None,
            status=SessionStatus.WORKING,
            status_at=now(),
            **values,
        )
        ops.sent(messages, before)  # opens the turn, unless you stopped it meanwhile


def stop(ops: "Ops", s) -> None:
    """End its turn and free its place in your Cursor plan. A later message wakes it."""
    try:
        ops.cloud.stop(s["runner_id"])
        save_cost(ops, s)
    except SessionLost:
        pass


def cancel(ops: "Ops", s) -> None:
    """End its turn. Unlike `stop`, this does not put the agent away, so its unpushed work stays."""
    try:
        # A message that was tried before must not count this turn as its own.
        ops.store.set("session", s["id"], run_id=ops.cloud.cancel(s["runner_id"]))
        save_cost(ops, s)
    except SessionLost:
        pass


def save_cost(ops: "Ops", s) -> None:
    try:
        cost = ops.cloud.cost(s["runner_id"])
    except RunnerError:  # only shown, so nothing waits for it
        return
    if cost.complete:
        ops.store.set("session", s["id"], cost=cost.usd)


# reports


def parse(text: str) -> dict:
    """The JSON object in an agent's last message, also with words or a code fence around it."""
    first, last = text.find("{"), text.rfind("}")
    try:
        report = json.loads(text[first : last + 1], strict=False)
    except ValueError as e:
        raise CabanaError(
            f"Your last message was not one JSON object ({e}). End your turn with the report only."
        ) from e
    if not isinstance(report, dict) or report.get("kind") not in KINDS:
        raise CabanaError(f'"kind" must be one of {", ".join(KINDS)}.')
    return report


def _text(report: dict, key: str) -> str:
    if not isinstance(value := report.get(key), str):
        raise CabanaError(f'A {report["kind"]} report needs "{key}" as text.')
    return value


def _draw(of: dict, name: str, into: Path) -> None:
    """Turn a picture in the report into the file that the checks expect."""
    of.pop("visual", None)  # a path on the server means nothing here
    if page := of.pop("visual_html", None):
        if not isinstance(page, str):
            raise CabanaError("visual_html must be one HTML page as text.")
        path = into / f"{name}.html"
        path.write_text(page)
        of["visual"] = str(path)


def _draw_all(of: dict, name: str, into: Path) -> None:
    """The same for a question with its options."""
    _draw(of, name, into)
    options = of.get("options")
    for n, o in enumerate(options if isinstance(options, list) else []):
        if isinstance(o, dict):
            _draw(o, f"{name}-option-{n}", into)


def record(ops: "Ops", s, report: dict) -> None:
    """Do what the matching `cabana` command does. Raises if that rejects it."""
    store, task_id, kind = ops.store, s["task_id"], report["kind"]
    t = store.task(task_id)
    if report.get("name") and not t["name"]:
        store.rename(task_id, _text(report, "name"))
    flow = report.get("workflow")
    if flow and t["workflow_by"] != "user" and flow != t["workflow"]:
        ops.choose_workflow(task_id, _text(report, "workflow"))
    _note_helpers(ops, s, report.get("helpers"))
    if kind not in ("ask", "request-push"):
        decided = report.get("decided") or []
        if not isinstance(decided, list) or not all(isinstance(x, str) for x in decided):
            raise CabanaError("decided must be a list of text.")
        for x in decided:
            ops.decided(task_id, x)
    with tempfile.TemporaryDirectory() as tmp:
        _draw_all(report, "card", Path(tmp))
        asked = report.get("questions")
        for n, q in enumerate(asked if isinstance(asked, list) else []):
            if isinstance(q, dict):
                _draw_all(q, f"question-{n}", Path(tmp))
        if kind == "ask":
            ops.ask(task_id, json.dumps(report))
        elif kind == "request-push":
            _text(report, "commit")
            ops.request_push(task_id, json.dumps(report))
        elif kind == "tell":
            ops.tell(task_id, _text(report, "text"))
        elif kind == "done-step":
            ops.done_step(task_id, _text(report, "text"))
        elif kind == "skip-step":
            ops.skip_step(task_id, _text(report, "step"), _text(report, "text"))
        else:
            item_id, question = parse_part(_text(report, "item"))
            item = store.item(item_id)
            if item["task_id"] != task_id:
                raise CabanaError(f"Q{item['id']} belongs to another task.")
            if item["state"] == "open":
                ops.reply(item_id, _text(report, "text"), report.get("visual"), question)
            else:  # you decided meanwhile, and that is on its way to the agent
                store.turn_worked(task_id)


def _note_helpers(ops: "Ops", s, listed) -> None:
    """For the task page and the required steps (needed.py). What does not fit is left out."""
    if any(json.loads(e["body"])["run"] == s["run_id"] for e in _helpers(ops.store, s["task_id"])):
        return  # this report is read again
    # What the agent started with, as the settings may have changed since. Older tasks have no record.
    kept = ops.store.events(s["task_id"], MODELS)
    models = json.loads(kept[-1]["body"]) if kept else ops.cfg.now.cloud
    roles = ops.files(s["task_id"]).roles
    for h in listed if isinstance(listed, list) else []:
        if isinstance(h, dict) and (role := roles.get(str(h.get("role", "")).lower())):
            body = {
                "run": s["run_id"],
                "role": role.label,
                "doing": " ".join(str(h.get("doing", "")).split())[:80],
                "model": models[role.model],
                "started_at": s["turn_at"],
            }
            ops.store.event(s["task_id"], "helper", json.dumps(body))


def _helpers(store, task_id: int) -> list:
    return store.events(task_id, "helper")


def subagents(store, task_id: int) -> list[dict]:
    """The sub-agents that the reports named, as the task page shows them."""
    out = []
    for e in _helpers(store, task_id):
        h = json.loads(e["body"])
        keys = ("role", "doing", "model", "started_at")
        out.append({k: h[k] for k in keys} | {"state": "done", "done_at": e["created_at"]})
    return out


# the branch, on this computer


def _check_tip(project: Project, branch: str, commit: str) -> None:
    site, there = _site(project), tip(project, branch)
    if there is None:
        raise CabanaError(f"Push request rejected: {branch} is not on {site}. Push it and retry.")
    if there != commit:
        raise CabanaError(
            f"Push request rejected: it names commit {commit[:12]}, but {branch} on {site} is at "
            f"{there}. Push your work and name that branch's last commit."
        )


def work(ops: "Ops", t, commit: str) -> away.Work:
    """What the agent wants to push, of a project without a folder here."""
    project = ops.cfg.project(t["project"])
    _check_tip(project, t["branch"], commit)
    with _asking():
        return away.work(project, commit)


@contextmanager
def tree(ops: "Ops", t, commit: str, name: str = "checks") -> Iterator[Path]:
    """A fresh folder with the commit the agent wants to push, for the project's tests."""
    project = ops.cfg.project(t["project"])
    repo, branch = project.path, t["branch"]
    _check_tip(project, branch, commit)
    bring(repo, project.base, branch)
    path = ops.cfg.home / "files" / f"T{t['id']}" / name
    _drop(repo, path)  # left behind if cabana was stopped during the tests
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        git(repo, "worktree", "add", "--detach", str(path), commit, timeout=600)
        yield path
    finally:
        _drop(repo, path)


def _drop(repo: Path, path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)
    git(repo, "worktree", "prune")


def bring(repo: Path, *branches: str) -> None:
    """Get the branches from the server. The last one is the task's, which nothing here works on."""
    fetch(repo, *branches)
    branch = branches[-1]
    git(repo, "update-ref", f"refs/heads/{branch}", f"refs/remotes/origin/{branch}")


def clear(ops: "Ops", t) -> str | None:
    """Delete a cancelled task's branch, unless it holds work. Says what stays."""
    project = ops.cfg.project(t["project"])
    repo, branch, site = project.path, t["branch"], _site(project)
    if there := tip(project, branch):
        if project.repo:
            with _asking():
                more = forge.forge_for(project).compare(project.base, there).commits
        else:
            fetch(repo, project.base, branch)
            more = _commits(repo, there, f"refs/remotes/origin/{project.base}")
        if more:
            return (
                f"Branch {branch} was kept on {site}, because it has commits that are not merged."
            )
        if not forge.forge_for(project).delete_branch(branch, there):
            return f"Branch {branch} was kept on {site}, because it just changed."
    if not project.repo and git(repo, "for-each-ref", f"refs/heads/{branch}").strip():
        git(repo, "branch", "-D", branch)
    return None


# the loop


class Watch:
    """Reads the cloud agents' turns and sends what you wrote. An outage changes nothing: every
    round starts from the database, and a turn is over only once its card is saved."""

    def __init__(self, ops: "Ops"):
        self.ops, self.store = ops, ops.store
        self.told = False  # that the key is refused
        self.seen: dict[int, str] = {}  # each task's last error, because an outage repeats

    def round(self) -> str | None:
        """One look at every cloud task. Returns why the cloud cannot be asked, if it cannot."""
        problem = None
        sends = [(t, lambda t=t: self._send(t)) for t in self._due()]
        reads = [
            (s["task_id"], lambda s=s: self._read(s))
            for s in self.store.open_sessions(cloud=True)
            if s["turn_open"]
        ]
        for task_id, step in [*sends, *reads]:  # reading can take as long as the tests do
            try:
                step()
                self.seen.pop(task_id, None)
            except KeyRefused as e:
                problem = self.seen[task_id] = str(e)
                self._ask_for_key(task_id, problem)
            except Exception as e:  # noqa: BLE001 - one bad reply must not hold up the others
                said = str(e) if isinstance(e, CabanaError) else f"{type(e).__name__}: {e}"
                problem = problem or said
                if self.seen.get(task_id) != said:
                    print(f"T{task_id}: {said}", file=sys.stderr, flush=True)
                self.seen[task_id] = said
        if problem is None and (sends or reads):
            self._key_works()
        return problem

    def _due(self) -> list[int]:
        """The tasks whose agent is free and has a message to get."""
        out = []
        for task_id in dict.fromkeys(m["task_id"] for m in self.store.pending()):
            s = self.store.session(task_id)
            if not self.store.task(task_id)["cloud"] or s and s["turn_open"]:
                continue
            due = self.store.due(task_id)
            if due and (not due[0]["tried_at"] or older_than(due[0]["tried_at"], RETRY)):
                out.append(task_id)
        return out

    def _send(self, task_id: int) -> None:
        with locked(self.ops.cfg.home, "work", shared=True):  # an update waits for a delivery
            self.ops.send(task_id)

    def _read(self, s) -> None:
        with self.store.tx():
            if not self._current(s):  # an earlier task's tests can take minutes
                return
        try:
            run = self.ops.cloud.run(s["runner_id"], s["run_id"])
        except SessionLost:  # the next message starts a new agent
            self._ended(s, "The cloud agent is gone.")
            return
        if run.active:
            return
        save_cost(self.ops, s)
        name = self.ops.cloud.label
        if run.finished and is_limit(run.result or ""):  # another turn would end the same way
            self._stopped(s, NO_USAGE.format(name), f"{name} said: {run.result.strip()}", True)
        elif run.finished:
            self._take(s, run.result)
        elif run.status == "CANCELLED":
            self._stopped(s, f"Stopped at {name}", f"Its turn was cancelled on {name}'s page.")
        else:
            self._ended(s, f"Its turn ended as {run.status.lower()} at {name}.")

    def _current(self, s) -> bool:
        """You did not close, cancel or finish it meanwhile. Call it in a transaction."""
        now_ = self.store.session(s["task_id"])
        same = now_["id"] == s["id"] and now_["run_id"] == s["run_id"]
        return same and now_["turn_open"] and self.store.task(s["task_id"])["state"] != "done"

    def _take(self, s, text: str) -> None:
        try:
            try:
                record(self.ops, s, parse(text))
            except (KeyError, TypeError, ValueError, AttributeError) as e:  # an odd report
                raise CabanaError(f"The report could not be read ({type(e).__name__}: {e}).") from e
            self.store.set("session", s["id"], status=SessionStatus.IDLE, status_at=now())
        except RunnerError:  # The server could not be reached. The same turn is read again
            raise
        except CheckFailed as e:  # the report was right in form, so it is not a rejected one
            if e.item:  # the card ended the turn
                self.store.set("session", s["id"], status=SessionStatus.IDLE, status_at=now())
                return
            with self.store.tx():
                if self._current(s):
                    self._idle(s)
                    self.store.add_message(s["task_id"], "nudge", str(e))
        except CabanaError as e:
            if s["rejected"] >= REJECTIONS:
                said = text.strip()[-SHOWN:] or "Nothing."
                self._stopped(s, "Its reports were rejected", f"{e}\n\nIts last message:\n\n{said}")
                return
            with self.store.tx():
                if self._current(s):
                    self._idle(s, rejected=s["rejected"] + 1)
                    self.store.add_message(s["task_id"], "nudge", f"Your report was rejected: {e}")

    def _ended(self, s, why: str) -> None:
        """A turn without a report. The agent gets one more."""
        if s["turn_nudged"]:
            self._stopped(s, "Stopped early twice", why)
            return
        with self.store.tx():
            if self._current(s):
                self._idle(s)
                self.store.add_message(s["task_id"], "nudge", prompts.nudge(s["task_id"]))

    def _stopped(self, s, title: str, brief: str, limit: bool = False) -> None:
        with self.store.tx():
            if self._current(s):
                if limit:
                    self.store.add_limit(self.ops.cloud.agent, s["model"])
                self._idle(s)
                self.store.add_item(s["task_id"], "stopped", title, brief)

    def _idle(self, s, **values) -> None:
        self.store.set("session", s["id"], turn_open=0, checks_pid=None, **values)
        self.store.set("session", s["id"], status=SessionStatus.IDLE, status_at=now())

    def _ask_for_key(self, task_id: int, why: str) -> None:
        if not self.told and not self._key_cards():
            self.store.add_item(
                task_id,
                "reminder",
                f"{self.ops.cloud.label} needs a new API key",
                f"{why} Replace it on the {self.ops.cloud.key_page}. Your cloud tasks then go on by themselves.",
                payload=json.dumps({"label": "Cloud key", "cloud_key": True}),
            )
        self.told = True

    def _key_works(self) -> None:
        self.told = False
        for i in self._key_cards():
            self.store.set("item", i["id"], state="withdrawn")

    def _key_cards(self) -> list:
        return [
            i for i in self.store.open_items() if "cloud_key" in json.loads(i["payload"] or "{}")
        ]
