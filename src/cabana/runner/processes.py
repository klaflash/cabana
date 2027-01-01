"""Find and end what an agent started. Its commands run in sessions of their own and outlive it."""

import os
import signal
import subprocess
from collections.abc import Iterable

Process = tuple[int, str]  # its ID and start time, because IDs are used again


def table() -> dict[int, tuple[int, str]]:
    """Every process: its parent and when it started."""
    p = subprocess.run(
        ["ps", "-axo", "pid=,ppid=,lstart="],
        check=False,
        capture_output=True,
        text=True,
        env={**os.environ, "LC_ALL": "C"},
        timeout=10,
    )
    rows = (line.split(None, 2) for line in p.stdout.splitlines())
    return {int(r[0]): (int(r[1]), r[2].strip()) for r in rows if len(r) == 3}


def family(roots: Iterable[Process], known: dict[int, tuple[int, str]]) -> list[Process]:
    """The roots that still run, and all they started."""
    found = {pid for pid, at in roots if known.get(pid, (0, ""))[1] == at}
    children: dict[int, list[int]] = {}
    for pid, (parent, _) in known.items():
        children.setdefault(parent, []).append(pid)
    todo = list(found)
    while todo:
        for child in children.get(todo.pop(), []):
            if child not in found:
                found.add(child)
                todo.append(child)
    return [(pid, known[pid][1]) for pid in sorted(found)]


def marked(id_: str) -> list[Process]:
    """What still runs with this chat's ID in its environment, such as a server started with `&`,
    which has no parent left. macOS hides the environment of its own tools, such as `sleep`."""
    p = subprocess.run(
        ["ps", "-axEww", "-o", "pid=,command="],
        check=False,
        capture_output=True,
        text=True,
        errors="replace",
        env={**os.environ, "LC_ALL": "C"},
        timeout=10,
    )
    mark, known = f"CABANA_CHAT_ID={id_}", table()
    found = [int(w[0]) for line in p.stdout.splitlines() if mark in (w := line.split())]
    return [(pid, known[pid][1]) for pid in found if pid in known]


def end(roots: Iterable[Process]) -> None:
    """Look twice, because a command can start another while the first ones go."""
    roots = list(roots)
    for _ in range(2):
        roots = family(roots, table())
        for pid, _ in roots:
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
