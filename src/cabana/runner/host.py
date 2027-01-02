"""Runs the agents, in a process of its own.

`cabana serve` restarts with each update, which would cut off every turn. So the first chat starts
this process, and it goes on without `serve`. It answers one JSON line per connection on a socket
that only the user can open. It never touches the database.
"""

import hashlib
import json
import os
import secrets
import shutil
import socket
import sys
import threading
import time
import traceback
from collections import deque
from contextlib import suppress
from pathlib import Path

from cabana.config import lock
from cabana.runner import chats, claude, codex, cursor, processes
from cabana.runner.base import RunnerError, SessionLost, SessionStatus
from cabana.runner.chats import LINE, PREFIX, Chat, agent_of, now
from cabana.runner.client import Agent
from cabana.worktree import NO_PUSH

LAST_SECONDS = 2  # for those who still wait when the host ends
SAMPLE_SECONDS = 2  # between looks at what the agents started
TOGETHER_SECONDS = 1  # sub-agents that end this close together wake the lead once
CANCEL_SECONDS = 3  # for a turn to end by itself before its process is ended
AGENTS = {"cursor": cursor, "claude-code": claude, "codex": codex}
START_TRIES = 3  # Cursor sometimes refuses a new chat, and accepts it a second later
OURS = {"CABANA_CHAT_ID", "XPC_SERVICE_NAME"}
ENDED = {"completed", "failed"}  # tool calls


def version() -> str:
    """Of the code that a running host keeps in memory."""
    here = Path(__file__).parent
    names = ("host", "adapters", "chats", "claude", "client", "codex", "cursor", "processes")
    return hashlib.sha256(b"".join((here / f"{n}.py").read_bytes() for n in names)).hexdigest()


def socket_path(home: Path) -> Path:
    return home / "host.sock"


def clean_env() -> dict[str, str]:
    """Without what belongs to the chat whose command may have started this."""
    ours = OURS | ({"CURSOR_CONFIG_DIR"} if "CABANA_CHAT_ID" in os.environ else set())
    return {
        k: v for k, v in os.environ.items() if k not in ours and not k.startswith("GIT_CONFIG_")
    }


