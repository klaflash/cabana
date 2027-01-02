"""Push an approved commit, open its pull request, merge and watch it. Except for logins and the setup
page, only this runs gh or glab."""

import base64
import json
import os
import re
import subprocess
import time
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol
from urllib.parse import quote

from cabana.config import CabanaError, Project


class NotYet(CabanaError):
    """The server is still working something out. Trying the merge again later can help."""


class NeedsApproval(CabanaError):
    """Someone else must approve the pull request before the server merges it."""


def run(
    cwd: Path,
    *args: str,
    timeout: int = 120,
    env: dict[str, str] | None = None,
    given: str | None = None,
) -> str:
    quiet = {"GIT_TERMINAL_PROMPT": "0", "GH_PROMPT_DISABLED": "1", "GLAB_NO_PROMPT": "1"}
    env = {**os.environ, **quiet, **(env or {})}
    try:
        p = subprocess.run(
            args,
            cwd=cwd,
            env=env,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            # On its standard input, if there is something to give.
            **({"stdin": subprocess.DEVNULL} if given is None else {"input": given}),
        )
    except FileNotFoundError as e:
        raise CabanaError(f"{args[0]} is not on PATH.") from e
    except subprocess.TimeoutExpired as e:
        raise CabanaError(f"{args[0]} {args[1]} did not finish in {timeout}s.") from e
    if p.returncode:
        said = (p.stderr.strip() or p.stdout.strip())[-600:]
        raise CabanaError(f"{args[0]} {args[1]}: {said or f'exit {p.returncode}'}")
    return p.stdout


def push(repo: Path, commit: str, branch: str) -> None:
    """Push exactly this commit, wherever the branch is by now. Never forces."""
    run(repo, "git", "push", "origin", f"{commit}:refs/heads/{branch}", timeout=600)


def delete_branch(repo: Path, commit: str, branch: str) -> bool:
    """Delete a branch on the server. False if it has other commits than this one, so it stays."""
    ref = f"refs/heads/{branch}"
    found = run(repo, "git", "ls-remote", "origin", ref, timeout=30).split()
    if not found:
        return True  # the server can be set to do this itself
    if found[0] != commit:
        return False
    lease = f"--force-with-lease={ref}:{commit}"  # refuses if someone pushes in between
    run(repo, "git", "push", "--no-verify", lease, "origin", f":{ref}", timeout=60)
    return True


def has_commit(repo: Path, commit: str, branch: str) -> bool:
    """The branch on the server is at exactly this commit."""
    found = run(repo, "git", "ls-remote", "origin", f"refs/heads/{branch}", timeout=30).split()
    return bool(found) and found[0] == commit


@dataclass(frozen=True)
class Origin:
    """The address of `origin` without its login, which can be a token."""

    host: str  # as written, so it can be an SSH alias. Empty if it cannot be read for sure
    path: str  # owner/repo. Empty if it may hold part of a login
    ssh: bool


SSH_NAME = r"[A-Za-z0-9][A-Za-z0-9._-]*"  # never starts with -, which ssh would take as an option
WEB_PORTS = {"http": "80", "https": "443"}


def origin(repo: Path) -> Origin | None:
    """None without an `origin` on a server. Never raises or passes on the address itself."""
    try:
        address = run(repo, "git", "remote", "get-url", "origin", timeout=5).strip()
    except (CabanaError, OSError):  # or macOS does not let cabana read the folder
        return None
    # https://host/owner/repo.git, ssh://git@host:22/owner/repo.git or git@host:owner/repo.git
    if m := re.fullmatch(r"(https?|ssh|git)://([^/]+)/(.+)", address, re.IGNORECASE):
        scheme, server, path = m[1].lower(), m[2], m[3]
    elif m := re.fullmatch(r"([^/:]+):(?!//)(.+)", address):
        scheme, server, path = "ssh", m[1], m[2]
    else:
        return None  # a folder on this computer
    if path.startswith(":") or re.search("[@?#]", path):
        # A remote helper, or a password with a / in it, which puts its end in the path.
        return Origin("", "", scheme == "ssh")
    host = ""
    if m := re.fullmatch(rf"({SSH_NAME})(?::(\d*))?", server.rpartition("@")[2]):
        host, port = m[1], m[2]
        if scheme in WEB_PORTS and port and port != WEB_PORTS[scheme]:
            host += f":{port}"
    return Origin(host, path.strip("/").removesuffix(".git"), scheme == "ssh")


