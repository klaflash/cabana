"""Runs the agents, each as a program of its provider that speaks ACP. Talks to host.py."""

import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from cabana import repos
from cabana.config import FAST_MODE, CabanaError, Config, Project, locked
from cabana.runner import adapters, chats, claude, codex, cursor, host
from cabana.runner.base import (
    Cost,
    Model,
    Offline,
    RunnerError,
    SessionLost,
    SessionStatus,
    Subagent,
    Tail,
    tail_of,
)
from cabana.runner.network import reaches
from cabana.worktree import block_push, git

ANSWER_SECONDS = 30
OPEN_SECONDS = 5 * 60  # starting or loading a chat
BOOT_SECONDS = 15
SETUP_SECONDS = 15 * 60
ADAPTED = {"claude-code": claude, "codex": codex}
MODELS_SECONDS = 60 * 60  # asking an adapter for the models takes a few seconds
ONCE_TOOLS = 3  # calls of a question that needs none, before it is stopped
TAIL = 400  # characters of each of the last messages


class Closing(Exception):
    """The host is ending, so ask the next one."""


class AcpRunner:
    def __init__(self, cfg: Config):
        self.cfg, self.home = cfg, cfg.home
        self._models: dict[str, tuple[float, list[Model]]] = {}  # by agent, and when it said so

    # the host
    def _ask(self, do: str, args: dict, timeout: float):
        """Raises ConnectionRefusedError or FileNotFoundError if no host runs."""
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(timeout)
            s.connect(str(host.socket_path(self.home)))
            try:
                with s.makefile("rw") as f:
                    f.write(json.dumps({"do": do, "args": args}) + "\n")
                    f.flush()
                    line = f.readline()
            except TimeoutError as e:
                raise RunnerError(f"cabana's host did not answer in {timeout:.0f}s.") from e
            except OSError as e:
                raise RunnerError(f"cabana's host: {e}") from e
        if not line:
            raise RunnerError("cabana's host ended during a request.")
        reply = json.loads(line)
        if reply.get("closing"):
            raise Closing
        if "error" in reply:
            raise (SessionLost if reply["lost"] else RunnerError)(reply["error"])
        return reply["said"]

    def _call(self, do: str, timeout: float = ANSWER_SECONDS, **args):
        """Ask the host, and start one if none runs."""
        end = time.monotonic() + BOOT_SECONDS
        while True:
            try:
                return self._ask(do, args, timeout)
            except (ConnectionRefusedError, FileNotFoundError, Closing):
                if time.monotonic() > end:
                    log = self.home / "host.log"
                    raise RunnerError(f"cabana's host does not start. See {log}.") from None
                self._boot()
            except OSError as e:
                raise RunnerError(f"cabana's host: {e}") from e

    def _running(self) -> bool:
        try:
            self._ask("version", {}, ANSWER_SECONDS)
        except (ConnectionRefusedError, FileNotFoundError, Closing):
            return False
        except OSError as e:
            raise RunnerError(f"cabana's host: {e}") from e
        return True

    def _boot(self) -> None:
        """In a session of its own, so it outlives `cabana serve`, like an update does."""
        with locked(self.home, "host-start"):
            if self._running():
                return
            with (self.home / "host.log").open("a") as log:
                p = subprocess.Popen(
                    [sys.executable, "-c", "from cabana.runner.host import main; main()"]
                    + [str(self.home)],
                    cwd=self.home,
                    env=host.clean_env(),
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                    start_new_session=True,
                )
            end = time.monotonic() + BOOT_SECONDS
            # It ends at once if the one before still holds the lock.
            while time.monotonic() < end and p.poll() is None and not self._running():
                time.sleep(0.1)
        if p.poll() is not None:
            time.sleep(0.2)

    # chats
    def start(
        self, project: Project, name: str, prompt: str, model: str, branch: str, fast: bool = False
    ) -> str:
        folder = self._folder(project, branch)
        new = not repos.has_branch(project, branch)
        repos.create(project, branch, folder)
        try:
            block_push(folder)
            self._setup(project, folder)
            about = {"name": name, "project": project.name, "model": model}
            if fast and project.harness in FAST_MODE:
                about["fast"] = True
            return self._open(prompt, folder, project.harness, **about)
        except BaseException:
            if new:
                repos.undo(project, branch, folder)
            else:  # the branch holds work from before
                git(project.path, "worktree", "remove", "--force", str(folder))
            raise

    def _folder(self, project: Project, branch: str) -> Path:
        name = re.sub(r"[^A-Za-z0-9_-]+", "-", branch.removeprefix("cabana/"))
        path = self.home / "worktrees" / project.name / name
        return path if not path.exists() else path.with_name(f"{name}-{secrets.token_hex(2)}")

    def _setup(self, project: Project, folder: Path) -> None:
        for command in project.setup:
            try:
                p = subprocess.run(
                    command,
                    shell=True,  # written by the user in config.toml
                    cwd=folder,
                    env=host.clean_env(),
                    check=False,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    text=True,
                    errors="replace",
                    timeout=SETUP_SECONDS,
                )
            except subprocess.TimeoutExpired as e:
                minutes = SETUP_SECONDS // 60
                raise RunnerError(f"`{command}` did not finish in {minutes} minutes.") from e
            if p.returncode:
                raise RunnerError(f"`{command}` failed: {p.stdout.strip()[-300:]}")

    def _open(self, text: str, cwd: Path, agent: str, **about) -> str:
        if agent not in host.AGENTS:
            raise RunnerError(f"cabana does not know the agent {agent}.")
        if kind := ADAPTED.get(agent):
            adapters.install(self.home, kind.ADAPTER)
        if agent != "cursor":  # a host from before an update, which still works, knows no other
            about["agent"] = agent
        return self._call("start", OPEN_SECONDS, cwd=str(cwd), prompt=text, **about)

    def send(self, runner_id: str, text: str) -> None:
        self._call("send", id=runner_id, text=text)

    def status(self) -> dict[str, SessionStatus]:
        """Never starts a host: without one, no chat is loaded."""
        known = chats.read(self.home)
        if not known:
            return {}
        try:
            if self._ask("version", {}, ANSWER_SECONDS) != host.version():
                self._ask("retire", {}, ANSWER_SECONDS)  # an update came. It ends once all are idle
            said = self._ask("status", {}, ANSWER_SECONDS)
            return {id_: SessionStatus(s) for id_, s in said.items()}
        except (ConnectionRefusedError, FileNotFoundError, Closing):
            gone, stopped = SessionStatus.GONE, SessionStatus.STOPPED
            return {i: gone if m["state"] == "gone" else stopped for i, m in known.items()}
        except OSError as e:
            raise RunnerError(f"cabana's host: {e}") from e

    def status_of(self, runner_id: str) -> SessionStatus:
        return self.status().get(runner_id, SessionStatus.GONE)

    def doing(self) -> dict[str, dict]:
        try:
            return self._ask("doing", {}, ANSWER_SECONDS)
        except (ConnectionRefusedError, FileNotFoundError, Closing):
            return {}
        except OSError as e:
            raise RunnerError(f"cabana's host: {e}") from e

    def subagents(self, parent: str | None = None) -> list[Subagent]:
        return [
            Subagent(
                id=id_,
                parent=m["parent"],
                name=m["name"],
                model=m["model"],
                state="working" if m["state"] == "starting" else m["state"],
                started_at=m["created_at"],
                active_at=m.get("finished_at", ""),
                branch=m.get("tree") or "",
            )
            for id_, m in chats.read(self.home).items()
            if m.get("parent") and parent in (None, m["parent"])
        ]

    def costs(self) -> dict[str, Cost]:
        """Cursor leaves it out of ACP."""
        known = chats.read(self.home).items()
        return {id_: Cost(m["cost"], m.get("cost_known", True)) for id_, m in known if "cost" in m}

    def start_subagent(
        self, project: Project, name: str, brief: str, model: str, worktree: bool = False
    ) -> None:
        parent = os.environ.get("CABANA_CHAT_ID", "")
        lead = chats.read(self.home).get(parent)
        if not lead:
            raise RunnerError("Only a chat that cabana runs can start this sub-agent.")
        about = {"name": name, "project": project.name, "model": model, "parent": parent}
        own = Path(lead["cwd"])
        if not worktree:
            self._open(brief, own, project.harness, **about)
            return
        # From the lead's last commit, so it has the parts that are done.
        branch = git(own, "branch", "--show-current").strip() or "cabana/part"
        branch = f"{branch}-part-{secrets.token_hex(2)}"
        folder = self._folder(project, branch)
        folder.parent.mkdir(parents=True, exist_ok=True)
        add = ("worktree", "add", "--no-track", "-b", branch, str(folder), "HEAD")
        git(own, *add, timeout=repos.ADD_SECONDS)
        try:
            block_push(folder)
            self._setup(project, folder)
            self._open(brief, folder, project.harness, tree=branch, **about)
        except BaseException:
            repos.undo(project, branch, folder)
            raise

    def ask_once(
        self,
        project: Project,
        name: str,
        prompt: str,
        model: str,
        seconds: float,
        wanted: Callable[[], bool],
    ) -> str | None:
        if not reaches(project.harness):
            raise Offline(f"{project.harness} cannot reach its provider.")
        folder = self._once() / secrets.token_hex(4)
        folder.mkdir(parents=True)
        id_ = None
        try:
            about = {"name": name, "project": project.name, "model": model}
            id_ = self._open(prompt, folder, project.harness, **about)
            end = time.monotonic() + seconds
            while (meta := chats.read_one(self.home, id_))["state"] == "working":
                if not wanted():
                    return None
                if meta.get("tools", 0) > ONCE_TOOLS:
                    raise RunnerError(f"{name}: it used tools instead of answering.")
                if time.monotonic() > end:
                    raise RunnerError(f"{name}: no answer in {seconds:.0f}s.")
                time.sleep(0.5)
            said = [x for x in chats.lines(self.home, id_) if x.get("role")]
            if not said or said[-1]["role"] != "agent":
                why = said[-1]["text"] if said and said[-1]["role"] == "error" else "no answer"
                raise RunnerError(f"{name}: {why}")
            return said[-1]["text"]
        finally:
            if id_:
                self._end_once(id_)
            shutil.rmtree(folder, ignore_errors=True)

    def _once(self) -> Path:
        return self.home / "once"

    def _end_once(self, id_: str) -> None:
        try:
            self.discard(id_)
        except RunnerError as e:
            print(f"{id_} was not ended: {e}", file=sys.stderr, flush=True)
        chats.prune(self.home, {id_})

    def clear_once(self) -> None:
        for id_, meta in chats.read(self.home).items():
            if Path(meta["cwd"]).parent == self._once() and meta["state"] != "gone":
                self._end_once(id_)
        shutil.rmtree(self._once(), ignore_errors=True)

    def interrupt(self, runner_id: str) -> bool:
        return self._call("interrupt", id=runner_id)

    def stop(self, runner_id: str) -> None:
        self._call("stop", id=runner_id)

    def resume(self, runner_id: str) -> None:
        self._call("resume", OPEN_SECONDS, id=runner_id)

    def discard(self, runner_id: str) -> None:
        known = chats.read(self.home)
        try:
            self._call("discard", id=runner_id)
        except SessionLost:
            pass
        lead = known.get(runner_id)
        for meta in known.values():
            if lead and meta.get("parent") == runner_id and meta.get("tree"):
                self._clear_part(Path(lead["cwd"]), Path(meta["cwd"]), meta["tree"])

    def _clear_part(self, own: Path, folder: Path, branch: str) -> None:
        """Remove a sub-agent's worktree and branch, unless they hold work that the lead lacks."""
        try:
            if folder.exists():
                git(own, "worktree", "remove", str(folder))  # refuses if anything is uncommitted
            missing = git(own, "cherry", "HEAD", branch)
            if not any(line.startswith("+") for line in missing.splitlines()):
                git(own, "branch", "-D", branch)
        except (CabanaError, OSError) as e:
            print(f"{branch} was kept: {e}", file=sys.stderr, flush=True)

    def tail(self, runner_id: str) -> Tail:
        said = [x for x in chats.lines(self.home, runner_id) if x.get("role")]
        return tail_of(
            [
                (None if x["role"] == "user" else x["text"][-TAIL:], x["role"] == "error")
                for x in said
            ],
            limited=bool(said and said[-1].get("limit")),
            resets=said[-1].get("resets", "") if said else "",
        )

    def online(self, runner_id: str) -> bool:
        return reaches(chats.agent_of(chats.read(self.home).get(runner_id, {})))

    def models(self, agent: str) -> list[Model]:
        if kind := ADAPTED.get(agent):
            at, known = self._models.get(agent, (0, None))
            if known is None or time.monotonic() - at > MODELS_SECONDS:
                known = kind.models(self.home)
                self._models[agent] = time.monotonic(), known
            return known
        if agent != "cursor":
            raise RunnerError(f"cabana does not know the agent {agent}.")
        return cursor.models()
