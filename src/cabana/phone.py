"""The page on your phone, through your own Tailscale network, while this computer is on.

`tailscale serve` gives the page a private HTTPS address and says who asks. Only the Tailscale user
of this computer gets in, because the page can approve merges. Who that is, and the address, are in
phone.json from when you turned it on. Without that file, the page answers only this computer.
"""

import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import threading
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from email.errors import HeaderParseError
from email.header import decode_header, make_header
from pathlib import Path

from cabana import notify
from cabana.config import CabanaError, write_whole

APP = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"  # it is also the command
SCHEME = "https"
SECONDS = 20
CERTIFICATE_SECONDS = 45  # Tailscale gets one on the first visit, which has to wait for it
QUICK_SECONDS = 3
TRUSTED = "/etc/ssl/cert.pem"  # the authorities that macOS ships
CONSENT = re.compile(r"https://login\.tailscale\.com/\S+")  # where you allow Serve, once
NOT_RUNNING = "Open Tailscale on this computer and log in first."


@dataclass(frozen=True)
class Access:
    host: str  # with the port, as requests name it
    login: str  # the only one who gets in

    @property
    def origin(self) -> str:
        return f"{SCHEME}://{self.host}"


def program() -> str | None:
    return shutil.which("tailscale") or (APP if os.access(APP, os.X_OK) else None)


def environment() -> dict[str, str]:
    return {**os.environ, "TAILSCALE_BE_CLI": "1"}  # else the app could open its window


def asked(*args: str) -> dict | None:
    """What a command says as JSON. None if it fails."""
    if not (tailscale := program()):
        return None
    try:
        p = subprocess.run(
            [tailscale, *args, "--json"],
            check=False,
            capture_output=True,
            text=True,
            timeout=SECONDS,
            stdin=subprocess.DEVNULL,
            env=environment(),
        )
        said = json.loads(p.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    return said if p.returncode == 0 and isinstance(said, dict) else None


def decoded(value: str) -> str:
    """Tailscale encodes a header that is not plain ASCII, like an email does."""
    try:
        return str(make_header(decode_header(value)))
    except (HeaderParseError, LookupError, ValueError):
        return ""


class Phone:
    def __init__(self, home: Path, port: int):
        self.file, self.port = home / "phone.json", port
        self.changing = threading.Lock()
        try:
            self.access = Access(**json.loads(self.file.read_text()))
        except (OSError, ValueError, TypeError):
            self.access = None

    def refuses(self, headers: Mapping[str, str]) -> str | None:
        """Why a request to the phone's address gets no answer. None: it is you."""
        login = decoded(headers.get("tailscale-user-login", ""))
        if "tailscale-funnel-request" in headers or not self.access or login != self.access.login:
            return "Only the owner of this computer can open this page, logged in to Tailscale."
        return None

    def _now(self) -> Access | None:
        """This computer's address and user at this moment. None: Tailscale is not connected."""
        said = asked("status")
        if not said or said.get("BackendState") != "Running":
            return None
        me = said.get("Self") or {}
        user = (said.get("User") or {}).get(str(me.get("UserID"))) or {}
        name, login = str(me.get("DNSName") or "").rstrip(".").lower(), user.get("LoginName")
        if me.get("Tags"):
            raise CabanaError("This computer has a tag in Tailscale, so it belongs to no user.")
        if not name or not login:
            raise CabanaError(
                "Tailscale gives this computer no name. Turn on MagicDNS in Tailscale."
            )
        return Access(f"{name}:{self.port}", login)

    def _served(self, host: str) -> str | None:
        """Where Tailscale sends what reaches this address. None: nowhere."""
        said = asked("serve", "status")
        if said is None:
            raise CabanaError("Tailscale did not say what it serves. Try again.")
        if str(self.port) not in (said.get("TCP") or {}):
            return None
        handlers = ((said.get("Web") or {}).get(host) or {}).get("Handlers") or {}
        return (handlers.get("/") or {}).get("Proxy") or "something else"

    @property
    def _here(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def _secure(self, host: str, seconds: float) -> bool:
        """Connect like your phone does. It would warn you as long as there is no certificate."""
        me = (asked("status") or {}).get("Self") or {}
        name, _, port = host.rpartition(":")
        try:
            trusted = ssl.create_default_context(cafile=TRUSTED)
            at = (me["TailscaleIPs"][0], int(port))
            with (
                socket.create_connection(at, seconds) as plain,
                trusted.wrap_socket(plain, server_hostname=name),
            ):
                return True
        except (OSError, KeyError, IndexError, ValueError):  # an SSLError is an OSError
            return False

    def view(self, allow: str | None = None, seconds: float = QUICK_SECONDS) -> dict:
        """For the page. `allow` is where you let Tailscale serve pages, if it asks for that."""
        state, problem, on, secure = "ready", "", False, False
        if not program():
            state = "missing"
        else:
            try:
                now = self._now()
                if not now:
                    state = "login"
                elif self.access == now:
                    on = self._served(now.host) == self._here
                    secure = on and self._secure(now.host, seconds)
            except CabanaError as e:
                problem = str(e)
        address = self.access.origin if on and self.access else None
        return {
            "state": state,
            "on": on,
            "secure": secure,
            "address": address,
            "login": self.access.login if on and self.access else None,
            "allow": allow,
            "problem": problem,
        }

    def _save(self, access: Access | None) -> None:
        """The file first, so that a restart never lets in more than this does."""
        if access:
            write_whole(self.file, json.dumps(asdict(access)))
        else:
            self.file.unlink(missing_ok=True)
        self.access = access

    def turn_on(self, again: bool = False) -> dict:
        """Opens the page where you allow it, if Tailscale asks. The settings then try `again` until
        you have, because Tailscale's command does not always wait for that."""
        with self.changing:
            if not program():
                raise CabanaError("Install Tailscale on this computer first.")
            now = self._now()
            if not now:
                raise CabanaError(NOT_RUNNING)
            if self._served(now.host) not in (None, self._here):
                raise CabanaError(f"Tailscale already serves something else on port {self.port}.")
            if allow := self._serve(f"--https={self.port}", "--bg", self._here):
                if not again:
                    notify.attempt(["open", allow])  # if it fails, the settings have the link
                return self.view(allow)
            self._save(now)
            return self.view(seconds=CERTIFICATE_SECONDS)

    def turn_off(self) -> dict:
        with self.changing:
            self._save(None)  # from here on nobody gets in, whatever Tailscale does
            now = self._now() if program() else None
            if now and self._served(now.host) == self._here:
                self._serve(f"--https={self.port}", "off")
            return self.view()

    def _serve(self, *args: str) -> str | None:
        """Returns the address where you allow it, if Tailscale asks. It would wait for that."""
        try:
            p = subprocess.Popen(
                [program() or "tailscale", "serve", *args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
                env=environment(),
            )
        except OSError as e:
            raise CabanaError(f"tailscale: {e.strerror}") from e
        late = threading.Timer(SECONDS, p.kill)
        late.start()
        said = ""
        try:
            with p:
                for line in p.stdout:
                    said += line
                    if found := CONSENT.search(line):
                        p.kill()
                        return found[0]
        finally:
            late.cancel()
        if p.returncode:
            words = " ".join(said.split())[-300:]
            raise CabanaError(f"Tailscale could not do that. {words}".strip())
        return None
