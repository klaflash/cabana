"""Per-computer config at ~/.cabana/config.toml. CABANA_HOME overrides the folder."""

import copy
import fcntl
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if not (REPO / "workflows").is_dir():  # installed as a package, which has copies of these files
    REPO = Path(__file__).resolve().parent / "shipped"
ROLES = ("lead", "cheap", "strong", "review")
# What the Models menu offers: the agents whose pushes cabana can block (worktree.py).
AGENTS = {"cursor": "Cursor", "claude-code": "Claude Code", "codex": "Codex"}
# What a quick task runs on, whatever its project uses, if this computer has it. Only Cursor offers a
# fast Opus to all plans.
QUICK_AGENT = "cursor"
# The agents with a fast model, and the key of each in [quick].
QUICK = {"cursor": "claude-opus-5-5-low-fast", "codex": "gpt-6.3-astra@low"}
QUICK_KEYS = {"cursor": "model", "codex": "codex"}
FAST_MODE = {"codex"}  # fast is a switch there. Cursor has it in the model's name
# What a task in the cloud runs on, whatever its project uses, until [cloud] says otherwise.
CLOUD = {
    "lead": "grok-4.7@medium",
    "cheap": "grok-4.7@low",
    "strong": "grok-4.7@high",
    "review": "grok-4.7@high",
    "quick": "grok-4.7@low",
}
# What an agent runs on until you set its models. Cursor's are the ones in config.example.toml.
STANDARD = {
    "claude-code": {
        "lead": "claude-opus-5-6@low",
        "cheap": "claude-sonnet-5-6@high",
        "strong": "claude-opus-5-6@medium",
        "review": "claude-opus-5-6@medium",
    },
    "codex": {
        "lead": "gpt-6.3-astra@low",
        "cheap": "gpt-6-luna@medium",
        "strong": "gpt-6.3-astra@medium",
        "review": "gpt-6.3-astra@medium",
    },
}


class CabanaError(Exception):
    """A problem to show the user or agent as one line."""


CURSOR_SECONDS = 10
_cursor_logged_out = False  # as of the last check


def has_cursor() -> bool:
    """The settings can name Cursor on a computer that never had it, or is logged out of it. Quick,
    because it does not ask Cursor again."""
    return shutil.which("cursor-agent") is not None and not _cursor_logged_out


def check_cursor() -> None:
    """Ask Cursor whether it is logged in. Without a clear no, such as offline, it counts as yes."""
    global _cursor_logged_out
    try:
        p = subprocess.run(
            ["cursor-agent", "status"],
            check=False,
            capture_output=True,
            text=True,
            timeout=CURSOR_SECONDS,
            stdin=subprocess.DEVNULL,
        )
        _cursor_logged_out = "Not logged in" in p.stdout + p.stderr
    except (OSError, subprocess.TimeoutExpired):
        _cursor_logged_out = False


@dataclass(frozen=True)
class Project:
    name: str
    path: Path
    runner_project: str = ""  # its ID in Orchestrator, if it is there
    base: str = "main"
    forge: str = "github"
    forge_host: str = "github.com"
    merge: str = "squash"  # or "merge" or "rebase"
    test: list[str] = field(default_factory=list)
    lint: list[str] = field(default_factory=list)
    setup: list[str] = field(default_factory=list)
    # How to run only some tests again, with {failed} for their names, and a pattern whose first
    # group finds those names in the output. Without both, one failed test fails the whole run.
    retest: str = ""
    failed: str = ""
    harness: str = ""  # empty uses the one in [runner]
    models: dict[str, str] = field(default_factory=dict)  # replaces [models], role by role
    # How it finds other projects on this computer: by project, an environment variable or a hint.
    finds: dict[str, str] = field(default_factory=dict)
    automerge: bool | None = None  # None: the one in [push]
    # Workflows whose routine pushes merge by themselves, where the other settings would ask (earned.py).
    automerge_workflows: list[str] = field(default_factory=list)
    # What runs its agents: Orchestrator ("ao"), or cabana itself ("acp"). That does not
    # know Codex, so its tasks still go to Orchestrator.
    runner: str = "ao"
    # Its name on the server, like owner/app, if it has no folder on this computer. All its tasks then
    # run in the cloud, and `forge.away` says how to reach the server.
    repo: str = ""


NOWHERE = Path("/this project is not on this computer")  # the path of such a project


NEEDED = 10  # approvals in a row until a card offers automerge (earned.py)


