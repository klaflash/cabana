"""Request, approve and push, against a real local remote and a fake gh or glab."""

import json
import os
import shutil
import subprocess
from dataclasses import replace

import pytest
from conftest import sh
from fastapi.testclient import TestClient
from test_cabana import question

from cabana import cli, gate
from cabana.config import CabanaError
from cabana.runner.base import RunnerError, SessionStatus
from cabana.web.app import create_app, view
from cabana.worktree import CODEX, CODEX_RULES, DENY, NO_PUSH, block_push

HOST = "http://127.0.0.1:4317"
PR = "https://example.com/pull/7"


def out(*args, cwd):
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def request(**changes):
    q = {"title": "feat: add login", "brief": "Adds a login page.", "summary": "Built."}
    q |= {"risks": [], "decided": [], "try_it": "Open `/login`."}
    return json.dumps(q | changes)


def configure(ops, **changes):
    ops.cfg.projects["app"] = replace(ops.cfg.projects["app"], **changes)


@pytest.fixture
def remote(repo, tmp_path):
    path = tmp_path / "remote.git"
    sh("git", "init", "--bare", "-b", "main", str(path), cwd=tmp_path)
    sh("git", "remote", "add", "origin", str(path), cwd=repo)
    sh("git", "push", "origin", "main", cwd=repo)
    return path


@pytest.fixture
def tree(ops, task, repo, remote, tmp_path):
    """The started task's worktree, with one commit."""
    configure(ops, lint=["true"])
    ops.start(task)
    path = tmp_path / "tree"
    sh("git", "worktree", "add", "-b", ops.store.task(task)["branch"], str(path), cwd=repo)
    (path / "login.txt").write_text("a\nb\n")
    sh("git", "add", ".", cwd=path)
    sh("git", "commit", "-m", "login", cwd=path)
    return path


@pytest.fixture
def host(tmp_path, monkeypatch):
    """Fake gh and glab. Returns a function that sets what `create` does, and has `.calls()`."""
    folder = tmp_path / "forge"
    folder.mkdir()
    for name in ("gh", "glab"):
        exe = folder / name
        exe.write_text(
            f'#!/bin/sh\ncase "$*" in *--input=-) body=$(cat);; esac\n'
            f'printf "%s\\n" "{name} $* $body" >> "{folder}/calls"\n'
            'case "$*" in\n'
            f'*=GET*) cat "{folder}/found";;\n'
            f'*pulls/7*|*merge_requests/7*) . "{folder}/edit"; echo "{{}}";;\n'
            f'*=POST*) . "{folder}/create";;\nesac\n'
        )
        exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}:/usr/bin:/bin")

    def create(script):
        (folder / "create").write_text(script)

    create(CREATED)
    (folder / "found").write_text("[]")
    # It notes the branches on the server, to show whether the push came first.
    (folder / "edit").write_text(f'git ls-remote --heads origin >> "{folder}/calls"')
    create.edit = lambda script: (folder / "edit").write_text(script)
    create.found = lambda found: (folder / "found").write_text(json.dumps(found))
    create.calls = lambda: (folder / "calls").read_text().splitlines()
    return create


CREATED = f"""echo '{json.dumps({"html_url": PR, "web_url": PR})}'"""


def pushed(remote, ops, task):
    return out("git", "branch", "--list", ops.store.task(task)["branch"], cwd=remote) != ""


@pytest.mark.parametrize(
    ("forge", "expected"),
    [
        (
            "github",
            (
                "gh api --hostname=github.com --method=POST repos/{{owner}}/{{repo}}/pulls --input=- "
                '{{"head": "{b}", "base": "main", "title": "feat: add login", "body": "Adds'
            ),
        ),
        (
            "gitlab",
            (
                "glab api --method=POST projects/:id/merge_requests --input=- "
                '{{"source_branch": "{b}", "target_branch": "main", "title": "feat: add'
            ),
        ),
    ],
)
def test_approval_pushes_that_commit_and_opens_a_pr(ops, task, tree, remote, host, forge, expected):
    configure(ops, forge=forge)
    q = ops.request_push(task, request())
    assert ops.store.session(task)["turn_open"] == 0
    assert not pushed(remote, ops, task)
    assert ops.approve(q) == PR
    branch = ops.store.task(task)["branch"]
    assert out("git", "rev-parse", branch, cwd=remote) == out("git", "rev-parse", "HEAD", cwd=tree)
    assert any(c.startswith(expected.format(b=branch)) for c in host.calls())
    t = ops.store.task(task)
    assert (t["pr_url"], t["state"]) == (PR, "active")
    assert ops.store.links(task)[0]["url"] == PR
    assert ops.runner.sessions["s1"] is SessionStatus.STOPPED
    assert ops.runner.sent == []
    with pytest.raises(CabanaError, match="already"):
        ops.approve(q)


