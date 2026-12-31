import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from cabana.config import CabanaError, Project


class SessionStatus(StrEnum):
    STARTING = "starting"
    WORKING = "working"
    IDLE = "idle"  # turn ended, agent still loaded
    NEEDS_RUNNER = "needs_runner"  # waiting on something only the runner can answer
    STOPPED = "stopped"  # agent exited, resumable
    GONE = "gone"  # cannot be resumed
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Subagent:
    id: str
    parent: str  # the chat that started it
    name: str
    model: str
    state: str  # working, needs_input, done, stopped, failed, or whatever a new runner reports
    started_at: str = ""
    active_at: str = ""  # when it finished, while its chat is still open


@dataclass(frozen=True)
class Cost:
    usd: float
    complete: bool  # False: part of the chat has no known price


@dataclass(frozen=True)
class Model:
    id: str
    label: str
    efforts: list[str]  # empty if it takes none
    standard: str = ""  # the effort without a picked one. Empty: the agent decides


@dataclass(frozen=True)
class Tail:
    """The end of a chat."""

    said: str  # the agent's last messages
    error: str = ""  # why its last turn failed
    limit: bool = False  # the error is that the plan has no usage left


# Cursor sends this as if the agent had said it, and the turn ends without an error.
LIMIT = re.compile(r"upgrade your plan to continue\.?", re.IGNORECASE)


def tail_of(entries: list[tuple[str, bool]]) -> Tail:
    """From the last texts of a chat, and whether each is an error."""
    entries = [(text.strip(), failed) for text, failed in entries if text.strip()]
    said = [text for text, failed in entries if not failed and not LIMIT.fullmatch(text)]
    last, failed = entries[-1] if entries else ("", False)
    limit = bool(LIMIT.fullmatch(last))
    return Tail("\n\n".join(said[-3:]), last if failed or limit else "", limit)


# A subagent in any other state may still be working.
FINISHED = {"done", "stopped", "failed"}
RUNNING = {"working", "needs_input"}  # any other state says nothing about how it went


class RunnerError(CabanaError):
    """The runner failed. The session may be fine, so try again later."""

    code: str | None = None  # the runner's own name for what went wrong


class Partial(dict[str, SessionStatus]):
    """The status of the chats that could be checked. `errors` says why others could not, by
    runner. Their chats are missing here, but not gone."""

    def __init__(self, statuses: dict[str, SessionStatus], errors: dict[str, str]):
        super().__init__(statuses)
        self.errors = errors

    def hides(self, runner_id: str) -> bool:
        return runner_of(runner_id) in self.errors


def runner_of(runner_id: str) -> str:
    """The `runner` setting that a chat was started with."""
    return "acp" if runner_id.startswith("acp-") else "ao"


class SessionLost(RunnerError):
    """This chat cannot be resumed. Continue in a new one."""


class Runner(Protocol):
    # Both start calls run on `project.harness`, so pass one from `Config.project`.
    # `fast` asks an agent in FAST_MODE for its faster, more expensive service.
    def start(
        self, project: Project, name: str, prompt: str, model: str, branch: str, fast: bool = False
    ) -> str: ...
    def send(self, runner_id: str, text: str) -> None: ...
    def status(self) -> dict[str, SessionStatus]: ...
    # The same for one chat. Raises if its runner cannot be reached.
    def status_of(self, runner_id: str) -> SessionStatus: ...
    # HTML in the chat this runs in. False: that chat cannot show any.
    def show(self, title: str, page: str) -> bool: ...
    def subagents(self, parent: str | None = None) -> list[Subagent]: ...  # of one chat, or all
    # What each working chat does right now, by chat. Empty if the runner cannot tell.
    def doing(self) -> dict[str, dict]: ...
    def costs(self) -> dict[str, Cost]: ...  # by chat, only those whose agent reports it

    # Called inside the parent's chat, which the runner wakes with the result.
    def start_subagent(
        self, project: Project, name: str, brief: str, model: str, worktree: bool = False
    ) -> None: ...
    # End its turn and its sub-agents. False: the agent is not loaded.
    def interrupt(self, runner_id: str) -> bool: ...
    def stop(self, runner_id: str) -> None: ...
    def resume(self, runner_id: str) -> None: ...

    # Opens the chat in the runner. None if it cannot be opened.
    def url(self, project: Project, runner_id: str) -> str | None: ...

    # Used only when a lost chat is replaced or reported.
    def discard(self, runner_id: str) -> None: ...
    def tail(self, runner_id: str) -> Tail: ...
    def online(self, runner_id: str) -> bool: ...  # can its agent reach the model provider

    def models(self, agent: str) -> list[Model]: ...

    # Tells the runner about a project and its agent. Returns the runner's project ID, or "" if it
    # keeps none.
    def register(self, project: Project) -> str: ...
