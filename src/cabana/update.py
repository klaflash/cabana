"""Update the running cabana after one of its own tasks merged, or when there is a new version.

`cabana serve` starts this as a process of its own, because launchd stops the service with all it
started. It waits until nothing is under way, stops the service, updates the checkout and runs
scripts/setup.sh, which starts the service again. Each merge or version gets one attempt.
"""

# Everything is imported up here: these files change while this runs.
import fcntl
import json
import os
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

from cabana import config, notify, robot, service
from cabana.config import CabanaError, lock
from cabana.ops import Ops
from cabana.worktree import git

WAIT_SECONDS = 20 * 60  # starting a chat can take 15 minutes
POLL_SECONDS = 0.2
SETUP_SECONDS = 10 * 60
RECHECK_SECONDS = 5  # setup.sh has already waited for the start
STOP_SECONDS = 30  # launchd kills a process that takes longer than 20


def by_hand() -> str:
    return f"`cd {shlex.quote(str(config.REPO))} && git pull && scripts/setup.sh`"


def save(home: Path, problem: str) -> None:
    (home / "update.error").write_text(" ".join(problem.split()))


def state(home: Path) -> dict:
    """What the page shows. Sharing the lock keeps two pages from blocking each other."""
    held = lock(home, "update", fcntl.LOCK_SH)
    if held is None:
        return {"running": True, "error": None}
    held.close()
    try:
        error = (home / "update.error").read_text()
    except OSError:
        error = ""
    return {"running": False, "error": error or None}


def current() -> str:
    return git(config.REPO, "branch", "--show-current").strip()


def followed() -> str:
    """The branch that updates come from: `release` if it is checked out, else `main`."""
    return "release" if current() == "release" else "main"


def commit() -> str | None:
    """The commit of the checkout, or None if cabana is installed as a package."""
    if not (config.REPO / ".git").exists():  # Git would look for one in the folders above
        return None
    return git(config.REPO, "rev-parse", "HEAD").strip()


def name(commit: str) -> str:
    """The release of a commit, like `release-2026-12-30-1743`, or how far it is past the last one."""
    try:
        said = git(config.REPO, "describe", "--tags", "--long", "--match", "release-*", commit)
    except CabanaError:  # no release before it
        return commit[:7]
    tag, past, _ = said.strip().rsplit("-", 2)
    if past == "0":
        return tag
    return f"{tag} + {past} commit{'' if past == '1' else 's'} ({commit[:7]})"


def release() -> list[str]:
    """Move `release` up to `main` on the server and tag it. Returns the titles of the commits it adds."""
    git(config.REPO, "fetch", "origin", "main", "release", env={"GIT_TERMINAL_PROMPT": "0"})
    if git(config.REPO, "rev-list", "--count", "origin/main..origin/release").strip() != "0":
        raise CabanaError("release has commits that are not on main. Merge them into main first.")
    new = git(config.REPO, "rev-parse", "origin/main").strip()
    titles = git(config.REPO, "log", "--format=%s", f"origin/release..{new}").splitlines()
    if titles:
        tag = time.strftime("release-%Y-%m-%d-%H%M")
        refs = (f"{new}:refs/heads/release", f"{new}:refs/tags/{tag}")
        git(config.REPO, "push", "--atomic", "origin", *refs)
    return titles


def own_projects(ops: Ops) -> set[str]:
    """The projects that are the checkout this cabana runs from."""
    projects = ops.cfg.now.projects.items()
    return {n for n, p in projects if p.base == "main" and p.path.resolve() == config.REPO}


def fetch() -> bool:
    """Whether the server has a newer version of the followed branch."""
    branch = followed()
    # With only the branch's name, Git would leave out the tags, which name the releases.
    ref = f"+refs/heads/{branch}:refs/remotes/origin/{branch}"
    git(config.REPO, "fetch", "origin", ref, env={"GIT_TERMINAL_PROMPT": "0"})
    return git(config.REPO, "rev-list", "--count", f"{branch}..origin/{branch}").strip() != "0"


def follow(ops: Ops) -> None:
    """Start an update if there is a new version. Only for those who do not work on cabana itself:
    with a project for it, `start` updates after each merge. Raises CabanaError if it cannot look,
    most likely because it is offline."""
    if os.environ.get("XPC_SERVICE_NAME") != service.LABEL:
        return
    home = ops.cfg.home
    if own_projects(ops) and followed() == "main":  # `start` sees no release
        return
    if not fetch():
        return
    new = git(config.REPO, "rev-parse", f"origin/{followed()}").strip()
    tried = home / "update.tried"
    if (tried.exists() and tried.read_text() == new) or not (held := lock(home, "update")):
        return
    with held:
        tried.write_text(new)  # first, so no version is ever tried twice
        save(home, f"The last update did not finish. Run {by_hand()}.")
        spawn(home, held)


