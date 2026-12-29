"""Git worktrees: find them, and stop the agent in one from pushing."""

import json
import os
import subprocess
from pathlib import Path

from cabana.config import CabanaError

# Each agent reads its own file when a chat starts, and it wins over automatic approval. It stops
# mistakes, not a determined agent. The cabana-protocol skill forbids all other changes on GitHub and
# GitLab. `git -C DIR push` needs its own rule.
DENY = {
    ".cursor/cli.json": (
        "Shell(git push)",
        "Shell(git push:*)",
        "Shell(git:-C * push*)",
        "Shell(git:-c * push*)",
        "Shell(gh:pr create*)",
        "Shell(gh:pr merge*)",
        "Shell(glab:mr create*)",
        "Shell(glab:mr merge*)",
    ),
    ".claude/settings.local.json": (
        "Bash(git push)",
        "Bash(git push *)",
        "Bash(git -C * push*)",
        "Bash(git -c * push*)",
        "Bash(gh pr create*)",
        "Bash(gh pr merge*)",
        "Bash(glab mr create*)",
        "Bash(glab mr merge*)",
    ),
}

# Codex reads these rules when a chat starts, if the project is trusted. Allowed commands run outside
# its sandbox, which cannot write to a worktree's Git folder or to cabana's database. The rules miss a
# push with a redirect or a heredoc, so NO_PUSH stops those.
CODEX_RULES = ".codex/rules/cabana.rules"
CODEX = """\
# Written by cabana.
prefix_rule(pattern=["git"], decision="allow")
prefix_rule(pattern=["cabana"], decision="allow")
prefix_rule(pattern=["git", "push"], decision="forbidden", justification="cabana pushes after approval.")
prefix_rule(pattern=["gh", "pr", ["create", "merge"]], decision="forbidden", justification="cabana does this.")
prefix_rule(pattern=["glab", "mr", ["create", "merge"]], decision="forbidden", justification="cabana does this.")
"""
# `ao` starts a Codex chat in fast mode, but resumes it without. Codex then takes this instead.
CODEX_CONFIG = ".codex/config.toml"
CODEX_FAST = '# Written by cabana.\nservice_tier = "fast"\n'
# Environment of every agent chat: Git sends each push to an address that does not exist, however
# the command is written. A remote with its own pushurl is not covered.
NO_PUSH = {
    "GIT_CONFIG_COUNT": "1",
    "GIT_CONFIG_KEY_0": "url./cabana-pushes-after-approval/.pushInsteadOf",
    "GIT_CONFIG_VALUE_0": "",
}


def git(cwd: Path, *args: str, timeout: int = 60, env: dict[str, str] | None = None) -> str:
    """`env` is added to the current environment."""
    try:
        p = subprocess.run(
            ["git", "-C", str(cwd), *args],
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            env={**os.environ, **env} if env else None,
        )
    except subprocess.TimeoutExpired as e:
        raise CabanaError(f"git {args[0]} did not finish in {timeout}s.") from e
    if p.returncode:
        raise CabanaError(f"git {args[0]}: {p.stderr.strip()[-300:]}")
    return p.stdout


def worktree_for(repo: Path, branch: str) -> Path | None:
    path = None
    for line in git(repo, "worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            path = Path(line[9:])
        elif line == f"branch refs/heads/{branch}":
            return path
    return None


def block_push(tree: Path) -> bool:
    """Deny pushing to agents that start in this worktree. True if that changed anything."""
    tree = Path(git(tree, "rev-parse", "--show-toplevel").strip())
    if (tree / ".git").is_dir():
        raise CabanaError(f"{tree} is your own checkout, not an agent's worktree.")
    changed = [_deny(tree, name, rules) for name, rules in DENY.items()]
    changed.append(_codex_rules(tree))
    return any(changed)


def _deny(tree: Path, name: str, rules: tuple[str, ...]) -> bool:
    path = tree / name
    try:
        config = json.loads(path.read_text()) if path.exists() else {}
        permissions = {"allow": [], "deny": [], **config.get("permissions", {})}
        missing = [rule for rule in rules if rule not in permissions["deny"]]
    except (ValueError, AttributeError, TypeError) as e:
        raise CabanaError(f"{path} is not a valid agent config: {e}") from e
    if not missing:
        return False
    if git(tree, "ls-files", name).strip():
        raise CabanaError(
            f"The project tracks {name}, so cabana will not change it. "
            f"Add these to its permissions.deny and commit: {', '.join(missing)}"
        )
    _hide(tree, name)
    permissions["deny"] = [*permissions["deny"], *missing]
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({**config, "permissions": permissions}, indent=2) + "\n")
    return True


def _codex_rules(tree: Path) -> bool:
    path = tree / CODEX_RULES
    if path.exists() and path.read_text() == CODEX:
        return False
    if git(tree, "ls-files", CODEX_RULES).strip():
        raise CabanaError(
            f"The project tracks {CODEX_RULES}, which cabana writes itself. Remove it."
        )
    _hide(tree, CODEX_RULES)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(CODEX)
    return True


def keep_fast(tree: Path) -> None:
    """Keep the Codex chat in this worktree fast after a resume. A file of the project's own stays."""
    path = tree / CODEX_CONFIG
    if path.exists():
        return
    _hide(tree, CODEX_CONFIG)
    path.parent.mkdir(exist_ok=True)
    path.write_text(CODEX_FAST)


def _hide(tree: Path, name: str) -> None:
    """Shared by every worktree of the repo and never committed. Otherwise the file counts as
    uncommitted work."""
    exclude = tree / git(tree, "rev-parse", "--git-path", "info/exclude").strip()
    ignored = exclude.read_text() if exclude.exists() else ""
    if f"/{name}" not in ignored.splitlines():
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text(f"{ignored.rstrip()}\n/{name}\n".lstrip())
