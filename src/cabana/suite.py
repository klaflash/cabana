"""Runs a project's tests for each push request, after its card has appeared. One run at a time on this
computer, because two at once slow each other down and make tests fail that wait for something."""

import contextlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from cabana import prompts, repos
from cabana.config import CabanaError, Project, locked
from cabana.runner.base import RunnerError
from cabana.store import Store, automatic, now, testing
from cabana.worktree import git

if TYPE_CHECKING:
    from cabana.ops import Ops

LOCK = "tests"
LIMIT = 20 * 60  # seconds for one command
LOOK = 0.5  # seconds between looks at whether the run is still wanted
STOPPING = 5  # seconds for a stopped command to end by itself
MOST_AGAIN = 10  # failed tests to run again. More are no accident
SHOWN = 3000  # characters of the output for the agent
COLORS = re.compile(r"\x1b\[[0-9;]*m")


class Stopped(Exception):
    """Nobody needs the result any more."""


class Pipeline(Protocol):
    """Runs setup, lint and tests on another computer, on the branch that a cloud agent pushed."""

    def look(self, ops: "Ops") -> None:
        """Called every few seconds. See how far each push request in `testing` is, without waiting
        for it, and end it with `passed` or `hand_back`."""


class Failed(CabanaError):
    """The tests failed because of the change."""


def note(store: Store, item_id: int, **values) -> None:
    """Save something about the item's test run. You can approve or answer it at any moment."""
    with store.tx():
        p = json.loads(store.item(item_id)["payload"])
        p["tests"] = p["tests"] | values
        store.set("item", item_id, payload=json.dumps(p))


def next_push(store: Store):
    """The push request to test now. One that you approved goes first, because only this holds it."""
    waiting = [i for i in store.open_items() if testing(i)]
    return min(waiting, key=lambda i: (not automatic(i), i["id"]), default=None)


def execute(
    tree: Path,
    command: str,
    env: dict[str, str] | None = None,
    wanted: Callable[[], bool] = lambda: True,
    began: Callable[[int], None] = lambda pid: None,
) -> tuple[int, str]:
    """Run one of the project's own commands. Returns its exit code and output."""
    with tempfile.TemporaryFile() as out:
        p = subprocess.Popen(
            command,
            shell=True,  # written by the user in config.toml
            cwd=tree,
            env={**os.environ, **env} if env else None,
            stdout=out,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,  # so that all it started can be stopped with it
        )
        try:
            began(p.pid)
            end = time.monotonic() + LIMIT
            while True:
                try:
                    p.wait(LOOK)
                    break
                except subprocess.TimeoutExpired:
                    if not wanted():
                        raise Stopped from None
                    if time.monotonic() > end:
                        raise Failed(f"`{command}` ran over {LIMIT // 60} minutes.") from None
        finally:
            if p.poll() is None:
                _end(p.pid, lambda: p.poll() is not None)
                p.wait()
        out.seek(0)
        return p.returncode, COLORS.sub("", out.read().decode(errors="replace"))


