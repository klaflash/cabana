"""What a new computer still needs, for the setup page: an agent, GitHub or GitLab, notifications.

Installs and logins run as jobs, because they wait for you in the browser. This never sees a
password: each tool logs in by itself. A GitLab token goes to `glab` on its standard input.
"""

import json
import os
import re
import shutil
import signal
import subprocess
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from cabana import config, forge, notify, robot
from cabana.config import AGENTS, CabanaError, Config, locked
from cabana.runner import adapters
from cabana.runner.acp import ADAPTED
from cabana.runner.base import Runner

# The command, what Homebrew calls it, and how it logs in. Each opens the browser itself.
TOOLS = {
    "cursor": ("cursor-agent", ["--cask", "cursor-cli"], ["cursor-agent", "login"]),
    "claude-code": ("claude", ["--cask", "claude-code"], ["claude", "auth", "login", "--claudeai"]),
    "codex": ("codex", ["--cask", "codex"], ["codex", "login"]),
}
CHECK_SECONDS = 20
INSTALL_SECONDS = 10 * 60
LOGIN_SECONDS = 10 * 60
HOST = r"[A-Za-z0-9][A-Za-z0-9.-]*(:\d+)?"
NOTIFICATIONS = "x-apple.systempreferences:com.apple.Notifications-Settings.extension"