def _full_name(host: str) -> bool:
    """Like git.example.com. An SSH alias is often short, or like github.com-work."""
    return bool(re.fullmatch(r"(?:[a-z0-9-]+\.)+(?:[a-z]+|xn--[a-z0-9-]+)(?::\d+)?", host))


def _known(host: str, projects: Iterable[Project]) -> tuple[str, str] | None:
    """The forge and main host of a host that needs no guess."""
    if host in ("github.com", "ssh.github.com"):
        return "github", "github.com"
    if host in ("gitlab.com", "altssh.gitlab.com"):
        return "gitlab", "gitlab.com"
    kinds = {p.forge for p in projects if p.forge_host.lower() == host}
    return (kinds.pop(), host) if len(kinds) == 1 else None


def identify(origin: Origin, projects: Iterable[Project]) -> tuple[str, str]:
    """`github` or `gitlab`, and the host. An empty forge means unclear, and the host is then only
    a suggestion. `projects` are the ones already added."""
    projects = list(projects)
    host = origin.host.lower()
    if found := _known(host, projects):
        return found
    if origin.ssh:
        # Your SSH config knows what an alias stands for. This opens no connection.
        try:
            said = run(Path.home(), "ssh", "-G", "--", origin.host, timeout=5)
        except (CabanaError, OSError):
            return "", host if _full_name(host) else ""
        m = re.search(rf"^hostname ({SSH_NAME})$", said, re.MULTILINE)
        host = m[1].lower() if m else ""
        if found := _known(host, projects):
            return found
    if not _full_name(host):
        return "", ""
    first = host.split(".")[0]
    if host.endswith(".ghe.com"):
        return "github", host
    return (first if first in ("github", "gitlab") else ""), host


def without_logins(text: str) -> str:
    """Drops everything up to an @ in each word, because a cut-off address can start anywhere, and
    what follows a ? or # in an address."""
    return re.sub(r"[?#]\S*=\S*", "", re.sub(r"\S*@", "", text))


def repo_url(project: Project) -> str | None:
    """The repository's web page. None without an `origin` on a server."""
    if project.repo:
        return f"https://{project.forge_host}/{quote(project.repo)}"
    o = origin(project.path)
    if not o or not o.path:
        return None
    # The host in `origin` can be an SSH alias, so use the configured one.
    return f"https://{project.forge_host}/{quote(o.path)}"


@dataclass(frozen=True)
class PrStatus:
    """A pull request and the checks that matter now: its own, or the base branch's once merged."""

    state: str  # open, merged or closed
    head: str
    checks: str  # passed, failed, running or none
    merged_at: str | None = None
    failed: list[tuple[str, str]] = field(default_factory=list)  # name and address
    conflict: bool | None = None  # with the base branch. None: the server has not worked it out
    no_ci: bool = False  # no check is expected, so there is nothing to wait for
    complete: bool = False  # all the checks that this commit should have are there
    # The pipeline that goes on only after a click on the server, and the jobs to start.
    manual: str | None = None
    manual_jobs: list[str] = field(default_factory=list)


# One request for everything. Checks sit on commits: the last one, the merge commit, and the newest
# one on the base branch. The base branch's last commits and the change's files tell if any will come.
GITHUB_STATUS = """query($url: URI!) { resource(url: $url) { ... on PullRequest {
  state mergeable headRefOid mergedAt mergeCommit { oid ...checks }
  baseRef { target { ... on Commit { oid ...checks
    history(first: 10) { nodes { oid ...names } } } } }
  repository { pullRequests(first: 5, states: MERGED,
    orderBy: {field: UPDATED_AT, direction: DESC}) { nodes {
      commits(last: 1) { nodes { commit { oid ...names } } } } } }
  commits(last: 1) { nodes { commit { oid ...checks tree { entries { name } } } } } } } }
fragment names on Commit { statusCheckRollup { state contexts(first: 50) { nodes {
  ... on CheckRun { name } ... on StatusContext { context } } } } }
fragment checks on Commit { statusCheckRollup { state contexts(first: 100) { nodes {
  ... on CheckRun { name conclusion detailsUrl }
  ... on StatusContext { context state targetUrl } } } } }"""
