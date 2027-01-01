"""What a push request and a start need to know about a repository that is not on this computer, read
through the API of GitHub or GitLab. Only for tasks in the cloud."""

from dataclasses import dataclass
from posixpath import normpath

from cabana import forge
from cabana.config import CabanaError, Project
from cabana.forge import Change, Entry

LINKS = 10  # followed in one path, so that a circle ends


@dataclass(frozen=True)
class Work:
    """What a commit changes, compared with where it left the base branch."""

    commit: str
    change: Change

    def size(self) -> dict[str, int]:
        files = self.change.files
        return {
            "files": len(files),
            "added": sum(f.added for f in files),
            "removed": sum(f.removed for f in files),
        }

    def states(self) -> list[tuple[str, str]]:
        """Each path with A, M or D, where a renamed file is a new one and a deleted one."""
        out = []
        for f in self.change.files:
            out += [("D", f.old), ("A", f.path)] if f.state == "R" else [(f.state, f.path)]
        return out


def work(project: Project, commit: str) -> Work:
    return Work(commit, forge.forge_for(project).compare(project.base, commit))


def lines(project: Project, commit: str) -> list[str]:
    """Like `ops.changed_lines`. Raises if the server does not show all of them."""
    change = forge.forge_for(project).compare(project.base, commit)
    if not change.complete or any(f.lines is None for f in change.files):
        raise CabanaError("The change is too large to compare.")
    out = []
    for f in sorted(change.files, key=lambda f: f.path):
        out += [f"{f.state} {f.old} {f.path}", *f.lines]
    return out


class Files:
    """The base branch's files, at one commit. Follows links inside the repository."""

    def __init__(self, project: Project):
        self.host = forge.forge_for(project)
        self.commit = self.host.tip(project.base)
        if not self.commit:
            raise CabanaError(f"{project.name} has no branch {project.base} on the server.")
        self.known: dict[str, dict[str, Entry]] = {}

    def _list(self, folder: str) -> dict[str, Entry]:
        if folder not in self.known:
            self.known[folder] = self.host.entries(self.commit, folder)
        return self.known[folder]

    def _find(self, path: str) -> tuple[str, Entry | None]:
        """Where a path leads, and what is there."""
        at, rest, links = "", [x for x in path.split("/") if x], 0
        entry = Entry("folder", "")
        while rest:
            if entry.kind != "folder":
                return at, None
            name, *rest = rest
            entry = self._list(at).get(name)
            if not entry:
                return at, None
            if entry.kind == "link":
                links += 1
                target = normpath(f"{at or '.'}/{self.host.blob(entry.id).strip()}")
                if links > LINKS or target.startswith(("/", "..")):  # leads out of the repository
                    return at, None
                rest = [*(x for x in target.split("/") if x != "."), *rest]
                at, entry = "", Entry("folder", "")
            else:
                at = f"{at}/{name}".strip("/")
        return at, entry

    def names(self, folder: str) -> list[str]:
        at, entry = self._find(folder)
        return sorted(self._list(at)) if entry and entry.kind == "folder" else []

    def read(self, path: str) -> str | None:
        _, entry = self._find(path)
        return self.host.blob(entry.id) if entry and entry.kind == "file" else None