class Live:
    """One chat. Its agent is loaded or not."""

    def __init__(self, host: "Host", chat: Chat):
        self.host, self.chat, self.id = host, chat, chat.id
        self.agent: Agent | None = None
        self.turn = self.cancelled = False
        self.loaded = False  # since then, it has not said what it cost
        self.held = False  # you pressed Stop, so what waits stays until the next message
        self.text: list[str] = []  # of the message that is arriving
        self.said = ""  # the last whole message
        self.calls: dict[str, dict] = {}  # tool calls under way
        self.past: set[str] = set()  # those of this turn that ended
        self.recent: deque[dict] = deque(maxlen=2)
        self.lock = threading.RLock()  # for a moment, around the state above
        self.loading = threading.Lock()  # around starting or ending the process
        self.over = threading.Event()  # no turn is running
        self.over.set()

    @property
    def meta(self) -> dict:
        return self.chat.meta

    @property
    def parent(self) -> str | None:
        return self.meta.get("parent")

    @property
    def kind(self):
        """The module of its agent."""
        return AGENTS[agent_of(self.meta)]

    # the process
    def open(self) -> None:
        """Start its agent, with a new session or the one it had."""
        with self.loading:
            if self.agent:
                return
            kind, name = self.kind, agent_of(self.meta)
            cwd, own = Path(self.meta["cwd"]), self.chat.path / name
            if self.meta["state"] == "gone" or not own.is_dir() or not cwd.is_dir():
                raise SessionLost(f"{self.id} is gone.")
            env = kind.env(own, {**self.host.env, **NO_PUSH, "CABANA_CHAT_ID": self.id}, self.meta)
            log = self.chat.path / f"{name}.log"
            command = kind.command(self.host.home)
            agent = Agent(kind.LABEL, command, cwd, env, log, self._update, self._exited)
            root = agent.process.pid
            started = processes.table().get(root, (0, ""))[1]
            self.chat.save(family=[[root, started]])  # before anything can fail
            try:
                if session := self.meta.get("session"):
                    kind.load_session(agent, cwd, session, self.meta["model"])
                else:
                    session = kind.new_session(agent, cwd, self.meta["model"])
            except RunnerError as e:
                self._end_processes()
                if self.meta.get("session") and kind.is_lost(e):
                    raise SessionLost(f"{self.id}: {e}") from e
                raise
            with self.lock:
                if agent.process.poll() is not None:
                    raise RunnerError(f"{kind.LABEL}'s process ended.")
                self.agent, self.loaded = agent, True
                self.chat.save(session=session, state="idle")

    def close(self, state: str = "stopped") -> None:
        """End its agent and every command that the agent started."""
        with self.loading:
            with self.lock:
                agent, self.agent = self.agent, None
                self.cancelled = True
                if agent and self.turn:
                    try:
                        agent.notify("session/cancel", {"sessionId": self.meta["session"]})
                    except RunnerError:
                        pass  # it just ended
            if agent:
                self.sample(processes.table())
                self.over.wait(CANCEL_SECONDS)
                if self.kind.OUTLIVE:  # it saves what the chat cost when it ends by itself
                    agent.end(CANCEL_SECONDS)
                self._end_processes()
                self.over.wait(CANCEL_SECONDS)
            with self.lock:
                if not self.parent:
                    self.chat.save(state=state)
                elif self.meta["state"] in ("starting", "working"):
                    self.chat.save(state=state, finished_at=now())

    def _end_processes(self) -> None:
        family = [tuple(x) for x in self.meta.get("family", [])]
        if family:
            processes.end([*family, *processes.marked(self.id)])
            self.chat.save(family=[])

    def sample(self, table: dict) -> None:
        """Remember what it started. After a crash, nothing else says which commands were its own."""
        old = self.meta.get("family", [])
        new = [list(x) for x in processes.family((tuple(x) for x in old), table)]
        if new != old and self.agent:
            self.chat.save(family=new)

    def _exited(self, agent: Agent) -> None:
        """The process ended without being asked."""
        with self.lock:
            if self.agent is not agent:
                return
            self.agent = None
            if not self.parent:
                self.chat.save(state="stopped")
        self._end_processes()

    # turns
    def send(self, text: str) -> None:
        with self.lock:
            if not self.agent:
                raise RunnerError(f"{self.id} is closed. Resume it first.")
            self.held = False
            self._queue("message", text)
            self._begin()

    def _queue(self, kind: str, text: str) -> None:
        self.chat.save(queue=[*self.meta["queue"], {"kind": kind, "text": text}])

    def result(self, text: str) -> None:
        """A sub-agent ended. Wait a moment, in case another one does too."""
        with self.lock:
            self._queue("result", text)
        timer = threading.Timer(TOGETHER_SECONDS, self._begin)
        timer.daemon = True
        timer.start()

    def _begin(self) -> None:
        with self.lock:
            waiting = self.meta["queue"]
            if not self.agent or self.turn or self.held or not waiting:
                return
            self.turn, self.cancelled = True, False
            self.over.clear()
            self.said = ""
            self.chat.save(queue=[], state="working")
            text = "\n\n".join(q["text"] for q in waiting)
            threading.Thread(target=self._turn, args=(self.agent, text), daemon=True).start()

    def _turn(self, agent: Agent, text: str) -> None:
        self.chat.add(role="user", text=text)
        error, reason, limit = "", "", None
        try:
            prompt = [{"type": "text", "text": text}]
            params = {"sessionId": self.meta["session"], "prompt": prompt}
            reply = agent.request("session/prompt", params, timeout=None)
            reason = reply.get("stopReason", "")
            if cost := self.kind.spent(reply, self.meta):
                known = cost[1] and self.meta.get("cost_known", True)
                self.chat.save(cost=self.meta.get("cost", 0) + cost[0], cost_known=known)
        except RunnerError as e:
            error, limit = str(e), self.kind.limit(e)
            if limit is not None:
                error = e.said  # how the page knows a limit of the whole plan
        with self.lock:
            self._flush()
            for call in list(self.calls.values()):
                self._call_ended(call, "cut off")
            self.calls.clear()
            self.past.clear()
            cancelled = self.cancelled or reason == "cancelled"
            if error and not cancelled:
                more = {} if limit is None else {"limit": True, "resets": limit}
                self.chat.add(role="error", text=error, **more)
            self.turn = False
            if not self.parent:
                self.chat.save(state="idle" if self.agent else "stopped")
            elif self.meta["state"] == "working":
                state = "stopped" if cancelled else "failed" if error else "done"
                self.chat.save(state=state, finished_at=now())
                self.host.ended(self, state, error or self.said)
            self.over.set()
        self._begin()

    def interrupt(self) -> bool:
        with self.lock:
            if not self.agent:
                return False
            self.held = True
            # The user is told that stopped sub-agents will not report.
            self.chat.save(queue=[q for q in self.meta["queue"] if q["kind"] == "message"])
            if self.turn:
                self.cancelled = True
                self.agent.notify("session/cancel", {"sessionId": self.meta["session"]})
        for helper in self.host.helpers(self.id):
            helper.close()
        if self.kind.OUTLIVE:  # so end its process too. The next message loads the chat again
            self.close()
        return True

    # what the agent does
    def _update(self, update: dict) -> None:
        with self.lock:
            if not self.turn:
                return  # the history that it repeats when a chat is loaded
            kind = update.get("sessionUpdate")
            if kind == "agent_message_chunk":
                self.text.append(update["content"].get("text") or "")
            elif kind in ("tool_call", "tool_call_update"):
                self._flush()
                self._call(self.kind.tidy(update))
            elif kind == "usage_update" and (cost := update.get("cost")):
                self._spent(cost["amount"])

    def _spent(self, total: float) -> None:
        """The agent's total is of the whole chat, but starts over if its process was killed."""
        before, last = self.meta.get("cost_before", 0), self.meta.get("cost_last", 0)
        if self.loaded and total <= last:
            before += last
        self.loaded = False
        self.chat.save(cost=before + total, cost_before=before, cost_last=total)

    def _flush(self) -> None:
        text = "".join(self.text).strip()
        self.text = []
        if text:
            self.said = text
            self.chat.add(role="agent", text=text)
            self.recent.append({"text": text})

    def _call(self, update: dict) -> None:
        id_ = update["toolCallId"]
        if id_ in self.past:
            return  # Claude Code says more about a call that was refused
        if id_ not in self.calls:
            if update["sessionUpdate"] == "tool_call_update" and update.get("status") in ENDED:
                return  # of a turn that is over
            self.calls[id_] = {"number": self.chat.next_tool(), "at": now()}
        call = self.calls[id_]
        names = {"rawInput": "input", "rawOutput": "output"}
        for key in ("title", "kind", "status", "rawInput", "rawOutput", "content", "locations"):
            if update.get(key):
                call[names.get(key, key)] = update[key]
        if "more" in update:  # it arrives in pieces
            call["output"] = call.get("output", "") + update["more"]
        if "exit" in update:
            call["exit"] = update["exit"]
        if call.get("status") in ENDED:
            self.past.add(id_)
            self._call_ended(self.calls.pop(id_), call["status"])
        elif call.get("input"):
            self.chat.write_tool(call["number"], call)

    def _call_ended(self, call: dict, status: str) -> None:
        call |= {"status": status, "ended_at": now()}
        self.chat.write_tool(call["number"], call)
        output = call.get("output")
        code = output.get("exitCode") if isinstance(output, dict) else call.get("exit")
        does = {"tool": f"{call['number']:04}", "kind": call.get("kind", ""), "for": aim(call)}
        self.chat.add(**does, result=status if code is None else f"exit {code}")
        self.recent.append(
            {"kind": does["kind"], "for": aim(call, full=True), "says": described(call)}
        )

    # what others see
    def works(self) -> bool:
        """A lead also works while a sub-agent does, or while a result waits. Otherwise the
        supervisor would remind it to go on."""
        waits = self.agent and self.meta["queue"] and not self.held
        return bool(self.turn or waits or self.host.helpers(self.id))

    def status(self) -> SessionStatus:
        state = self.meta["state"]
        if state == "starting":
            return SessionStatus.STARTING
        if state == "gone":
            return SessionStatus.GONE
        if not self.agent:
            return SessionStatus.STOPPED
        return SessionStatus.WORKING if self.works() else SessionStatus.IDLE

    def doing(self) -> dict | None:
        """The newest command or tool call under way, and the last two things before it."""
        with self.lock:
            if not self.turn:
                return None
            call = list(self.calls.values())[-1] if self.calls else {}
            # Cursor names a call "Terminal" until it sends the command.
            unnamed = call.get("kind") == "execute" and not call.get("input")
            return {
                "kind": call.get("kind", ""),
                "for": "" if unnamed else aim(call, full=True),
                "says": described(call),
                "since": call.get("at"),
                "recent": list(self.recent),
            }