GITHUB_FAILED = {"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE"}
CI_FILES = {
    ".github",
    ".circleci",
    ".buildkite",
    ".travis.yml",
    "azure-pipelines.yml",
    "Jenkinsfile",
}
RECENT = 10  # commits, as in GITHUB_STATUS
CHECKS = {
    "SUCCESS": "passed",
    "FAILURE": "failed",
    "ERROR": "failed",  # GitHub
    "success": "passed",
    "skipped": "passed",
    "failed": "failed",
    "canceled": "failed",
}


def expects_none(head: dict, tip: dict) -> bool:
    """Neither the last commits on the base branch had checks, nor does this one set any up."""
    recent = (tip.get("history") or {}).get("nodes") or []
    files = {e["name"] for e in (head.get("tree") or {}).get("entries") or []}
    unchecked = len(recent) == RECENT and not any(c["statusCheckRollup"] for c in recent)
    return unchecked and bool(files) and not files & CI_FILES


def check_names(commit: dict) -> set[str]:
    contexts = (commit.get("statusCheckRollup") or {}).get("contexts") or {}
    return {c.get("name") or c.get("context") for c in contexts.get("nodes") or []}


def has_usual(commit: dict, earlier: list[dict]) -> bool:
    """It has each check that ran on at least 2 of the last 5 commits like it. False if there were
    none, because then nothing says what to expect."""
    earlier = [c for c in earlier if c.get("oid") != commit.get("oid")][:5]
    seen = Counter(name for c in earlier for name in check_names(c))
    usual = {name for name, n in seen.items() if n >= 2}
    return bool(usual) and usual <= check_names(commit)


def github_status(raw: str) -> PrStatus:
    pr = json.loads(raw)["data"]["resource"]
    merged = pr["mergeCommit"]
    head = pr["commits"]["nodes"][0]["commit"]
    rollup = (merged or head)["statusCheckRollup"]
    # A newer merge cancels this one's deployment, which reads as failed. The newest commit contains
    # this one, so its checks decide.
    tip = (pr.get("baseRef") or {}).get("target") or {}
    newer = tip.get("statusCheckRollup") if merged and tip.get("oid") != merged.get("oid") else None
    if newer and rollup and CHECKS.get(rollup["state"]) == "failed":
        rollup = newer
    failed = [
        (c.get("name") or c.get("context"), c.get("detailsUrl") or c.get("targetUrl") or "")
        for c in (rollup["contexts"]["nodes"] if rollup else [])
        if (c.get("conclusion") or c.get("state")) in GITHUB_FAILED
    ]
    checks = CHECKS.get(rollup["state"], "running") if rollup else "none"
    conflict = {"CONFLICTING": True, "MERGEABLE": False}.get(pr.get("mergeable"))
    no_ci = checks == "none" and not head["statusCheckRollup"] and expects_none(head, tip)
    state = pr["state"].lower()
    if merged:
        complete = has_usual(merged, (tip.get("history") or {}).get("nodes") or [])
    else:
        others = ((pr.get("repository") or {}).get("pullRequests") or {}).get("nodes") or []
        complete = has_usual(head, [n["commits"]["nodes"][0]["commit"] for n in others])
    at = pr["mergedAt"]
    return PrStatus(state, pr["headRefOid"], checks, at, failed, conflict, no_ci, complete)


# What GitLab says when it tries out a pipeline that would not exist.
NO_CI_FILE = "Missing CI config file"
NO_PIPELINE = (
    NO_CI_FILE,
    "The resulting pipeline would have been empty",
    "The pipeline did not run",
)


# Reasons GitLab gives for not merging. These pass by themselves.
GITLAB_BUSY = ("unchecked", "checking", "preparing", "approvals_syncing", "ci_still_running")
GITLAB_BLOCKED = {
    "ci_must_pass": "its pipeline must pass first",
    "commits_status": "its branch is gone or has no commits",
    "conflict": "it has conflicts",
    "discussions_not_resolved": "it has unresolved threads",
    "draft_status": "it is a draft",
    "merge_request_blocked": "another merge request blocks it",
    "need_rebase": "it must be rebased first",
    "not_approved": "it still needs an approval",
    "requested_changes": "a reviewer asked for changes",
    "status_checks_must_pass": "its external status checks must pass first",
}
MERGE_TRIES, MERGE_WAIT_SECONDS = 6, 2


