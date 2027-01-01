"""Agents on Cursor's servers. The only file that calls its Cloud Agents API, a public beta."""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from cabana import keychain
from cabana.config import CabanaError
from cabana.runner.base import Cost, KeyRefused, Model, RunnerError, SessionLost

API = "https://api.cursor.com"
SECONDS = 30
CANCEL_SECONDS = 10  # for a cancelled turn to count as over
ACTIVE = {"CREATING", "RUNNING", "WAITING_FOR_BACKGROUND_WORK"}


class Refused(RunnerError):
    """Cursor understood the request and said no."""

    def __init__(self, code: str, message: str):
        super().__init__(f"Cursor: {message}")
        self.code = code


@dataclass(frozen=True)
class Helper:
    """A sub-agent that the lead can start by its name."""

    name: str
    description: str
    prompt: str
    model: str


@dataclass(frozen=True)
class Run:
    """One turn of an agent."""

    id: str
    status: str
    result: str  # its last message, once the turn has ended

    @property
    def active(self) -> bool:
        return self.status in ACTIVE

    @property
    def finished(self) -> bool:
        return self.status == "FINISHED"


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # it would send the key along to the other address


def _values(variant: dict) -> dict[str, str]:
    return {p["id"]: p["value"] for p in variant["params"]}


def _effort(variant: dict) -> str:
    """GPT models call it `reasoning`, others `effort` or `reasoning_effort`."""
    found = (v for k, v in _values(variant).items() if k == "reasoning" or k.endswith("effort"))
    return next(found, "")


def _efforts(variants: list[dict]) -> list[str]:
    return list(dict.fromkeys(e for v in variants if (e := _effort(v))))


def _standard(efforts: list[str]) -> str:
    """Cursor names no default, and its first one is the lowest."""
    return "medium" if "medium" in efforts else next(iter(efforts), "")


