"""The tests of a push request, which run after its card has appeared."""
# ruff: noqa: F811

import json
import subprocess
import threading
import time

import pytest
from conftest import sh
from test_push import PR, add, configure, host, out, remote, request, tree  # noqa: F401

from cabana import cli, config, suite
from cabana.config import CabanaError
from cabana.store import Store
from cabana.web.app import view

# A test runner that fails the tests named in the file "failing", and lists them like pytest.
RUNNER = """\
#!/bin/sh
echo "$*" >> "{log}"
[ $# = 0 ] && set -- one two "three [a b]"
code=0
for t in "$@"; do
  if grep -qxF -- "$t" failing "{once}" 2>/dev/null; then echo "FAILED $t - broken"; code=1; fi
done
rm -f "{once}"
exit $code
"""


@pytest.fixture
def runner(ops, tree, tmp_path):
    """Has `log`, the runs so far, and `once`, a file of tests that fail only the next time."""

    class Runner:
        log, once = tmp_path / "log", tmp_path / "once"

        def runs(self):
            return self.log.read_text().splitlines()

    exe = tmp_path / "run"
    exe.write_text(RUNNER.format(log=Runner.log, once=Runner.once))
    exe.chmod(0o755)
    configure(
        *(ops,),
        test=[str(exe)],
        retest=f"{exe} {{failed}}",
        failed=r"^FAILED (.+?)(?: - .*)?$",
    )
    return Runner()


def payload(ops, q):
    return json.loads(ops.store.item(q)["payload"])


def test_the_card_comes_before_the_tests(ops, sup, task, runner):
    q = ops.request_push(task, request())
    [card] = view(ops, sup, task)["items"]
    assert card["push"]["testing"] == "waiting" and card["push"]["checks"] == ["Lint"]
    assert not runner.log.exists()
    assert suite.test_next(ops) and not suite.test_next(ops)
    [card] = view(ops, sup, task)["items"]
    assert card["push"]["testing"] is None and card["push"]["checks"] == ["Tests", "Lint"]
    assert payload(ops, q)["tests"]["ended_at"]


def test_a_failure_goes_to_the_agent(ops, task, tree, runner):
    add(tree, "failing", "one\n")
    q = ops.request_push(task, request())
    suite.test_next(ops)
    assert ops.store.item(q)["state"] == "withdrawn" and not ops.store.open_items(task)
    [m] = ops.store.pending(task)
    assert "FAILED one - broken" in m["body"] and f"Q{q}" in m["body"]


def test_an_early_approval_waits_for_the_tests(ops, sup, task, runner, remote, host):
    q = ops.request_push(task, request())
    assert ops.approve(q) == ""
    state = view(ops, sup, task)
    assert state["items"] == [] and state["tasks"][0]["line"] == "Running tests"
    ops.approve_routine()
    assert ops.store.item(q)["state"] == "open" and not ops.store.task(task)["pr_url"]
    suite.test_next(ops)
    ops.approve_routine()
    assert ops.store.item(q)["answer"] == f"Approved. {PR}"
    assert not payload(ops, q).get("automatic") and payload(ops, q)["auto"]


def test_an_early_approval_does_not_push_a_failure(ops, task, tree, runner):
    add(tree, "failing", "one\n")
    q = ops.request_push(task, request())
    ops.approve(q)
    suite.test_next(ops)
    ops.approve_routine()
    assert ops.store.item(q)["state"] == "withdrawn" and not ops.store.task(task)["pr_url"]
    q = ops.request_push(task, request())
    assert not payload(ops, q).get("approved")  # you see the fix before it goes out


def test_a_message_takes_an_early_approval_back(ops, task, runner):
    q = ops.request_push(task, request())
    with pytest.raises(CabanaError, match="Write it there"):
        ops.note(task, "Make it blue")
    ops.approve(q)
    m = ops.note(task, "Make it blue")
    assert ops.store.item(q)["answer"] == "Make it blue"
    [pending] = ops.store.pending(task)
    assert pending["id"] == m and "Make it blue" in pending["body"]
    assert not suite.test_next(ops)
    ops.approve_routine()
    assert not ops.store.task(task)["pr_url"]


def test_an_approved_push_is_tested_first(ops, task, runner):
    q = ops.request_push(task, request())
    commit = payload(ops, q)["commit"]
    other = ops.store.new_task("Other", "app")
    later = {"commit": commit, "tests": {"state": "waiting"}, "approved": True}
    later = ops.store.add_item(other, "push", "t", "b", payload=json.dumps(later))
    assert suite.next_push(ops.store)["id"] == later


def test_a_test_that_passes_on_the_second_try(ops, sup, task, tree, runner):
    runner.once.write_text("three [a b]\n")
    ops.request_push(task, request())
    suite.test_next(ops)
    [card] = view(ops, sup, task)["items"]
    assert card["push"]["flaky"] == ["three [a b]"] and "Tests" in card["push"]["checks"]
    assert runner.runs() == ["", "three [a b]"]  # only that one ran again


def before(ops, tree, *tests):
    """Break these tests on the base branch, below the task's work."""
    repo = ops.cfg.projects["app"].path
    add(repo, "failing", "".join(f"{t}\n" for t in tests))
    sh("git", "push", "origin", "main", cwd=repo)
    sh("git", "rebase", "main", cwd=tree)


