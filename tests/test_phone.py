"""The page on your phone through Tailscale: who gets in, and what is closed there."""

import json
import socket
import ssl
import subprocess
import threading

import pytest
from fastapi.testclient import TestClient

from cabana import phone as phones
from cabana.config import CabanaError
from cabana.phone import Phone
from cabana.web.app import create_app

HOST = "mac.example.ts.net:4317"
AWAY = f"https://{HOST}"
HERE = "http://127.0.0.1:4317"
ME = {"Tailscale-User-Login": "me@example.com"}
FAKE = """#!/bin/bash
cd "$(dirname "$0")"
echo "$*" >>calls
case "$*" in
"status --json") cat status ;;
"serve status --json") cat served ;;
"serve --https=4317 --bg http://127.0.0.1:4317")
  if [ -e consent ]; then
    echo "Serve is not enabled on your tailnet."
    echo "To enable, visit:"
    echo
    echo "         https://login.tailscale.com/f/serve?node=abc"
    exec sleep 30
  fi
  [ ! -e broken ] || { echo "no such port" >&2; exit 1; }
  cp serving served ;;
"serve --https=4317 off") echo '{}' >served ;;
*) exit 9 ;;
esac
"""


def status(login="me@example.com", **more):
    me = {"DNSName": "mac.example.ts.net.", "UserID": 7}
    return {"BackendState": "Running", "Self": me, "User": {"7": {"LoginName": login}}} | more


def serving(to=HERE):
    web = {HOST: {"Handlers": {"/": {"Proxy": to}}}}
    return {"TCP": {"4317": {"HTTPS": True}}, "Web": web}


@pytest.fixture
def tailscale(tmp_path, monkeypatch):
    folder = tmp_path / "tailscale"
    folder.mkdir()
    command = folder / "tailscale"
    command.write_text(FAKE)
    command.chmod(0o755)
    (folder / "status").write_text(json.dumps(status()))
    (folder / "served").write_text("{}")
    (folder / "serving").write_text(json.dumps(serving()))
    monkeypatch.setattr(phones, "program", lambda: str(command))
    monkeypatch.setattr(Phone, "_secure", lambda self, host, seconds: True)
    return folder


@pytest.fixture
def app(sup, tailscale):
    sup.ops.cfg.home.mkdir(exist_ok=True)
    return create_app(sup)


@pytest.fixture
def here(app):
    return TestClient(app, base_url=HERE, headers={"Origin": HERE})


@pytest.fixture
def away(app, here):
    assert here.post("/api/phone/on").json()["on"]
    return TestClient(app, base_url=AWAY, headers={"Origin": AWAY} | ME)


NEW = {"title": "x", "project": ""}


def test_off_until_you_turn_it_on(app, here):
    web = TestClient(app, base_url=AWAY, headers={"Origin": AWAY} | ME)
    assert here.get("/api/phone").json()["on"] is False
    assert web.get("/").status_code == 403


def test_you_get_in(here, away):
    now = here.get("/api/phone").json()
    assert (now["on"], now["address"], now["login"]) == (True, AWAY, "me@example.com")
    assert away.get("/").status_code == 200
    assert away.post("/api/tasks", json=NEW).status_code == 200
    assert away.get("/api/version").status_code == 200
    assert away.post("/api/files?name=a.txt", content=b"hi").status_code == 200


def test_nobody_else_gets_in(app, away):
    for headers in (
        {},  # a device with a tag
        {"Tailscale-User-Login": "friend@example.com"},
        {"Tailscale-User-Login": ""},
        ME | {"Tailscale-Funnel-Request": "?1"},
    ):
        web = TestClient(app, base_url=AWAY, headers={"Origin": AWAY} | headers)
        assert web.get("/").status_code == 403
        assert web.post("/api/tasks", json=NEW).status_code == 403
    for host in ("mac.example.ts.net", "evil.example", "other.example.ts.net:4317"):
        assert away.get("/", headers={"Host": host}).status_code == 403
    for origin in (HERE, f"http://{HOST}", "https://evil.example", "null", ""):
        assert away.post("/api/tasks", json=NEW, headers={"Origin": origin}).status_code == 403


def test_the_computer_itself_needs_no_login(here, away):
    assert here.post("/api/tasks", json=NEW).status_code == 200
    assert here.post("/api/tasks", json=NEW, headers={"Origin": AWAY}).status_code == 403


CLOSED = [
    ("GET", "/api/setup"),
    ("GET", "/api/setup/jobs"),
    ("POST", "/api/setup/agent/cursor"),
    ("POST", "/api/setup/github"),
    ("POST", "/api/setup/gitlab"),
    ("POST", "/api/setup/cloud"),
    ("POST", "/api/setup/cloud/remove"),
    ("POST", "/api/setup/cancel/github"),
    ("POST", "/api/setup/git"),
    ("POST", "/api/setup/notifications"),
    ("POST", "/api/setup/orchestrator"),
    ("POST", "/api/files/find"),
    ("POST", "/api/files/pick"),
    ("GET", "/api/repositories"),
    ("GET", "/api/repositories/remote"),
    ("POST", "/api/repositories/clone"),
    ("POST", "/api/projects/check"),
    ("POST", "/api/projects"),
    ("POST", "/api/settings/workflows/open"),
    ("GET", "/api/phone"),
    ("POST", "/api/phone/on"),
    ("POST", "/api/phone/off"),
]


@pytest.mark.parametrize("method, path", CLOSED)
def test_what_belongs_to_the_computer_is_closed(away, method, path):
    assert away.request(method, path, json={} if method == "POST" else None).status_code == 403


