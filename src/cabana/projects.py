"""Find Git repositories on this computer and add them as projects, for the page and the CLI."""

import os
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from itertools import islice
from pathlib import Path

from cabana import forge, local
from cabana.config import (
    NOWHERE,
    CabanaError,
    Config,
    Project,
    append_project,
    check_name,
    locked,
    save_commands,
)
from cabana.worktree import git

# Where to look before there is a project to look beside.
USUAL = ("Repos", "repos", "Projects", "Code", "code", "src", "dev", "Developer")
COMMANDS = ("setup", "test", "lint")
MOST_ENTRIES = 1000  # per folder
CLONE_SECONDS = 10 * 60


def git_dir(folder: Path) -> Path | None:
    """The same for a repository and all of its worktrees."""
    try:
        out = forge.run(folder, "git", "rev-parse", "--git-common-dir", timeout=5)
        return (folder / out.strip()).resolve()
    except (CabanaError, OSError):
        return None


def _same(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _short(path: Path) -> str:
    """With ~ for the home folder. `check` and `add` take it back."""
    home = Path.home().resolve()
    return f"~/{path.relative_to(home)}" if home in path.parents else str(path)


def _beside(cfg: Config) -> list[Path]:
    """The folders your projects are in, except your home folder."""
    folders = [p.path.resolve().parent for p in cfg.projects.values()]
    return [f for f in folders if not _same(f, Path.home())]


def _on_server(cfg: Config, path: Path) -> dict | None:
    """Where `origin` is, in the form that `clone` takes. None if that is unclear."""
    try:
        origin = forge.origin(path)
        if not origin or not origin.host or not origin.path:
            return None
        kind, host = forge.identify(origin, cfg.projects.values())
    except (CabanaError, OSError):
        return None
    return {"forge": kind, "host": host, "name": origin.path} if kind else None


def nearby(cfg: Config) -> list[dict]:
    """Repositories beside your projects that are not added yet, with their `remote` if that is not
    a project either. Looks one level deep, because reading more folders can make macOS ask for
    access."""
    projects = cfg.projects.values()
    folders = _beside(cfg) or [Path.home() / name for name in USUAL]
    added = [d for p in projects if (d := git_dir(p.path))]
    found = {}
    for folder in folders:
        try:
            folder = folder.resolve()
            with os.scandir(folder) as entries:
                for e in islice(entries, MOST_ENTRIES):
                    # isprintable also leaves out names that are not valid text.
                    if e.name.startswith(".") or not e.name.isprintable():
                        continue
                    path = Path(e.path)
                    # In a worktree, .git is a file.
                    if not e.is_dir(follow_symlinks=False) or not os.path.isdir(path / ".git"):
                        continue
                    if not any(_same(path / ".git", d) for d in added):
                        s = path.stat()  # ~/Code and ~/code can be one folder
                        found.setdefault((s.st_dev, s.st_ino), path)
        except OSError:
            continue
    with ThreadPoolExecutor() as pool:
        remotes = list(pool.map(lambda path: _on_server(cfg, path), found.values()))
    urls = {url.lower() for p in projects if (url := forge.repo_url(p))}
    repos = []
    for path, remote in zip(found.values(), remotes, strict=True):
        repo = {"name": path.name, "path": _short(path)}
        if remote and f"https://{remote['host']}/{remote['name']}".lower() not in urls:
            repo["remote"] = remote
        repos.append(repo)
    return sorted(repos, key=lambda r: (r["name"].lower(), r["path"]))


def added_as(cfg: Config, path: Path) -> str | None:
    """The project that has this repository."""
    here = git_dir(path)
    for name, p in cfg.projects.items():
        if here and (d := git_dir(p.path)) and _same(d, here):
            return name
    return None


def _folder(cfg: Config, given: str | Path) -> Path:
    """The repository's full path, if it can be added."""
    try:
        path = Path(given).expanduser()
        if not path.is_absolute():
            raise CabanaError("Give the full path, starting with / or ~.")
        path = path.resolve()
        os.stat(path / ".git")
    except PermissionError as e:
        raise CabanaError(
            f"macOS does not let cabana read {given}. Allow it in System Settings > "
            "Privacy & Security > Files and Folders."
        ) from e
    # expanduser raises RuntimeError for a user that does not exist, resolve ValueError
    except (OSError, RuntimeError, ValueError) as e:
        # Not repeated, because an address can hold a token. Path turns :// into :/.
        if re.search(r"\w:/|@[^/]*:", str(given)):
            raise CabanaError("Give a folder on this computer. cabana does not clone.") from None
        raise CabanaError(f"{given} is not a Git repository.") from e
    if git_dir(path) is None:
        raise CabanaError(f"Git cannot read {path}. Run `git status` there to see why.")
    if name := added_as(cfg, path):
        raise CabanaError(f"Already added as {name}.")
    return path


def _has(path: Path, ref: str) -> bool:
    try:
        git(path, "show-ref", "--verify", "--quiet", ref)
    except CabanaError:
        return False
    return True


def _has_branch(path: Path, name: str) -> bool:
    return _has(path, f"refs/heads/{name}") or _has(path, f"refs/remotes/origin/{name}")


def _base(path: Path) -> str:
    """The branch that work most likely merges into. Empty if there is none to suggest."""
    try:
        ref = git(path, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD").strip()
        default = [ref.removeprefix("refs/remotes/origin/")]
    except CabanaError:
        default = []  # not a clone
    for name in (*default, "main", "master"):
        if _has_branch(path, name):
            return name
    return git(path, "branch", "--show-current").strip()


def _remote(cfg: Config, path: Path) -> dict:
    """What `origin` says about where to push. Never holds a login from its address."""

    def out(state: str, forge: str = "", host: str = "", problem: str = "") -> dict:
        return {"state": state, "forge": forge, "host": host, "problem": problem}

    remotes = git(path, "remote").split()
    if not remotes:
        return out("none")
    if "origin" not in remotes:
        return out("unusable", problem="No remote is called origin, and cabana pushes to origin.")
    origin = forge.origin(path)
    if origin is None:
        return out("unusable", problem="origin is not on a server, and cabana pushes to origin.")
    if not origin.host:
        return out("unclear", problem="Cannot read the host in the address of origin.")
    kind, host = forge.identify(origin, cfg.projects.values())
    if kind:
        return out("found", kind, host)
    problem = f"Cannot tell if {host or origin.host} is GitHub or GitLab."
    return out("unclear", host=host, problem=problem)


def check(cfg: Config, given: str | Path) -> dict:
    """What the page fills in for a repository. Refuses one that cannot be added."""
    path = _folder(cfg, given)
    return {
        "path": _short(path),
        "name": re.sub(r"[^A-Za-z0-9_-]+", "-", path.name).strip("-"),
        "base": _base(path),
        "remote": _remote(cfg, path),
    }


def clone(cfg: Config, kind: str, host: str, name: str) -> dict:
    """Copy a repository from GitHub or GitLab to this computer, beside your projects. Returns what
    `check` says about it. One that is already there is used as it is."""
    if not re.fullmatch(r"\w[\w.-]*(/\w[\w.-]*)+", name, re.ASCII):
        raise CabanaError("Give the repository as owner/name.")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*(:\d+)?", host):
        raise CabanaError("The host must be a plain name, such as github.com.")
    usual = [f for n in USUAL if (f := Path.home() / n).is_dir()]
    folder = [*_beside(cfg), *usual, Path.home() / USUAL[0]][0]
    path = folder / name.rpartition("/")[2]
    with locked(cfg.home, "projects"):
        if os.path.lexists(path):
            there = forge.origin(path)
            if there and there.path.lower() == name.lower():
                found = forge.identify(there, cfg.projects.values())[1]
                if found == host.lower():
                    return check(cfg, path)
            raise CabanaError(f"{_short(path)} already exists and is something else.")
        try:
            folder.mkdir(parents=True, exist_ok=True)
            # A copy that was cut off never gets the final name.
            with tempfile.TemporaryDirectory(dir=folder, prefix=".cabana-clone-") as temporary:
                new = Path(temporary) / path.name
                tool = ("gh",) if kind == "github" else ("glab",)
                env = {"GH_HOST": host} if kind == "github" else {"GITLAB_HOST": host}
                args = (*tool, "repo", "clone", name, str(new))
                forge.run(folder, *args, timeout=CLONE_SECONDS, env=env)
                new.rename(path)
        except CabanaError as e:
            raise CabanaError(forge.without_logins(str(e))) from None
        except OSError as e:
            raise CabanaError(f"{folder}: {e.strerror}") from e
    return check(cfg, path)


def _where(cfg: Config, remote: dict, kind: str | None, host: str | None) -> tuple[str, str]:
    """The forge and host to save. What you give wins, and the rest is never a guess."""
    if kind and host:
        return kind, host
    if host:
        kind, _ = forge.identify(forge.Origin(host, "", ssh=False), cfg.projects.values())
        if not kind:
            raise CabanaError(f"Cannot tell if {host} is GitHub or GitLab. Set --forge too.")
        return kind, host
    if remote["state"] == "none":  # not used until there is a remote
        kind = kind or "github"
        return kind, f"{kind}.com"
    if not kind:
        if remote["state"] != "found":
            raise CabanaError(f"{remote['problem']} Set --forge and --forge-host.")
        return remote["forge"], remote["host"]
    if remote["forge"] not in ("", kind):
        raise CabanaError(
            f"origin is on {remote['host']}, which looks like {remote['forge']}, not {kind}. "
            "Set --forge-host too."
        )
    if not remote["host"]:
        raise CabanaError(f"{remote['problem']} Set --forge-host too.")
    return kind, remote["host"]


def add_away(cfg: Config, project: Project) -> None:
    """Add a project that has only `repo`, which is its name on the server. `forge.away` must reach it."""
    if not re.fullmatch(r"\w[\w.-]*(/\w[\w.-]*)+", project.repo, re.ASCII):
        raise CabanaError("Give the repository as owner/name.")
    with locked(cfg.home, "projects"):
        cfg.reload()
        check_name(project.name)
        if project.name in cfg.projects:
            raise CabanaError(f"Project '{project.name}' already exists. Pick another name.")
        for name, p in cfg.projects.items():
            same = (p.forge, p.forge_host) == (project.forge, project.forge_host)
            if same and p.repo.lower() == project.repo.lower():
                raise CabanaError(f"Already added as {name}.")
        project = replace(project, path=NOWHERE, **_cleaned(project))
        _check_base_away(project)
        append_project(cfg.home, project)
        cfg.reload()


def change_away(cfg: Config, project: Project) -> None:
    """Save the base branch and the commands of such a project, as they are in `project`."""
    with locked(cfg.home, "projects"):
        _check_base_away(project)
        save_commands(cfg.home, project.name, project.base, **_cleaned(project))
        cfg.reload()


def _cleaned(project: Project) -> dict[str, list[str]]:
    return {k: _commands(getattr(project, k)) for k in COMMANDS}


def _check_base_away(project: Project) -> None:
    if not forge.forge_for(project).tip(project.base):
        raise CabanaError(f"{project.repo} has no branch '{project.base}'.")


def _commands(given: list[str]) -> list[str]:
    return [c.strip() for c in given if c.strip()]


def add(
    cfg: Config,
    path: str | Path,
    name: str,
    base: str,
    forge_kind: str | None = None,
    host: str | None = None,
    test: list[str] = (),
    lint: list[str] = (),
    setup: list[str] = (),
) -> None:
    """Check everything, then save. Without a forge and host, `origin` decides."""
    with locked(cfg.home, "projects"):
        cfg.reload()
        check_name(name)
        if name in cfg.projects:
            raise CabanaError(f"Project '{name}' already exists. Pick another name.")
        # Not repeated in the error, because a pasted address can hold a token.
        if host and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*(:\d+)?", host):
            raise CabanaError("The host must be a plain name, such as github.com.")
        folder = _folder(cfg, path)
        if not _has_branch(folder, base):
            likely = _base(folder)
            hint = f" Its main branch looks like {likely}." if likely not in ("", base) else ""
            raise CabanaError(f"{folder} has no branch '{base}'.{hint}")
        remote = _remote(cfg, folder)
        forge_kind, host = _where(cfg, remote, forge_kind, host)
        project = Project(
            name=name,
            path=folder,
            base=base,
            forge=forge_kind,
            forge_host=host,
            test=_commands(test),
            lint=_commands(lint),
            setup=_commands(setup),
        )
        if remote["state"] == "none":
            local.check(project)
        append_project(cfg.home, project)
        cfg.reload()
