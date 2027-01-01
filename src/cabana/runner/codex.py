"""What is special about Codex when cabana runs it over ACP, through an adapter on Node."""

import json
import os
import shlex
import shutil
import tempfile
from pathlib import Path

from cabana.runner import adapters
from cabana.runner.base import Model, RunnerError
from cabana.runner.client import PROTOCOL, Agent, AgentError

LABEL = "Codex"
ADAPTER = "codex-acp"
OUTLIVE = True  # its commands can go on after a turn
LOST = -32002
NO_USAGE = -32003
MODE = "agent"  # a sandbox without network, and a second model that reviews what wants out of it
# Dollars for a million tokens: new input, cached input, cache writes and output. From
# https://developers.openai.com/api/docs/pricing on 2027-01-01. Fast costs twice as much.
PRICES = {
    "gpt-6.3-astra": (8, 0.4, 10, 40),
    "gpt-6.2-astra": (8, 0.4, 10, 40),
    "gpt-6.2-sol": (2, 0.1, 2.5, 10),
    "gpt-6.1-terra": (1, 0.05, 1.25, 5),
    "gpt-6.1-sol": (2, 0.1, 2.5, 10),
    "gpt-6-astra": (10, 1, 12.5, 50),
    "gpt-6-sol": (2, 0.2, 2.5, 10),
    "gpt-6-luna": (0.1, 0.01, 0.125, 0.5),
    "gpt-5.6-luna": (0.2, 0.02, 0.25, 1.2),
}
COUNTS = ("inputTokens", "cachedInputTokens", "cacheWriteInputTokens", "outputTokens")
OPENED = {
    "protocolVersion": PROTOCOL,
    "clientCapabilities": {
        "fs": {"readTextFile": False, "writeTextFile": False},
        "terminal": False,
    },
    "clientInfo": {"name": "cabana", "version": "1"},
}


class NoModel(RunnerError):
    """Trying again does not help."""


def command(home: Path) -> list[str]:
    return [str(adapters.program(home, ADAPTER))]


def prepare(own: Path) -> None:
    """Its login and settings stay where they are. What a chat needs goes into CODEX_CONFIG."""


def wanted(model: str, fast: bool) -> dict[str, str]:
    """`gpt-6.3-astra@low` as Codex's own settings. Without an effort, yours counts."""
    name, _, effort = model.partition("@")
    out = {"model": name}
    if effort:
        out["model_reasoning_effort"] = effort
    if fast:
        out["service_tier"] = "fast"
    return out


def env(own: Path, given: dict[str, str], meta: dict) -> dict[str, str]:
    codex = shutil.which("codex", path=given.get("PATH"))
    if not codex:
        raise RunnerError("codex is not on PATH.")
    # The host may have been started from inside a Codex chat.
    given = {k: v for k, v in given.items() if not k.startswith("CODEX_") or k == "CODEX_HOME"}
    if "model" in meta:
        given["CODEX_CONFIG"] = json.dumps(wanted(meta["model"], meta.get("fast", False)))
    return {**given, "CODEX_PATH": codex}


def _options(reply: dict) -> dict[str, dict]:
    return {o["id"]: o for o in reply.get("configOptions") or []}


def _check(agent: Agent, session: str, model: str, reply: dict) -> None:
    """It took the model and effort from CODEX_CONFIG, or fail: it would go on with another one."""
    options = _options(reply)
    name, _, effort = model.partition("@")
    if name not in [o["value"] for o in options.get("model", {}).get("options", [])]:
        raise NoModel(f"{LABEL} has no model {name}.")
    if options["model"].get("currentValue") != name:
        raise NoModel(f"{LABEL} did not take {name}.")
    takes = options.get("reasoning_effort", {})
    if effort and effort not in [o["value"] for o in takes.get("options", [])]:
        raise NoModel(f"{LABEL} has no effort {effort} for {name}.")
    if effort and takes.get("currentValue") != effort:
        raise NoModel(f"{LABEL} did not take effort {effort} for {name}.")
    if options.get("mode", {}).get("currentValue") != MODE:
        params = {"sessionId": session, "configId": "mode", "value": MODE}
        now = _options(agent.request("session/set_config_option", params))
        if now.get("mode", {}).get("currentValue") != MODE:
            raise NoModel(f"{LABEL} did not take mode {MODE}.")


