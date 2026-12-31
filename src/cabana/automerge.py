"""What automerge may merge without asking you: automerge.toml in ~/.cabana, which you can edit."""

import tomllib
from pathlib import Path

from cabana.config import CabanaError

FILE = "automerge.toml"
# What can make a push ask you, and how the settings name it.
RULES = {
    "major_risk": "a major risk",
    "visual": "a picture or mockup",
    "before_merge": "steps to do before merging",
    "revert": "a revert",
    "no_remote": "a project without GitHub or GitLab",
}


def asks(home: Path) -> set[str]:
    """The rules that ask you. One that the file leaves out asks."""
    try:
        raw = tomllib.loads((home / FILE).read_text())
    except FileNotFoundError:
        return set(RULES)
    except (OSError, ValueError) as e:
        raise CabanaError(f"{FILE} cannot be read: {e}") from e
    if unknown := [k for k in raw if k not in RULES]:
        raise CabanaError(f"{FILE} has unknown keys: {', '.join(unknown)}.")
    for key, value in raw.items():
        if value not in ("ask", "merge"):
            raise CabanaError(f'{FILE}: {key} must be "ask" or "merge".')
    return {k for k in RULES if raw.get(k) != "merge"}


def checked(home: Path) -> tuple[set[str], str | None]:
    """The same, and what is wrong with the file. A file that cannot be used asks about everything."""
    try:
        return asks(home), None
    except CabanaError as e:
        return set(RULES), f"{e} Until you fix it, everything in it asks you."