def gitlab_status(
    mr: dict,
    pipeline: dict | None,
    commit: str | None = None,
    no_ci: bool = False,
    manual_jobs: list[str] | None = None,
) -> PrStatus:
    """`commit` is the one whose pipeline matters: the last one, or what the merge made."""
    state = {"opened": "open", "locked": "open"}.get(mr["state"], mr["state"])
    checks = CHECKS.get(pipeline["status"], "running") if pipeline else "none"
    failed = [("Pipeline", pipeline["web_url"])] if checks == "failed" else []
    # `has_conflicts` is false until GitLab has checked, so on its own it does not mean "none".
    checked = mr.get("merge_status") in ("can_be_merged", "cannot_be_merged")
    conflict = bool(mr.get("has_conflicts")) if checked else None
    # One status covers all jobs. Right after a push it can still be the pipeline of the last one.
    complete = bool(pipeline) and pipeline.get("sha") == (commit or mr["sha"])
    merged_at = mr.get("merged_at")
    manual = pipeline["web_url"] if pipeline and pipeline["status"] == "manual" else None
    return PrStatus(
        *(state, mr["sha"], checks, merged_at, failed, conflict, no_ci, complete),
        manual=manual,
        manual_jobs=manual_jobs or [],
    )


# Color codes and GitLab's section markers, and the time in front of GitHub's lines.
LOG_NOISE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|section_(?:start|end):\d+:[^\r\n]*")
GITHUB_TIME = re.compile(r"^\ufeff?\d{4}-\d\d-\d\dT[\d:.]+Z ?", re.MULTILINE)


@dataclass(frozen=True)
class JobLog:
    name: str
    url: str
    text: str  # all of it


def clean_log(raw: str) -> str:
    return "\n".join(x.rstrip() for x in LOG_NOISE.sub("", raw).split("\n") if x.strip())


@dataclass(frozen=True)
class Changed:
    path: str
    old: str  # its path before. The same unless it was renamed
    state: str  # A, M, D or R, as in Git
    added: int
    removed: int
    lines: list[str] | None  # the added and removed ones. None: the server does not show them


@dataclass(frozen=True)
class Change:
    """What a commit adds to a branch, since it left that branch."""

    commits: int
    files: list[Changed]
    complete: bool  # False: there are more files or lines than the server shows


@dataclass(frozen=True)
class Entry:
    kind: str  # file, folder, link or another
    id: str


def _patch_lines(patch: str) -> list[str]:
    """Without the ones around the change, which can differ if the base branch changed there."""
    return [x for x in patch.split("\n") if x.startswith(("+", "-"))]


class Forge(Protocol):
    def check(self) -> None: ...  # installed and logged in
    def find_pr(self, branch: str) -> str | None: ...  # an open one, so a retry never opens two
    def create_pr(self, branch: str, base: str, title: str, body: str) -> str: ...
    def update_pr(self, url: str, title: str, body: str) -> None: ...
    def status(self, url: str) -> PrStatus: ...
    def merge(self, url: str, commit: str) -> None: ...  # refuses if the PR has another head
    def failed_logs(self, name: str, url: str) -> list[JobLog]: ...  # of one PrStatus.failed
    def tip(self, branch: str) -> str | None: ...  # its commit on the server
    def create_branch(self, branch: str, commit: str) -> None: ...  # a commit the server has
    def delete_branch(self, branch: str, commit: str) -> bool: ...  # False if it is at another one
    def compare(self, base: str, commit: str) -> Change: ...
    def entries(self, commit: str, folder: str) -> dict[str, Entry]: ...  # {} if it has none
    def blob(self, id: str) -> str: ...  # the text of a file, or where a link leads


class Api(Protocol):
    """Sends requests to GitHub or GitLab. `repo` is how a path names the repository."""

    repo: str

    def call(self, method: str, path: str, body: dict | None = None): ...  # the JSON it answers
    def text(self, path: str) -> str: ...