def new_session(agent: Agent, cwd: Path, model: str) -> str:
    agent.request("initialize", OPENED)
    reply = agent.request("session/new", {"cwd": str(cwd), "mcpServers": []})
    _check(agent, reply["sessionId"], model, reply)
    return reply["sessionId"]


def load_session(agent: Agent, cwd: Path, session: str, model: str) -> None:
    agent.request("initialize", OPENED)
    params = {"sessionId": session, "cwd": str(cwd), "mcpServers": []}
    _check(agent, session, model, agent.request("session/load", params, timeout=120))


def is_lost(e: RunnerError) -> bool:
    """Codex does not know the session, as opposed to being offline or logged out."""
    return isinstance(e, AgentError) and e.number == LOST


def tidy(update: dict) -> dict:
    """In the form of the other agents: the command without the shell around it, and the output."""
    out, meta = dict(update), update.get("_meta") or {}
    given = update.get("rawInput")
    if isinstance(given, dict) and isinstance(given.get("command"), str):
        try:
            words = shlex.split(given["command"])
        except ValueError:
            words = []
        if len(words) == 3 and words[1] == "-lc":
            out["rawInput"] = {**given, "command": words[2]}
    if text := (meta.get("terminal_output_delta") or {}).get("data"):
        out["more"] = text
    if (code := (meta.get("terminal_exit") or {}).get("exit_code")) is not None:
        out["exit"] = code
    return out


def spent(reply: dict, meta: dict) -> tuple[float, bool] | None:
    """What a turn cost at the prices of the API, and whether every model has a known price."""
    quota = (reply.get("_meta") or {}).get("quota") or {}
    used = quota.get("model_usage") or []
    if not used:
        return None
    total = 0.0
    for one in used:
        counts = [one.get("token_count", {}).get(k, 0) for k in COUNTS]
        prices = PRICES.get(one.get("model"), (0, 0, 0, 0))
        total += sum(n * price for n, price in zip(counts, prices, strict=True)) / 1e6
    known = all(one.get("model") in PRICES for one in used)
    return total * (2 if meta.get("fast") else 1), known


def limit(e: RunnerError) -> str | None:
    """When the plan has usage again, or "" if it does not say. None: it failed for another reason."""
    if not isinstance(e, AgentError) or e.number != NO_USAGE:
        return None
    return (e.data or {}).get("resetsAt") or ""


def models(home: Path) -> list[Model]:
    """What your plan offers, each with its efforts. Asks a session that gets no message."""
    adapters.install(home, ADAPTER)
    with tempfile.TemporaryDirectory() as cwd:
        agent = Agent(
            *(LABEL, command(home), Path(cwd), env(Path(cwd), dict(os.environ), {})),
            *(Path(cwd) / "log", lambda update: None, lambda agent: None),
        )
        try:
            agent.request("initialize", OPENED)
            reply = agent.request("session/new", {"cwd": cwd, "mcpServers": []})
            out = []
            for o in _options(reply).get("model", {}).get("options", []):
                params = {"sessionId": reply["sessionId"], "configId": "model", "value": o["value"]}
                try:
                    now = _options(agent.request("session/set_config_option", params))
                except AgentError:
                    continue  # listed, but not in your plan
                efforts = [x["value"] for x in now.get("reasoning_effort", {}).get("options", [])]
                out.append(Model(o["value"], f"GPT-{o.get('name', o['value'])}", efforts))
            return out
        finally:
            agent.process.kill()
            agent.process.wait()