def test_a_quick_test_run_still_counts_as_a_step(ops, task, tree):
    ops.request_push(task, request())  # over before `cabana serve` looks
    assert [e["body"] for e in ops.store.events(task, "stage")] == ["Run lint"]


def test_commit_after_the_request_voids_the_approval(ops, task, tree, remote, host, sup):
    q = ops.request_push(task, request())
    sh("git", "commit", "--allow-empty", "-m", "sneaky", cwd=tree)
    with pytest.raises(CabanaError, match="Not pushed"):
        ops.approve(q)
    assert not pushed(remote, ops, task)
    sup.tick()
    assert "request-push" in ops.runner.sent[0][1] and "moved from" in ops.runner.sent[0][1]
    assert ops.store.open_items() == []


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({"title": "x" * 81}, "title"),
        ({"title": "a\nb"}, "title"),
        ({"brief": "word " * 41}, "brief"),
        ({"risks": ["word " * 21]}, "risks 1 is 21 words"),
        ({"try_it": "word " * 21}, "try_it is 21 words"),
        ({"try_it": "a\nb"}, "try_it must be one line"),
        ({"try_it": None}, "Every value must be text"),
        ({"decided": None}, "decided must be"),
        ({"summary": " "}, "summary"),
        ({"brief": 5}, "text"),
    ],
)
def test_bad_request_is_rejected(ops, task, tree, changes, error):
    with pytest.raises(CabanaError, match=error):
        ops.request_push(task, request(**changes))
    assert ops.store.open_items() == [] and ops.store.task(task)["summary"] == ""


def test_try_it_is_required_and_kept(ops, task, tree):
    old = {k: v for k, v in json.loads(request()).items() if k != "try_it"}
    with pytest.raises(CabanaError, match=r"KeyError: 'try_it'(.|\n)*if nothing to try"):
        ops.request_push(task, json.dumps(old))
    for said, kept in ((" Open `/login`.\n", "Open `/login`."), ("", "")):
        q = ops.request_push(task, request(try_it=said))
        assert json.loads(ops.store.item(q)["payload"])["try_it"] == kept


def test_request_needs_clean_passing_work(ops, task, tree):
    (tree / "wip.txt").write_text("x")
    with pytest.raises(CabanaError, match=r"uncommitted(.|\n)*wip.txt"):
        ops.request_push(task, request())
    (tree / "wip.txt").unlink()
    configure(ops, lint=["echo 3 broken; exit 1"])
    with pytest.raises(CabanaError, match="3 broken"):
        ops.request_push(task, request())
    configure(ops, lint=["touch report.txt"])
    with pytest.raises(CabanaError, match="commands left it"):
        ops.request_push(task, request())
    (tree / "report.txt").unlink()
    configure(ops, lint=["git commit -q --allow-empty -m x"])
    with pytest.raises(CabanaError, match="moved during"):
        ops.request_push(task, request())
    configure(ops, lint=[])
    sh("git", "reset", "--hard", "origin/main", cwd=tree)
    with pytest.raises(CabanaError, match="changes nothing"):
        ops.request_push(task, request())
    assert ops.store.open_items() == []


@pytest.mark.parametrize("passes", [True, False])
def test_the_test_run_is_recorded_while_it_lasts(ops, task, tree, monkeypatch, passes):
    during = []

    def check(tree, command, env):
        during.append(ops.store.session(task)["checks_pid"])
        if not passes:
            raise CabanaError("failed")

    monkeypatch.setattr("cabana.ops.run_check", check)
    if passes:
        ops.request_push(task, request())
    else:
        with pytest.raises(CabanaError, match="failed"):
            ops.request_push(task, request())
    assert during and set(during) == {os.getpid()}
    assert ops.store.session(task)["checks_pid"] is None


def test_failed_pr_retries_only_the_pr(ops, task, tree, remote, host, sup):
    host("echo HTTP 502 >&2; exit 1")
    q = ops.request_push(task, request())
    with pytest.raises(CabanaError, match="502"):
        ops.approve(q)
    state = view(ops, sup)
    push = state["items"][0]["push"]
    assert (state["items"][0]["failed"], push["pushed"]) == ("PR failed", True) and "502" in push[
        "error"
    ]
    assert (state["tasks"][0]["status"], state["tasks"][0]["line"]) == ("stopped", "PR failed")
    sh("git", "remote", "set-url", "origin", "/nowhere", cwd=ops.cfg.projects["app"].path)
    host(CREATED)
    assert ops.approve(q) == PR  # a second push would fail