def test_a_test_that_also_fails_without_the_change(ops, sup, task, tree, runner, capsys):
    before(ops, tree, "one")
    ops.store.set("task", task, automerge=1)
    q = ops.request_push(task, request())
    assert payload(ops, q)["automatic"]
    suite.test_next(ops)
    [card] = view(ops, sup, task)["items"]  # nobody has seen it, so it asks
    assert card["push"]["failed_before"] == ["one"] and card["push"]["checks"] == ["Lint"]
    assert "also without this change" in card["push"]["review_reason"]
    cli.show_item(ops.store, ops.store.item(q))
    assert "Fails also without this change: one" in capsys.readouterr().out
    assert len(out("git", "worktree", "list", cwd=tree).splitlines()) == 2


def test_one_new_failure_beside_an_old_one_counts(ops, task, tree, runner):
    before(ops, tree, "one")
    add(tree, "failing", "one\ntwo\n")
    q = ops.request_push(task, request())
    suite.test_next(ops)
    assert ops.store.item(q)["state"] == "withdrawn"


@pytest.mark.parametrize("why", ["many", "no names", "no setting", "old code"])
def test_an_unclear_failure_counts(ops, task, tree, runner, monkeypatch, why):
    if why == "many":
        monkeypatch.setattr(suite, "MOST_AGAIN", 1)
        runner.once.write_text("one\ntwo\n")
    elif why == "no names":
        configure(ops, test=["false"])
    elif why == "no setting":
        configure(ops, retest="", failed="")
        runner.once.write_text("one\n")
    else:
        before(ops, tree, "one")
        configure(ops, setup=["false"])
    q = ops.request_push(task, request())
    suite.test_next(ops)
    assert ops.store.item(q)["state"] == "withdrawn"


@pytest.mark.parametrize(
    ("test", "says"),
    [("touch report.txt", "commands left it"), ("git commit -q --allow-empty -m x", "moved")],
)
def test_the_tests_must_leave_the_work_as_it_was(ops, task, tree, test, says):
    configure(ops, test=[test])
    ops.request_push(task, request())
    suite.test_next(ops)
    assert says in ops.store.pending(task)[0]["body"]


def background(ops):
    """`suite.test_next` in a thread, as in `cabana serve`."""
    own = type(ops)(ops.cfg, Store(ops.cfg.home / "cabana.db"), ops.runner)
    t = threading.Thread(target=suite.test_next, args=(own,))
    t.start()
    return t


def until(true):
    end = time.monotonic() + 20
    while not true():
        assert time.monotonic() < end
        time.sleep(0.05)


def test_asking_for_changes_stops_the_run(ops, task, tree, tmp_path):
    pid = tmp_path / "pid"
    configure(ops, test=[f"sleep 60 & echo $! > {pid}; wait"])
    q = ops.request_push(task, request())
    run = background(ops)
    until(lambda: pid.exists() and pid.read_text().strip())
    assert payload(ops, q)["tests"]["state"] == "running"
    ops.answer(q, "Make it blue")
    run.join(20)
    assert not run.is_alive() and payload(ops, q)["tests"]["state"] == "stopped"
    child = pid.read_text().strip()
    until(lambda: subprocess.run(["ps", "-p", child], check=False, capture_output=True).returncode)
    assert len(ops.store.pending(task)) == 1  # only your answer


def test_a_run_waits_for_other_tests(ops, task, runner):
    ops.request_push(task, request())
    with config.locked(ops.cfg.home, suite.LOCK):
        run = background(ops)
        time.sleep(0.5)
        assert not runner.log.exists()
    run.join(20)
    assert runner.runs() == [""]


def test_a_run_cut_off_by_a_restart_starts_again(ops, task, tree):
    configure(ops, test=["true"])
    q = ops.request_push(task, request())
    left = subprocess.Popen("sleep 61; true", shell=True, start_new_session=True)
    suite.note(ops.store, q, state="running", pid=left.pid, command="sleep 61")
    suite.test_next(ops)
    assert left.wait(20) and "Tests" in payload(ops, q)["checks"]


def test_a_command_over_the_limit_is_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(suite, "LIMIT", 0)
    with pytest.raises(suite.Failed, match="ran over"):
        suite.execute(tmp_path, "sleep 60")


def test_alone_runs_in_the_same_queue(tmp_path):
    (tmp_path / "home").mkdir()
    assert cli.alone(["--", "sh", "-c", "exit 3"]) == 3
    with pytest.raises(CabanaError, match="Say which"):
        cli.alone([])
    with pytest.raises(CabanaError, match="not found"):
        cli.alone(["no-such-command"])


@pytest.mark.parametrize(
    ("lines", "says"),
    [
        ('retest = "x {failed}"', "needs both"),
        ('retest = "x"\nfailed = "(a)"', "no {failed}"),
        ('retest = "x {failed}"\nfailed = "a"', "needs one group"),
        ('retest = "x {failed}"\nfailed = "("', "not a pattern"),
        ("retest = 3", "must be text"),
    ],
)
def test_the_settings_are_checked(tmp_path, lines, says):
    text = (config.REPO / "config.example.toml").read_text()
    with pytest.raises(CabanaError, match=says):
        config.parse(tmp_path, f'{text}\n[projects.web]\npath = "/web"\n{lines}\n')
