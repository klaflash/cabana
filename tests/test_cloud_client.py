"""The Keychain and Cursor's cloud API. Neither the real Keychain nor the real API is used."""

import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest

from cabana import keychain
from cabana.config import CabanaError
from cabana.runner.base import Model, RunnerError, SessionLost
from cabana.runner.cursor_cloud import CursorCloud, Helper, KeyRefused, Refused

KEY = "key_secret-123456"
REAL_SECURITY = keychain._security


def variant(context, effort, fast, **more):
    names = ("context", "reasoning_effort", "fast")
    params = [{"id": k, "value": v} for k, v in zip(names, (context, effort, fast), strict=True)]
    return {"params": params, **more}


MODELS = {
    "items": [
        {
            "id": "grok-4.7",
            "displayName": "Grok 4.7",
            "variants": [
                variant("500k", "low", "false", isMaxMode=True),
                variant("256k", "low", "true"),
                variant("256k", "low", "false"),
                variant("256k", "medium", "false"),
            ],
        },
        {
            "id": "gpt",
            "variants": [
                {"params": [{"id": "reasoning", "value": v}, {"id": "fast", "value": "false"}]}
                for v in ("low", "high")
            ],
        },
        {"id": "plain"},
    ]
}


class Server:
    """Answers like Cursor did on 2026-12-28. `replies` go first, by method and path."""

    def __init__(self):
        self.asked, self.replies = [], {("GET", "/v1/models"): [(200, MODELS)] * 9}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self):
                size = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(size)) if size else None
                outer.asked.append((self.command, self.path, body, self.headers["Authorization"]))
                code, said = outer.replies[self.command, self.path].pop(0)
                if self.headers["Content-Type"] and not size:
                    code, said = 400, b"Body cannot be empty."
                self.send_response(code)
                if code == 302:
                    self.send_header("Location", said)
                self.end_headers()
                self.wfile.write(said if isinstance(said, bytes) else json.dumps(said).encode())

            do_GET = do_POST = answer

            def log_message(self, *args):
                pass

        self.http = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def on(self, method, path, code, said):
        self.replies.setdefault((method, path), []).append((code, said))

    def calls(self):
        return [(m, p) for m, p, *_ in self.asked]


def no(code, message="No."):
    return {"error": {"code": code, "message": message}}


@pytest.fixture
def server():
    s = Server()
    yield s
    s.http.shutdown()
    s.http.server_close()


@pytest.fixture
def cloud(server):
    return CursorCloud(lambda: KEY, server.url)


def create(cloud):
    helper = Helper("builder", "Builds", "You build.", "grok-4.7@low")
    return cloud.create(
        "bc-1", "T1 Work", "Do it.", "grok-4.7@medium", "https://g/x", "cabana/T1", [helper]
    )


def test_it_starts_an_agent_on_our_branch_without_a_pull_request(server, cloud):
    server.on("POST", "/v1/agents", 201, {"run": {"id": "run-1"}})
    assert create(cloud) == "run-1"
    *_, body, auth = server.asked[-1]
    assert auth == f"Bearer {KEY}"
    assert body["repos"] == [{"url": "https://g/x", "startingRef": "cabana/T1"}]
    assert body["workOnCurrentBranch"] is True and body["autoCreatePR"] is False
    assert body["model"]["params"] == variant("256k", "medium", "false")["params"]
    lows = variant("256k", "low", "false")["params"]
    assert body["customSubagents"][0]["model"]["params"] == lows  # neither fast nor the largest


def test_a_second_try_finds_the_agent_that_the_first_one_started(server, cloud):
    server.on("POST", "/v1/agents", 409, no("agent_id_conflict"))
    server.on("GET", "/v1/agents/bc-1", 200, {"latestRunId": "run-1"})
    assert create(cloud) == "run-1"


def test_an_unknown_model_or_effort_is_named(cloud):
    for name in ("nope", "grok-4.7@huge", "plain@low"):
        with pytest.raises(RunnerError, match=name.partition("@")[0]):
            cloud._model(name)
    assert cloud._model("plain") == {"id": "plain"}


def test_without_an_effort_it_runs_on_the_one_the_menu_shows(cloud):
    mediums = variant("256k", "medium", "false")["params"]
    assert cloud._model("grok-4.7")["params"] == mediums
    assert [cloud._model(m)["params"][0]["value"] for m in ("gpt", "gpt@high")] == ["low", "high"]