@dataclass(frozen=True)
class Settings:
    """What config.toml says at one moment. Its agents and models belong together."""

    harness: str
    mode: str
    permission: str
    models: dict[str, str]
    projects: dict[str, Project]
    agents: dict[str, dict[str, str]] = field(default_factory=dict)  # models of other agents
    quick: dict[str, str] = field(default_factory=lambda: dict(QUICK))  # by agent
    cloud: dict[str, str] = field(default_factory=lambda: dict(CLOUD))  # by role, and "quick"
    automerge: bool = False  # routine pushes merge without asking you
    automerge_after: int = NEEDED

    def automerge_for(self, project: str, workflow: str | None = None) -> bool:
        p = self.projects[project]
        if p.automerge is not None:
            return p.automerge
        return self.automerge or workflow in p.automerge_workflows

    def harness_for(self, project: str) -> str:
        p = self.projects.get(project)
        return (p and p.harness) or self.harness

    def model(self, project: str, role: str) -> str:
        p = self.projects.get(project)
        return (p and p.models.get(role)) or self.models[role]

    def models_for(self, project: str) -> dict[str, str]:
        return {role: self.model(project, role) for role in ROLES}

    def models_on(self, agent: str, project: str = "") -> dict[str, str] | None:
        """The standard models of an agent, for a task that may not run on its project's agent.
        Until you set them, Claude Code and Codex have the ones that cabana ships. Cursor has none."""
        return self.models_set(agent, project) or STANDARD.get(agent)

    def models_set(self, agent: str, project: str = "") -> dict[str, str] | None:
        """The same, but only what the file says. Without a set of its own, the agent takes the one
        of the first project that uses it."""
        if self.harness_for(project) == agent:
            return self.models_for(project)
        if self.harness == agent:
            return {r: self.models[r] for r in ROLES}
        if agent in self.agents:
            return self.agents[agent]
        uses = [p for p in sorted(self.projects) if self.harness_for(p) == agent]
        return self.models_for(uses[0]) if uses else None

    def standard(self, project: str, setting: str, agent: str | None = None) -> dict[str, str]:
        """The agent and lead model of a task, unless you pick others. `setting` is the one its
        workflow names, a role or "quick", and `agent` is one you picked. No model if the agent has
        none set. Without Cursor, a quick task runs on its project's agent."""
        role = setting
        if setting == "quick":
            cursor = has_cursor() and self.models_on(QUICK_AGENT, project) is not None
            agent = agent or (QUICK_AGENT if cursor else self.harness_for(project))
            if model := self.quick_on(agent, project):
                return {"agent": agent, "model": model}
            role = "lead"
        agent = agent or self.harness_for(project)
        return {"agent": agent, "model": (self.models_on(agent, project) or {role: ""})[role]}

    def quick_on(self, agent: str, project: str) -> str | None:
        """The agent's fast model. None if it has none, or is not set up."""
        return self.quick.get(agent) if self.models_on(agent, project) else None

    def project(self, name: str, agent: str | None = None) -> Project:
        """With the agent and all four models it runs on: `agent`'s, its own or the global ones."""
        if name not in self.projects:
            known = ", ".join(self.projects) or "none"
            raise CabanaError(f"Unknown project '{name}'. Configured: {known}.")
        agent = agent or self.harness_for(name)
        models = self.models_on(agent, name)
        if models is None:
            label = AGENTS.get(agent, agent)
            raise CabanaError(f"No standard models for {label}. Set them under Models.")
        return replace(self.projects[name], harness=agent, models=models)


class Config:
    """The settings, shared by every thread. A change replaces `now` in one step, so read an agent
    and its model from one `now` or one `project()`, never from two calls here."""

    def __init__(self, home: Path, now: Settings, port: int = 4317):
        self.home, self.now, self.port = home, now, port
        self._reloading = threading.Lock()  # a slow reload must not undo a newer one

    def __getattr__(self, name: str):
        return getattr(self.now, name)

    def reload(self) -> None:
        """Pick up changes to the file, except the port. A bad file keeps the old settings."""
        with self._reloading:
            self.now = parse(self.home, read(self.home)).now


def own_chat() -> str | None:
    """The chat whose agent runs this command. None: you run it."""
    return os.environ.get("CABANA_CHAT_ID") or os.environ.get("AO_SESSION_ID")


def home_dir() -> Path:
    return Path(os.environ.get("CABANA_HOME") or Path.home() / ".cabana")