def said(*args: str) -> tuple[int, str]:
    """How a command ended and all it printed. Never raises."""
    try:
        p = subprocess.run(
            args,
            check=False,
            capture_output=True,
            text=True,
            timeout=CHECK_SECONDS,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""
    return p.returncode, p.stdout + p.stderr


def logged_in(agent: str) -> bool:
    if agent == "cursor":  # it exits with 0 either way
        return "Logged in as" in said("cursor-agent", "status")[1]
    if agent == "claude-code":
        try:
            return json.loads(said("claude", "auth", "status")[1]).get("loggedIn") is True
        except (ValueError, AttributeError):
            return False
    return said("codex", "login", "status")[0] == 0


def agent_state(agent: str) -> str:
    if not shutil.which(TOOLS[agent][0]) or agent in ADAPTED and not adapters.has_node():
        return "missing"
    return "ready" if logged_in(agent) else "login"


def github() -> bool:
    return (
        bool(shutil.which("gh")) and not said("gh", "auth", "status", "--hostname", "github.com")[0]
    )


def gitlab_hosts() -> list[str]:
    """The servers that glab is logged in to."""
    if not shutil.which("glab"):
        return []
    return sorted(set(re.findall(r"Logged in to (\S+) as", said("glab", "auth", "status")[1])))


def identity() -> dict[str, str]:
    """The name and email that Git puts on commits."""
    return {k: said("git", "config", "--global", f"user.{k}")[1].strip() for k in ("name", "email")}


def suggested() -> dict[str, str]:
    """From your GitHub account. The address is the one GitHub gives you to keep yours private."""
    try:
        me = json.loads(said("gh", "api", "user")[1])
        email = f"{me['id']}+{me['login']}@users.noreply.github.com"
        return {"name": me.get("name") or me["login"], "email": email}
    except (ValueError, KeyError, TypeError):
        return {"name": "", "email": ""}


def save_identity(name: str, email: str) -> None:
    name, email = name.strip(), email.strip()
    if not name or not re.fullmatch(r"[^\s@<>]+@[^\s@<>]+", email) or not name.isprintable():
        raise CabanaError("Enter a name and an email address.")
    for key, value in (("name", name), ("email", email)):
        if said("git", "config", "--global", f"user.{key}", value)[0]:
            raise CabanaError(f"Git could not save your {key}.")


def notifications() -> str:
    """ "on", "off" or "ask": macOS has not asked you yet."""
    if "authorized" in (robot.state(robot.program()), robot.state(robot.TOOL)):
        return "on"
    return "ask" if robot.state(robot.program()) == "not requested yet" else "off"


def allow_notifications() -> None:
    if notifications() == "ask":
        robot.ask()
    else:  # macOS asks only once
        said("open", NOTIFICATIONS)


def unknown_models(cfg: Config, runner: Runner) -> list[str]:
    """The chosen agent's standard models that your plan does not list."""
    now = cfg.now
    try:
        listed = {m.id for m in runner.models(now.harness)}
    except CabanaError:
        return []  # the first task says what is wrong
    used = dict.fromkeys(now.models[r].partition("@")[0] for r in config.ROLES)
    return [m for m in used if m not in listed] if listed else []


def state(cfg: Config, runner: Runner) -> dict:
    """Asks every tool, which takes a second or two."""
    with ThreadPoolExecutor() as pool:
        agents = {a: pool.submit(agent_state, a) for a in TOOLS}
        gh, gitlab = pool.submit(github), pool.submit(gitlab_hosts)
        me, told = pool.submit(identity), pool.submit(notifications)
        agents = {a: f.result() for a, f in agents.items()}
        gh, me = gh.result(), me.result()
        chosen = cfg.now.harness if agents.get(cfg.now.harness) == "ready" else None
        return {
            "agents": agents,
            "agent": chosen,
            "unknown_models": unknown_models(cfg, runner) if chosen else [],
            "github": gh,
            "gitlab": gitlab.result(),
            "git": me,
            "suggested": suggested() if gh and not all(me.values()) else None,
            "notifications": told.result(),
            "dock_app": bool(notify.dock_app(f"http://127.0.0.1:{cfg.port}/")),
        }


class Job:
    """One install or login. `doing` is for the page, and so is what you need for the login."""

    def __init__(self, doing: str):
        self.doing, self.running, self.error = doing, True, ""
        self.output, self.cancelled = "", False
        self.process: subprocess.Popen | None = None
        self.lock = threading.Lock()

    def run(self, doing: str, *args: str, given: str = "", seconds: int = LOGIN_SECONDS) -> None:
        """Run a command to its end. `given` goes to its standard input and nowhere else."""
        with self.lock:
            if self.cancelled:
                raise CabanaError("Cancelled.")
            self.doing, self.output = doing, ""
            env = {**os.environ, "HOMEBREW_NO_AUTO_UPDATE": "1", "NONINTERACTIVE": "1"}
            try:
                p = self.process = subprocess.Popen(
                    args,
                    stdin=subprocess.PIPE if given else subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    errors="replace",
                    env=env,
                    start_new_session=True,
                )
            except OSError as e:
                raise CabanaError(f"{args[0]}: {e.strerror}") from e
        late = threading.Timer(seconds, self.end)
        late.start()
        try:
            if given:
                try:
                    p.stdin.write(given)
                    p.stdin.close()
                except OSError:
                    pass  # it ended without reading, and says why
            for line in p.stdout:
                self.output = (self.output + line)[-4000:]
            code = p.wait()
        finally:
            expired = not late.is_alive()
            late.cancel()
        if self.cancelled:
            raise CabanaError("Cancelled.")
        if expired:
            raise CabanaError(f"{doing} took longer than {seconds // 60} minutes. Try again.")
        if code:
            last = [x for x in plain(self.output).splitlines() if x.strip()][-3:]
            raise CabanaError(" ".join(" ".join(last).split()) or f"{args[0]} ended with {code}.")

    def end(self) -> None:
        if self.process and self.process.poll() is None:
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def cancel(self) -> None:
        with self.lock:
            self.cancelled = True
            self.end()

    def view(self) -> dict:
        text = plain(self.output) if self.running else ""
        url = re.search(r"https://\S+", text)
        code = re.search(r"one-time code: ([A-Z0-9]{4}-[A-Z0-9]{4})", text)
        return {
            "doing": self.doing,
            "running": self.running,
            "error": self.error,
            "url": url[0] if url else None,
            "code": code[1] if code else None,
        }


def plain(text: str) -> str:
    """Without colors, and without the hidden address of a link, which repeats the visible one."""
    text = re.sub(r"\x1b\][^\x07\x1b]*(\x07|\x1b\\)", "", text)
    return re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text)