def test_turning_it_off_ends_it_at_once(here, away, tailscale):
    assert here.post("/api/phone/off").json()["on"] is False
    assert away.get("/").status_code == 403
    assert json.loads((tailscale / "served").read_text()) == {}


def test_off_also_without_tailscale(here, away, monkeypatch):
    monkeypatch.setattr(phones, "program", lambda: None)
    assert here.post("/api/phone/off").json()["state"] == "missing"
    assert away.get("/").status_code == 403


def test_it_stays_on_after_a_restart(sup, away):
    web = TestClient(create_app(sup), base_url=AWAY, headers={"Origin": AWAY} | ME)
    assert web.get("/").status_code == 200


def test_another_account_has_to_turn_it_on_again(here, away, app, tailscale):
    (tailscale / "status").write_text(json.dumps(status("new@example.com")))
    assert here.get("/api/phone").json()["on"] is False
    other = {"Tailscale-User-Login": "new@example.com"}
    assert away.get("/", headers=other).status_code == 403
    assert here.post("/api/phone/on").json()["login"] == "new@example.com"
    assert away.get("/", headers=other).status_code == 200
    assert away.get("/").status_code == 403


def test_tailscale_asks_you_to_allow_it(here, tailscale, monkeypatch):
    opened = []
    monkeypatch.setattr(phones.notify, "attempt", opened.append)
    (tailscale / "consent").touch()
    now = here.post("/api/phone/on").json()
    assert now["allow"] == "https://login.tailscale.com/f/serve?node=abc"
    assert not now["on"]
    assert here.post("/api/phone/on?again=true").json()["allow"] == now["allow"]
    assert opened == [["open", now["allow"]]]  # only once
    (tailscale / "consent").unlink()
    assert here.post("/api/phone/on?again=true").json()["on"]


def test_it_leaves_what_you_serve_yourself(here, tailscale):
    (tailscale / "served").write_text(json.dumps(serving("http://127.0.0.1:9000")))
    r = here.post("/api/phone/on")
    assert r.status_code == 409 and "something else" in r.json()["detail"]
    here.post("/api/phone/off")
    calls = (tailscale / "calls").read_text()
    assert "--bg" not in calls and " off" not in calls


def test_a_failure_says_why_and_lets_nobody_in(here, tailscale, app):
    (tailscale / "broken").touch()
    assert "no such port" in here.post("/api/phone/on").json()["detail"]
    web = TestClient(app, base_url=AWAY, headers=ME)
    assert web.get("/").status_code == 403


def test_logged_out_tagged_or_missing(tailscale, tmp_path, monkeypatch):
    phone = Phone(tmp_path, 4317)
    (tailscale / "status").write_text(json.dumps(status(BackendState="NeedsLogin")))
    assert phone.view()["state"] == "login"
    with pytest.raises(CabanaError, match="log in first"):
        phone.turn_on()
    tagged = status()
    tagged["Self"]["Tags"] = ["tag:server"]
    (tailscale / "status").write_text(json.dumps(tagged))
    assert "tag" in phone.view()["problem"]
    monkeypatch.setattr(phones, "program", lambda: None)
    assert phone.view()["state"] == "missing"
    with pytest.raises(CabanaError, match="Install Tailscale"):
        phone.turn_on()


def test_a_damaged_file_lets_nobody_in(tmp_path):
    for text in ("", "[]", "{}", '{"host": "x"}', "null"):
        (tmp_path / "phone.json").write_text(text)
        assert Phone(tmp_path, 4317).access is None


def test_a_login_that_is_not_ascii(tmp_path):
    phone = Phone(tmp_path, 4317)
    phone.access = phones.Access(HOST, "jürgen@example.com")
    assert not phone.refuses({"tailscale-user-login": "=?utf-8?q?j=C3=BCrgen@example.com?="})
    assert phone.refuses({"tailscale-user-login": "jurgen@example.com"})


def test_it_says_if_there_is_no_certificate_yet(here, monkeypatch):
    monkeypatch.setattr(Phone, "_secure", lambda self, host, seconds: False)
    now = here.post("/api/phone/on").json()
    assert (now["on"], now["secure"]) == (True, False)
    monkeypatch.setattr(Phone, "_secure", lambda self, host, seconds: True)
    assert here.get("/api/phone").json()["secure"]


def test_only_a_trusted_certificate_for_the_name_counts(tmp_path, monkeypatch):
    key, cert = tmp_path / "key.pem", tmp_path / "cert.pem"
    subprocess.run(
        [
            *("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2"),
            *("-keyout", str(key), "-out", str(cert), "-subj", "/CN=mac.example.ts.net"),
            *("-addext", "subjectAltName=DNS:mac.example.ts.net"),
        ],
        check=True,
        capture_output=True,
    )
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(cert, key)
    monkeypatch.setattr(phones, "asked", lambda *a: {"Self": {"TailscaleIPs": ["127.0.0.1"]}})
    phone = Phone(tmp_path, 4317)
    with socket.create_server(("127.0.0.1", 0)) as sock:
        port = sock.getsockname()[1]

        def answer():
            while True:
                try:
                    plain, _ = sock.accept()
                except OSError:
                    return
                try:
                    server.wrap_socket(plain, server_side=True).close()
                except OSError:
                    plain.close()

        threading.Thread(target=answer, daemon=True).start()
        assert not phone._secure(f"mac.example.ts.net:{port}", 5)  # nobody trusts it
        monkeypatch.setattr(phones, "TRUSTED", str(cert))
        assert phone._secure(f"mac.example.ts.net:{port}", 5)
        assert not phone._secure(f"other.example.ts.net:{port}", 5)
    assert not phone._secure(f"mac.example.ts.net:{port}", 1)  # nothing answers