def _end(group: int, over: Callable[[], bool]) -> None:
    """Stop a command and all it started."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(group, signal.SIGTERM)
        end = time.monotonic() + STOPPING
        while not over() and time.monotonic() < end:
            time.sleep(0.05)
        os.killpg(group, signal.SIGKILL)


def _end_left(pid: int, command: str) -> None:
    """Stop a run that `cabana serve` left behind when it restarted. Its number can be another
    process by now, so compare the command."""
    p = subprocess.run(
        ["ps", "-o", "command=", "-p", str(pid)], check=False, capture_output=True, text=True
    )
    if command in p.stdout:
        _end(pid, lambda: False)


def names(project: Project, output: str) -> list[str]:
    """The failed tests that the output names. Empty if the project does not say how to find them."""
    if not (project.retest and project.failed):
        return []
    found = re.finditer(project.failed, output, re.MULTILINE)
    return list(dict.fromkeys(m[1].strip() for m in found if m[1]))


def _again(project: Project, tests: list[str]) -> str:
    return project.retest.replace("{failed}", " ".join(shlex.quote(t) for t in tests))


@contextmanager
def _before(ops: "Ops", task_id: int, project: Project, commit: str) -> Iterator[Path]:
    """A folder with the code that the change started from."""
    base = project.base
    with contextlib.suppress(CabanaError):  # without a remote, only the local one exists
        git(project.path, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{base}")
        base = f"origin/{base}"
    start = git(project.path, "merge-base", base, commit).strip()
    path = ops.cfg.home / "files" / f"T{task_id}" / "before"
    _drop(project.path, path)  # left behind if cabana was stopped during the tests
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        git(project.path, "worktree", "add", "--detach", str(path), start, timeout=600)
        yield path
    finally:
        _drop(project.path, path)


def _drop(repo: Path, path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)
    git(repo, "worktree", "prune")


def judge(
    ops: "Ops",
    task_id: int,
    project: Project,
    commit: str,
    tree: Path,
    command: str,
    run: Callable[[Path, str], tuple[int, str]],
) -> tuple[list[str], list[str]]:
    """Run one test command. Returns the tests that passed only on a second try, and those that also
    fail without the change. Raises `Failed` if the change is at fault, or if that is not clear."""
    code, output = run(tree, command)
    if not code:
        return [], []
    failed = Failed(f"`{command}` failed.\n{output.strip()[-SHOWN:]}")
    first = names(project, output)
    if not 0 < len(first) <= MOST_AGAIN:
        raise failed
    code, output = run(tree, _again(project, first))
    if not code:
        return first, []
    still = names(project, output)
    if not still or not set(still) <= set(first):
        raise failed
    try:
        with _before(ops, task_id, project, commit) as old:
            for setup in project.setup:
                if run(old, setup)[0]:
                    raise failed
            code, output = run(old, _again(project, still))
    except Failed:
        raise failed from None
    except CabanaError as e:  # the old code could not be tested
        raise failed from e
    # A test that is new there is not named, so it counts as the change's own.
    if not code or not set(still) <= set(names(project, output)):
        raise failed
    return [t for t in first if t not in still], still


def test_next(ops: "Ops") -> bool:
    """Test the next push request, if there is one. Returns whether there was."""
    if ops.pipeline:
        ops.pipeline.look(ops)
        return False
    if not (item := next_push(ops.store)):
        return False
    with locked(ops.cfg.home, LOCK):
        # You may have answered it while another run went on.
        if (item := ops.store.item(item["id"]))["state"] == "open" and testing(item):
            _test(ops, item)
    return True


def _test(ops: "Ops", item) -> None:
    store, item_id, p = ops.store, item["id"], json.loads(item["payload"])
    t = store.task(item["task_id"])
    if left := p["tests"].get("pid"):
        _end_left(left, p["tests"]["command"])
    note(store, item_id, state="running", started_at=now(), pid=None)

    def wanted() -> bool:
        return store.item(item_id)["state"] == "open"

    flaky, before = [], []
    try:
        project, _ = ops._pushed_to(t, p)
        with ops._tree(t, {"repo": p.get("repo"), "commit": p["commit"]}, "tests") as tree:
            name = project.name
            env = repos.variables(project, ops._folders(t)) if p.get("repo") else None

            ops._unchanged({name: tree}, {name: p["commit"]}, "It came after the request", "")

            def run(folder: Path, command: str) -> tuple[int, str]:
                def began(pid: int) -> None:
                    note(store, item_id, pid=pid, command=command)

                return execute(folder, command, env, wanted, began)

            for command in project.setup if t["cloud"] else ():  # the folder is new
                code, output = run(tree, command)
                if code:
                    raise Failed(f"`{command}` failed.\n{output.strip()[-SHOWN:]}")
            for command in project.test:
                again, old = judge(ops, t["id"], project, p["commit"], tree, command, run)
                flaky += again
                before += old
            ops._unchanged({name: tree}, {name: p["commit"]}, "The test commands left it", "")
    except Stopped:
        note(store, item_id, state="stopped", ended_at=now(), pid=None)
        return
    except RunnerError:  # a cloud task's branch could not be fetched. The next look tries again
        note(store, item_id, state="waiting", pid=None)
        raise
    except CabanaError as e:
        hand_back(ops, item_id, str(e))
        return
    passed(store, item_id, flaky, before, project.base)


def passed(
    store: Store,
    item_id: int,
    flaky: Sequence[str] = (),
    before: Sequence[str] = (),
    base: str = "",
    names: Sequence[str] = ("Tests",),
) -> None:
    """`names` are the checks that the card then lists."""
    with store.tx():
        p = json.loads(store.item(item_id)["payload"])
        p["tests"] |= {"state": "passed", "ended_at": now(), "pid": None}
        p["tests"] |= {"flaky": [*flaky], "before": [*before]}
        if before:
            if p.pop("automatic", None):  # nobody has looked at it
                n = len(before)
                fail = "test fails" if n == 1 else "tests fail"
                p["review_reason"] = f"{n} {fail}, also without this change."
        else:
            p["checks"] = [*names, *p["checks"]]
        store.set("item", item_id, payload=json.dumps(p))


def hand_back(ops: "Ops", item_id: int, why: str) -> None:
    """The tests failed, so the agent gets the output and the card goes away."""
    store = ops.store
    note(store, item_id, state="failed", ended_at=now(), pid=None)
    with store.tx():
        item = store.item(item_id)
        if item["state"] != "open":
            return  # you answered it as the run ended
        store.set("item", item_id, state="withdrawn")
        store.add_message(item["task_id"], "answer", prompts.tests_failed(item, why), item_id)
        ops._activate(item["task_id"])