class Cli:
    """Through gh or glab, with your login there. They fill in the repository of this folder."""

    SECONDS = 30
    TEXT_SECONDS = 120

    def __init__(self, project: Project):
        self.path, github = project.path, project.forge == "github"
        self.tool = "gh" if github else "glab"
        self.repo = "{owner}/{repo}" if github else ":id"
        self.host = (f"--hostname={project.forge_host}",) if github else ()

    def check(self, host: str) -> None:
        run(self.path, self.tool, "auth", "status", f"--hostname={host}")

    def call(self, method: str, path: str, body: dict | None = None):
        given = None if body is None else json.dumps(body)
        sent = () if body is None else ("--input=-",)
        args = (*self.host, f"--method={method}", path, *sent)
        said = run(self.path, self.tool, "api", *args, timeout=self.SECONDS, given=given)
        try:
            return json.loads(said) if said.strip() else None
        except ValueError as e:
            raise CabanaError(f"{self.tool} api: the answer could not be read.") from e

    def text(self, path: str) -> str:
        args = (self.path, self.tool, "api", *self.host, path)
        colors = "--allow-escape-sequences"
        try:
            return run(*args, timeout=self.TEXT_SECONDS)
        except CabanaError as e:
            if colors not in str(e):  # a newer gh asks for it, and an older one does not know it
                raise
        return run(*args, colors, timeout=self.TEXT_SECONDS)


def _number(url: str) -> str:
    """Of a pull request."""
    return url.rstrip("/").rsplit("/", 1)[-1]


UNREADABLE = (ValueError, KeyError, TypeError, AttributeError, IndexError)
# GitHub merges through a queue if the base branch has one, and then takes no direct merge.
GITHUB_MERGE = """query($url: URI!) { resource(url: $url) { ... on PullRequest {
  id state isMergeQueueEnabled isInMergeQueue } } }"""
GITHUB_MERGE_NOW = """mutation($input: MergePullRequestInput!) {
  mergePullRequest(input: $input) { clientMutationId } }"""
GITHUB_ENQUEUE = """mutation($input: EnqueuePullRequestInput!) {
  enqueuePullRequest(input: $input) { clientMutationId } }"""

GITHUB_UPDATE = """mutation($input: UpdateRefsInput!) {
  updateRefs(input: $input) { clientMutationId } }"""


