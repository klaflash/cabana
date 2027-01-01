"""One agent process that speaks the Agent Client Protocol (ACP) over its input and output.

Our own instead of the `agent-client-protocol` package, which drops fields that Cursor adds.
"""

import itertools
import json
import queue
import subprocess
import threading
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from cabana.runner.base import RunnerError

PROTOCOL = 1
METHOD_NOT_FOUND = -32601


class AgentError(RunnerError):
    """The agent refused a request."""

    def __init__(self, label: str, method: str, error: dict):
        data = error.get("data")
        more = data.get("message") if isinstance(data, dict) else None
        self.said = more or error.get("message", "failed")
        super().__init__(f"{label} {method}: {self.said}")
        self.number, self.data = error.get("code"), data if isinstance(data, dict) else None


class Agent:
    def __init__(
        self,
        label: str,
        command: list[str],
        cwd: Path,
        env: dict[str, str],
        log: Path,
        on_update: Callable[[dict], None],
        on_exit: Callable[["Agent"], None],
    ):
        self.label, self.on_update, self.on_exit = label, on_update, on_exit
        self._ids, self._waiting = itertools.count(1), {}
        self._lock = threading.Lock()
        self._over = False
        with log.open("w") as err:
            try:
                self.process = subprocess.Popen(
                    command,
                    cwd=cwd,
                    env=env,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=err,
                    text=True,
                    start_new_session=True,
                )
            except OSError as e:
                raise RunnerError(f"{command[0]} could not be started: {e}") from e
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()
        threading.Thread(target=self._wait, daemon=True).start()

    def end(self, seconds: float) -> None:
        """Let it end by itself, for this long."""
        self.process.terminate()
        with suppress(subprocess.TimeoutExpired):
            self.process.wait(seconds)

    def _ended(self) -> str:
        return f"{self.label}'s process ended."

    def _send(self, message: dict) -> None:
        try:
            with self._lock:
                self.process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
                self.process.stdin.flush()
        except (OSError, ValueError) as e:
            raise RunnerError(self._ended()) from e

    def notify(self, method: str, params: dict) -> None:
        self._send({"method": method, "params": params})

    def request(self, method: str, params: dict, timeout: float | None = 60) -> dict:
        number, answer = next(self._ids), queue.Queue()
        with self._lock:
            if self._over:
                raise RunnerError(self._ended())
            self._waiting[number] = answer
        try:
            self._send({"id": number, "method": method, "params": params})
            reply = answer.get(timeout=timeout)
        except queue.Empty:
            raise RunnerError(f"{self.label} {method} did not answer in {timeout:.0f}s.") from None
        finally:
            with self._lock:
                self._waiting.pop(number, None)
        if reply is None:
            raise RunnerError(self._ended())
        if "error" in reply:
            raise AgentError(self.label, method, reply["error"])
        return reply.get("result") or {}

    def _read(self) -> None:
        for line in self.process.stdout:
            try:
                message = json.loads(line)
                if "method" in message:
                    self._asked(message)
                elif answer := self._waiting.get(message.get("id")):
                    answer.put(message)
            except (ValueError, KeyError, TypeError, AttributeError, RunnerError) as e:
                print(f"From {self.label}: {type(e).__name__}: {e}: {line[:300]}", flush=True)

    def _wait(self) -> None:
        """Not the end of its output, which a command that it left behind can keep open."""
        self.process.wait()
        self._reader.join(1)  # what it said last
        with self._lock:
            self._over = True
            waiting = list(self._waiting.values())
        for answer in waiting:
            answer.put(None)
        self.on_exit(self)

    def _asked(self, message: dict) -> None:
        method, params = message["method"], message.get("params") or {}
        if method == "session/update":
            self.on_update(params["update"])
        elif method == "session/request_permission":
            # The same as `ao`'s automatic approval. What worktree.py denies never gets here.
            kinds = {o["kind"]: o["optionId"] for o in reversed(params["options"])}
            pick = kinds.get("allow_once") or kinds.get("allow_always")
            outcome = (
                {"outcome": "selected", "optionId": pick} if pick else {"outcome": "cancelled"}
            )
            self._send({"id": message["id"], "result": {"outcome": outcome}})
        elif "id" in message:
            error = {"code": METHOD_NOT_FOUND, "message": f"cabana does not offer {method}"}
            self._send({"id": message["id"], "error": error})
