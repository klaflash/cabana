"""Sends the requests of `forge.py` with a token, for a repository that is not on this computer."""

import json
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import quote, urljoin
from urllib.request import HTTPRedirectHandler, Request, build_opener

from cabana.config import CabanaError
from cabana.forge import NotYet

SECONDS = 30
TEXT_SECONDS = 120
REDIRECTS = (301, 302, 303, 307, 308)


class TokenRefused(CabanaError):
    """The server does not accept the token. Trying again would not help."""


class RateLimited(NotYet):
    """Too many requests. They work again later."""


class Unreachable(CabanaError):
    """No answer that says anything about the request."""


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # it would send the token along to the other address


def _address(kind: str, host: str) -> str:
    if kind == "gitlab":
        return f"https://{host}/api/v4"
    if host == "github.com" or host.endswith(".ghe.com"):
        return f"https://api.{host}"
    return f"https://{host}/api/v3"


class Http:
    """`kind` is github or gitlab, and `name` is like owner/repo."""

    def __init__(self, kind: str, host: str, name: str, token: str, api: str = ""):
        self.server = "GitHub" if kind == "github" else "GitLab"
        self.api, self.token = api or _address(kind, host), token
        self.repo = quote(name, safe="/" if kind == "github" else "")
        self.repo_path = f"{'repos' if kind == 'github' else 'projects'}/{self.repo}"

    def check(self, host: str) -> None:
        """The token works for this repository."""
        self.call("GET", self.repo_path)

    def call(self, method: str, path: str, body: dict | None = None):
        data = None if body is None else json.dumps(body).encode()
        said = self._send(self._request(method, path, data), SECONDS)
        try:
            out = json.loads(said) if said.strip() else None
        except ValueError:
            raise Unreachable(f"{self.server} sent something other than an answer.") from None
        if path == "graphql" and out and out.get("errors"):  # with the status of a success
            limited = any(e.get("type") == "RATE_LIMITED" for e in out["errors"])
            what = "; ".join(str(e.get("message")) for e in out["errors"])
            raise (RateLimited if limited else CabanaError)(self._said(what))
        return out

    def text(self, path: str) -> str:
        request = self._request("GET", path)
        try:
            return self._send(request, TEXT_SECONDS).decode(errors="replace")
        except _Elsewhere as e:  # a signed address of its own, which must not get the token
            return self._send(Request(e.url), TEXT_SECONDS).decode(errors="replace")

    def _request(self, method: str, path: str, data: bytes | None = None) -> Request:
        # GitHub Enterprise Server has GraphQL beside its other API.
        base = self.api.removesuffix("/v3") if path == "graphql" else self.api
        headers = {"Authorization": f"Bearer {self.token}", "User-Agent": "cabana"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        return Request(f"{base}/{path}", data=data, headers=headers, method=method)

    def _send(self, request: Request, seconds: int) -> bytes:
        try:
            with build_opener(_NoRedirects).open(request, timeout=seconds) as r:
                return r.read()
        except HTTPError as e:
            raise self._refusal(e, request) from None
        except (OSError, HTTPException) as e:
            why = type(e).__name__
            raise Unreachable(f"{self.server} could not be reached ({why}).") from None

    def _refusal(self, e: HTTPError, request: Request) -> CabanaError:
        where = e.headers.get("Location")
        if e.code in REDIRECTS and where:
            return _Elsewhere(self.server, urljoin(request.full_url, where))
        if not request.has_header("Authorization"):  # the signed address, which stays out of errors
            return Unreachable(f"{self.server} did not give the log (HTTP {e.code}).")
        try:
            said = json.loads(e.read())
            what = said.get("message") or said.get("error") or ""
            details = [x.get("message") for x in said.get("errors") or [] if isinstance(x, dict)]
            what = "; ".join(str(x) for x in (what, *details) if x)
        except (OSError, HTTPException, ValueError, AttributeError, TypeError):
            what = ""
        text = self._said(f"{what or 'no reason given'} (HTTP {e.code})")
        spent = e.headers.get("x-ratelimit-remaining") == "0" or e.headers.get("retry-after")
        if e.code == 429 or e.code == 403 and spent:
            return RateLimited(text)
        if e.code == 401:
            return TokenRefused(text)
        return Unreachable(text) if e.code >= 500 else CabanaError(text)

    def _said(self, what: str) -> str:
        return f"{self.server}: {what}".replace(self.token, "***")


class _Elsewhere(CabanaError):
    """The answer is at another address."""

    def __init__(self, server: str, url: str):
        super().__init__(f"{server} sent this request to another address. Was the project renamed?")
        self.url = url