def load(home: Path | None = None) -> Config:
    home = home or home_dir()
    path = home / "config.toml"
    if not path.exists():
        home.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / "config.example.toml", path)
    return parse(home, read(home))


def read(home: Path) -> str:
    try:
        return (home / "config.toml").read_bytes().decode()  # read_text would change line ends
    except (OSError, ValueError) as e:
        raise CabanaError(f"{home / 'config.toml'}: {e}") from e


def _check_retest(p: Project) -> None:
    if not (isinstance(p.retest, str) and isinstance(p.failed, str)):
        raise TypeError(f"{p.name}.retest and {p.name}.failed must be text")
    if bool(p.retest) != bool(p.failed):
        raise TypeError(f"{p.name} needs both retest and failed")
    if p.retest and "{failed}" not in p.retest:
        raise TypeError(f"{p.name}.retest has no {{failed}} for the names of the tests")
    try:
        groups = re.compile(p.failed).groups
    except re.error as e:
        raise TypeError(f"{p.name}.failed is not a pattern: {e}") from e
    if p.failed and groups != 1:
        raise TypeError(f"{p.name}.failed needs one group, around the name of the test")


def _project_path(p: dict) -> Path:
    if p.get("repo"):
        if "path" in p:
            raise TypeError("A project has either a path or a repo")
        return NOWHERE
    return Path(p["path"]).expanduser()


def parse(home: Path, text: str) -> Config:
    path = home / "config.toml"
    try:
        raw = tomllib.loads(text)
        runner = raw.get("runner", {})
        projects = {
            name: Project(name=name, **{**p, "path": _project_path(p)})
            for name, p in raw.get("projects", {}).items()
        }
        models = raw.get("models", {})
        harness = runner.get("harness", "cursor")
        agents = raw.get("agents", {})
        quick = {a: raw.get("quick", {}).get(QUICK_KEYS[a], m) for a, m in QUICK.items()}
        cloud = CLOUD | raw.get("cloud", {})
        others = [
            *quick.values(),
            *cloud.values(),
            *(m for of in agents.values() for m in of.values()),
        ]
        for x in (harness, *models.values(), *others, *(p.harness for p in projects.values())):
            if not isinstance(x, str):
                raise TypeError(f"agents and models must be text, not {x!r}")
        for p in projects.values():
            _check_retest(p)
            if not all(isinstance(m, str) for m in p.models.values()):
                raise TypeError(f"{p.name}.models must be text")
            if not all(isinstance(how, str) and how.strip() for how in p.finds.values()):
                raise TypeError(f"{p.name}.finds must be text")
            earned = p.automerge_workflows
            if not isinstance(earned, list) or not all(isinstance(w, str) for w in earned):
                raise TypeError(f"{p.name}.automerge_workflows must be a list of names")
        automerge = raw.get("push", {}).get("automerge", False)
        for x in (automerge, *(p.automerge for p in projects.values() if p.automerge is not None)):
            if not isinstance(x, bool):
                raise TypeError(f"automerge must be true or false, not {x!r}")
        after = raw.get("push", {}).get("automerge_after", NEEDED)
        if type(after) is not int or after < 1:
            raise TypeError(f"automerge_after must be a whole number from 1, not {after!r}")
        port = raw.get("server", {}).get("port", 4317)
    # expanduser raises RuntimeError for a user that does not exist
    except (ValueError, KeyError, TypeError, AttributeError, RuntimeError) as e:
        raise CabanaError(f"{path}: {e}") from e
    if missing := [r for r in ROLES if not models.get(r)]:
        raise CabanaError(f"{path}: no model set for {', '.join(missing)}.")
    for a, model in quick.items():
        if not model.strip():
            raise CabanaError(f"{path}: quick.{QUICK_KEYS[a]} is empty.")
    if unknown := [k for k in cloud if k not in CLOUD]:
        raise CabanaError(f"{path}: cloud has unknown keys: {', '.join(unknown)}.")
    if empty := [k for k, model in cloud.items() if not model.strip()]:
        raise CabanaError(f"{path}: cloud.{empty[0]} is empty.")
    for a, of in agents.items():
        if set(of) != set(ROLES) or not all(of.values()):
            raise CabanaError(f"{path}: agents.{a} needs a model for each of {', '.join(ROLES)}.")
    for p in projects.values():
        if unknown := [r for r in p.models if r not in ROLES]:
            raise CabanaError(f"{path}: {p.name}.models has unknown roles: {', '.join(unknown)}.")
        missing = [r for r in ROLES if not p.models.get(r)]
        if p.harness and p.harness != harness and missing:  # model IDs differ between agents
            raise CabanaError(
                f"{path}: {p.name} runs on {p.harness}, so set {p.name}.models for "
                f"{', '.join(missing)} too."
            )
        if p.runner not in ("ao", "acp"):
            raise CabanaError(f"{path}: {p.name}.runner must be ao or acp.")
        if p.forge not in ("github", "gitlab"):
            raise CabanaError(f"{path}: {p.name}.forge must be github or gitlab.")
        if p.merge not in ("squash", "merge", "rebase"):
            raise CabanaError(f"{path}: {p.name}.merge must be squash, merge or rebase.")
    now = Settings(
        harness=harness,
        mode=runner.get("mode", "chat"),
        permission=runner.get("permission", "auto"),
        models=models,
        projects=projects,
        agents=agents,
        quick=quick,
        cloud=cloud,
        automerge=automerge,
        automerge_after=after,
    )
    return Config(home, now, port)


