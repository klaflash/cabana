"""Whether an agent can reach its model provider."""

import socket
from urllib.request import getproxies

PROVIDER_HOST = {
    "cursor": "api2.cursor.sh",
    "claude-code": "api.anthropic.com",
    "codex": "chatgpt.com",  # where it goes with a ChatGPT login
}


def reaches(harness: str | None) -> bool:
    """Whether this agent can reach its provider."""
    host = PROVIDER_HOST.get(harness)
    if host is None or "https" in getproxies():
        return True  # a direct connection says nothing behind a proxy
    try:
        socket.create_connection((host, 443), timeout=3).close()
    except OSError:
        return False
    return True
