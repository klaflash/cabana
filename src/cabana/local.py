"""Merge an approved commit into the local base branch, for a repository without a remote."""

import subprocess
from pathlib import Path

from cabana.config import NOWHERE, CabanaError, Project
from cabana.worktree import git, worktree_for

MOVE_SECONDS = 600  # a large checkout, or your own post-merge hook


class Conflict(CabanaError):
    """The commit does not merge cleanly. `files` can be empty."""

    def __init__(self, files: list[str]):
        super().__init__(f"Conflict in {', '.join(files) or 'a merge commit'}.")
        self.files = files


def no_remote(repo: Path) -> bool:
    if repo == NOWHERE:  # it is only on the server
        return False
    return not git(repo, "remote").strip()


def contains(repo: Path, base: str, sha: str) -> bool:
    try:
        return bool(git(repo, "for-each-ref", "--contains", sha, f"refs/heads/{base}").strip())
    except CabanaError as e:
        if "no such commit" in str(e):  # never merged, and Git cleaned it up since
            return False
        raise


def merge_tree(repo: Path, ours: str, theirs: str, *opts: str) -> str:
    """The merged files as a tree, made without touching a worktree or a branch."""
    args = ("merge-tree", "--write-tree", "--name-only", "--no-messages", *opts, ours, theirs)
    try:
        p = subprocess.run(
            ["git", "-C", str(repo), "-c", "core.quotePath=false", *args],
            check=False,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=60,
        )
    except subprocess.TimeoutExpired as e:
        raise CabanaError("git merge-tree did not finish in 60s.") from e
    lines = p.stdout.splitlines()
    if p.returncode == 0:
        return lines[0]
    if p.returncode == 1 and lines:
        raise Conflict(lines[1:])
    if p.returncode == 129:
        raise CabanaError("Git 2.40 or newer is needed.")
    raise CabanaError(f"git merge-tree: {p.stderr.strip()[-300:]}")


def build(project: Project, commit: str, message: str) -> str:
    """The commit the base branch should move to. Changes no worktree and no branch."""
    repo = project.path
    base = _tip(project)
    tree = merge_tree(repo, base, commit)
    if tree == _tree(repo, base):
        return base  # you merged it by hand
    if project.merge == "rebase":
        return _replay(repo, base, commit, tree)
    parents = ["-p", base] + (["-p", commit] if project.merge == "merge" else [])
    return git(repo, "commit-tree", tree, *parents, "-m", message).strip()


def _tip(project: Project) -> str:
    ref = f"refs/heads/{project.base}"
    if not git(project.path, "for-each-ref", ref).strip():
        raise CabanaError(f"Branch {project.base} does not exist in {project.path}.")
    return git(project.path, "rev-parse", f"{ref}^{{commit}}").strip()


def _tree(repo: Path, commit: str) -> str:
    return git(repo, "rev-parse", f"{commit}^{{tree}}").strip()


def _replay(repo: Path, base: str, commit: str, tree: str) -> str:
    """Put the branch's commits on top of the base, like `git rebase`."""
    if git(repo, "merge-base", base, commit).strip() == base:
        return commit
    onto, last = base, _tree(repo, base)
    commits = git(
        repo, "rev-list", "--reverse", "--topo-order", "--no-merges", f"{base}..{commit}"
    ).split()
    for c in commits:
        merged = merge_tree(repo, onto, c, f"--merge-base={c}^")
        if merged == last:
            continue
        text = git(
            *(repo, "log", "-1", "--no-show-signature", "--encoding=UTF-8"),
            *("--date=raw", "--format=%an%x00%ae%x00%ad%x00%B", c),
        )
        name, email, date, message = text.split("\0", 3)
        env = {
            "GIT_AUTHOR_NAME": name,
            "GIT_AUTHOR_EMAIL": email,
            "GIT_AUTHOR_DATE": f"@{date}",
        }
        args = ("commit-tree", merged, "-p", onto, "-m", message.rstrip("\n"))
        onto, last = git(repo, *args, env=env).strip(), merged
    if last != tree:
        raise Conflict([])  # a merge commit on the branch held changes that a rebase drops
    return onto


def move(repo: Path, base: str, sha: str) -> None:
    """Fast-forward the base branch to this commit, or raise and leave your files as they were."""
    if contains(repo, base, sha):
        return
    if where := worktree_for(repo, base):
        if changes := git(where, "status", "--porcelain", "--untracked-files=no").rstrip():
            raise CabanaError(
                f"{base} has uncommitted changes in {where}. Commit or stash them, then retry.\n"
                f"{changes[:1000]}"
            )
        _fast_forward(where, base, sha)
    else:
        # Not update-ref, which also moves a branch that is being rebased. Aborting the rebase
        # would then drop the merge. A fetch refuses that.
        git(
            *(repo, "fetch", "--quiet", "--no-tags", "--no-prune", "--no-write-fetch-head"),
            *("--no-auto-maintenance", "--no-recurse-submodules"),
            *(".", f"{sha}:refs/heads/{base}"),
            timeout=MOVE_SECONDS,
        )
    if not contains(repo, base, sha):
        raise CabanaError(f"{base} did not move to {sha[:7]}.")


def _fast_forward(where: Path, base: str, sha: str) -> None:
    """In the folder that has the base checked out, without changes to tracked files."""

    def look() -> str | None:
        try:
            return git(where, "status", "--porcelain", "--untracked-files=normal")
        except CabanaError:  # such as a broken filter, so assume the worst
            return None

    old, before = git(where, "rev-parse", "HEAD").strip(), look()
    # Without these flags, Git may overwrite ignored files, stash changes, or not commit.
    safe = ("--ff-only", "--no-overwrite-ignore", "--no-autostash", "--no-squash")
    try:
        git(where, "merge", *safe, sha, timeout=MOVE_SECONDS)
    except CabanaError as e:
        if contains(where, base, sha):
            return  # only something after the merge failed, such as a slow hook
        # Git updates the files before the branch, so a locked branch leaves the new files behind.
        if before is not None and look() == before:
            raise
        try:
            git(where, "read-tree", "-m", "-u", sha, old)  # refuses to overwrite newer edits
        except CabanaError:
            pass  # the check below says so
        if before is not None and look() == before:
            raise
        raise CabanaError(
            f"{e}\nThis unfinished merge left changed files in {where}. {base} itself did not move. "
            "Check `git status` there and undo them, then retry."
        ) from e


def check(project: Project) -> None:
    """For `cabana doctor`: the base branch exists and Git is new enough."""
    base = _tip(project)
    merge_tree(project.path, base, base, f"--merge-base={base}")
