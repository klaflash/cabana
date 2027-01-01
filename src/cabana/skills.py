"""Installed skills that a workflow's step can name: where each agent keeps them, and which one counts.

A project's skills are read from its base branch, because a task's folder starts from there.
"""

import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from cabana import away, repos
from cabana.config import AGENTS, CabanaError, Project
from cabana.worktree import git

# Where each agent looks, in your home folder and in a project alike. From their documentation on
# 2026-12-31. Each skill is a folder in one of these with a SKILL.md. Deeper ones do not count.
FOLDERS = {
    "claude-code": (".claude/skills",),
    "cursor": (".agents/skills", ".cursor/skills", ".claude/skills", ".codex/skills"),
    "codex": (".agents/skills",),
}
FILE = "SKILL.md"
# What Git says of a link that it cannot follow.
NOT_FOUND = (b"symlink", b"dangling", b"loop", b"notdir")


@dataclass(frozen=True)
class Skill:
    name: str  # as the workflow calls it
    path: str  # of its SKILL.md: absolute for yours, relative to the repository for a project's
    project: str = ""  # whose it is. Empty: yours


def find(name: str, project: Project, agent: str, cloud: bool = False) -> Skill:
    """The skill that this agent would load in this project. Raises if there is none. The project's
    own wins over yours, which does not exist in the cloud."""
    folders = FOLDERS.get(agent, ())
    there = away.Files(project) if project.repo and folders else None
    for folder in folders:
        if path := _on_server(name, there, folder) if there else _committed(name, project, folder):
            return Skill(name, path, project.name)
    for folder in () if cloud else folders:
        if path := _yours(name, Path.home() / folder):
            return Skill(name, str(path))
    label = AGENTS.get(agent, agent)
    if not folders:
        raise CabanaError(f"cabana does not know where {label} keeps the skill {name}.")
    base = project.base
    if not project.repo:
        base = repos.base_ref(project).removeprefix("refs/heads/").removeprefix("refs/remotes/")
    if cloud:
        raise CabanaError(
            f"{label} does not have the skill {name} in the cloud, where only the project's own "
            f"skills exist. Add it to {project.name} in {folders[0]} on {base}."
        )
    fetch = "" if base == project.base else " If it is there already, run `git fetch`."
    raise CabanaError(
        f"{label} does not have the skill {name}. Install it in ~/{folders[0]}, or add it to "
        f"{project.name} in {folders[0]} on {base}.{fetch}"
    )


def _yours(name: str, folder: Path) -> Path | None:
    try:
        if (path := folder / name / FILE).is_file():
            return path
        others = sorted(p / FILE for p in folder.iterdir())
    except OSError:
        return None
    for path in others:
        try:
            if _named(path.read_bytes()) == name:
                return path
        except OSError:
            continue  # not a skill
    return None


def _on_server(name: str, there: away.Files, folder: str) -> str | None:
    """Like `_committed`."""
    if there.read(path := f"{folder}/{name}/{FILE}") is not None:
        return path
    for other in there.names(folder):
        text = there.read(path := f"{folder}/{other}/{FILE}")
        if text is not None and _named(text.encode()) == name:
            return path
    return None


def _committed(name: str, project: Project, folder: str) -> str | None:
    base = repos.base_ref(project)
    if any(kind == b"blob" for kind, _ in _read(project, [f"{base}:{folder}/{name}/{FILE}"])):
        return f"{folder}/{name}/{FILE}"
    # The folder can be a link itself, which `ls-tree` would not follow.
    [(kind, tree)] = _read(project, [f"{base}:{folder}"], "--batch-check")
    if kind != b"tree":
        return None
    names = git(project.path, "ls-tree", "-z", "--name-only", tree.decode()).split("\0")
    paths = [f"{folder}/{n}/{FILE}" for n in names if n and "\n" not in n]
    found = _read(project, [f"{base}:{p}" for p in paths])
    return next(
        (
            p
            for p, (kind, text) in zip(paths, found, strict=True)
            if kind == b"blob" and _named(text) == name
        ),
        None,
    )


def _read(
    project: Project, objects: list[str], how: str = "--batch"
) -> Iterator[tuple[bytes, bytes]]:
    """The kind of each object and its content, or with `--batch-check` its ID. Links inside the
    repository are followed. One that leads out of it or nowhere has no kind."""
    if not objects:
        return
    try:
        p = subprocess.run(
            ["git", "-C", str(project.path), "cat-file", how, "--follow-symlinks"],
            input="".join(f"{o}\n" for o in objects).encode(errors="surrogateescape"),
            check=False,
            capture_output=True,
            timeout=60,
        )
    except subprocess.TimeoutExpired as e:
        raise CabanaError("git cat-file did not finish in 60s.") from e
    if p.returncode:
        raise CabanaError(f"git cat-file: {p.stderr.decode(errors='replace').strip()[-300:]}")
    rest = p.stdout
    for _ in objects:
        line, _, rest = rest.partition(b"\n")
        words = line.split(b" ")
        if words[0] in NOT_FOUND and len(words) == 2:
            rest = rest[int(words[1]) + 1 :]  # the link's target
            yield b"", b""
        elif len(words) != 3 or not words[2].isdigit():  # "OBJECT missing"
            yield b"", b""
        elif how == "--batch":
            size = int(words[2])
            yield words[1], rest[:size]
            rest = rest[size + 1 :]
        else:
            yield words[1], words[0]


def _named(file: bytes) -> str | None:
    """The name in the header of a SKILL.md. The rest of it can hold anything, also mistakes."""
    first, *lines = file.decode(errors="replace").removeprefix("\ufeff").splitlines() or [""]
    if first.strip() != "---":
        return None
    for line in lines:
        if line.strip() == "---":
            break
        key, colon, value = line.partition(":")
        if colon and key == "name":
            return value.strip().strip("\"'") or None
    return None
