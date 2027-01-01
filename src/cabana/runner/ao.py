"""Orchestrator.inc runner. The only file that calls `ao`."""

import json
import re
import subprocess
import tempfile
import time
from http.client import HTTPException
from pathlib import Path
from urllib.parse import quote
from urllib.request import ProxyHandler, build_opener

from cabana.config import Config, Project
from cabana.runner.base import (
    FINISHED,
    Cost,
    Model,
    RunnerError,
    SessionLost,
    SessionStatus,
    Subagent,
    Tail,
    tail_of,
)
from cabana.runner.network import reaches
from cabana.worktree import NO_PUSH

LOST = {"SESSION_NOT_FOUND", "SESSION_TERMINATED", "CHAT_RESUME_FAILED"}
# Cursor sometimes refuses a new chat with this, and accepts the same one seconds later.
FLAKY_START = "Failed to initialize session services"
# Agents whose commands outlive an interrupt. Those of a sub-agent end only with its own process.
OUTLIVE = {"claude-code", "codex"}
START_RETRIES = 2
RETRY_SECONDS = 1
ACTIVITY = {
    "active": SessionStatus.WORKING,
    "idle": SessionStatus.IDLE,
    "waiting_input": SessionStatus.NEEDS_RUNNER,
    "blocked": SessionStatus.NEEDS_RUNNER,
    "exited": SessionStatus.STOPPED,
}


def to_status(s: dict) -> SessionStatus:
    if s.get("isTerminated") or s.get("provisionState") == "failed":
        return SessionStatus.GONE
    if s.get("status") == "no_signal":
        return SessionStatus.UNKNOWN
    if s.get("provisionState", "ready") != "ready":
        return SessionStatus.STARTING
    return ACTIVITY.get(s.get("activity"), SessionStatus.UNKNOWN)


def model_args(model: str) -> list[str]:
    """`claude-opus-5-6@low` is a model and its effort. Cursor puts the effort in the ID."""
    name, _, effort = model.partition("@")
    return [f"--model={name}", *([f"--effort={effort}"] if effort else [])]


