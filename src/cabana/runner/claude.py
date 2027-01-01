"""What is special about Claude Code when cabana runs it over ACP, through an adapter on Node."""

import os
import re
import shutil
import subprocess
import tempfile
import tomllib
from pathlib import Path

from cabana import config
from cabana.runner.base import Model, RunnerError
from cabana.runner.client import PROTOCOL, Agent, AgentError

LABEL = "Claude Code"
ADAPTER = "claude-agent-acp"
OUTLIVE = True  # its commands can go on after a cancelled turn
NODE = 22  # the oldest that the adapter runs on
INSTALL_SECONDS = 5 * 60
LOST = {-32002, -32602}
HOUR = 60 * 60 * 1000
SETTINGS = {
    # When such a command ends, Claude starts a turn that nobody asked for, and its text is lost.
    "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",
    # So long commands, such as all tests, run in the foreground. Its own limits are 2 and 10 minutes.
    "BASH_DEFAULT_TIMEOUT_MS": str(HOUR // 2),
    "BASH_MAX_TIMEOUT_MS": str(HOUR),
}
OPENED = {
    "protocolVersion": PROTOCOL,
    "clientCapabilities": {
        "fs": {"readTextFile": False, "writeTextFile": False},
        "terminal": False,
    },
    "clientInfo": {"name": "cabana", "version": "1"},
}


def pinned() -> str:
    return tomllib.loads((config.REPO / "versions.toml").read_text())[ADAPTER]


def folder(home: Path) -> Path:
    """One for each version, because chats still run on the last one during an update."""
    return home / "adapters" / f"{ADAPTER}-{pinned()}"


def program(home: Path) -> Path:
    return folder(home) / "node_modules" / ".bin" / ADAPTER


def install(home: Path) -> bool:
    """Get the adapter if this version is not there yet. Returns whether it did."""
    if program(home).exists():
        return False
    with config.locked(home, "adapters"):
        if program(home).exists():
            return False
        _check_node()
        path = folder(home)
        path.parent.mkdir(exist_ok=True)
        # Made elsewhere and moved, so an install that was cut off never counts.
        new = Path(tempfile.mkdtemp(prefix="new-", dir=path.parent))
        try:
            (new / "package.json").write_text('{"private": true}\n')
            what = f"@agentclientprotocol/{ADAPTER}@{pinned()}"
            # The optional part is another Claude Code. It uses the installed one.
            args = ("npm", "install", "--omit=optional", "--no-audit", "--no-fund", what)
            try:
                p = subprocess.run(
                    args,
                    cwd=new,
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=INSTALL_SECONDS,
                    stdin=subprocess.DEVNULL,
                )
            except (OSError, subprocess.TimeoutExpired) as e:
                raise RunnerError(f"{ADAPTER} could not be installed: {e}") from e
            if p.returncode:
                raise RunnerError(f"{ADAPTER} could not be installed: {p.stderr.strip()[-300:]}")
            shutil.rmtree(path, ignore_errors=True)
            new.rename(path)
        finally:
            shutil.rmtree(new, ignore_errors=True)
    return True


def _check_node() -> None:
    try:
        p = subprocess.run(
            ["node", "--version"], check=False, capture_output=True, text=True, timeout=10
        )
        found = re.match(r"v(\d+)", p.stdout)
    except (OSError, subprocess.TimeoutExpired):
        found = None
    if not found or int(found[1]) < NODE or not shutil.which("npm"):
        raise RunnerError(f"{LABEL} needs Node {NODE} or newer. Run `brew install node`.")


def command(home: Path) -> list[str]:
    return [str(program(home))]


def prepare(own: Path) -> None:
    """Its login and settings stay where they are: picking a model does not change them."""


def env(own: Path, given: dict[str, str]) -> dict[str, str]:
    claude = shutil.which("claude", path=given.get("PATH"))
    if not claude:
        raise RunnerError("claude is not on PATH.")
    if "CLAUDECODE" in given:  # the host was started from inside a Claude Code chat
        given = {k: v for k, v in given.items() if not k.startswith(("CLAUDECODE", "CLAUDE_CODE_"))}
    return {**given, **SETTINGS, "CLAUDE_CODE_EXECUTABLE": claude}


def _id(option: dict) -> str:
    """The newest of each kind is only called `opus`. Its name, "Opus 5.6", says which one it is."""
    value = option["value"]
    if value.startswith("claude-"):
        return value
    return "claude-" + re.sub(r"[ .]+", "-", option.get("name", value).strip().lower())


def _options(reply: dict) -> dict[str, dict]:
    return {o["id"]: o for o in reply.get("configOptions") or []}


def _models(options: dict[str, dict]) -> list[dict]:
    """Without `default`, which is another name for one of them."""
    found = options.get("model", {}).get("options", [])
    return [o for o in found if o["value"] != "default"]


def _choose(agent: Agent, session: str, option: str, value: str) -> dict[str, dict]:
    params = {"sessionId": session, "configId": option, "value": value}
    now = _options(agent.request("session/set_config_option", params))
    if now.get(option, {}).get("currentValue") != value:
        raise NoModel(f"{LABEL} did not take {option} {value}.")
    return now


class NoModel(RunnerError):
    """Trying again does not help."""


def pick_model(agent: Agent, session: str, model: str, options: dict[str, dict]) -> None:
    """Set exactly this model and effort, like `claude-opus-5-6@low`, or fail."""
    name, _, effort = model.partition("@")
    value = next((o["value"] for o in _models(options) if name in (o["value"], _id(o))), None)
    if value is None:
        raise NoModel(f"{LABEL} has no model {name}.")
    options = _choose(agent, session, "model", value)
    if effort:
        if effort not in [o["value"] for o in options.get("effort", {}).get("options", [])]:
            raise NoModel(f"{LABEL} has no effort {effort} for {name}.")
        options = _choose(agent, session, "effort", effort)
    options = _choose(agent, session, "mode", "auto")
    kept = {k: options.get(k, {}).get("currentValue") for k in ("model", "effort")}
    if kept["model"] != value or (effort and kept["effort"] != effort):
        raise NoModel(f"{LABEL} did not keep {model}.")


def new_session(agent: Agent, cwd: Path, model: str) -> str:
    agent.request("initialize", OPENED)
    reply = agent.request("session/new", {"cwd": str(cwd), "mcpServers": []})
    pick_model(agent, reply["sessionId"], model, _options(reply))
    return reply["sessionId"]


def load_session(agent: Agent, cwd: Path, session: str, model: str) -> None:
    """The chat keeps its model but not its effort."""
    agent.request("initialize", OPENED)
    params = {"sessionId": session, "cwd": str(cwd), "mcpServers": []}
    reply = agent.request("session/load", params, timeout=120)
    pick_model(agent, session, model, _options(reply))


def is_lost(e: RunnerError) -> bool:
    """Claude Code does not know the session, as opposed to being offline or logged out."""
    return isinstance(e, AgentError) and e.number in LOST


def models(home: Path) -> list[Model]:
    """What your plan offers, each with its efforts. Asks a session that gets no message."""
    install(home)
    with tempfile.TemporaryDirectory() as cwd:
        agent = Agent(
            *(LABEL, command(home), Path(cwd), env(Path(cwd), dict(os.environ))),
            *(Path(cwd) / "log", lambda update: None, lambda agent: None),
        )
        try:
            agent.request("initialize", OPENED)
            reply = agent.request("session/new", {"cwd": cwd, "mcpServers": []})
            out = []
            for o in _models(_options(reply)):
                try:
                    now = _choose(agent, reply["sessionId"], "model", o["value"])
                except (AgentError, NoModel):
                    continue  # it lists some that your plan does not have
                efforts = [x["value"] for x in now.get("effort", {}).get("options", [])]
                label = f"Claude {o.get('name', o['value'])}"
                out.append(Model(_id(o), label, [x for x in efforts if x != "default"]))
            return out
        finally:
            agent.process.kill()
            agent.process.wait()