def test_failed_push_can_be_retried(ops, task, tree, remote, host, sup):
    path = ops.cfg.projects["app"].path
    sh("git", "remote", "set-url", "origin", "/nowhere", cwd=path)
    q = ops.request_push(task, request())
    with pytest.raises(CabanaError, match="git push"):
        ops.approve(q)
    assert view(ops, sup)["items"][0]["failed"] == "Push failed"
    sh("git", "remote", "set-url", "origin", str(remote), cwd=path)
    assert ops.approve(q) == PR


@pytest.mark.parametrize(
    ("forge", "key", "expected"),
    [
        (
            "github",
            "html_url",
            (
                "gh api --hostname=github.com --method=PATCH repos/{owner}/{repo}/pulls/7 --input=- "
                '{"title": "feat: add login", "body": "Adds a login page."}'
            ),
        ),
        (
            "gitlab",
            "web_url",
            (
                "glab api --method=PUT projects/:id/merge_requests/7 --input=- "
                '{"title": "feat: add login", "description": "Adds a login page."}'
            ),
        ),
    ],
)
def test_open_pr_is_reused_with_the_new_text(ops, task, tree, remote, host, forge, key, expected):
    configure(ops, forge=forge)
    host("exit 1")
    host.found([{key: PR}])
    assert ops.approve(ops.request_push(task, request())) == PR
    calls = host.calls()
    assert expected in calls and pushed(remote, ops, task)
    # Checks can read the text as it was at the push, so it changes first.
    assert not any(ops.store.task(task)["branch"] in c for c in calls[calls.index(expected) + 1 :])


def test_nothing_is_pushed_if_the_open_pr_keeps_its_old_text(ops, task, tree, remote, host):
    host.found([{"html_url": PR}])
    host.edit("echo HTTP 502 >&2; exit 1")
    q = ops.request_push(task, request())
    with pytest.raises(CabanaError, match="502"):
        ops.approve(q)
    assert not pushed(remote, ops, task)
    host.edit("")
    assert ops.approve(q) == PR and pushed(remote, ops, task)


def test_runner_outage_does_not_undo_an_approval(ops, task, tree, remote, host):
    q = ops.request_push(task, request())
    ops.runner.down = True
    assert ops.approve(q) == PR
    assert ops.store.item(q)["state"] == "answered" and ops.store.task(task)["pr_url"] == PR


def test_task_stays_open_for_fixes_after_the_pr(ops, task, tree, remote, host, sup):
    q = ops.request_push(task, request())
    ops.followup(q, "What could break?")  # never answered, and must not reopen the chat
    ops.approve(q)
    sup.tick()

    def line():
        return view(ops, sup)["tasks"][0]["line"]

    assert ops.runner.sent == [] and ops.runner.sessions["s1"] is SessionStatus.STOPPED
    assert line() == "PR open"
    ops.resume(task)
    assert ops.runner.sent == [] and line() == "PR open"
    ops.runner.sessions["s1"] = SessionStatus.WORKING
    sup.tick()
    assert line() == "Working"
    sh("git", "commit", "--allow-empty", "-m", "review fix", cwd=tree)
    host.found([{"html_url": PR}])
    ops.approve(ops.request_push(task, request()))
    branch = ops.store.task(task)["branch"]
    assert out("git", "rev-parse", branch, cwd=remote) == out("git", "rev-parse", "HEAD", cwd=tree)
    ops.done(task)
    assert line() == "Done"


def test_browser_shows_the_facts_and_approves(ops, task, tree, remote, host, sup):
    web = TestClient(create_app(sup), base_url=HOST, headers={"Origin": HOST})
    ops.store.event(task, "decided", "Kept it simple")
    ops.ask(task, question())
    q = ops.request_push(task, request(risks=["Not tried on a `phone`"]))
    [item] = view(ops, sup)["items"]  # the older question is withdrawn
    assert item["title"] == "feat: add login"
    commit = out("git", "rev-parse", "HEAD", cwd=tree)[:7]
    assert item["push"] == {
        "base": "main",
        "automerge": False,
        "lost": None,
        "review_reason": None,
        "approved_as": None,
        "checks": ["Lint"],
        "testing": None,
        "flaky": [],
        "failed_before": [],
        "files": 1,
        "added": 2,
        "removed": 0,
        "commit": commit,
        "pushed": False,
        "local": None,
        "repo": None,
        "more": False,
        "automatic": False,
        "before_merge": None,
        "description_extra": None,
        "error": None,
        "ruling": None,
        "proof": None,
        "undone": False,
        "steps_checked": [],
        "skipped": [],
        "tests_changed": [],
        "pipeline_changed": [],
        "partial": False,
    }
    assert item["decided"] == [{"code": "D1", "html": "Kept it simple"}]
    assert item["risks"] == [{"code": "R1", "html": "Not tried on a <code>phone</code>"}]
    state = web.post(f"/api/items/{q}/approve?task={task}").json()
    assert state["items"] == [] and state["detail"]["pr_url"] == PR