def aim(call: dict, full: bool = False) -> str:
    """What a tool call is for: its command or file, else its title."""
    given = call.get("input")
    given = given if isinstance(given, dict) else {}
    text = given.get("command") or given.get("path") or call.get("title") or ""
    return str(text) if full else " ".join(str(text).split())[:LINE]


def described(call: dict) -> str:
    """What the agent itself says that a command is for. Only Claude Code does."""
    given = call.get("input")
    text = given.get("description") if isinstance(given, dict) else None
    return " ".join(text.split())[:LINE] if isinstance(text, str) else ""


class Host:
    def __init__(self, home: Path):
        self.home, self.env, self.version = home, clean_env(), version()
        self.lock = threading.Lock()
        self.closing = False
        self.over = False  # retired: `serve` answers those who wait and ends
        self.busy = 0  # requests that must not be cut off
        self.lives: dict[str, Live] = {}
        for id_, meta in chats.read(home).items():
            meta.setdefault("queue", [])
            self.lives[id_] = Live(self, Chat(chats.folder(home) / id_, meta))
        for live in list(self.lives.values()):
            self._recover(live)

    def _recover(self, live: Live) -> None:
        """The host before this one ended without ending its agents."""
        live._end_processes()
        state = live.meta["state"]
        if live.parent:
            if state in ("starting", "working"):
                live.chat.save(state="failed", finished_at=now())
                self.ended(live, "failed", "It was cut off.")
        elif state == "starting":
            live.chat.save(state="gone")
        elif state != "gone":
            live.chat.save(state="stopped")

    def helpers(self, id_: str) -> list[Live]:
        """Its sub-agents that still run."""
        return [
            x
            for x in list(self.lives.values())
            if x.parent == id_ and x.meta["state"] in ("starting", "working")
        ]

    def ended(self, helper: Live, state: str, said: str) -> None:
        if state != "stopped" and (lead := self.lives.get(helper.parent)):
            how = "is done. Its last message" if state == "done" else "failed"
            lead.result(f'Your sub-agent "{helper.meta["name"]}" {how}:\n\n{said or "Nothing."}')
        threading.Thread(target=helper.close, daemon=True).start()  # it is not needed any more

    def live(self, id_: str) -> Live:
        if id_ not in self.lives:
            raise SessionLost(f"{id_} is gone.")
        return self.lives[id_]

    # requests
    def do_version(self) -> str:
        return self.version

    def do_start(
        self,
        name: str,
        project: str,
        cwd: str,
        model: str,
        prompt: str,
        agent: str = "cursor",
        fast: bool = False,
        parent: str | None = None,
        tree: str | None = None,
    ) -> str:
        """`tree` is the branch of a worktree made for this chat alone."""
        if parent and not self.live(parent).agent:
            raise RunnerError("The lead's chat is closed.")
        about = {"name": name, "project": project, "cwd": cwd, "model": model, "agent": agent}
        if fast:
            about["fast"] = True
        id_ = PREFIX + secrets.token_hex(4)
        chat = Chat.create(self.home, id_, **about, parent=parent, tree=tree)
        live = self.lives[id_] = Live(self, chat)
        try:
            live.kind.prepare(chat.path / agent)
            for left in reversed(range(START_TRIES)):
                try:
                    live.open()
                    break
                except RunnerError as e:
                    if not left or isinstance(e, live.kind.NoModel):
                        raise
                    time.sleep(1)
            with live.lock:
                if live.cancelled:
                    raise RunnerError("It was stopped before it began.")
                live.send(prompt)
        except BaseException:
            live.close()
            del self.lives[id_]
            shutil.rmtree(chat.path, ignore_errors=True)  # it never got the prompt
            raise
        return id_

    def do_send(self, id: str, text: str) -> None:
        self.live(id).send(text)

    def do_resume(self, id: str) -> None:
        self.live(id).open()

    def do_stop(self, id: str) -> None:
        self.live(id).close()

    def do_interrupt(self, id: str) -> bool:
        return self.live(id).interrupt()

    def do_discard(self, id: str) -> None:
        for helper in self.helpers(id):
            helper.close()
        self.live(id).close("gone")

    def do_status(self) -> dict[str, str]:
        return {x.id: x.status() for x in list(self.lives.values())}

    def do_doing(self) -> dict[str, dict]:
        found = {x.id: x.doing() for x in list(self.lives.values())}
        return {id_: d for id_, d in found.items() if d}

    def do_retire(self) -> bool:
        """End, unless a chat works. The next request starts a host with the new code, and idle
        chats are loaded again when they get a message."""
        with self.lock:
            if self.busy > 1 or any(x.works() for x in list(self.lives.values())):
                return False
            self.closing = True
        for live in list(self.lives.values()):
            if live.agent:
                live.close()
        return True

    # the socket
    def answer(self, connection: socket.socket) -> None:
        retired = False
        with connection, connection.makefile("rw") as f:
            try:
                request = json.loads(f.readline())
                with self.lock:
                    if self.closing:
                        reply = {"closing": True}
                        request = None
                    else:
                        self.busy += 1
                if request:
                    try:
                        said = getattr(self, f"do_{request['do']}")(**request["args"])
                        reply = {"said": said}
                        retired = request["do"] == "retire" and said
                    except RunnerError as e:
                        reply = {"error": str(e), "lost": isinstance(e, SessionLost)}
                    except Exception as e:  # noqa: BLE001 - one bad request must not end the others
                        traceback.print_exc()
                        reply = {"error": f"{type(e).__name__}: {e}", "lost": False}
                    finally:
                        with self.lock:
                            self.busy -= 1
                f.write(json.dumps(reply) + "\n")
                f.flush()
            except (OSError, ValueError):
                pass  # the caller is gone
        if retired:
            self.over = True
            # `serve` waits for a connection. This fails only if another one came first.
            with suppress(OSError), socket.socket(socket.AF_UNIX) as wake:
                wake.connect(str(socket_path(self.home)))

    def watch(self) -> None:
        while True:
            time.sleep(SAMPLE_SECONDS)
            try:
                loaded = [x for x in list(self.lives.values()) if x.agent]
                table = processes.table() if loaded else {}
                for live in loaded:
                    live.sample(table)
            except Exception:  # noqa: BLE001 - it must go on
                traceback.print_exc()

    def serve(self) -> None:
        path = socket_path(self.home)
        path.unlink(missing_ok=True)
        with socket.socket(socket.AF_UNIX) as server:
            old = os.umask(0o177)  # only here, or the agents' files would get it too
            try:
                server.bind(str(path))
            finally:
                os.umask(old)
            server.listen(64)
            threading.Thread(target=self.watch, daemon=True).start()
            answers: list[threading.Thread] = []

            def take() -> None:
                connection, _ = server.accept()
                answers[:] = [x for x in answers if x.is_alive()]
                answers.append(
                    threading.Thread(target=self.answer, args=(connection,), daemon=True)
                )
                answers[-1].start()

            while not self.over:
                take()
            # Whoever is connected by now hears that this host closes, and asks the next one.
            # Without an answer they could not tell whether their request was carried out.
            path.unlink(missing_ok=True)
            server.setblocking(False)
            try:
                while True:
                    take()
            except BlockingIOError:
                pass
            end = time.monotonic() + LAST_SECONDS
            for one in answers:
                one.join(max(0, end - time.monotonic()))
            os._exit(0)


def main() -> None:
    home = Path(sys.argv[1])
    held = lock(home, "host")
    if held is None:
        sys.exit("The host is already running.")
    Host(home).serve()