class GitHub:
    def __init__(self, project: Project, api: Api | None = None):
        self.api = api or Cli(project)
        self.host, self.method = project.forge_host, project.merge
        self.repo = f"repos/{self.api.repo}"

    def check(self) -> None:
        self.api.check(self.host)

    def _graphql(self, query: str, **variables) -> dict:
        return self.api.call("POST", "graphql", {"query": query, "variables": variables})["data"]

    def find_pr(self, branch: str) -> str | None:
        owner = self.api.repo.partition("/")[0]
        head = f"{owner}:{quote(branch, safe='/')}"
        found = self.api.call("GET", f"{self.repo}/pulls?state=open&head={head}")
        return found[0]["html_url"] if found else None

    def create_pr(self, branch: str, base: str, title: str, body: str) -> str:
        text = {"title": title, "body": body}
        made = self.api.call("POST", f"{self.repo}/pulls", {"head": branch, "base": base} | text)
        return made["html_url"]

    def update_pr(self, url: str, title: str, body: str) -> None:
        text = {"title": title, "body": body}
        self.api.call("PATCH", f"{self.repo}/pulls/{_number(url)}", text)

    def status(self, url: str) -> PrStatus:
        try:
            return github_status(json.dumps({"data": self._graphql(GITHUB_STATUS, url=url)}))
        except UNREADABLE as e:
            raise CabanaError(f"GitHub: cannot read the state of {url}.") from e

    def merge(self, url: str, commit: str) -> None:
        try:
            pr = self._graphql(GITHUB_MERGE, url=url)["resource"]
            state, queue, queued = pr["state"], pr["isMergeQueueEnabled"], pr["isInMergeQueue"]
            what = {"pullRequestId": pr["id"], "expectedHeadOid": commit}
        except UNREADABLE as e:
            raise CabanaError(f"GitHub: cannot read the state of {url}.") from e
        if state == "MERGED" or queued:
            return
        if queue:
            self._graphql(GITHUB_ENQUEUE, input=what)
        else:
            how = {"mergeMethod": self.method.upper()}
            self._graphql(GITHUB_MERGE_NOW, input=what | how)

    def failed_logs(self, name: str, url: str) -> list[JobLog]:
        m = re.search(r"/actions/runs/\d+/job/(\d+)", url)
        if not m:
            return []  # another service, such as Vercel
        raw = self.api.text(f"{self.repo}/actions/jobs/{m[1]}/logs")
        return [JobLog(name, url, clean_log(GITHUB_TIME.sub("", raw)))]

    def tip(self, branch: str) -> str | None:
        # Unlike the request for one branch, this does not fail if there is none.
        path = f"{self.repo}/git/matching-refs/heads/{quote(branch, safe='/')}"
        found = self.api.call("GET", path)
        ref = f"refs/heads/{branch}"  # others can begin with the same name
        return next((r["object"]["sha"] for r in found if r["ref"] == ref), None)

    def create_branch(self, branch: str, commit: str) -> None:
        fields = {"ref": f"refs/heads/{branch}", "sha": commit}
        self.api.call("POST", f"{self.repo}/git/refs", fields)

    def delete_branch(self, branch: str, commit: str) -> bool:
        if (tip := self.tip(branch)) != commit:
            return tip is None  # the server can be set to do this itself
        # GitHub refuses it if someone pushes in between.
        update = {"name": f"refs/heads/{branch}", "beforeOid": commit, "afterOid": "0" * 40}
        what = {"repositoryId": self.api.call("GET", self.repo)["node_id"], "refUpdates": [update]}
        self._graphql(GITHUB_UPDATE, input=what)
        return True

    FILES = 300  # that a comparison shows at most

    def compare(self, base: str, commit: str) -> Change:
        said = self.api.call("GET", f"{self.repo}/compare/{quote(base, safe='')}...{commit}")
        states = {"added": "A", "removed": "D", "renamed": "R", "copied": "A"}
        files = []
        try:
            for f in said.get("files") or []:
                patch = f.get("patch")
                # Without a patch it is binary, large or only renamed. The same content is the same
                # change.
                shown = [f"is {f['sha']}"] if patch is None else _patch_lines(patch)
                name, old = f["filename"], f.get("previous_filename") or f["filename"]
                state = states.get(f["status"], "M")
                files.append(Changed(name, old, state, f["additions"], f["deletions"], shown))
            return Change(said["ahead_by"], files, len(files) < self.FILES)
        except UNREADABLE as e:
            raise CabanaError(f"GitHub: cannot read the change of {commit[:7]}.") from e

    def entries(self, commit: str, folder: str) -> dict[str, Entry]:
        try:
            found = self.api.call("GET", f"{self.repo}/contents/{quote(folder)}?ref={commit}")
        except CabanaError as e:
            if "HTTP 404" in str(e):
                return {}
            raise
        if not isinstance(found, list):  # a file
            return {}
        kinds = {"file": "file", "dir": "folder", "symlink": "link"}
        return {e["name"]: Entry(kinds.get(e["type"], e["type"]), e["sha"]) for e in found}

    def blob(self, id: str) -> str:
        said = self.api.call("GET", f"{self.repo}/git/blobs/{id}")
        return base64.b64decode(said["content"]).decode(errors="replace")