def test_the_models_to_pick_from(cloud):
    assert cloud.models() == [
        Model("grok-4.7", "Grok 4.7", ["low", "medium"], "medium"),
        Model("gpt", "gpt", ["low", "high"], "low"),
        Model("plain", "plain", []),
    ]


def test_sending_wakes_an_archived_agent(server, cloud):
    runs = "/v1/agents/bc-1/runs"
    server.on("POST", runs, 409, no("agent_archived"))
    server.on("POST", "/v1/agents/bc-1/unarchive", 200, {"id": "bc-1"})
    server.on("POST", runs, 201, {"run": {"id": "run-2"}})
    assert cloud.send("bc-1", "Go on.", "run-1") == "run-2"


def test_a_text_that_arrived_is_not_sent_twice(server, cloud):
    server.on("GET", "/v1/agents/bc-1", 200, {"latestRunId": "run-2"})
    assert cloud.send("bc-1", "Go on.", "run-1", again=True) == "run-2"
    assert ("POST", "/v1/agents/bc-1/runs") not in server.calls()


def test_a_text_that_did_not_arrive_is_sent_again(server, cloud):
    server.on("GET", "/v1/agents/bc-1", 200, {"latestRunId": "run-1"})
    server.on("POST", "/v1/agents/bc-1/runs", 201, {"run": {"id": "run-2"}})
    assert cloud.send("bc-1", "Go on.", "run-1", again=True) == "run-2"


def test_a_busy_agent_says_so(server, cloud):
    server.on("POST", "/v1/agents/bc-1/runs", 409, no("agent_busy"))
    with pytest.raises(Refused) as e:
        cloud.send("bc-1", "Go on.", "run-1")
    assert e.value.code == "agent_busy"


def test_a_turn_that_ended(server, cloud):
    path = "/v1/agents/bc-1/runs/run-1"
    server.on("GET", path, 200, {"id": "run-1", "status": "RUNNING"})
    server.on("GET", path, 200, {"id": "run-1", "status": "FINISHED", "result": "{}"})
    server.on("GET", path, 200, {"id": "run-1", "status": "EXPIRED"})
    first, second, third = (cloud.run("bc-1", "run-1") for _ in range(3))
    assert first.active and not first.finished and first.result == ""
    assert second.finished and second.result == "{}"
    assert not third.active and not third.finished


@pytest.mark.parametrize("race", [False, True])
def test_stopping_ends_the_turn_and_puts_the_agent_away(server, cloud, race):
    server.on("GET", "/v1/agents/bc-1", 200, {"latestRunId": "run-1"})
    server.on("GET", "/v1/agents/bc-1/runs/run-1", 200, {"id": "run-1", "status": "RUNNING"})
    said = (409, no("run_not_cancellable")) if race else (200, {"id": "run-1"})
    server.on("POST", "/v1/agents/bc-1/runs/run-1/cancel", *said)
    server.on("POST", "/v1/agents/bc-1/archive", 200, {"id": "bc-1"})
    cloud.stop("bc-1")
    assert server.calls()[-1] == ("POST", "/v1/agents/bc-1/archive")


@pytest.mark.parametrize(("running", "waits"), [(0, 1), (3, 4), (99, 10)])
def test_cancelling_waits_for_the_turn_to_be_over(server, cloud, monkeypatch, running, waits):
    slept = []
    monkeypatch.setattr("cabana.runner.cursor_cloud.time", SimpleNamespace(sleep=slept.append))
    run = "/v1/agents/bc-1/runs/run-1"
    server.on("GET", "/v1/agents/bc-1", 200, {"latestRunId": "run-1"})
    for status in ["RUNNING"] * (1 + running) + ["CANCELLED"]:
        server.on("GET", run, 200, {"id": "run-1", "status": status})
    server.on("POST", f"{run}/cancel", 200, {"id": "run-1"})
    assert cloud.cancel("bc-1") == "run-1"
    assert len(slept) == waits and ("POST", "/v1/agents/bc-1/archive") not in server.calls()


def test_cancelling_an_ended_turn_does_nothing(server, cloud):
    server.on("GET", "/v1/agents/bc-1", 200, {"latestRunId": "run-1"})
    server.on("GET", "/v1/agents/bc-1/runs/run-1", 200, {"id": "run-1", "status": "FINISHED"})
    assert cloud.cancel("bc-1") == "run-1"
    assert [m for m, _ in server.calls()] == ["GET", "GET"]


def test_the_cost_is_at_list_price(server, cloud):
    cost = {"rawCostCents": 131.07, "chargedCents": 0}
    server.on("GET", "/v1/agents/bc-1/usage", 200, {"cost": cost})
    server.on("GET", "/v1/agents/bc-1/usage", 200, {})
    assert cloud.cost("bc-1").usd == pytest.approx(1.3107)
    assert not cloud.cost("bc-1").complete


