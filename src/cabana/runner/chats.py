"""The chats that cabana runs itself, as files for an agent to read. The page never shows them.

~/.cabana/chats/ID/ holds `chat.json`, `messages.jsonl` with a line per message and tool call,
`tools/` with the full input and output of each call, and `cursor/`, the own folder of Cursor's agent.
"""

import json
import os
import shutil
import threading
from datetime import UTC, datetime
from pathlib import Path

PREFIX = "acp-"  # of a chat's ID
LINE = 200  # characters of what a tool call was for


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def agent_of(meta: dict) -> str:
    """Chats from before there was a choice are Cursor's."""
    return meta.get("agent", "cursor")


def folder(home: Path) -> Path:
    return home / "chats"


class Chat:
    """One chat's files. `meta` is what `chat.json` holds."""

    def __init__(self, path: Path, meta: dict):
        self.path, self.meta = path, meta
        self.id = path.name
        self._lock = threading.Lock()

    @classmethod
    def create(cls, home: Path, id_: str, **meta) -> "Chat":
        # Tool output can contain secrets, so only the user may look inside.
        folder(home).mkdir(mode=0o700, exist_ok=True)
        path = folder(home) / id_
        path.mkdir(mode=0o700)
        (path / "tools").mkdir()
        (path / agent_of(meta)).mkdir()
        chat = cls(path, {"state": "starting", "created_at": now(), "queue": [], **meta})
        chat.save()
        return chat

    def save(self, **changes) -> None:
        with self._lock:
            self.meta |= changes
            new = self.path / "chat.json.new"
            new.write_text(json.dumps(self.meta, indent=1))
            os.replace(new, self.path / "chat.json")

    def add(self, **line) -> None:
        with self._lock, (self.path / "messages.jsonl").open("a") as f:
            f.write(json.dumps({"at": now(), **line}, ensure_ascii=False) + "\n")

    def next_tool(self) -> int:
        """Cursor's IDs contain line breaks, so calls are numbered."""
        self.meta["tools"] = self.meta.get("tools", 0) + 1
        self.save()
        return self.meta["tools"]

    def write_tool(self, number: int, call: dict) -> None:
        try:
            path = self.path / "tools" / f"{number:04}.json"
            path.write_text(json.dumps(call, indent=1, ensure_ascii=False))
        except FileNotFoundError:
            pass  # `prune` took the folder


def read(home: Path) -> dict[str, dict]:
    """What `chat.json` says, for every chat, oldest first."""
    out = {}
    for path in folder(home).glob(f"{PREFIX}*/chat.json"):
        try:
            out[path.parent.name] = json.loads(path.read_text())
        except (OSError, ValueError):
            continue  # it is being made or deleted
    return dict(sorted(out.items(), key=lambda x: x[1].get("created_at", "")))


def read_one(home: Path, id_: str) -> dict:
    return json.loads((folder(home) / id_ / "chat.json").read_text())


def lines(home: Path, id_: str) -> list[dict]:
    try:
        text = (folder(home) / id_ / "messages.jsonl").read_text()
    except OSError:
        return []
    out = []
    for line in text.splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue  # cut off by a crash
    return out


def prune(home: Path, leads: set[str]) -> None:
    """Delete the tool details of these chats and their sub-agents, and Cursor's own copy, which
    holds the same. The messages stay. Claude Code deletes its copy by itself."""
    for id_, meta in read(home).items():
        if id_ in leads or meta.get("parent") in leads:
            for name in ("tools", agent_of(meta)):
                shutil.rmtree(folder(home) / id_ / name, ignore_errors=True)
