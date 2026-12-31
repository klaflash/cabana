"""What is special about Cursor's agent when cabana runs it over ACP."""

import os
import re
from pathlib import Path

from cabana.runner.base import RunnerError
from cabana.runner.client import PROTOCOL, Agent, AgentError

# --trust: Cursor refuses a folder it does not know, and every worktree is new.
COMMAND = ["cursor-agent", "--trust", "acp"]
OPENED = {
    "protocolVersion": PROTOCOL,
    # Without the last one, Cursor offers no effort and ignores the one in a model's name.
    "clientCapabilities": {
        "fs": {"readTextFile": False, "writeTextFile": False},
        "terminal": False,
        "_meta": {"parameterizedModelPicker": True},
    },
    "clientInfo": {"name": "cabana", "version": "1"},
}
EFFORTS = {"none", "minimal", "low", "medium", "high", "xhigh", "max"}
EFFORT_OPTIONS = ("reasoning_effort", "reasoning", "effort")


class NoModel(RunnerError):
    """Trying again does not help."""


def copy_config(folder: Path) -> None:
    """Choosing a model rewrites Cursor's config, so each chat has a copy. Rules, skills, hooks and
    MCP servers still come from ~/.cursor."""
    home = Path(os.environ.get("CURSOR_CONFIG_DIR") or Path.home() / ".cursor")
    try:
        text = (home / "cli-config.json").read_text()
    except FileNotFoundError:
        return  # Cursor makes one
    path = folder / "cli-config.json"
    path.touch(mode=0o600)
    path.write_text(text)


def split(model: str) -> tuple[str, str, bool, bool]:
    """`claude-opus-5-thinking-low-fast` as model, effort, thinking and fast."""
    parts = model.removeprefix("cursor-").replace("extra-high", "xhigh").split("-")
    fast = parts[-1] == "fast"
    if fast:
        parts.pop()
    thinking = "thinking" in parts
    parts = [p for p in parts if p != "thinking"]
    effort = parts.pop() if parts[-1] in EFFORTS else ""
    name = "-".join(parts)
    # The list calls it claude-4.6-sonnet, and ACP claude-sonnet-4-6.
    if old := re.fullmatch(r"claude-(\d)(?:\.(\d))?-([a-z]+)", name):
        name = "-".join(x for x in ("claude", old[3], old[1], old[2]) if x)
    return "default" if name == "auto" else name, effort, thinking, fast


def _options(reply: dict) -> dict[str, dict]:
    return {o["id"]: o for o in reply.get("configOptions") or []}


def pick_model(agent: Agent, session: str, model: str, options: dict[str, dict]) -> None:
    """Set exactly this model, or fail. Cursor would otherwise go on with another one."""

    def choose(option: str, value: str) -> dict[str, dict]:
        params = {"sessionId": session, "configId": option, "value": value}
        now = _options(agent.request("session/set_config_option", params))
        if now.get(option, {}).get("currentValue") != value:
            raise NoModel(f"Cursor did not take {option} {value} for {model}.")
        return now

    def values(option: str) -> list[str]:
        return [x["value"] for x in options.get(option, {}).get("options", [])]

    name, effort, thinking, fast = split(model)
    if name not in values("model"):
        raise NoModel(f"Cursor has no model {model}.")
    options = choose("model", name)
    takes = next((o for o in EFFORT_OPTIONS if o in options), None)
    if effort == "xhigh" and takes and "extra-high" in values(takes):
        effort = "extra-high"
    if takes and not effort:
        effort = "medium"  # names without one, like gpt-5.2, stand for it
    if effort and (not takes or effort not in values(takes)):
        raise NoModel(f"Cursor has no model {model}: {name} has no effort {effort}.")
    if (thinking and "thinking" not in options) or (fast and "fast" not in options):
        raise NoModel(f"Cursor has no model {model}.")
    wanted = {takes: effort} if takes else {}
    # Always, because Cursor's own standard for some models is fast, which costs more.
    wanted |= {"thinking": str(thinking).lower(), "fast": str(fast).lower()}
    if sizes := values("context"):
        wanted["context"] = sizes[0]  # the smallest
    for option, value in wanted.items():
        if option in options and options[option].get("currentValue") != value:
            options = choose(option, value)
    for option, value in wanted.items():  # one choice may have changed another
        if option in options and options[option].get("currentValue") != value:
            raise NoModel(f"Cursor did not keep {option} {value} for {model}.")


def new_session(agent: Agent, cwd: Path, model: str) -> str:
    agent.request("initialize", OPENED)
    reply = agent.request("session/new", {"cwd": str(cwd), "mcpServers": []})
    pick_model(agent, reply["sessionId"], model, _options(reply))
    return reply["sessionId"]


def load_session(agent: Agent, cwd: Path, session: str) -> None:
    """The chat's own config still has its model."""
    agent.request("initialize", OPENED)
    params = {"sessionId": session, "cwd": str(cwd), "mcpServers": []}
    agent.request("session/load", params, timeout=120)


def is_lost(e: RunnerError) -> bool:
    """Cursor does not know the session, as opposed to being offline or logged out."""
    return isinstance(e, AgentError) and e.number == -32602