class CursorCloud:
    agent, label = "cursor", "Cursor"  # whose models it runs, and its name for a person
    key_page = "[setup page](#setup)"  # where you replace its key

    def __init__(self, key: Callable[[], str | None] = keychain.read, api: str = API):
        self.read, self.api = key, api
        self.known: str | None = None  # the page asks every second, and the Keychain is slower
        self.catalog: dict[str, list[dict]] = {}  # each model's sets of settings

    def _call(self, method: str, path: str, body: dict | None = None, key: str | None = None):
        key = key or self.key()
        if not key:
            raise KeyRefused("No Cursor API key is saved.")
        headers, data = {"Authorization": f"Bearer {key}"}, None
        if body is not None:  # it refuses JSON that is empty
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode()
        request = Request(self.api + path, data=data, headers=headers, method=method)
        try:
            with build_opener(_NoRedirects).open(request, timeout=SECONDS) as r:
                out = json.loads(r.read() or b"{}")
        except HTTPError as e:
            raise self._refusal(e) from None
        except (OSError, HTTPException, ValueError) as e:
            raise RunnerError(f"Cursor could not be reached ({type(e).__name__}).") from None
        if not isinstance(out, dict):
            raise RunnerError("Cursor sent something other than an answer.")
        return out

    def _refusal(self, e: HTTPError) -> RunnerError:
        try:
            error = json.loads(e.read())["error"]
            code, message = str(error["code"]), str(error["message"])
        except (OSError, HTTPException, ValueError, KeyError, TypeError):
            code, message = "", f"it answered with error {e.code}."
        if e.code == 401:
            return KeyRefused("Cursor does not accept the saved API key.")
        if code == "agent_not_found":
            return SessionLost("The cloud agent is gone.")
        if e.code == 429 or e.code >= 500:
            return RunnerError(f"Cursor: {message}")
        return Refused(code, message)

    # the key
    def key(self) -> str | None:
        if self.known is None:
            self.known = self.read()
        return self.known

    def connected(self) -> bool:
        try:
            return self.key() is not None
        except CabanaError:  # the Keychain is locked
            return False

    def connect(self, key: str) -> None:
        """Save a key that Cursor accepts, in place of the old one."""
        self.check(key.strip())
        keychain.save(key)
        self.known = key.strip()

    def disconnect(self) -> None:
        keychain.remove()
        self.known = None

    def check(self, key: str) -> None:
        """Raises if Cursor does not accept this key."""
        self._call("GET", "/v1/me", key=key)

    def repositories(self) -> list[str]:
        """The addresses on GitHub that Cursor may use. It leaves out GitLab. Its limit for this one is strict."""
        return [r["url"] for r in self._call("GET", "/v1/repositories").get("items", [])]

    # agents
    def create(
        self,
        agent_id: str,
        name: str,
        prompt: str,
        model: str,
        repo: str,
        branch: str,
        helpers: list[Helper],
    ) -> str:
        """Start an agent that works on this branch, which must exist. Returns its first turn. With
        the same `agent_id` again it finds the one it started, so a retry never starts two."""
        body = {
            "agentId": agent_id,
            "name": name[:100],
            "prompt": {"text": prompt},
            "model": self._model(model),
            "repos": [{"url": repo, "startingRef": branch}],
            "workOnCurrentBranch": True,
            "autoCreatePR": False,
        }
        if helpers:
            body["customSubagents"] = [
                {
                    "name": h.name,
                    "description": h.description,
                    "prompt": h.prompt,
                    "model": self._model(h.model),
                }
                for h in helpers
            ]
        try:
            return self._call("POST", "/v1/agents", body)["run"]["id"]
        except Refused as e:
            if e.code != "agent_id_conflict":
                raise
            return self.latest(agent_id)

    def latest(self, agent_id: str) -> str:
        """The agent's newest turn."""
        return self._call("GET", f"/v1/agents/{agent_id}")["latestRunId"]

    def send(self, agent_id: str, text: str, last: str, again: bool = False) -> str:
        """Begin a new turn with this text. Returns it. `last` is the newest turn you know of, and
        `again` says that this text was tried before. It may then have arrived although the answer
        got lost, so a newer turn counts as the one it began."""
        if again and (newest := self.latest(agent_id)) != last:
            return newest
        path, body = f"/v1/agents/{agent_id}/runs", {"prompt": {"text": text}}
        try:
            return self._call("POST", path, body)["run"]["id"]
        except Refused as e:
            if e.code != "agent_archived":
                raise
        self._call("POST", f"/v1/agents/{agent_id}/unarchive")
        return self._call("POST", path, body)["run"]["id"]

    def run(self, agent_id: str, run_id: str) -> Run:
        r = self._call("GET", f"/v1/agents/{agent_id}/runs/{run_id}")
        return Run(r["id"], r["status"], r.get("result") or "")

    def cancel(self, agent_id: str) -> str:
        """End its turn, and give it a moment to be over, because Cursor takes no new turn before
        that. Returns the newest turn."""
        run_id, active = self._cancel(agent_id)
        for _ in range(CANCEL_SECONDS if active else 0):
            time.sleep(1)
            if not self.run(agent_id, run_id).active:
                break
        return run_id

    def _cancel(self, agent_id: str) -> tuple[str, bool]:
        """Returns the newest turn, and whether it was still at work."""
        run = self.run(agent_id, self.latest(agent_id))
        if run.active:
            try:
                self._call("POST", f"/v1/agents/{agent_id}/runs/{run.id}/cancel")
            except Refused as e:
                if e.code != "run_not_cancellable":  # it ended by itself
                    raise
        return run.id, run.active

    def stop(self, agent_id: str) -> None:
        """End its turn and put it away, which frees its place in your plan. `send` wakes it."""
        self._cancel(agent_id)
        self._call("POST", f"/v1/agents/{agent_id}/archive")

    def cost(self, agent_id: str) -> Cost:
        """At list price, also while your plan includes it."""
        cost = self._call("GET", f"/v1/agents/{agent_id}/usage").get("cost") or {}
        return Cost((cost.get("rawCostCents") or 0) / 100, "rawCostCents" in cost)

    def url(self, agent_id: str) -> str:
        return f"https://cursor.com/agents/{agent_id}"

    # models
    def _load(self) -> list[dict]:
        """Never keeps a fast set or one with the largest context, which cost more."""
        items = self._call("GET", "/v1/models").get("items", [])
        self.catalog = {
            m["id"]: [
                v
                for v in m.get("variants", [])
                if not v.get("isMaxMode") and _values(v).get("fast") != "true"
            ]
            for m in items
        }
        return items

    def models(self) -> list[Model]:
        """What `_model` accepts, as the settings offer it."""
        return [
            Model(
                m["id"],
                m.get("displayName") or m["id"],
                efforts := _efforts(self.catalog[m["id"]]),
                _standard(efforts),
            )
            for m in self._load()
        ]

    def _model(self, name: str) -> dict:
        """`grok-4.7@medium` is a model and its effort. Cursor takes only whole sets of settings
        from its list."""
        model, _, effort = name.partition("@")
        if model not in self.catalog:
            self._load()
        if model not in self.catalog:
            raise RunnerError(f"Cursor's cloud has no model {model}.")
        effort = effort or _standard(_efforts(self.catalog[model]))
        for variant in self.catalog[model]:
            if effort == _effort(variant):
                return {"id": model, "params": variant["params"]}
        if effort:
            raise RunnerError(f"{model} has no effort {effort} in Cursor's cloud.")
        return {"id": model}