class AoRunner:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.harnesses: dict[str, str | None] = {}  # by chat, from the last status check

    def _ao(self, *args: str, timeout: int = 60) -> dict:
        try:
            p = subprocess.run(
                ["ao", "--json", *args],
                check=False,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except FileNotFoundError as e:
            raise RunnerError("ao is not on PATH.") from e
        except subprocess.TimeoutExpired as e:
            raise RunnerError(f"ao {args[0]} did not answer in {timeout}s.") from e
        if p.returncode:
            try:
                err = json.loads(p.stderr)["error"]
                message, code = err["message"], err.get("code")
            except (ValueError, KeyError, TypeError):
                message, code = p.stderr.strip()[-300:] or f"exit {p.returncode}", None
            error = (SessionLost if code in LOST else RunnerError)(f"ao {args[0]}: {message}")
            error.code = code
            raise error
        try:
            return json.loads(p.stdout)
        except ValueError as e:
            raise RunnerError(f"ao {args[0]} printed something other than JSON.") from e

    def start(
        self, project: Project, name: str, prompt: str, model: str, branch: str, fast: bool = False
    ) -> str:
        harness = project.harness or self.cfg.harness
        args = (
            "spawn",
            f"--project={project.runner_project}",
            f"--name={name[:100]}",
            f"--harness={harness}",
            f"--mode={self.cfg.mode}",
            f"--permission={self.cfg.permission}",
            *model_args(model),
            f"--branch={branch}",
            f"--prompt={prompt}",
        )
        if fast:  # `ao spawn` has no option for it, only the action behind it
            model_id, _, effort = model.partition("@")
            body = {
                "projectId": project.runner_project,
                "displayName": name[:100],
                "displayNameExplicit": True,
                "harness": harness,
                "mode": self.cfg.mode,
                "approvalMode": self.cfg.permission,
                "model": model_id,
                **({"effort": effort} if effort else {}),
                "fastMode": True,
                "branch": branch,
                "prompt": prompt,
            }
            args = ("call", "session.spawn", f"--input={json.dumps(body)}")
        for left in reversed(range(START_RETRIES + 1)):
            try:
                # project setup commands run first
                return self._ao(*args, timeout=900)["session"]["id"]
            except RunnerError as e:
                if not left or FLAKY_START not in str(e):
                    raise
                if failed := re.search(r"session (\S+) failed to start", str(e)):
                    try:
                        self.discard(failed[1])  # it never got the prompt, so it holds no work
                    except RunnerError:
                        pass  # it only stays in ao's list
            time.sleep(RETRY_SECONDS)

    def send(self, runner_id: str, text: str) -> None:
        self._ao("send", f"--session={runner_id}", f"--message={text}")

    def status(self) -> dict[str, SessionStatus]:
        out = self._ao("session", "ls", "--include-terminated")
        self.harnesses = {s["id"]: s.get("harness") for s in out["data"]}
        return {s["id"]: to_status(s) for s in out["data"]}

    def status_of(self, runner_id: str) -> SessionStatus:
        return self.status().get(runner_id, SessionStatus.GONE)

    def show(self, title: str, page: str) -> bool:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "page.html"
            path.write_text(page)
            self._ao("render", str(path), f"--title={title}")  # ao keeps its own copy
        return True

    def doing(self) -> dict[str, dict]:
        return {}

    def subagents(self, parent: str | None = None) -> list[Subagent]:
        out = self._ao("subagent", "ls", "--include-terminated")
        return [
            Subagent(
                id=s["id"],
                parent=s.get("parentSessionId", ""),
                name=s.get("displayName", ""),
                model="@".join(x for x in (s.get("model"), s.get("effort")) if x),
                state=s.get("state", "unknown"),
                started_at=s.get("createdAt", ""),
                active_at=s.get("lastActivityAt", ""),
                branch=s.get("branch") or "",
            )
            for s in sorted(out["data"], key=lambda s: s.get("createdAt", ""))
            if parent is None or s.get("parentSessionId", "") == parent
        ]

    def costs(self) -> dict[str, Cost]:
        # No ao command lists this, only the address its app reads. Never through a proxy.
        url = f"http://127.0.0.1:{self._ao('status').get('port')}/api/v1/usage/sessions"
        try:
            with build_opener(ProxyHandler({})).open(url, timeout=5) as r:
                sessions = json.load(r)["sessions"]
            return {
                s["sessionId"]: Cost(c["totalNanos"] / 1e9, c.get("coverage") == "complete")
                for s in sessions
                if (c := s.get("estimatedCost")) and c.get("totalNanos") is not None
            }
        except (OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError) as e:
            raise RunnerError(f"ao usage: {type(e).__name__}: {e}") from e

    def start_subagent(
        self, project: Project, name: str, brief: str, model: str, worktree: bool = False
    ) -> None:
        # Without --session, ao takes the parent from AO_SESSION_ID and wakes it with the result.
        agent = f"--agent={project.harness or self.cfg.harness}"
        args = (f"--name={name[:100]}", agent, *model_args(model))
        if worktree:
            args += ("--worktree",)
        self._ao("subagent", "start", *args, "--", brief)

    def interrupt(self, runner_id: str) -> bool:
        if runner_id not in self.harnesses:
            self.status()
        ends = self.harnesses.get(runner_id) in OUTLIVE
        # The interrupt makes these read as stopped, although their commands still run.
        helpers = self.subagents() if ends else []
        helpers = [a.id for a in helpers if a.parent == runner_id and a.state not in FINISHED]
        try:
            self._ao("session", "interrupt", runner_id)
        except RunnerError as e:
            if e.code == "CHAT_CONTROLLER_NOT_READY":
                return False
            if e.code != "CHAT_NO_ACTIVE_TURN":
                raise
        for rid in [runner_id, *helpers] if ends else []:
            try:
                self.stop(rid)
            except SessionLost:
                if rid == runner_id:
                    raise
        return True

    def stop(self, runner_id: str) -> None:
        self._ao("session", "exit-agent", runner_id)

    def resume(self, runner_id: str) -> None:
        self._ao("session", "resume-agent", runner_id, timeout=120)

    def url(self, project: Project, runner_id: str) -> str | None:
        if not project.runner_project:
            return None
        return f"ao://sessions/{quote(project.runner_project, safe='')}/{quote(runner_id, safe='')}"

    def discard(self, runner_id: str) -> None:
        try:
            self._ao("session", "kill", runner_id)
        except SessionLost:
            pass

    def tail(self, runner_id: str) -> Tail:
        out = self._ao("session", "get", runner_id, "--transcript=8", "--cap=400")
        turn = (out["transcript"].get("turns") or [{}])[-1]
        usage = turn.get("state") == "failed" and turn.get("usageLimit") or {}
        return tail_of(
            [
                (
                    None if e.get("role") == "user" else e.get("text") or e.get("summary") or "",
                    e.get("activityKind") == "error",
                )
                for e in out["transcript"]["entries"]
                if e.get("activityKind") != "ao_action"  # a note by `ao`, such as that it ended
            ],
            limited=bool(usage),
            resets=usage.get("resetsAt") or "",
        )

    def online(self, runner_id: str) -> bool:
        # An open chat keeps its agent when the project moves to another one.
        return reaches(self.harnesses.get(runner_id))

    def models(self, agent: str) -> list[Model]:
        out = self._ao("call", "agent.models", f"--input={json.dumps({'agent': agent})}")
        models = [
            Model(
                id=m["id"],
                label=(m.get("label") or "").replace("\u200b", "").strip() or m["id"],
                efforts=m.get("efforts") or [],
            )
            for m in out.get("models") or []
        ]
        # Claude Code also lists "Opus 5.6", a shortcut for whichever Opus is its default.
        labels = {m.label for m in models}
        return [m for m in models if f"Claude {m.label}" not in labels]

    def register(self, project: Project) -> str:
        """Add the project to ao if needed and apply our settings. Returns ao's project ID."""
        ids = [p["id"] for p in self._ao("project", "ls")["projects"]]
        known = {self._ao("project", "get", i)["project"]["path"]: i for i in ids}
        pid = known.get(str(project.path))
        if pid is None:
            args = ("project", "add", f"--path={project.path}", f"--default-branch={project.base}")
            pid = self._ao(*args)["project"]["id"]
        config = self._ao("project", "get", pid)["project"].get("config") or {}
        # Both default to on, and would wake chats that were closed on purpose.
        config |= {"autoInjectCI": False, "autoInjectReview": False}
        config |= {"defaultBranch": project.base}
        config["postCreate"] = ["cabana worktree-setup", *project.setup]
        config["env"] = {**(config.get("env") or {}), **NO_PUSH}
        # The desktop app starts this chat by itself and replaces it if it is removed.
        config["orchestratorRules"] = (
            "Do no work, and never start sessions, tasks or subagents, whatever you are asked. "
            "Reply in one line: this chat is not used, "
            f"create a task in cabana at http://127.0.0.1:{self.cfg.port} instead."
        )
        for role in ("worker", "orchestrator"):
            config[role] = {**config.get(role, {}), "agent": project.harness}
        self._ao("project", "set-config", pid, f"--config-json={json.dumps(config)}")
        return pid
