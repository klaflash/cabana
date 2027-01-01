"""Orchestrator and cabana's own runner side by side, until the first one can go.

A new chat goes to the runner its project names, and all else to the runner that has the chat. If
one is down, the chats of the other go on.
"""

import os
import sys
from collections.abc import Callable
from dataclasses import replace

from cabana.config import Config, Project
from cabana.runner import chats
from cabana.runner.acp import AcpRunner
from cabana.runner.ao import AoRunner
from cabana.runner.base import (
    Cost,
    Model,
    Partial,
    Runner,
    RunnerError,
    SessionStatus,
    Subagent,
    Tail,
    runner_of,
)


class BothRunners:
    log = False  # only `serve` logs: an agent would read it as an error of its own command

    def __init__(self, cfg: Config, ao: Runner | None = None, acp: Runner | None = None):
        self.cfg = cfg
        self.by = {"ao": ao or AoRunner(cfg), "acp": acp or AcpRunner(cfg)}
        self._last: dict[tuple[str, str], object] = {}  # by question and runner
        self._said: dict[tuple[str, str], str] = {}  # the error of each, so it is logged once

    def _of(self, runner_id: str) -> Runner:
        return self.by[runner_of(runner_id)]

    def _here(self) -> Runner:
        """The runner of the chat that this command runs in."""
        return self.by["acp" if os.environ.get("CABANA_CHAT_ID") else "ao"]

    def _alone(self) -> bool:
        return not chats.folder(self.cfg.home).exists()

    def _each(self, what: str, ask: Callable, empty) -> dict[str, object]:
        """Ask both. One that fails gives its last answer."""
        if self._alone():
            return {"ao": ask(self.by["ao"])}
        out = {}
        for name, runner in self.by.items():
            key = what, name
            try:
                out[name] = self._last[key] = ask(runner)
                self._said.pop(key, None)
            except RunnerError as e:
                if self.log and self._said.get(key) != str(e):
                    print(e, file=sys.stderr, flush=True)
                self._said[key] = str(e)
                out[name] = self._last.get(key, empty)
        return out

    # all chats
    def status(self) -> dict[str, SessionStatus]:
        if self._alone():
            return self.by["ao"].status()
        found, errors = {}, {}
        for name, runner in self.by.items():
            try:
                found |= runner.status()
            except RunnerError as e:
                errors[name] = str(e)
        if len(errors) == len(self.by):
            raise RunnerError(" ".join(errors.values()))
        return Partial(found, errors)

    def subagents(self, parent: str | None = None) -> list[Subagent]:
        if parent:
            return self._of(parent).subagents(parent)
        found = self._each("subagents", lambda r: r.subagents(), [])
        return sorted((a for of in found.values() for a in of), key=lambda a: a.started_at)

    def costs(self) -> dict[str, Cost]:
        found = self._each("costs", lambda r: r.costs(), {})
        return {id_: cost for of in found.values() for id_, cost in of.items()}

    def doing(self) -> dict[str, dict]:
        return self.by["acp"].doing()

    # by project
    def start(
        self, project: Project, name: str, prompt: str, model: str, branch: str, fast: bool = False
    ) -> str:
        if project.runner == "ao":
            own = self.cfg.projects.get(project.name)
            # `ao` knows nothing of a project on the other runner until another agent needs it.
            if not project.runner_project or (own and own.runner == "acp"):
                project = replace(project, runner_project=self.by["ao"].register(project))
        return self.by[project.runner].start(project, name, prompt, model, branch, fast)

    # by the chat this runs in
    def start_subagent(
        self, project: Project, name: str, brief: str, model: str, worktree: bool = False
    ) -> None:
        self._here().start_subagent(project, name, brief, model, worktree)

    def show(self, title: str, page: str) -> bool:
        return self._here().show(title, page)

    # by chat
    def status_of(self, runner_id: str) -> SessionStatus:
        return self._of(runner_id).status_of(runner_id)

    def send(self, runner_id: str, text: str) -> None:
        self._of(runner_id).send(runner_id, text)

    def interrupt(self, runner_id: str) -> bool:
        return self._of(runner_id).interrupt(runner_id)

    def stop(self, runner_id: str) -> None:
        self._of(runner_id).stop(runner_id)

    def resume(self, runner_id: str) -> None:
        self._of(runner_id).resume(runner_id)

    def url(self, project: Project, runner_id: str) -> str | None:
        return self._of(runner_id).url(project, runner_id)

    def discard(self, runner_id: str) -> None:
        self._of(runner_id).discard(runner_id)

    def tail(self, runner_id: str) -> Tail:
        return self._of(runner_id).tail(runner_id)

    def online(self, runner_id: str) -> bool:
        return self._of(runner_id).online(runner_id)

    def register(self, project: Project) -> str:
        return self.by[project.runner].register(project)

    # by agent
    def models(self, agent: str) -> list[Model]:
        own = agent == "cursor" or (
            agent == "claude-code"
            and any(p.runner == "acp" for p in self.cfg.now.projects.values())
        )
        return self.by["acp" if own else "ao"].models(agent)