def test_the_pull_request_lists_the_risks(ops, task, tree, remote, host):
    ops.approve(
        ops.request_push(task, request(risks=["Slow on old phones"], major_risks=["Opens all"]))
    )
    calls = "\n".join(host.calls())
    body = "Adds a login page.\n\nRisks:\n- Opens all\n- Slow on old phones"
    assert json.dumps({"body": body})[1:-2] in calls  # more follows
    assert "major" not in calls.lower()


@pytest.mark.parametrize("risks", [[], ["Slow"]])
def test_the_pull_request_gets_the_text_that_the_project_requires(
    ops, task, tree, remote, host, sup, capsys, risks
):
    extra = "Ticket: ABC-12\n" + "word " * 50 + "end"  # the brief's limit does not count
    q = ops.request_push(task, request(risks=risks, description_extra=f"\n{extra}\n"))
    [card] = view(ops, sup)["items"]
    assert card["push"]["description_extra"] == extra and "Ticket" not in card["brief"]
    cli.show_item(ops.store, ops.store.item(q))
    assert f"Also in the description:\n{extra}" in capsys.readouterr().out
    ops.approve(q)
    before = "Adds a login page.\n\n" + ("Risks:\n- Slow\n\n" if risks else "")
    assert json.dumps({"body": f"{before}{extra}"})[1:-1] in "\n".join(host.calls())


def test_the_extra_text_must_be_text(ops, task, tree):
    with pytest.raises(CabanaError, match="must be text"):
        ops.request_push(task, request(description_extra=["Ticket: ABC-12"]))
    q = ops.request_push(task, request(description_extra=" "))
    assert "description_extra" not in json.loads(ops.store.item(q)["payload"])


def test_requested_changes_reach_the_agent(ops, task, tree, sup):
    q = ops.request_push(task, request())
    ops.answer(q, "Rename the button")
    sup.tick()
    assert (
        "was not pushed" in ops.runner.sent[0][1] and "Rename the button" in ops.runner.sent[0][1]
    )


def test_agent_cannot_approve(ops, task, tree, monkeypatch):
    q = ops.request_push(task, request())
    monkeypatch.setenv("CABANA_HOME", str(ops.cfg.home))
    monkeypatch.setenv("CABANA_CHAT_ID", "s1")
    with pytest.raises(CabanaError, match="for the user"):
        cli.run(cli.parser().parse_args(["approve", f"Q{q}"]))


# the push block


def test_push_block_is_invisible_to_git_and_keeps_other_settings(tree):
    path = tree / ".cursor/cli.json"
    path.parent.mkdir()
    path.write_text('{"permissions": {"allow": ["Shell(ls)"], "deny": ["Shell(rm)"]}}')
    assert block_push(tree)
    permissions = json.loads(path.read_text())["permissions"]
    assert permissions == {"allow": ["Shell(ls)"], "deny": ["Shell(rm)", *DENY[".cursor/cli.json"]]}
    claude = json.loads((tree / ".claude/settings.local.json").read_text())
    assert "Bash(git push *)" in claude["permissions"]["deny"]
    assert (tree / CODEX_RULES).read_text() == CODEX
    assert out("git", "status", "--porcelain", cwd=tree) == ""
    assert not block_push(tree)


def test_push_block_refuses_your_checkout_and_tracked_files(repo, tree):
    with pytest.raises(CabanaError, match="your own checkout"):
        block_push(repo)
    (tree / ".cursor").mkdir()
    (tree / ".cursor/cli.json").write_text("{}")
    sh("git", "add", "-f", ".", cwd=tree)
    with pytest.raises(CabanaError, match="tracks"):
        block_push(tree)


def test_an_agents_environment_stops_every_push(tree, remote, monkeypatch):
    for k, v in NO_PUSH.items():
        monkeypatch.setenv(k, v)
    url = out("git", "remote", "get-url", "origin", cwd=tree).strip()
    for to in ("origin", url):
        with pytest.raises(subprocess.CalledProcessError) as e:
            sh("git", "push", to, "HEAD:refs/heads/sneaky", cwd=tree)
        assert b"/cabana-pushes-after-approval/" in e.value.stderr
    sh("git", "fetch", "origin", cwd=tree)
    assert "sneaky" not in out("git", "ls-remote", "origin", cwd=tree)


