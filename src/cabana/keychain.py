"""The Cursor API key, kept in the macOS Keychain. It is never in ~/.cabana, a log or an error."""

import re
import subprocess

from cabana.config import CabanaError

SERVICE = "cabana-cursor-cloud"
ACCOUNT = "cabana"
SECONDS = 20
NOT_FOUND = 44  # how `security` ends if there is no such entry
KEY = r"[A-Za-z0-9._~+/=-]{8,500}"  # nothing that `security` would read as more than one word


def _security(*args: str, given: str | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            ["security", *args],
            check=False,
            capture_output=True,
            text=True,
            timeout=SECONDS,
            input=given or "",
        )
    except (OSError, subprocess.TimeoutExpired):
        raise CabanaError(
            "The macOS Keychain did not answer."
        ) from None  # its cause can hold the key


def read() -> str | None:
    """None if no key was saved."""
    p = _security("find-generic-password", "-s", SERVICE, "-a", ACCOUNT, "-w")
    if p.returncode == NOT_FOUND:
        return None
    if p.returncode:
        raise CabanaError("The macOS Keychain did not give cabana its Cursor key. Is it locked?")
    return p.stdout.strip() or None


def save(key: str) -> None:
    key = key.strip()
    if not re.fullmatch(KEY, key):
        raise CabanaError("That does not look like an API key.")
    # On its standard input, because every program can see the arguments of another.
    _security("-i", given=f"add-generic-password -U -s {SERVICE} -a {ACCOUNT} -w {key}\n")
    if read() != key:  # with -i it ends with 0 either way
        raise CabanaError("The macOS Keychain did not save the key.")


def remove() -> None:
    p = _security("delete-generic-password", "-s", SERVICE, "-a", ACCOUNT)
    if p.returncode not in (0, NOT_FOUND):
        raise CabanaError("The macOS Keychain did not remove the key.")
