"""Approve without a remote: merge into the local base branch, in real repositories."""

import io
import json
import subprocess
import threading
from dataclasses import replace
from types import SimpleNamespace

import pytest
from conftest import sh
from fastapi.testclient import TestClient
from test_push import HOST, configure, out, request

from cabana import cli, local, notify, prompts
from cabana.config import CabanaError
from cabana.ops import Ops, diff_size
from cabana.runner.base import RunnerError, SessionStatus
from cabana.store import Store
from cabana.web.app import create_app, view

METHODS = ("squash", "merge", "rebase")
MESSAGE = "feat: add login\n\nAdds a login page."


@pytest.fixture(autouse=True)
def own_git_config(monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


def commit(cwd, message="change", author="t <t@example.com>", **files):
    for name, text in files.items():
        (cwd / name).write_text(text)
    sh("git", "add", "-f", *files, cwd=cwd)
    sh("git", "commit", "-m", message, "--author", author, cwd=cwd)
    return head(cwd)


def head(cwd, ref="HEAD"):
    return out("git", "rev-parse", ref, cwd=cwd)


def files(cwd, ref="main"):
    return out("git", "ls-tree", "--name-only", ref, cwd=cwd).split()


def subjects(cwd, ref="main"):
    return out("git", "log", "--format=%s", ref, cwd=cwd).splitlines()


def worktree(ops, task, path):
    ops.start(task)
    repo = ops.cfg.projects["app"].path
    sh("git", "worktree", "add", "-b", ops.store.task(task)["branch"], str(path), cwd=repo)
    return path


@pytest.fixture
def tree(ops, task, repo, tmp_path):
    """The started task's worktree, with two commits by someone else."""
    commit(repo, "base", shared="one\n")
    path = worktree(ops, task, tmp_path / "tree")
    commit(path, "first\n\nWhy.", "Ann <ann@example.com>", login="a\n")
    commit(path, "second", "Ann <ann@example.com>", login="a\nb\n")
    return path


def state_of(cwd):
    """All that a merge could touch: the commit, the index, and each file."""
    kept = {p.name: p.read_text() for p in cwd.iterdir() if p.is_file() and p.name != ".git"}
    return (
        head(cwd),
        out("git", "status", "--porcelain", "--ignored", cwd=cwd),
        out("git", "diff", "--cached", cwd=cwd),
        out("git", "stash", "list", cwd=cwd),
        kept,
    )


def finished(ops, task, q):
    t, item = ops.store.task(task), ops.store.item(q)
    return t["state"] == "done" and item["state"] == "answered" and t["pr_url"] is None


# what lands on the base branch


@pytest.mark.parametrize("moved", [False, True])
@pytest.mark.parametrize("method", METHODS)
def test_each_merge_setting(ops, task, tree, repo, method, moved):
    configure(ops, merge=method)
    if moved:
        commit(repo, "other work", other="x\n")
    base, tip = head(repo), head(tree)
    q = ops.request_push(task, request())
    said = ops.approve(q)
    new = head(repo)
    assert said == f"Merged into main as {new[:7]}." == ops.store.item(q)["answer"]
    assert finished(ops, task, q)
    assert files(repo) == ["login", *(["other"] if moved else []), "shared"]
    assert (repo / "login").read_text() == "a\nb\n"  # your folder is up to date
    assert out("git", "status", "--porcelain", cwd=repo) == ""
    message, author = (out("git", "log", "-1", f"--format={f}", cwd=repo) for f in ("%B", "%an"))
    parents = out("git", "log", "-1", "--format=%P", cwd=repo).split()
    if method == "squash":
        assert (message, author, parents) == (MESSAGE, "t", [base])
    elif method == "merge":
        assert (message, author, parents) == (MESSAGE, "t", [base, tip])
    else:
        assert subjects(repo) == [
            "second",
            "first",
            *(["other work"] if moved else []),
            "base",
            "x",
        ]
        assert author == "Ann" and out("git", "log", "--merges", cwd=repo) == ""
        assert out("git", "log", "-1", "--format=%B", "HEAD~1", cwd=repo) == "first\n\nWhy."
        assert (new == tip) is not moved
        dates = [out("git", "log", "-2", "--format=%ad", r, cwd=repo) for r in (new, tip)]
        assert dates[0] == dates[1]
    assert head(tree) == tip  # the task's branch stays


def test_rebase_skips_what_the_base_already_has(ops, task, tree, repo):
    configure(ops, merge="rebase")
    commit(tree, "third", extra="x\n")
    commit(repo, "third, by hand", extra="x\n")
    q = ops.request_push(task, request())
    ops.approve(q)
    assert subjects(repo) == ["second", "first", "third, by hand", "base", "x"]


def test_rebase_never_drops_what_a_merge_commit_holds(ops, task, tree, repo):
    configure(ops, merge="rebase")
    commit(repo, "other", other="x\n")
    sh("git", "merge", "--no-commit", "main", cwd=tree)
    commit(tree, "merge main", extra="only in the merge\n")
    commit(repo, "more", more="x\n")
    base = head(repo)
    q = ops.request_push(task, request())
    with pytest.raises(CabanaError, match="conflicts with main"):
        ops.approve(q)
    assert head(repo) == base and "git rebase main" in ops.store.item(q)["answer"]


def test_work_you_merged_by_hand_only_finishes_the_task(ops, task, tree, repo):
    q = ops.request_push(task, request())
    sh("git", "merge", "--squash", ops.store.task(task)["branch"], cwd=repo)
    sh("git", "commit", "-m", "by hand", cwd=repo)
    base = head(repo)
    ops.approve(q)
    assert head(repo) == base and finished(ops, task, q)


# where the base branch is


def test_base_checked_out_in_another_worktree(ops, task, tree, repo, tmp_path):
    sh("git", "switch", "-c", "mine", cwd=repo)
    linked = tmp_path / "linked"
    sh("git", "worktree", "add", str(linked), "main", cwd=repo)
    (repo / "shared").write_text("dirty, but not on main\n")
    before = state_of(repo)
    q = ops.request_push(task, request())
    ops.approve(q)
    assert finished(ops, task, q) and (linked / "login").exists()
    assert state_of(repo) == before


def test_base_checked_out_nowhere(ops, task, tree, repo):
    sh("git", "switch", "-c", "mine", cwd=repo)
    before = state_of(repo)
    q = ops.request_push(task, request())
    ops.approve(q)
    assert finished(ops, task, q) and files(repo) == ["login", "shared"]
    assert state_of(repo) == before
    assert not (repo / ".git/FETCH_HEAD").exists()


# your files are never lost


def refused(ops, q, places, match):
    """Approval fails, changes nothing anywhere, and tells the agent nothing."""
    before = [state_of(p) for p in places]
    with pytest.raises(CabanaError, match=match):
        ops.approve(q)
    assert [state_of(p) for p in places] == before
    item = ops.store.item(q)
    assert item["state"] == "open" and json.loads(item["payload"])["error"]
    assert ops.store.pending() == [] and ops.runner.sent == []
    assert ops.store.task(item["task_id"])["state"] == "active"


@pytest.mark.parametrize("autostash", ["false", "true"])
@pytest.mark.parametrize("kind", ["staged", "unstaged", "untracked", "ignored"])
def test_uncommitted_work_in_the_base_stops_the_merge(ops, task, tree, repo, kind, autostash):
    sh("git", "config", "merge.autostash", autostash, cwd=repo)
    if kind in ("staged", "unstaged"):
        (repo / "shared").write_text("mine\n")
        if kind == "staged":
            sh("git", "add", "shared", cwd=repo)
    else:
        (repo / "login").write_text("mine\n")
        if kind == "ignored":
            (repo / ".git/info/exclude").write_text("login\n")
    q = ops.request_push(task, request())
    match = "uncommitted changes in" if kind in ("staged", "unstaged") else "login"
    refused(ops, q, [repo, tree], match)
    if kind in ("staged", "unstaged"):
        sh("git", "checkout", "HEAD", "--", "shared", cwd=repo)
    else:
        (repo / "login").unlink()
    ops.approve(q)
    assert finished(ops, task, q) and "error" not in json.loads(ops.store.item(q)["payload"])
    assert subjects(repo) == ["feat: add login", "base", "x"]


def test_an_unrelated_untracked_file_does_not_block(ops, task, tree, repo):
    (repo / "notes").write_text("mine\n")
    q = ops.request_push(task, request())
    ops.approve(q)
    assert finished(ops, task, q) and (repo / "notes").read_text() == "mine\n"


def test_a_merge_in_progress_is_left_alone(ops, task, tree, repo):
    sh("git", "switch", "-c", "side", cwd=repo)
    commit(repo, "side", side="x\n")
    sh("git", "switch", "main", cwd=repo)
    sh("git", "merge", "--no-ff", "--no-commit", "side", cwd=repo)
    q = ops.request_push(task, request())
    refused(ops, q, [repo, tree], "uncommitted changes in")
    sh("git", "rm", "-q", "--cached", "side", cwd=repo)  # looks clean, but is still merging
    refused(ops, q, [repo, tree], "git merge")
    assert (repo / ".git/MERGE_HEAD").exists()


def test_a_rebase_in_progress_is_left_alone(ops, task, tree, repo):
    sh("git", "switch", "-c", "side", "HEAD~1", cwd=repo)
    commit(repo, "side", shared="two\n")
    sh("git", "switch", "main", cwd=repo)
    base = head(repo)
    with pytest.raises(Exception, match="rebase"):
        sh("git", "rebase", "side", cwd=repo)
    q = ops.request_push(task, request())
    refused(ops, q, [repo, tree], "git fetch")
    assert head(repo, "main") == base
    sh("git", "rebase", "--abort", cwd=repo)
    ops.approve(q)
    assert finished(ops, task, q)


def test_a_bisect_in_progress_is_left_alone(ops, task, tree, repo):
    commit(repo, "more", more="x\n")
    sh("git", "bisect", "start", "main", "main~2", cwd=repo)
    q = ops.request_push(task, request())
    refused(ops, q, [repo, tree], "git fetch")


def test_a_locked_base_branch_leaves_no_files_behind(ops, task, tree, repo):
    commit(tree, "third", shared="two\n")
    (repo / "notes").write_text("mine\n")
    lock = repo / ".git/refs/heads/main.lock"
    lock.write_text("")
    q = ops.request_push(task, request())
    refused(ops, q, [repo, tree], "git merge: .*File exists")
    lock.unlink()
    ops.approve(q)
    assert finished(ops, task, q) and (repo / "shared").read_text() == "two\n"


def test_files_a_failed_merge_cannot_undo_are_named_as_such(ops, task, tree, repo):
    commit(tree, "attributes", **{".gitattributes": "big filter=big\n", "big": "x\n"})
    q, base = ops.request_push(task, request()), head(repo)
    sh("git", "config", "filter.big.smudge", "false", cwd=repo)
    sh("git", "config", "filter.big.required", "true", cwd=repo)
    with pytest.raises(CabanaError, match="unfinished merge left changed files"):
        ops.approve(q)
    assert head(repo) == base and ops.store.item(q)["state"] == "open"


def test_squash_in_the_branch_config_does_not_matter(ops, task, tree, repo):
    sh("git", "config", "branch.main.mergeoptions", "--squash", cwd=repo)
    q = ops.request_push(task, request())
    ops.approve(q)
    assert finished(ops, task, q) and out("git", "status", "--porcelain", cwd=repo) == ""


def test_rebase_keeps_messages_in_any_log_encoding(ops, task, tree, repo):
    configure(ops, merge="rebase")
    sh("git", "config", "i18n.logOutputEncoding", "ISO-8859-1", cwd=repo)
    commit(tree, "café", extra="x\n")
    commit(repo, "other", other="x\n")
    q = ops.request_push(task, request())
    ops.approve(q)
    said = out("git", "log", "-1", "--format=%s", "--encoding=UTF-8", cwd=repo)
    assert finished(ops, task, q) and said == "café"


def test_missing_base_branch_is_not_created(ops, task, tree, repo):
    q = ops.request_push(task, request())
    sh("git", "branch", "-m", "main", "trunk", cwd=repo)
    refused(ops, q, [repo, tree], "Branch main does not exist in")
    assert out("git", "branch", "--list", "main", cwd=repo) == ""


# conflicts


@pytest.mark.parametrize("method", METHODS)
def test_a_conflict_goes_to_the_agent(ops, task, tree, repo, sup, method):
    configure(ops, merge=method)
    commit(tree, "third", shared="theirs\n")
    commit(repo, "mine", shared="mine\n")
    q = ops.request_push(task, request())
    before = [state_of(p) for p in (repo, tree)]
    with pytest.raises(CabanaError, match=r"Not merged\. It conflicts with main in shared\."):
        ops.approve(q)
    assert [state_of(p) for p in (repo, tree)] == before
    assert ops.store.open_items() == [] and ops.store.task(task)["state"] == "active"
    sup.tick()
    [(_, sent)] = ops.runner.sent
    how = "rebase" if method == "rebase" else "merge"
    assert "was not merged" in sent and f"git {how} main" in sent and "shared" in sent
    # the agent resolves it on its own branch
    with pytest.raises(Exception, match=how):
        sh("git", how, "main", cwd=tree)
    (tree / "shared").write_text("both\n")
    sh("git", "add", ".", cwd=tree)
    sh("git", "-c", "core.editor=true", how, "--continue", cwd=tree)
    q = ops.request_push(task, request())
    ops.approve(q)
    assert finished(ops, task, q) and (repo / "shared").read_text() == "both\n"


# approvals


def test_a_commit_after_the_request_voids_the_approval(ops, task, tree, repo):
    q, base = ops.request_push(task, request()), head(repo)
    commit(tree, "sneaky", sneaky="x\n")
    with pytest.raises(CabanaError, match="Not merged. The branch moved"):
        ops.approve(q)
    assert head(repo) == base and "moved from" in ops.store.pending()[0]["body"]


def test_retry_after_a_crash_never_merges_twice(ops, task, tree, repo, monkeypatch):
    q = ops.request_push(task, request())
    with monkeypatch.context() as m:
        m.setattr(ops, "_finish", lambda _: (_ for _ in ()).throw(KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            ops.approve(q)
    landed = head(repo)
    assert ops.store.item(q)["state"] == "open" and files(repo) == ["login", "shared"]
    last = commit(repo, "rewrite", login="something else\n")  # would now conflict
    assert ops.approve(q) == f"Merged into main as {landed[:7]}."
    assert head(repo) == last and finished(ops, task, q)


def test_retry_after_a_crash_right_after_the_base_moved(ops, task, tree, repo, monkeypatch):
    q, move = ops.request_push(task, request()), local.move

    def crash(*args):
        move(*args)
        raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(local, "move", crash)
        with pytest.raises(KeyboardInterrupt):
            ops.approve(q)
    last = commit(repo, "rewrite", login="something else\n")
    ops.approve(q)
    assert head(repo) == last and finished(ops, task, q)


def test_changes_asked_for_after_a_crash_say_it_was_merged(ops, task, tree, repo, monkeypatch):
    q = ops.request_push(task, request())
    with monkeypatch.context() as m:
        m.setattr(ops, "_finish", lambda _: (_ for _ in ()).throw(KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            ops.approve(q)
    ops.answer(q, "Make it blue.")
    first, second = [m["body"] for m in ops.store.pending(task)]
    assert "Make it blue." in first
    assert f"already merged into main as {head(repo)[:7]}" in second and "git merge main" in second


@pytest.mark.parametrize("step", ["build", "move"])
def test_changes_asked_for_during_the_merge_win(ops, task, tree, repo, monkeypatch, step):
    q, base, real = ops.request_push(task, request()), head(repo), getattr(local, step)

    def meanwhile(*args):
        result = real(*args)
        ops.answer(q, "Make it blue.")
        return result

    monkeypatch.setattr(local, step, meanwhile)
    with pytest.raises(CabanaError, match="answered"):
        ops.approve(q)
    item = ops.store.item(q)
    assert item["answer"] == "Make it blue." and "error" not in json.loads(item["payload"])
    assert ops.store.task(task)["state"] == "active"
    assert (head(repo) == base) is (step == "build")
    told = "".join(m["body"] for m in ops.store.pending(task))
    assert ("already merged into main" in told) is (step == "move")


def test_marked_done_during_the_merge_sends_nothing(ops, task, tree, repo, monkeypatch):
    q, move = ops.request_push(task, request()), local.move

    def meanwhile(*args):
        move(*args)
        ops.done(task, force=True)

    monkeypatch.setattr(local, "move", meanwhile)
    with pytest.raises(CabanaError, match="Merged into main"):
        ops.approve(q)
    assert ops.store.pending(task) == [] and ops.store.task(task)["state"] == "done"


def test_a_built_commit_that_git_cleaned_up_is_built_again(ops, task, tree, repo):
    q = ops.request_push(task, request())
    payload = json.loads(ops.store.item(q)["payload"]) | {"landed": "1" * 40}
    ops.store.set("item", q, payload=json.dumps(payload))
    ops.approve(q)
    assert finished(ops, task, q) and files(repo) == ["login", "shared"]


def together(ops, *items):
    """Approve at the same moment, each with its own database connection like the web app."""
    gate, results = threading.Barrier(len(items)), []

    def approve(q):
        own = Ops(ops.cfg, Store(ops.cfg.home / "cabana.db"), ops.runner)
        gate.wait()
        try:
            results.append(own.approve(q))
        except CabanaError as e:
            results.append(str(e))

    threads = [threading.Thread(target=approve, args=(q,)) for q in items]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    return sorted(results)


def test_two_approvals_of_one_request_merge_once(ops, task, tree, repo):
    q = ops.request_push(task, request())
    said = together(ops, q, q)
    assert said[0].startswith("Merged into main") and "already answered" in said[1]
    assert subjects(repo) == ["feat: add login", "base", "x"]


def test_two_tasks_approved_together_both_land(ops, task, tree, repo, tmp_path):
    other = ops.store.new_task("Add logout", "app", name="Logout")
    commit(worktree(ops, other, tmp_path / "other"), logout="x\n")
    items = [ops.request_push(t, request(title=f"feat: {t}")) for t in (task, other)]
    said = together(ops, *items)
    assert all(s.startswith("Merged into main") for s in said)
    assert files(repo) == ["login", "logout", "shared"]
    assert sorted(subjects(repo)[:2]) == [f"feat: {task}", f"feat: {other}"]


def test_the_chat_closes(ops, task, tree):
    q = ops.request_push(task, request())
    ops.runner.sessions["s1"] = SessionStatus.WORKING
    ops.approve(q)
    s = ops.store.session(task)
    assert ops.runner.sessions["s1"] is SessionStatus.STOPPED
    assert s["closed_at"] and not s["turn_open"] and not ops.watched(ops.store.task(task))


def test_runner_outage_does_not_undo_a_merge(ops, task, tree):
    q = ops.request_push(task, request())
    ops.runner.status = lambda: (_ for _ in ()).throw(RunnerError("ao is down"))
    ops.approve(q)
    assert finished(ops, task, q)
    assert "ao is down" in ops.store.events(task, "chat")[-1]["body"]


# with a remote, or unsure


def test_the_extra_text_ends_the_commit_message(ops, task, tree, repo):
    ops.approve(ops.request_push(task, request(description_extra="Ticket: ABC-12")))
    said = subprocess.check_output(["git", "log", "-1", "--format=%B"], cwd=repo, text=True)
    assert said.strip().endswith("Adds a login page.\n\nTicket: ABC-12")


def test_a_remote_of_any_name_never_merges(ops, task, tree, repo, monkeypatch):
    monkeypatch.setattr(cli.forge, "forge_for", lambda p: SimpleNamespace(find_pr=lambda b: None))
    sh("git", "remote", "add", "upstream", "/nowhere", cwd=repo)
    q, base = ops.request_push(task, request()), head(repo)
    assert "local" not in json.loads(ops.store.item(q)["payload"])
    with pytest.raises(CabanaError, match="git push"):
        ops.approve(q)
    assert head(repo) == base


def test_unreadable_remotes_never_merge(ops, task, tree, repo, monkeypatch):
    q, base = ops.request_push(task, request()), head(repo)

    def broken(_):
        raise CabanaError("git remote: broken")

    monkeypatch.setattr(local, "no_remote", broken)
    with pytest.raises(CabanaError, match="broken"):
        ops.approve(q)
    assert head(repo) == base and ops.store.item(q)["state"] == "open"


def test_a_remote_added_after_the_request_is_refused_once(ops, task, tree, repo, monkeypatch):
    monkeypatch.setattr(cli.forge, "forge_for", lambda p: SimpleNamespace(find_pr=lambda b: None))
    q, base = ops.request_push(task, request()), head(repo)
    sh("git", "remote", "add", "origin", "/nowhere", cwd=repo)
    with pytest.raises(CabanaError, match="approve again"):
        ops.approve(q)
    with pytest.raises(CabanaError, match="git push"):
        ops.approve(q)
    assert head(repo) == base


def test_a_changed_base_branch_is_refused_once(ops, task, tree, repo):
    q, base = ops.request_push(task, request()), head(repo)
    sh("git", "branch", "dev", cwd=repo)
    configure(ops, base="dev")
    with pytest.raises(CabanaError, match="approve again"):
        ops.approve(q)
    ops.approve(q)
    assert head(repo) == base and files(repo, "dev") == ["login", "shared"]


def test_size_is_measured_against_the_right_base(ops, tree, repo):
    old = head(repo)
    sh("git", "update-ref", "refs/remotes/origin/main", head(tree, "HEAD~1"), cwd=repo)
    assert head(repo) == old
    assert diff_size(tree, "main")["added"] == 1  # with a remote, as before
    assert diff_size(tree, "main", True)["added"] == 2


# what you and the agents see


def test_card_status_and_failure(ops, task, tree, repo, sup, monkeypatch):
    q = ops.request_push(task, request(before_merge="Run `migrate`."))
    state = view(ops, sup)
    push = state["items"][0]["push"]
    assert push["local"] == "main" and "migrate" in push["before_merge"]
    assert state["tasks"][0]["line"] == "Approve merge"
    shown = []
    monkeypatch.setattr(notify, "attempt", lambda cmd: shown.append(cmd))
    notify.notify(ops.store.item(q), ops.store.task(task), 1)
    assert "\u200bApprove merge" in shown[0]
    (repo / "shared").write_text("mine\n")
    web = TestClient(create_app(sup), base_url=HOST, headers={"Origin": HOST})
    r = web.post(f"/api/items/{q}/approve")
    assert r.status_code == 409 and "uncommitted changes" in r.json()["detail"]
    assert view(ops, sup)["items"][0]["failed"] == "Merge failed"
    sh("git", "checkout", "shared", cwd=repo)
    state = web.post(f"/api/items/{q}/approve?task={task}").json()
    assert state["items"] == [] and state["tasks"][0]["line"] == "Done"  # no second card
    assert state["detail"]["decisions"][0]["card"]["answer"].startswith("Merged into main as ")


def test_command_line(ops, task, tree, repo, monkeypatch, capsys):
    monkeypatch.delenv("AO_SESSION_ID", raising=False)
    monkeypatch.setattr(cli.config, "load", lambda: ops.cfg)
    monkeypatch.setattr(cli, "BothRunners", lambda _: ops.runner)
    monkeypatch.setattr("sys.stdin", io.StringIO(request(before_merge="Migrate.")))

    def run(*args):
        cli.run(cli.parser().parse_args(args))
        return capsys.readouterr().out

    assert "The user approves and cabana merges." in run("request-push", f"T{task}")
    [q] = ops.store.open_items()
    (repo / "shared").write_text("mine\n")
    with pytest.raises(CabanaError, match="uncommitted"):
        run("approve", f"Q{q['id']}")
    shown = run("show", f"T{task}")
    for text in ("Merge failed:", "Merges into local main", "Do this before you approve: Migrate."):
        assert text in shown
    sh("git", "checkout", "shared", cwd=repo)
    said = run("approve", f"Q{q['id']}")
    assert said == f"Merged into main as {head(repo)[:7]}.\nT{task} is done.\n"


def test_subagents_compare_with_the_local_base(ops, task, repo, tmp_path):
    def brief():
        project = ops.cfg.project("app")
        return prompts.subagent(
            ops.store, task, ops.files(task).role("reviewer"), project, tmp_path, "Job"
        )

    assert "`git diff main...HEAD`" in brief()
    sh("git", "remote", "add", "origin", "/nowhere", cwd=repo)
    assert "`git diff origin/main...HEAD`" in brief()


def test_doctor_checks_the_base_branch_instead_of_the_forge(ops, repo, monkeypatch, capsys):
    def no_forge(_):
        raise CabanaError("asked the forge")

    monkeypatch.setattr(cli.forge, "forge_for", no_forge)
    monkeypatch.setattr(cli.service, "loaded", lambda: False)
    cfg = ops.cfg
    cfg.projects["old"] = replace(cfg.projects["app"], name="old", base="gone")
    cfg.projects["missing"] = replace(cfg.projects["app"], name="missing", path=repo / "missing")
    cli.doctor(cfg)
    said = capsys.readouterr().out
    assert "ok    app can merge into local main" in said
    assert "FAIL  old can merge into local gone (Branch gone does not exist" in said
    assert "missing can reach github.com (asked the forge)" in said
    sh("git", "remote", "add", "origin", "/nowhere", cwd=repo)
    cli.doctor(cfg)
    assert "app can reach github.com (asked the forge)" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("status", "line"),
    [
        ("authorized", "ok    claude-code is installed and logged in (its model"),
        (
            "configured",
            "ok    claude-code is installed and logged in (login not verified, its model",
        ),
        ("unknown", "FAIL  claude-code is installed and logged in (its model"),
    ],
)
def test_doctor_reads_the_login_status(ops, tmp_path, monkeypatch, capsys, status, line):
    tools = tmp_path / "tools"
    tools.mkdir()
    listed = json.dumps({"supported": [{"id": "claude-code", "authStatus": status}]})
    (tools / "ao").write_text(f"#!/bin/sh\necho '{listed}'\n")
    (tools / "ao").chmod(0o755)
    monkeypatch.setenv("PATH", str(tools), prepend=":")
    monkeypatch.setattr(cli.service, "loaded", lambda: False)
    cfg = ops.cfg
    cfg.projects["app"] = replace(cfg.projects["app"], harness="claude-code")
    cli.doctor(cfg)
    assert line in capsys.readouterr().out