def test_older_chat_restarts_once_to_pick_up_the_block(ops, task, tree):
    stopped = []
    stop = ops.runner.stop
    ops.runner.stop = lambda rid: (stopped.append(rid), stop(rid))
    ops.done_step(task, "Done.")
    for text in ("one", "two"):
        ops._reopen(task, text)
    assert stopped == ["s1"] and [t for _, t in ops.runner.sent] == ["one", "two"]
    assert (tree / ".cursor/cli.json").exists()


def test_outage_while_restarting_keeps_the_message(ops, task, tree, sup):
    q = ops.request_push(task, request())
    ops.answer(q, "Rename it")
    ops.runner.resume = lambda rid: (_ for _ in ()).throw(RunnerError("the runner is down"))
    sup.tick()
    assert ops.store.pending()[0]["error"] == "the runner is down"


@pytest.mark.parametrize(("steps", "auto"), [(None, True), ("Apply the migration.", False)])
def test_approval_decides_who_merges(ops, task, tree, remote, host, sup, steps, auto):
    q = ops.request_push(task, request(before_merge=steps))
    shown = view(ops, sup)["items"][0]["push"]["before_merge"]
    assert (steps or "") in (shown or "") and bool(shown) is bool(steps)
    ops.approve(q)
    assert json.loads(ops.store.item(q)["payload"])["auto"] is auto


@pytest.mark.parametrize(
    "steps",
    [
        "Apply it:\n\n```sh\nmigrate --remote\n```",
        "```sh\ncd /a\nx\n```\nThen:\n```bash\n# go\ny\n```",
    ],
)
def test_commands_before_a_merge_must_say_where_to_run(ops, task, tree, steps):
    with pytest.raises(CabanaError, match="start every `sh` block with `cd`") as e:
        ops.request_push(task, request(before_merge=steps))
    assert str(tree) in str(e.value)


@pytest.mark.parametrize(
    "steps",
    [
        "```sh\n# first\ncd /a/b\nmigrate\n```",
        '```sh\ncd "~/a b" && migrate\n```',
        "Set `KEY` on the server.",
        "```sql\nselect 1;\n```",
    ],
)
def test_these_steps_before_a_merge_are_fine(ops, task, tree, steps):
    assert ops.request_push(task, request(before_merge=steps))


def test_push_request_can_show_a_picture(ops, task, tree, sup, tmp_path):
    shot = tmp_path / "shot.png"
    shot.write_bytes(b"png")
    with pytest.raises(CabanaError, match="visual"):
        ops.request_push(task, request(visual="/nope.png"))
    q = ops.request_push(task, request(visual=str(shot)))
    assert view(ops, sup)["items"][0]["visual"] == f"/files/T{task}/Q{q}.png"


def test_reply_can_add_a_new_picture_each_time(ops, task, tree, sup, tmp_path):
    q = ops.request_push(task, request())
    web = TestClient(create_app(sup), base_url=HOST)
    seen = set()
    for text in ("one", "two"):
        ops.followup(q, "Show me how it looks")
        shot = tmp_path / "shot.svg"
        shot.write_text(text)
        ops.reply(q, "Here.", str(shot))
        url = view(ops, sup)["items"][0]["visual"]
        assert web.get(url).text == text
        seen.add(url)
    assert len(seen) == 2


@pytest.fixture
def merged(ops, task, tree, remote, host, repo):
    """The task's pull request was merged, and its worktree is gone."""
    ops.approve(ops.request_push(task, request()))
    ops.store.set("task", task, pr=json.dumps({"state": "merged", "checks": "passed"}))
    sh("git", "worktree", "remove", "--force", str(tree), cwd=repo)
    return ops.store.task(task)["branch"]


def has(branch, cwd):
    return out("git", "branch", "--list", branch, cwd=cwd) != ""


def test_a_merged_branch_is_deleted(ops, task, merged, remote, repo):
    assert has(merged, repo) and has(merged, remote)
    ops.done(task)
    assert not has(merged, repo) and not has(merged, remote)
    ops.done(task)  # already gone, for example deleted by the server
    assert ops.store.events(task, "branch") == []


def test_a_branch_that_is_not_merged_stays(ops, task, merged, remote, repo):
    ops.store.set("task", task, pr=json.dumps({"state": "closed", "checks": "passed"}))
    ops.done(task)
    assert has(merged, repo) and has(merged, remote)


@pytest.mark.parametrize("server", [True, False])
def test_a_branch_with_other_commits_stays(ops, task, merged, remote, repo, server):
    sh("git", "checkout", merged, cwd=repo)
    sh("git", "commit", "--allow-empty", "-m", "more", cwd=repo)
    sh("git", "checkout", "main", cwd=repo)
    if server:
        sh("git", "push", "origin", merged, cwd=repo)
        sh("git", "branch", "-f", merged, f"{merged}~1", cwd=repo)
    ops.done(task)
    assert (has(merged, remote), has(merged, repo)) == (server, not server)
    [e] = ops.store.events(task, "branch")
    assert "other commits" in e["body"]