@contextmanager
def locked(
    home: Path, name: str = "config", shared: bool = False, wait: bool = True
) -> Iterator[bool]:
    """One writer of config.toml, or one merge, at a time, across threads and processes. Any number
    can share a lock, and `work` is shared by all that a restart must not cut off (update.py).
    Yields False without the lock if another holds it and `wait` is off."""
    with (home / f"{name}.lock").open("w") as f:
        how = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        try:
            fcntl.flock(f, how if wait else how | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def lock(home: Path, name: str = "serve", how: int = fcntl.LOCK_EX):
    """The same without waiting. It lasts as long as the returned file is open. None if another
    holds it: for `serve`, the running supervisor."""
    f = (home / f"{name}.lock").open("w")
    try:
        fcntl.flock(f, how | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        return None
    return f


def check_name(name: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise CabanaError("Project names may use letters, digits, - and _.")


def append_project(home: Path, p: Project) -> None:
    check_name(p.name)
    values = {**p.__dict__, "path": str(p.path)}
    del values["name"]
    # A new project starts on the global agent and models.
    del values["harness"], values["models"]
    del values["finds"]  # you add this by hand
    del values["automerge"], values["automerge_workflows"]  # it starts as the settings say
    if p.runner == Project.runner:
        del values["runner"]
    if not p.runner_project:
        del values["runner_project"]
    # JSON strings and string arrays are also valid TOML, except for a bare DEL.
    lines = [
        f"{k} = {json.dumps(v, ensure_ascii=False)}".replace("\x7f", "\\u007F")
        for k, v in values.items()
    ]
    with locked(home):
        text = read(home)
        if p.name in parse(home, text).projects:
            raise CabanaError(f"Project '{p.name}' already exists. Pick another name.")
        text += f"\n[projects.{p.name}]\n" + "\n".join(lines) + "\n"
        parse(home, text)
        write_whole(home / "config.toml", text)


def save_models(
    home: Path,
    project: str,
    harness: str | None,
    models: dict[str, str] | None,
    runner: str | None = None,
) -> None:
    """Change the agent and all four models of one project. Without them it goes back to the
    global ones. Without a runner it keeps the one it has."""
    with locked(home):
        text = read(home)
        old = parse(home, text).now
        old.project(project)  # refuses an unknown one
        if (harness is None) != (models is None):
            raise CabanaError("Pick an agent and its models.")
        if harness is not None:
            _check_setup(old, harness, models)
        text = edited(text, project, harness, models)
        new = parse(home, text).now
        agent = old.harness_for(project)
        if new.models_set(agent) is None:
            text = edited_agent(text, agent, old.models_for(project))
        if runner is not None:
            text = edited_runner(text, project, runner)
        parse(home, text)
        write_whole(home / "config.toml", text)


def save_finds(home: Path, project: str, other: str, how: str) -> None:
    """Note how one project finds another on this computer. Never replaces what is there."""
    with locked(home):
        text = read(home)
        projects = parse(home, text).projects
        if other in projects[project].finds:
            raise CabanaError(
                f"config.toml already says how {project} finds {other}: "
                f"{projects[project].finds[other]}. Only the user changes that."
            )
        text = edited_finds(text, project, other, how)
        parse(home, text)
        write_whole(home / "config.toml", text)


def save_automerge(home: Path, project: str | None, value: bool | None) -> None:
    """Whether routine pushes merge without asking you: in all projects, or in one. None is for a
    project that goes back to what all use."""
    with locked(home):
        text = read(home)
        old = parse(home, text).now
        if project is not None:
            old.project(project)  # refuses an unknown one
        elif value is None:
            raise CabanaError("Pick whether to ask.")
        text = edited_automerge(text, project, value)
        parse(home, text)
        write_whole(home / "config.toml", text)


def save_earned(home: Path, project: str, workflow: str, on: bool) -> None:
    """Whether routine pushes of one workflow merge by themselves in a project."""
    with locked(home):
        text = read(home)
        old = parse(home, text).now.project(project).automerge_workflows
        if on == (workflow in old):
            return
        new = [*old, workflow] if on else [w for w in old if w != workflow]
        text = edited_earned(text, project, new)
        parse(home, text)
        write_whole(home / "config.toml", text)


def save_all(
    home: Path,
    harness: str,
    models: dict[str, dict[str, str]],
    quick: dict[str, str] | None = None,
    cloud: dict[str, str] | None = None,
) -> None:
    """Change what all projects share, in one step: the default agent, and by agent its models and
    its quick one. An agent that is left out keeps its own. `cloud` has one for each role, and
    "quick"."""
    with locked(home):
        text = read(home)
        old = parse(home, text).now
        for agent, its in models.items():
            _check_setup(old, agent, its)
        its = models.get(harness) or old.models_on(harness)
        if its is None:
            raise CabanaError(f"Pick the models of {AGENTS.get(harness, harness)} first.")
        _check_setup(old, harness, its)
        if harness != old.harness:
            # These rely on the old agent, or on some of its models, so write both down for them.
            for p in old.projects.values():
                partial = any(not p.models.get(r) for r in ROLES)
                if (p.models and not p.harness) or (p.harness == old.harness and partial):
                    text = edited(text, p.name, old.harness, old.models_for(p.name))
            # It keeps its models, also for tasks that still run on it.
            text = edited_agent(text, old.harness, {r: old.models[r] for r in ROLES})
        text = edited(text, None, harness, its)
        for agent, its in models.items():
            if agent != harness:
                text = edited_agent(text, agent, its)
        for agent, model in (quick or {}).items():
            text = edited_quick(text, agent, model)
        if cloud is not None:
            if set(cloud) != set(CLOUD) or not all(m.strip() for m in cloud.values()):
                raise CabanaError(f"Pick a cloud model for {', '.join(CLOUD)}.")
            text = edited_cloud(text, cloud)
        parse(home, text)
        write_whole(home / "config.toml", text)


def choose_agent(home: Path, agent: str) -> None:
    """The first choice, on the setup page. Unlike `save_all` it forgets the old agent, which may
    not even be installed."""
    with locked(home):
        text = read(home)
        old = parse(home, text).now
        if old.projects:
            raise CabanaError("You have projects. Change their agent under Models.")
        if agent == old.harness:
            return
        example = tomllib.loads((REPO / "config.example.toml").read_text())["models"]
        models = old.agents.get(agent) or STANDARD.get(agent, example)
        _check_setup(old, agent, models)
        text = edited(text, None, agent, models)
        parse(home, text)
        write_whole(home / "config.toml", text)


def _check_setup(s: Settings, agent: str, models: dict[str, str]) -> None:
    if agent not in agents_known(s):
        raise CabanaError(f"Unknown agent '{agent}'.")
    if set(models) != set(ROLES) or not all(m.strip() for m in models.values()):
        raise CabanaError(f"Pick a model for {', '.join(ROLES)}.")


def agents_used(s: Settings) -> set[str]:
    return {s.harness, *(s.harness_for(p) for p in s.projects)}


def agents_known(s: Settings) -> dict[str, str]:
    """Every agent a task can run on, with its name."""
    return AGENTS | {a: a for a in sorted({*agents_used(s), *s.agents}) if a not in AGENTS}


def write_whole(path: Path, text: str) -> None:
    """Replace the file in one step, so nothing ever reads half of it."""
    path = path.resolve()  # keep a symlink
    try:
        fd, name = tempfile.mkstemp(dir=path.parent, prefix=".config-")
    except OSError as e:
        raise CabanaError(f"{path}: {e.strerror}") from e
    try:
        with open(fd, "wb") as f:
            f.write(text.encode())
        if path.exists():
            shutil.copymode(path, name)
        os.replace(name, path)
    except OSError as e:
        Path(name).unlink(missing_ok=True)
        raise CabanaError(f"{path}: {e.strerror}") from e


def _path(d: dict) -> tuple[str, ...]:
    """The key path of a one-line document: `[a.b]` gives (a, b)."""
    out = ()
    while isinstance(d, dict) and len(d) == 1:
        [(k, d)] = d.items()
        out += (k,)
    return out


def _toml(v) -> str:
    """JSON strings are also valid TOML."""
    if isinstance(v, dict):
        return "{" + ", ".join(f"{k} = {_toml(x)}" for k, x in v.items()) + "}"
    return json.dumps(v, ensure_ascii=False)


def _scan(lines: list[str]) -> dict[tuple, dict]:
    """Each table's header line and the line of each of its keys."""
    tables = {}
    keys = tables[()] = {}
    for n, line in enumerate(lines):
        try:
            d = tomllib.loads(line)
        except tomllib.TOMLDecodeError:
            continue  # part of a longer value
        if line.lstrip().startswith("["):
            keys = tables[_path(d)] = {None: n}
        elif d:
            keys[next(iter(d))] = n
    return tables


def _put(lines: list[str], table: tuple, key: str, value) -> None:
    """Set one key, or remove it with None."""
    keys = _scan(lines).get(table)
    if keys is None:
        lines += ["", f"[{'.'.join(table)}]"]
        keys = {None: len(lines) - 1}
    n = keys.get(key)
    if value is None:
        if n is not None:
            del lines[n]
    elif n is None:
        lines.insert(keys[None] + 1, f"{key} = {_toml(value)}")  # the last value may span lines
    else:
        left, _, rest = lines[n].partition("=")
        for end in range(1, len(rest) + 1):  # the shortest text that is a whole value
            try:
                tomllib.loads(f"v ={rest[:end]}")
                break
            except tomllib.TOMLDecodeError:
                pass
        lines[n] = f"{left}= {_toml(value)}{rest[end:]}"


def edited(text: str, project: str | None, harness: str | None, models: dict | None) -> str:
    """The file's text with one agent and its models changed, and its comments and layout kept.
    `project` None is the global settings. harness and models None go back to the global ones."""
    if "\r\n" in text and text.count("\r\n") == text.count("\n"):  # Windows line ends
        return edited(text.replace("\r\n", "\n"), project, harness, models).replace("\n", "\r\n")
    want = copy.deepcopy(tomllib.loads(text))
    lines = text.split("\n")
    end = lines.pop() if lines[-1] == "" else None
    if project is None:
        want.setdefault("runner", {})["harness"] = harness
        want.setdefault("models", {}).update(models)
        _put(lines, ("runner",), "harness", harness)
        for role, m in models.items():
            _put(lines, ("models",), role, m)
    else:
        table = ("projects", project)
        own = want["projects"][project]
        for k, v in (("harness", harness), ("models", models)):
            own.pop(k, None)
            if v is not None:
                own[k] = v
        sub = _scan(lines).get((*table, "models"))
        if sub and models:
            for role, m in models.items():
                _put(lines, (*table, "models"), role, m)
        elif sub:
            for n in sorted(sub.values(), reverse=True):
                del lines[n]
        else:
            _put(lines, table, "models", models)
        _put(lines, table, "harness", harness)
    return _joined(lines, end, want)


def edited_agent(text: str, agent: str, models: dict[str, str]) -> str:
    """The same for the standard models of one agent, in [agents.NAME]."""
    if "\r\n" in text and text.count("\r\n") == text.count("\n"):
        return edited_agent(text.replace("\r\n", "\n"), agent, models).replace("\n", "\r\n")
    want = copy.deepcopy(tomllib.loads(text))
    want.setdefault("agents", {})[agent] = {r: models[r] for r in ROLES}
    lines = text.split("\n")
    end = lines.pop() if lines[-1] == "" else None
    for role in reversed(ROLES):  # each new one goes first
        _put(lines, ("agents", agent), role, models[role])
    return _joined(lines, end, want)


def edited_quick(text: str, agent: str, model: str) -> str:
    """The same for an agent's model of quick tasks."""
    if agent not in QUICK:
        raise CabanaError(f"{AGENTS.get(agent, agent)} has no model for quick tasks.")
    key = QUICK_KEYS[agent]
    if model == tomllib.loads(text).get("quick", {}).get(key, QUICK[agent]):
        return text
    if "\r\n" in text and text.count("\r\n") == text.count("\n"):
        return edited_quick(text.replace("\r\n", "\n"), agent, model).replace("\n", "\r\n")
    want = copy.deepcopy(tomllib.loads(text))
    want.setdefault("quick", {})[key] = model
    lines = text.split("\n")
    end = lines.pop() if lines[-1] == "" else None
    _put(lines, ("quick",), key, model)
    return _joined(lines, end, want)


def edited_cloud(text: str, models: dict[str, str]) -> str:
    """The same for the models of tasks in the cloud."""
    if "\r\n" in text and text.count("\r\n") == text.count("\n"):
        return edited_cloud(text.replace("\r\n", "\n"), models).replace("\n", "\r\n")
    want = copy.deepcopy(tomllib.loads(text))
    want["cloud"] = dict(models)
    lines = text.split("\n")
    end = lines.pop() if lines[-1] == "" else None
    for key in reversed(CLOUD):  # each new one goes first
        _put(lines, ("cloud",), key, models[key])
    return _joined(lines, end, want)


def edited_finds(text: str, project: str, other: str, how: str) -> str:
    """The same for how one project finds another."""
    if "\r\n" in text and text.count("\r\n") == text.count("\n"):
        return edited_finds(text.replace("\r\n", "\n"), project, other, how).replace("\n", "\r\n")
    want = copy.deepcopy(tomllib.loads(text))
    finds = want["projects"][project].setdefault("finds", {})
    finds[other] = how
    lines = text.split("\n")
    end = lines.pop() if lines[-1] == "" else None
    table = ("projects", project)
    if (*table, "finds") in _scan(lines):
        _put(lines, (*table, "finds"), other, how)
    else:
        _put(lines, table, "finds", finds)
    return _joined(lines, end, want)


def edited_runner(text: str, project: str, runner: str) -> str:
    """The same for what runs a project's agents."""
    if "\r\n" in text and text.count("\r\n") == text.count("\n"):
        return edited_runner(text.replace("\r\n", "\n"), project, runner).replace("\n", "\r\n")
    want = copy.deepcopy(tomllib.loads(text))
    own = want["projects"][project]
    own.pop("runner", None)
    value = None if runner == Project.runner else runner
    if value:
        own["runner"] = value
    lines = text.split("\n")
    end = lines.pop() if lines[-1] == "" else None
    _put(lines, ("projects", project), "runner", value)
    return _joined(lines, end, want)


def edited_automerge(text: str, project: str | None, value: bool | None) -> str:
    """The same for whether routine pushes merge without asking you."""
    if "\r\n" in text and text.count("\r\n") == text.count("\n"):
        return edited_automerge(text.replace("\r\n", "\n"), project, value).replace("\n", "\r\n")
    want = copy.deepcopy(tomllib.loads(text))
    own = want.setdefault("push", {}) if project is None else want["projects"][project]
    own.pop("automerge", None)
    if value is not None:
        own["automerge"] = value
    lines = text.split("\n")
    end = lines.pop() if lines[-1] == "" else None
    table = ("push",) if project is None else ("projects", project)
    _put(lines, table, "automerge", value)
    return _joined(lines, end, want)


def edited_earned(text: str, project: str, workflows: list[str]) -> str:
    """The same for the workflows whose routine pushes merge by themselves."""
    if "\r\n" in text and text.count("\r\n") == text.count("\n"):
        return edited_earned(text.replace("\r\n", "\n"), project, workflows).replace("\n", "\r\n")
    want = copy.deepcopy(tomllib.loads(text))
    own = want["projects"][project]
    own.pop("automerge_workflows", None)
    if workflows:
        own["automerge_workflows"] = workflows
    lines = text.split("\n")
    end = lines.pop() if lines[-1] == "" else None
    _put(lines, ("projects", project), "automerge_workflows", workflows or None)
    return _joined(lines, end, want)


def _joined(lines: list[str], end: str | None, want: dict) -> str:
    out = "\n".join(lines + ([end] if end is not None else []))
    try:
        same = tomllib.loads(out) == want
    except tomllib.TOMLDecodeError:
        same = False
    if not same:  # a layout this does not know, such as dotted keys
        raise CabanaError(
            "config.toml is laid out in a way the menu cannot edit. Change it by hand."
        )
    return out