class Jobs:
    """At most one for each step of the page. The last one stays until the next, for its error."""

    def __init__(self, cfg: Config, runner: Runner):
        self.cfg, self.runner = cfg, runner
        self.jobs: dict[str, Job] = {}
        self.lock = threading.Lock()

    def view(self) -> dict[str, dict]:
        return {step: job.view() for step, job in list(self.jobs.items())}

    def _start(self, step: str, work: Callable[[Job], None]) -> None:
        with self.lock:
            if (old := self.jobs.get(step)) and old.running:
                raise CabanaError("This is already running.")
            job = self.jobs[step] = Job("Starting")

        def run() -> None:
            try:
                with locked(self.cfg.home, "work", shared=True):  # an update would cut it off
                    work(job)
            except CabanaError as e:
                job.error = "" if job.cancelled else str(e)
            except Exception as e:  # noqa: BLE001 - the page must not wait forever
                job.error = f"{type(e).__name__}: {e}"
            finally:
                job.running = False

        threading.Thread(target=run, daemon=True).start()

    def cancel(self, step: str) -> None:
        if job := self.jobs.get(step):
            job.cancel()

    def agent(self, agent: str) -> None:
        """Install it and log in, as far as needed. Without a project yet, new ones run on it."""
        if agent not in TOOLS:
            raise CabanaError(f"Unknown agent '{agent}'.")
        tool, package, login = TOOLS[agent]
        label = AGENTS[agent]

        def work(job: Job) -> None:
            install(job, tool, label, *package)
            if kind := ADAPTED.get(agent):
                if not adapters.has_node():
                    job.run("Installing Node", "brew", "install", "node", seconds=INSTALL_SECONDS)
                job.doing = f"Installing {label}'s adapter"
                adapters.install(self.cfg.home, kind.ADAPTER)
            if not logged_in(agent):
                job.run(f"Log in to {label} in your browser", *login)
                if not logged_in(agent):
                    raise CabanaError(f"{label} is still not logged in. Try again.")
            if agent == "cursor":
                config.check_cursor()
            if not self.cfg.now.projects:
                config.choose_agent(self.cfg.home, agent)
                self.cfg.reload()

        self._start(agent, work)

    def github(self) -> None:
        def work(job: Job) -> None:
            install(job, "gh", "GitHub's tool", "gh")
            host = ("--hostname", "github.com")
            if not github():
                how = ("--web", "--git-protocol", "https", "--skip-ssh-key")
                job.run("Enter this code on GitHub", "gh", "auth", "login", *host, *how)
                job.run("Connecting Git", "gh", "auth", "setup-git", *host)

        self._start("github", work)

    def gitlab(self, host: str, token: str) -> None:
        """gitlab.com logs in through the browser. Any other server needs a token, because its
        administrator may not have set up glab's browser login."""
        host, token = host.strip().lower(), token.strip()
        if not re.fullmatch(HOST, host):
            raise CabanaError("The host must be a plain name, such as gitlab.com.")
        if not token and host != "gitlab.com":
            raise CabanaError(f"{host} needs an access token.")

        def work(job: Job) -> None:
            install(job, "glab", "GitLab's tool", "glab")
            args = ["glab", "auth", "login", "--hostname", host, "--git-protocol", "https"]
            args += ["--api-protocol", "https", "--setup-git-credential-helper"]
            if token:
                job.run(f"Connecting to {host}", *args, "--stdin", given=f"{token}\n")
            else:
                job.run("Log in to GitLab in your browser", *args, "--web")
            if host not in gitlab_hosts():  # glab also saves a token that does not work
                said("glab", "auth", "logout", "--hostname", host)
                raise CabanaError(f"{host} did not accept this login.")

        self._start("gitlab", work)


def install(job: Job, tool: str, label: str, *package: str) -> None:
    if shutil.which(tool):
        return
    job.run(f"Installing {label}", "brew", "install", *package, seconds=INSTALL_SECONDS)
    if not shutil.which(tool):
        raise CabanaError(f"Homebrew installed {label}, but cabana cannot find `{tool}`.")


def repositories(cfg: Config) -> dict:
    """The latest 100 of each account that are not projects yet. You can type any other name."""
    added = {url.lower() for p in cfg.projects.values() if (url := forge.repo_url(p))}

    def listed(kind: str, host: str) -> list[dict]:
        if kind == "github":
            path = "user/repos?per_page=100&sort=pushed"
            out = forge.run(cfg.home, "gh", "api", "--hostname", host, path, timeout=30)
            names = [r["full_name"] for r in json.loads(out)]
        else:
            path = "projects?membership=true&simple=true&per_page=100&order_by=last_activity_at"
            out = forge.run(cfg.home, "glab", "api", "--hostname", host, path, timeout=30)
            names = [r["path_with_namespace"] for r in json.loads(out)]
        return [
            {"forge": kind, "host": host, "name": n}
            for n in names
            if f"https://{host}/{n}".lower() not in added
        ]

    with ThreadPoolExecutor() as pool:
        gh, hosts = pool.submit(github), pool.submit(gitlab_hosts)
        places = [("github", "github.com")] if gh.result() else []
        places += [("gitlab", h) for h in hosts.result()]
        found, problems = [], []
        for (_, host), f in [(p, pool.submit(listed, *p)) for p in places]:
            try:
                found += f.result()
            except CabanaError as e:
                problems.append(f"{host}: {forge.without_logins(str(e))}")
            except (ValueError, KeyError, TypeError):
                problems.append(f"{host}: the reply could not be read.")
    accounts = [{"forge": kind, "host": host} for kind, host in places]
    return {"repositories": found, "accounts": accounts, "problems": problems}