def test_cancel_deletes_work_that_is_on_the_server(ops, task, tree, remote, host, repo, sup):
    branch = ops.store.task(task)["branch"]
    ops.approve(ops.request_push(task, request()))
    ops.runner.sessions["s1"] = SessionStatus.WORKING
    ops.cancel(task)
    assert not tree.exists() and not has(branch, repo) and has(branch, remote)
    assert ops.runner.sessions["s1"] is SessionStatus.GONE
    assert not ops.watched(ops.store.task(task)) and ops.store.completed() == []
    state = view(ops, sup, task)
    assert state["tasks"][0]["status"] == "cancelled" and state["items"] == []
    assert state["detail"]["kept"] is None and state["detail"]["chat_url"] is None
    with pytest.raises(CabanaError, match="is done"):
        ops.cancel(task)


def test_cancel_deletes_a_branch_without_commits(ops, task, tree, repo):
    sh("git", "reset", "--hard", "main", cwd=tree)
    (tree / ".gitignore").write_text("built\n.gitignore\n")
    (tree / "built").write_text("x")
    ops.cancel(task)
    assert not tree.exists() and not has(ops.store.task(task)["branch"], repo)


@pytest.mark.parametrize("why", ["uncommitted", "commits", "offline", "deleted there", "elsewhere"])
def test_cancel_keeps_what_is_saved_nowhere_else(ops, task, tree, remote, repo, why, tmp_path, sup):
    branch = ops.store.task(task)["branch"]
    if why != "commits":
        sh("git", "push", "origin", branch, cwd=tree)
    if why == "uncommitted":
        (tree / "new.txt").write_text("x")
    if why == "offline":
        remote.rename(tmp_path / "offline.git")
    if why == "deleted there":  # the copy here of what the server had is out of date
        sh("git", "branch", "-D", branch, cwd=remote)
    if why == "elsewhere":
        sh("git", "checkout", "-b", "other", cwd=tree)
    ops.cancel(task)
    assert tree.exists() and has(branch, repo)
    assert ops.runner.sessions["s1"] is SessionStatus.STOPPED
    detail = view(ops, sup, task)["detail"]
    assert branch in detail["kept"] and detail["chat_path"]
    assert why == "elsewhere" or str(tree) in detail["kept"]
    assert ops.store.task(task)["cancelled"]


def test_cancel_never_touches_your_own_folder(ops, task, tree, repo):
    branch = ops.store.task(task)["branch"]
    sh("git", "worktree", "remove", str(tree), cwd=repo)
    sh("git", "checkout", branch, cwd=repo)
    ops.cancel(task)
    assert has(branch, repo) and (repo / "login.txt").exists()
    assert "your own folder" in ops.store.events(task, "kept")[0]["body"]


def test_cancel_after_the_folder_was_removed_by_hand(ops, task, tree, remote, repo):
    branch = ops.store.task(task)["branch"]
    sh("git", "push", "origin", branch, cwd=tree)
    shutil.rmtree(tree)
    ops.cancel(task)
    assert not has(branch, repo) and ops.store.events(task, "kept") == []


def test_cancel_refuses_what_has_not_started_or_is_merged(ops, task):
    with pytest.raises(CabanaError, match="not started"):
        ops.cancel(task)
    ops.start(task)
    ops.store.set("task", task, pr=json.dumps({"state": "merged"}))
    with pytest.raises(CabanaError, match="already merged"):
        ops.cancel(task)
    ops.store.set("task", task, pr=None)
    ops.runner.down = True
    with pytest.raises(CabanaError, match="down"):
        ops.cancel(task)
    assert ops.store.task(task)["state"] == "active"


def test_a_branch_that_cannot_be_deleted_does_not_reopen_the_task(
    ops, task, merged, remote, repo, tmp_path
):
    sh("git", "worktree", "add", str(tmp_path / "still-here"), merged, cwd=repo)
    remote.rename(tmp_path / "offline.git")
    ops.done(task)
    assert ops.store.task(task)["state"] == "done" and has(merged, repo)
    [e] = ops.store.events(task, "branch")
    assert "on the server" in e["body"]


@pytest.fixture
def in_use(ops, task, merged, remote, repo, tmp_path):
    """The task ran in the cloud and is done, but you have its branch in a folder."""
    sh("git", "worktree", "add", str(tmp_path / "still-here"), merged, cwd=repo)
    ops.done(task)
    ops.store.set("task", task, cloud=1)
    assert has(merged, repo) and not has(merged, remote)
    ops.clear_branches()
    assert has(merged, repo) and ops.store.events(task, "branch") == []
    return merged