class GitLab:
    def __init__(self, project: Project, api: Api | None = None):
        self.api = api or Cli(project)
        self.host, self.method = project.forge_host, project.merge
        self.repo = f"projects/{self.api.repo}"

    def check(self) -> None:
        self.api.check(self.host)

    def _get(self, path: str):
        return self.api.call("GET", path)

    def find_pr(self, branch: str) -> str | None:
        ref = quote(branch, safe="")
        found = self._get(f"{self.repo}/merge_requests?state=opened&source_branch={ref}")
        return found[0]["web_url"] if found else None

    def create_pr(self, branch: str, base: str, title: str, body: str) -> str:
        fields = {"source_branch": branch, "target_branch": base}
        fields |= {"title": title, "description": body}
        return self.api.call("POST", f"{self.repo}/merge_requests", fields)["web_url"]

    def update_pr(self, url: str, title: str, body: str) -> None:
        self.api.call("PUT", self._mr(url), {"title": title, "description": body})

    def _mr(self, url: str) -> str:
        return f"{self.repo}/merge_requests/{_number(url)}"

    def _no_pipeline(self, branch: str, reasons: tuple[str, ...]) -> bool:
        """GitLab tries out a pipeline for the branch, without running it. False if it cannot say."""
        ref = quote(branch, safe="")
        try:
            said = self._get(f"{self.repo}/ci/lint?dry_run=true&dry_run_ref={ref}")
        except CabanaError:
            return False
        return not said["valid"] and any(e.startswith(reasons) for e in said["errors"])

    def _manual_jobs(self, pipeline: int) -> list[str]:
        """The jobs that hold it up. Others with a button can stay as they are."""
        path = f"{self.repo}/pipelines/{pipeline}/jobs?scope%5B%5D=manual&per_page=100"
        try:
            return sorted(j["name"] for j in self._get(path) if not j.get("allow_failure"))
        except CabanaError:  # only shown
            return []

    def status(self, url: str) -> PrStatus:
        try:
            mr = self._get(self._mr(url))
            pipeline, landed = mr.get("head_pipeline"), None
            if mr["state"] == "merged":
                # A fast-forward merge makes no commit of its own.
                landed = mr["merge_commit_sha"] or mr["squash_commit_sha"] or mr["sha"]
                ref = f"ref={quote(mr['target_branch'], safe='')}&per_page=1"
                query = f"{self.repo}/pipelines?{ref}"
                pipeline = next(iter(self._get(f"{query}&sha={landed}")), None)
                if pipeline and CHECKS.get(pipeline["status"]) == "failed":
                    # A newer merge can cancel this pipeline. The newest one contains this change.
                    pipeline = next(iter(self._get(query)), pipeline)
            no_ci = False
            if not pipeline and mr["state"] == "merged":
                no_ci = self._no_pipeline(mr["target_branch"], NO_PIPELINE)
            elif not pipeline and mr["state"] == "opened":
                # The trial is not for a merge request, whose jobs can have rules of their own.
                no_ci = self._no_pipeline(mr["source_branch"], (NO_CI_FILE,))
            waits = pipeline and pipeline["status"] == "manual"
            jobs = self._manual_jobs(pipeline["id"]) if waits else []
            return gitlab_status(mr, pipeline, landed, no_ci, jobs)
        except UNREADABLE as e:
            raise CabanaError(f"GitLab: cannot read the state of {url}.") from e

    def _approve(self, mr: str, commit: str) -> None:
        """Give your approval if GitLab takes it. Raises if someone else must approve too."""
        given = self._get(f"{mr}/approvals")
        if given.get("user_can_approve") and not given.get("user_has_approved"):
            try:
                self.api.call("POST", f"{mr}/approve", {"sha": commit})
            except CabanaError as e:
                raise CabanaError(
                    f"GitLab did not take your approval. Approve it there.\n\n{e}"
                ) from e
            given = self._get(f"{mr}/approvals")
        if left := given.get("approvals_left"):
            count = "1 more approval" if left == 1 else f"{left} more approvals"
            yours = "You approved it" if given.get("user_has_approved") else "You cannot approve it"
            raise NeedsApproval(f"{yours}, and it needs {count} from someone else.")

    def _unblock(self, mr: str, commit: str) -> None:
        """Return once GitLab would merge it. Raises with the reason if it would not."""
        for tried in range(MERGE_TRIES):
            if tried:
                time.sleep(MERGE_WAIT_SECONDS)
            # Older versions do not have this field. The merge then says what is wrong.
            status = self._get(mr).get("detailed_merge_status") or "mergeable"
            if status == "mergeable":
                return
            if status == "not_approved":
                self._approve(mr, commit)  # GitLab takes a moment to count it
            elif status not in GITLAB_BUSY:
                break
        if status in GITLAB_BUSY:
            raise NotYet("GitLab is still checking the merge request. Try again in a moment.")
        reason = GITLAB_BLOCKED.get(status, status.replace("_", " "))
        raise CabanaError(f"GitLab does not allow the merge: {reason}.")

    def merge(self, url: str, commit: str) -> None:
        self._unblock(self._mr(url), commit)
        # GitLab's project settings decide the rest.
        fields = {"sha": commit, "squash": self.method == "squash"}
        self.api.call("PUT", f"{self._mr(url)}/merge", fields)

    def failed_logs(self, name: str, url: str) -> list[JobLog]:
        m = re.search(r"/pipelines/(\d+)", url)
        if not m:
            return []
        try:
            jobs = self._get(f"{self.repo}/pipelines/{m[1]}/jobs?scope%5B%5D=failed&per_page=20")
            return [
                JobLog(
                    j["name"],
                    j["web_url"],
                    clean_log(self.api.text(f"{self.repo}/jobs/{j['id']}/trace")),
                )
                for j in jobs
                if not j.get("allow_failure")
            ]
        except UNREADABLE as e:
            raise CabanaError(f"GitLab: cannot read the jobs of {url}.") from e

    def tip(self, branch: str) -> str | None:
        # Not from the list of branches: GitLab keeps that for a while, with their old commits.
        try:
            return self._get(self._branch(branch))["commit"]["id"]
        except CabanaError as e:
            if "404 Branch Not Found" in str(e):  # not the same as a project it does not find
                return None
            raise

    def _branch(self, branch: str) -> str:
        return f"{self.repo}/repository/branches/{quote(branch, safe='')}"

    def create_branch(self, branch: str, commit: str) -> None:
        self.api.call("POST", f"{self.repo}/repository/branches", {"branch": branch, "ref": commit})

    def delete_branch(self, branch: str, commit: str) -> bool:
        if (tip := self.tip(branch)) != commit:
            return tip is None  # the server can be set to do this itself
        # GitLab cannot make sure that nobody pushes in between.
        self.api.call("DELETE", self._branch(branch))
        return True

    def compare(self, base: str, commit: str) -> Change:
        ask = f"from={quote(base, safe='')}&to={commit}&straight=false"
        said = self._get(f"{self.repo}/repository/compare?{ask}")
        files, complete = [], True
        try:
            for f in said["diffs"]:
                hidden = f.get("too_large") or f.get("collapsed")
                complete = complete and not hidden
                diff = f["diff"]
                lines = _patch_lines(diff)
                added = sum(x.startswith("+") for x in lines)
                state = "A" if f["new_file"] else "D" if f["deleted_file"] else "M"
                state = "R" if f["renamed_file"] else state
                shown = [f"mode {f.get('a_mode')} {f.get('b_mode')}", *lines]
                if hidden or diff.startswith("Binary files"):
                    shown = None
                counts = added, len(lines) - added
                files.append(Changed(f["new_path"], f["old_path"], state, *counts, shown))
            return Change(len(said["commits"]), files, complete and not said["compare_timeout"])
        except UNREADABLE as e:
            raise CabanaError(f"GitLab: cannot read the change of {commit[:7]}.") from e

    PAGE = 100

    def entries(self, commit: str, folder: str) -> dict[str, Entry]:
        ask = f"ref={commit}&path={quote(folder, safe='')}&per_page={self.PAGE}"
        found, page = [], 1
        while len(found) == self.PAGE * (page - 1):
            try:
                found += self._get(f"{self.repo}/repository/tree?{ask}&page={page}")
            except CabanaError as e:
                if "HTTP 404" in str(e):
                    return {}
                raise
            page += 1
        kinds = {"040000": "folder", "120000": "link", "160000": "repository"}
        return {e["name"]: Entry(kinds.get(e["mode"], "file"), e["id"]) for e in found}

    def blob(self, id: str) -> str:
        return self.api.text(f"{self.repo}/repository/blobs/{id}/raw")


# Sends the requests for a project that is not on this computer. A hosted `cabana` sets it.
away: Callable[[Project], Api] | None = None


def forge_for(project: Project) -> Forge:
    if project.repo and not away:
        raise CabanaError(f"{project.name} is not on this computer, and nothing can reach it.")
    api = away(project) if project.repo else None
    return {"github": GitHub, "gitlab": GitLab}[project.forge](project, api)