def start(ops: Ops) -> None:
    """Start an update if a task of the project that this cabana runs from is done and merged."""
    home, store, own = ops.cfg.home, ops.store, own_projects(ops)
    due = [
        t["id"]
        for t in store.tasks(include_done=True)
        if t["state"] == "done"
        and own & {t["project"], *(r["project"] for r in store.repos(t["id"]))}
        and json.loads(t["pr"] or "{}").get("state") == "merged"
        and not store.events(t["id"], "update")
    ]
    if not due or not (held := lock(home, "update")):
        return  # during an update, these wait for the next one
    with held:
        with store.tx():  # before anything else, so no merge is ever tried twice
            for task_id in due:
                store.event(task_id, "update", "Started")
        try:
            if not fetch():
                return
        except CabanaError as e:
            save(home, f"{e} Fix that, then run {by_hand()}.")
            return
        if os.environ.get("XPC_SERVICE_NAME") != service.LABEL:
            save(home, f"`cabana serve` runs in a terminal. Stop it, then run {by_hand()}.")
            return
        save(home, f"The last update did not finish. Run {by_hand()}.")
        spawn(home, held)


def spawn(home: Path, held) -> None:
    """In a session of its own, it outlives the service. It inherits the lock and so keeps it."""
    with (home / "update.log").open("w") as log:
        subprocess.Popen(
            [sys.executable, "-c", "from cabana.update import main; main()", str(home)],
            cwd=config.REPO,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            start_new_session=True,
            pass_fds=(held.fileno(),),
        )


def check() -> str:
    """Refuse to touch a checkout that you are working in. Returns the branch to update."""
    branch = followed()
    if current() != branch:
        raise CabanaError("Neither main nor release is checked out in cabana's folder.")
    if git(config.REPO, "status", "--porcelain", "--untracked-files=no").strip():
        raise CabanaError("cabana's folder has uncommitted changes.")
    if git(config.REPO, "rev-list", "--count", f"origin/{branch}..{branch}").strip() != "0":
        raise CabanaError(f"Local {branch} has commits that are not on GitHub or GitLab.")
    return branch


def idle(home: Path):
    """The `work` lock, once no action, delivery or merge is under way."""
    end = time.monotonic() + WAIT_SECONDS
    while not (held := lock(home, "work")):
        if time.monotonic() > end:
            raise CabanaError(f"cabana was busy for {WAIT_SECONDS // 60} minutes.")
        time.sleep(POLL_SECONDS)
    return held


def setup() -> str:
    """Run setup.sh and say how it ended. Its output goes to this process's own, update.log."""
    p = subprocess.Popen(["scripts/setup.sh"], cwd=config.REPO, start_new_session=True)
    try:
        code = p.wait(SETUP_SECONDS)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)  # with all it started
        p.wait()
        return f"did not finish in {SETUP_SECONDS // 60} minutes"
    return f"ended with exit code {code}"


def update(home: Path) -> None:
    stopping = False
    try:
        with idle(home):
            branch = check()
            stopping = True
            service.stop(home)
            if service.running(home):
                raise CabanaError("cabana could not be stopped.")
        # Without the hook that setup.sh adds, which would run it a first time.
        no_hooks = {
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "core.hooksPath",
            "GIT_CONFIG_VALUE_0": "/dev/null",
        }
        safe = ("--ff-only", "--no-autostash", "--no-overwrite-ignore")
        print(
            git(config.REPO, "merge", *safe, f"origin/{branch}", timeout=600, env=no_hooks),
            flush=True,
        )
        ended = setup()
        print(f"setup.sh {ended}", flush=True)
        # Not its exit code: its last step also fails for reasons that have nothing to do with this.
        if not service.started(home, RECHECK_SECONDS):
            raise CabanaError(f"scripts/setup.sh {ended}. See {home / 'update.log'}.")
        (home / "update.error").unlink(missing_ok=True)
    except Exception as e:  # noqa: BLE001 - whatever it was, cabana must come back and say so
        problem = str(e) if isinstance(e, CabanaError) else f"{type(e).__name__}: {e}"
        if stopping:
            problem += restart(home)
        print(problem, flush=True)
        save(home, f"{problem} Fix that, then run {by_hand()}.")


def restart(home: Path) -> str:
    """After a failure, start the service again, once. Returns what to add to the problem."""
    try:
        if service.loaded():
            if service.started(home, RECHECK_SECONDS):
                return ""
        else:  # one that is slow to stop still runs for a moment
            service.wait_for(lambda: not service.running(home), STOP_SECONDS)
        service.install(home)
        return ""
    except Exception as e:  # noqa: BLE001
        if service.started(home, RECHECK_SECONDS):
            return ""
        title, text = "Cabana is not running", f"An update failed. Run {by_hand()}."
        if notify.attempt([robot.sender(), "-title", title, "-message", text]):
            notify.attempt(["osascript", "-e", notify.APPLESCRIPT, text, title, ""])
        return f" cabana did not start again: {e}"


def main() -> None:
    update(Path(sys.argv[1]))