def test_a_branch_in_use_is_deleted_once_its_folder_is_gone(ops, task, in_use, repo, tmp_path):
    sh("git", "worktree", "remove", str(tmp_path / "still-here"), cwd=repo)
    for _ in range(2):
        ops.clear_branches()
    assert not has(in_use, repo) and len(ops.store.events(task, "branch")) == 1


def test_a_branch_in_use_stays_if_it_got_other_commits(ops, task, in_use, repo, tmp_path):
    sh("git", "commit", "--allow-empty", "-m", "more", cwd=tmp_path / "still-here")
    sh("git", "worktree", "remove", str(tmp_path / "still-here"), cwd=repo)
    ops.clear_branches()
    [e] = ops.store.events(task, "branch")
    assert has(in_use, repo) and "other commits" in e["body"]


def test_a_branch_whose_folder_has_changes_is_given_up(ops, task, in_use, repo, tmp_path):
    (tmp_path / "still-here" / "notes.txt").write_text("x")
    ops.store.db.execute("UPDATE event SET created_at = '2026-01-01T00:00:00+00:00'")
    ops.clear_branches()
    [e] = ops.store.events(task, "branch")
    assert has(in_use, repo) and "still there" in e["body"]


def test_the_folder_of_a_chat_on_this_computer_goes_at_once(ops, task, in_use, repo, tmp_path):
    ops.store.set("task", task, cloud=0)
    ops.clear_branches()
    assert not has(in_use, repo) and not (tmp_path / "still-here").exists()


def test_a_folder_of_a_cloud_task_is_removed_later(ops, task, in_use, repo, tmp_path):
    ops.store.db.execute("UPDATE event SET created_at = '2026-01-01T00:00:00+00:00'")
    ops.clear_branches()
    [e] = ops.store.events(task, "branch")
    assert not has(in_use, repo) and not (tmp_path / "still-here").exists()
    assert "was deleted here" in e["body"]


def go_on(ops, task):
    """The lead had more to do after the merge."""
    push = ops.store.shipped(task)
    p = json.loads(push["payload"]) | {"more": True, "over": True}
    ops.store.set("item", push["id"], payload=json.dumps(p))


@pytest.mark.parametrize("restarted", [False, True])
def test_a_merged_branch_is_deleted_if_the_task_went_on(
    ops, task, merged, remote, repo, tmp_path, restarted
):
    go_on(ops, task)
    if restarted:  # the branch starts again from the merged base
        sh("git", "commit", "--allow-empty", "-m", "squashed", cwd=repo)
        sh("git", "branch", "-f", merged, "main", cwd=repo)
    folder = tmp_path / "second-chat"
    sh("git", "worktree", "add", str(folder), merged, cwd=repo)
    ops.done(task)
    assert has(merged, repo) and not has(merged, remote)
    sh("git", "worktree", "remove", str(folder), cwd=repo)
    ops.clear_branches()
    assert not has(merged, repo)


def test_new_commits_after_the_merge_stay(ops, task, merged, remote, repo):
    go_on(ops, task)
    sh("git", "checkout", merged, cwd=repo)
    sh("git", "commit", "--allow-empty", "-m", "more", cwd=repo)
    sh("git", "checkout", "main", cwd=repo)
    ops.done(task)
    [e] = ops.store.events(task, "branch")
    assert has(merged, repo) and "other commits" in e["body"]


def test_a_reopened_task_keeps_its_branch(ops, task, in_use, repo, tmp_path):
    ops.store.set("task", task, state="active")  # a late check failed
    sh("git", "worktree", "remove", str(tmp_path / "still-here"), cwd=repo)
    ops.clear_branches()
    assert has(in_use, repo)


# Checks of the workflow's steps


@pytest.fixture
def gated(ops, task, tree):
    """The task's workflow has a check that passes once `fixed` is committed."""
    from test_workflows import put, steps

    def use(*lines):
        put(ops._kept_files(task), "workflows/ship.md", steps(*lines))
        ops.store.set("task", task, workflow="ship")

    use("Build", "Verify (check: echo looking; test -e fixed, tries: 2)")
    return use


def add(tree, name, text="x"):
    path = tree / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    sh("git", "add", ".", cwd=tree)
    sh("git", "commit", "-m", name, cwd=tree)


def ran(ops, task):
    return [json.loads(e["body"])["passed"] for e in ops.store.events(task, "check")]


