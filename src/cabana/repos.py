"""The other repositories of a task that changes several: a worktree and branch in each."""

import re
from pathlib import Path

from cabana import cloud, forge, local
from cabana.config import CabanaError, Project
from cabana.worktree import git, worktree_for

ADD_SECONDS = 600  # a large checkout


def base_ref(project: Project) -> str:
    """The base branch that this repository's changes merge into, as this computer last saw it."""
    if local.no_remote(project.path):
        return f"refs/heads/{project.base}"
    return f"refs/remotes/origin/{project.base}"


def create(project: Project, branch: str, folder: Path) -> None:
    """A worktree on a new branch, which starts at the newest base branch. One that a lost chat
    left behind is used again."""
    if has_branch(project, branch):
        folder.parent.mkdir(parents=True, exist_ok=True)
        git(project.path, "worktree", "add", str(folder), branch, timeout=ADD_SECONDS)
        return
    if not local.no_remote(project.path):
        cloud.fetch(project.path, project.base)
    folder.parent.mkdir(parents=True, exist_ok=True)
    args = ("worktree", "add", "--no-track", "-b", branch, str(folder), base_ref(project))
    git(project.path, *args, timeout=ADD_SECONDS)


def has_branch(project: Project, branch: str) -> bool:
    return bool(git(project.path, "for-each-ref", f"refs/heads/{branch}").strip())


def undo(project: Project, branch: str, folder: Path) -> None:
    """Take back `create` of a new branch, before any work was done there."""
    git(project.path, "worktree", "remove", "--force", str(folder), timeout=ADD_SECONDS)
    git(project.path, "branch", "-D", branch)


def restart(project: Project, branch: str, commit: str) -> bool:
    """After `commit` was merged, move its branch to the new base branch, so the next change there
    starts clean. False if that could lose work or did not work. The lead then merges the base."""
    repo = project.path
    try:
        tree = worktree_for(repo, branch)
        if not tree or git(tree, "status", "--porcelain").strip():
            return False
        alone = local.no_remote(repo)
        if not alone:
            cloud.fetch(repo, project.base)
        base = base_ref(project)
        tip = git(tree, "rev-parse", "HEAD").strip()
        if tip == git(repo, "rev-parse", base).strip():
            return True
        if tip != commit:
            return False
        # The next push starts elsewhere, which the server refuses while the old branch is there.
        if not alone and not forge.delete_branch(repo, commit, branch):
            return False
        git(tree, "reset", "--hard", base, timeout=ADD_SECONDS)
    except CabanaError:
        return False
    return True


def is_variable(how: str) -> bool:
    """`finds` names an environment variable, which cabana can set. Anything else is for the lead."""
    return bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", how))


def variables(project: Project, folders: dict[str, Path]) -> dict[str, str]:
    """What points this project at the task's own copies of the other repositories."""
    return {
        how: str(folders[name])
        for name, how in project.finds.items()
        if name in folders and name != project.name and is_variable(how)
    }