@pytest.mark.parametrize(
    ("code", "said", "kind"),
    [
        (401, no("unauthorized"), KeyRefused),
        (404, no("agent_not_found"), SessionLost),
        (429, no("rate_limited"), RunnerError),
        (502, b"<html>", RunnerError),
        (400, no("validation_error", "Branch 'x' does not exist."), Refused),
        (200, b"not json", RunnerError),
        (200, [], RunnerError),
    ],
)
def test_what_each_problem_means(server, cloud, code, said, kind):
    server.on("GET", "/v1/agents/bc-1", code, said)
    with pytest.raises(RunnerError) as e:
        cloud.latest("bc-1")
    assert type(e.value) is kind and KEY not in str(e.value)


def test_offline(server, cloud):
    server.http.shutdown()
    server.http.server_close()
    with pytest.raises(RunnerError, match="could not be reached") as e:
        cloud.latest("bc-1")
    assert type(e.value) is RunnerError


def test_the_key_never_follows_a_redirect(server, cloud):
    server.on("GET", "/v1/agents/bc-1", 302, f"{server.url}/elsewhere")
    with pytest.raises(RunnerError):
        cloud.latest("bc-1")
    assert server.calls() == [("GET", "/v1/agents/bc-1")]


def test_without_a_key_nothing_is_asked(server):
    with pytest.raises(KeyRefused, match="No Cursor API key"):
        CursorCloud(lambda: None, server.url).repositories()
    assert not server.asked


def test_a_new_key_is_checked_before_it_is_saved(server):
    server.on("GET", "/v1/me", 200, {})
    CursorCloud(lambda: None, server.url).check("key_new-12345678")
    assert server.asked[-1][3] == "Bearer key_new-12345678"


# the Keychain


@pytest.fixture
def security(monkeypatch):
    """Stands in for macOS's `security`."""
    monkeypatch.setattr(keychain, "_security", REAL_SECURITY)
    fake = SimpleNamespace(kept=None, args=[], works=True, code=0)

    def run(args, **kw):
        fake.args.append(args)
        code, out = fake.code, ""
        if args[1] == "-i" and fake.works:
            fake.kept = kw["input"].split()[-1]
        elif args[1] == "find-generic-password" and not code:
            code, out = (44, "") if fake.kept is None else (0, f"{fake.kept}\n")
        elif args[1] == "delete-generic-password" and not code:
            code, fake.kept = (44 if fake.kept is None else 0), None
        return SimpleNamespace(returncode=code, stdout=out, stderr="")

    monkeypatch.setattr(
        keychain, "subprocess", SimpleNamespace(run=run, TimeoutExpired=subprocess.TimeoutExpired)
    )
    return fake


def test_a_key_is_saved_read_replaced_and_removed(security):
    assert keychain.read() is None
    keychain.save(f" {KEY}\n")
    assert keychain.read() == KEY
    keychain.save("another-key-1")
    assert keychain.read() == "another-key-1"
    keychain.remove()
    keychain.remove()
    assert keychain.read() is None
    assert not any(KEY in part for args in security.args for part in args)


@pytest.mark.parametrize(
    "bad", ["", "short", "two words-here", 'a"; delete-keychain', "line\nbreak-123"]
)
def test_what_is_not_a_key_is_refused(security, bad):
    with pytest.raises(CabanaError, match="does not look like"):
        keychain.save(bad)
    assert not security.args


def test_a_keychain_that_does_not_save_or_open_says_so(security):
    security.works = False
    with pytest.raises(CabanaError, match="did not save") as e:
        keychain.save(KEY)
    assert KEY not in str(e.value)
    security.code = 36
    with pytest.raises(CabanaError, match="locked"):
        keychain.read()


def test_connecting_saves_only_a_key_that_works(server, security):
    c = CursorCloud(api=server.url)
    assert not c.connected()
    server.on("GET", "/v1/me", 401, no("unauthorized"))
    with pytest.raises(KeyRefused):
        c.connect("wrong-key-1")
    assert security.kept is None and not c.connected()
    server.on("GET", "/v1/me", 200, {})
    c.connect(f"{KEY}\n")
    assert security.kept == KEY and c.key() == KEY
    c.disconnect()
    assert security.kept is None and not c.connected()


def test_a_locked_keychain_counts_as_not_connected(security):
    security.code = 36
    assert not CursorCloud().connected()