def test_a_push_request_runs_what_has_not_passed_at_its_commit(ops, task, tree, gated):
    add(tree, "fixed")
    ops.request_push(task, request())  # the lead never ran it
    assert ran(ops, task) == [True]
    ops.request_push(task, request())
    assert ran(ops, task) == [True]
    add(tree, "more")
    ops.check(task, "Verify")
    ops.request_push(task, request())
    assert ran(ops, task) == [True, True]
    add(tree, "again")
    ops.request_push(task, request())
    assert ran(ops, task) == [True, True, True]


def test_a_check_that_fails_there_is_a_try_too(ops, task, tree, gated):
    with pytest.raises(gate.CheckFailed) as e:
        ops.request_push(task, request())
    assert str(e.value) == (
        "Push request rejected: Verify, try 1 of 2: `echo looking; test -e fixed` failed. "
        "Fix the cause, commit and request the push again.\nlooking"
    )
    ops.ask(task, question())  # the only open question a push request can meet
    with pytest.raises(gate.CheckFailed) as e:
        ops.request_push(task, request())
    [card] = ops.store.open_items(task)
    assert card["id"] == e.value.item and card["title"] == "Verify failed 2 times"
    assert not ops.store.session(task)["checks_pid"]
    with pytest.raises(CabanaError, match="waits for the user"):
        ops.request_push(task, request())
    assert ran(ops, task) == [False, False]


def test_the_projects_own_lint_comes_first(ops, task, tree, gated):
    configure(ops, lint=["false"])
    with pytest.raises(CabanaError, match="`false` failed"):
        ops.request_push(task, request())
    assert ran(ops, task) == []


def test_a_project_without_tests_shows_its_checks(ops, task, tree, gated):
    configure(ops, test=[], lint=[])
    add(tree, "fixed")
    ops.request_push(task, request())
    assert [e["body"] for e in ops.store.events(task, "stage")] == ["Run checks"]


def facts(ops, task):
    q = ops.request_push(task, request())
    p = json.loads(ops.store.item(q)["payload"])
    return q, {k: p.get(k) for k in ("steps_checked", "skipped", "tests_changed")}


def skip_verify(ops, task):
    for _ in range(2):
        with pytest.raises(gate.CheckFailed):
            ops.check(task, "Verify")
    ops.answer(gate.waiting(ops.store, task)["id"], "b")


def test_the_card_says_what_passed_and_what_you_skipped(ops, task, tree, gated, sup, capsys):
    gated("Smoke (check: true)", "Verify (check: test -e fixed, tries: 2)")
    skip_verify(ops, task)
    q, found = facts(ops, task)
    assert found == {"steps_checked": ["Smoke"], "skipped": ["Verify"], "tests_changed": []}
    [card] = view(ops, sup)["items"]
    assert (card["push"]["steps_checked"], card["push"]["skipped"]) == (["Smoke"], ["Verify"])
    cli.show_item(ops.store, ops.store.item(q))
    said = capsys.readouterr().out
    assert "  Lint passed, Smoke passed. 1 files" in said
    assert "\n  Skipped: Verify\n" in said and "Tests changed" not in said


def test_a_workflow_without_checks_has_no_such_facts(ops, task, tree):
    ops.store.set("task", task, workflow="simple")
    assert facts(ops, task)[1] == dict.fromkeys(("steps_checked", "skipped", "tests_changed"))


@pytest.mark.parametrize("alone", [False, True])
def test_the_card_lists_changed_tests_but_not_new_ones(ops, task, tree, repo, gated, alone, capsys):
    old = ("tests/a b.py", "tests/größe.py", "src/__tests__/x.ts", "ui/pay.spec.ts", "conftest.py")
    gone = ("pkg/test_gone.py", "pkg/moved_test.go")
    other = ("src/contests/a.py", "src/latest.py")
    for name in (*old, *gone, *other):
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(f"{name}\n" * 9)
    sh("git", "add", ".", cwd=repo)
    sh("git", "commit", "-m", "tests", cwd=repo)
    if alone:
        sh("git", "remote", "remove", "origin", cwd=repo)
    else:
        sh("git", "push", "origin", "main", cwd=repo)
    sh("git", "merge", "main", cwd=tree)
    for name in (*old, *other):
        (tree / name).write_text("changed")
    sh("git", "rm", "-q", gone[0], cwd=tree)
    sh("git", "mv", gone[1], "pkg/renamed_test.go", cwd=tree)
    add(tree, "tests/new.py")
    add(tree, "fixed")
    q, found = facts(ops, task)
    assert found["tests_changed"] == sorted([*old, *gone])
    cli.show_item(ops.store, ops.store.item(q))
    assert "  Tests changed: conftest.py, pkg/moved_test.go" in capsys.readouterr().out
