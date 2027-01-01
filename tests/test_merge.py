"""Merge an approved pull request and follow the pipeline to the end."""

import json
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cabana import forge, supervisor, undo
from cabana.config import CabanaError
from cabana.forge import JobLog, PrStatus, github_status, gitlab_status
from cabana.notify import notify
from cabana.runner.base import SessionStatus
from cabana.supervisor import watch_prs
from cabana.web.app import create_app, view

FIXTURES = Path(__file__).parent / "fixtures/forge"
HOST = "http://127.0.0.1:4317"
PR = "https://example.com/pull/7"
FAILED = [("deploy", "https://example.com/run/1")]


def ago(seconds):
    return (datetime.now(UTC) - timedelta(seconds=seconds)).isoformat()


class FakeForge:
    def __init__(self):
        self.pr, self.merged = PrStatus("open", "c1", "passed"), []

    def status(self, url):
        return self.pr

    def failed_logs(self, name, url):
        return [JobLog(name, url, "npm error: build broke")]

    def merge(self, url, commit):
        self.merged.append((url, commit))
        self.pr = PrStatus("merged", "c1", "none", ago(1))


@pytest.fixture
def host(monkeypatch):
    fake = FakeForge()
    monkeypatch.setattr(forge, "forge_for", lambda project: fake)
    return fake


@pytest.fixture
def approved(ops, task, host):
    """A task whose push was approved, with its pull request open."""
    ops.start(task)
    ops.store.end_turn(task)
    q = ops.store.add_item(task, "push", "feat: x", "x", payload=json.dumps({"commit": "c1"}))
    ops.store.set("item", q, state="answered", answer=f"Approved. {PR}", answered_at=ago(9999))
    ops.store.set("task", task, pr_url=PR, branch="b")
    ops.close(task)
    return task


def line(ops, sup):
    [t] = view(ops, sup)["tasks"]
    return t["status"], t["line"]


def test_merge_then_done_when_the_pipeline_passes(ops, approved, host, sup):
    web = TestClient(create_app(sup), base_url=HOST, headers={"Origin": HOST})
    assert line(ops, sup) == ("working", "PR open")  # cabana has not looked at it yet
    watch_prs(ops, {})
    assert line(ops, sup) == ("need", "Ready to merge")
    assert web.post(f"/api/tasks/{approved}/merge").status_code == 200
    assert host.merged == [(PR, "c1")] and ops.store.open_items() == []
    assert line(ops, sup) == ("working", "Waiting for checks")
    host.pr = PrStatus("merged", "c1", "passed", ago(5))
    watch_prs(ops, {})
    assert line(ops, sup)[1] == "Waiting for checks"  # others may still appear
    host.pr = PrStatus("merged", "c1", "running", ago(5))
    watch_prs(ops, {})
    assert line(ops, sup)[1] == "Pipeline running"
    host.pr = PrStatus("merged", "c1", "running", ago(9999))
    watch_prs(ops, {})
    assert line(ops, sup)[1] == "Pipeline running"
    host.pr = PrStatus("merged", "c1", "passed", ago(9999))
    watch_prs(ops, {})
    assert ops.store.task(approved)["state"] == "done" and ops.store.open_items() == []


def test_ready_to_merge_reaches_the_queue_once(ops, approved, host, sup):
    for _ in range(2):
        watch_prs(ops, {})
    [item] = view(ops, sup)["items"]
    assert (item["title"], item["ready"], item["failed"]) == ("feat: x", PR, None)
    ops.dismiss(item["id"])
    watch_prs(ops, {})
    assert ops.store.open_items() == [] and line(ops, sup) == ("waiting", "Ready to merge")
    host.pr = PrStatus("open", "c1", "running")
    watch_prs(ops, {})
    host.pr = PrStatus("open", "c1", "passed")
    watch_prs(ops, {})
    assert len(ops.store.open_items()) == 1
    host.pr = PrStatus("closed", "c1", "passed")
    watch_prs(ops, {})
    assert ops.store.open_items() == []


def test_opening_the_chat_keeps_ready_to_merge_in_the_queue(ops, approved, host):
    ops.store.add_item(approved, "reminder", "Reminder: x", "vendor")
    watch_prs(ops, {})
    ops.resume(approved)
    watch_prs(ops, {})
    assert [i["title"] for i in ops.store.open_items()] == ["feat: x"]
    assert ops.runner.sent == []


def test_question_about_an_open_pr_does_not_lose_the_merge(ops, approved, host, sup):
    watch_prs(ops, {})
    ops.note(approved, "Why this way?")
    sup.tick()
    q = ops.tell(approved, "Because.")
    items = view(ops, sup)["items"]
    assert [(i["id"] == q, i["reply"], bool(i["ready"])) for i in items] == [
        (False, False, True),
        (True, True, False),
    ]
    ops.merge(approved)
    assert host.merged == [(PR, "c1")]


def test_new_pr_is_not_ready_before_its_checks_can_appear(ops, approved, host, sup):
    ops.store.db.execute("UPDATE item SET answered_at = ?", (ago(5),))
    host.pr = PrStatus("open", "c1", "none")
    watch_prs(ops, {})
    assert ops.store.open_items() == [] and line(ops, sup)[1] == "Waiting for checks"


def test_ready_notification_says_so(ops, approved, host, monkeypatch):
    sent = []
    monkeypatch.setattr("cabana.notify.attempt", lambda cmd: sent.append(cmd))
    watch_prs(ops, {})
    notify(ops.store.open_items()[0], ops.store.task(approved), 4317)
    assert "\u200bReady to merge" in sent[0]


def test_no_pipeline_finishes_after_a_wait(ops, approved, host):
    host.pr = PrStatus("merged", "c1", "none", ago(9999))  # merged on the website
    watch_prs(ops, {})
    assert ops.store.task(approved)["state"] == "done"


@pytest.mark.parametrize(
    ("state", "checks", "error", "shown"),
    [
        ("open", "running", "still running", ("working", "PR checks running")),
        ("open", "failed", "failed", ("stopped", "PR checks failed")),
        ("closed", "passed", "closed", ("stopped", "PR closed")),
    ],
)
def test_merge_is_refused(ops, approved, host, sup, state, checks, error, shown):
    host.pr = PrStatus(state, "c1", checks)
    with pytest.raises(CabanaError, match=error):
        ops.merge(approved)
    watch_prs(ops, {})
    assert host.merged == [] and line(ops, sup) == shown
    assert ops.store.task(approved)["state"] == "active"


def test_nothing_to_merge_without_an_approval(ops, task, host):
    with pytest.raises(CabanaError, match="no approved"):
        ops.merge(task)


def test_failed_pipeline_reaches_the_queue_once_and_the_agent_can_fix_it(ops, approved, host, sup):
    host.pr = PrStatus("merged", "c1", "failed", ago(1), FAILED)
    watch_prs(ops, {}), watch_prs(ops, {})
    [item] = view(ops, sup)["items"]
    assert (item["failed"], item["pipeline"]) == ("Pipeline failed", FAILED[0][1])
    assert "deploy" in item["brief"] and line(ops, sup) == ("stopped", "Pipeline failed")
    ops.resume(approved)
    [(_, text)] = ops.runner.sent
    assert "git merge origin/main" in text and "npm error: build broke" in text
    watch_prs(ops, {})  # the old pipeline no longer matters
    assert ops.store.open_items() == [] and line(ops, sup)[1] == "Working"


def test_unreadable_log_does_not_hold_up_the_fix(ops, approved, host):
    host.pr = PrStatus("merged", "c1", "failed", ago(1), FAILED)
    host.failed_logs = lambda name, url: (_ for _ in ()).throw(CabanaError("HTTP 404"))
    watch_prs(ops, {})
    ops.resume(approved)
    assert "HTTP 404" in ops.runner.sent[0][1]


def test_rerun_that_passes_finishes_the_task(ops, approved, host):
    host.pr = PrStatus("merged", "c1", "failed", ago(9999), FAILED)
    watch_prs(ops, {})
    host.pr = PrStatus("merged", "c1", "passed", ago(9999))
    watch_prs(ops, {})
    assert ops.store.task(approved)["state"] == "done" and ops.store.open_items() == []


def test_working_agent_is_not_cut_off(ops, approved, host):
    ops.resume(approved)
    ops.runner.sessions["s1"] = SessionStatus.WORKING
    host.pr = PrStatus("merged", "c1", "passed", ago(9999))
    watch_prs(ops, {})
    assert ops.store.task(approved)["state"] == "active"
    ops.runner.sessions["s1"] = SessionStatus.IDLE
    watch_prs(ops, {})
    assert ops.store.task(approved)["state"] == "done"


def test_outage_is_logged_once_and_changes_nothing(ops, approved, host, capsys):
    host.status = lambda url: (_ for _ in ()).throw(CabanaError("offline"))
    seen = {}
    watch_prs(ops, seen), watch_prs(ops, seen)
    assert capsys.readouterr().err.count("offline") == 1
    assert ops.store.task(approved)["state"] == "active"


# a pull request that conflicts with the base branch

CONFLICT = PrStatus("open", "c1", "passed", conflict=True)


def gave_up(ops, task, host):
    """The agent was told about the conflict and stopped without resolving it."""
    host.pr = CONFLICT
    watch_prs(ops, {})
    ops.tell(task, "I could not resolve it.")
    ops.store.drop_pending(task, "delivered")
    ops.store.withdraw_replies(task)
    watch_prs(ops, {})


@pytest.mark.parametrize("checks", ["running", "failed", "none", "passed"])
def test_the_agent_resolves_a_conflict_without_asking_you(ops, auto, host, sup, checks):
    ops.store.db.execute("UPDATE item SET answered_at = ?", (ago(5),))  # also before the wait ends
    host.pr = replace(CONFLICT, checks=checks)
    watch_prs(ops, {}), watch_prs(ops, {})
    assert ops.store.open_items() == [] and line(ops, sup) == ("working", "Sending")
    sup.tick()
    [(_, text)] = ops.runner.sent
    assert "conflicts with main" in text and "git merge origin/main" in text
    assert "checks" not in text and "logs" not in text
    for now in ("passed", "running", "passed"):
        host.pr = replace(CONFLICT, checks=now)
        watch_prs(ops, {})
        assert ops.store.open_items() == [] and line(ops, sup) == ("working", "Working")
    host.pr = replace(CONFLICT, conflict=False)  # the old commit does not merge under its hands
    watch_prs(ops, {})
    assert host.merged == [] and len(ops.runner.sent) == 1


def test_a_conflict_the_agent_did_not_resolve_is_yours(ops, approved, host, sup):
    gave_up(ops, approved, host)
    watch_prs(ops, {})
    [item] = view(ops, sup)["items"]
    assert item["title"] == "The pull request conflicts with main"
    assert (item["failed"], item["ready"], item["conflict"]) == ("PR conflicts", None, PR)
    assert line(ops, sup) == ("stopped", "PR conflicts") and ops.store.pending(approved) == []
    ops.resume(approved)
    assert "git merge origin/main" in ops.runner.sent[-1][1]
    watch_prs(ops, {})
    assert ops.store.open_items() == [] and line(ops, sup) == ("working", "Working")


def test_a_dismissed_conflict_stays_visible(ops, approved, host, sup):
    gave_up(ops, approved, host)
    [item] = ops.store.open_items()
    ops.dismiss(item["id"])
    watch_prs(ops, {})
    assert ops.store.open_items() == [] and line(ops, sup) == ("stopped", "PR conflicts")


def test_a_conflict_after_the_next_approval_goes_to_the_agent_again(ops, approved, host):
    gave_up(ops, approved, host)
    q = ops.store.add_item(approved, "push", "feat: x", "x", payload=json.dumps({"commit": "c2"}))
    ops.store.set("item", q, state="answered", answer=f"Approved. {PR}", answered_at=ago(9999))
    watch_prs(ops, {})
    [message] = ops.store.pending(approved)
    assert message["item_id"] == q and "git merge origin/main" in message["body"]


def test_a_stopped_agent_is_not_sent_a_conflict(ops, approved, host, sup):
    ops.stop(approved)
    host.pr = CONFLICT
    watch_prs(ops, {})
    assert ops.store.pending(approved) == [] and line(ops, sup) == ("stopped", "PR conflicts")


def test_undo_takes_the_conflict_back_from_the_agent(ops, approved, host):
    host.pr = CONFLICT
    watch_prs(ops, {})
    push = ops._approved(approved)["id"]
    undo.undo(ops, push)
    assert ops.store.pending(approved) == [] and ops.store.item(push)["state"] == "open"
    assert "resolving" not in json.loads(ops.store.item(push)["payload"])


def test_a_message_about_a_conflict_takes_its_card_away_while_the_agent_works(
    ops, approved, host, sup
):
    gave_up(ops, approved, host)
    ops.note(approved, "Please resolve this")
    watch_prs(ops, {})
    assert ops.store.open_items() == [] and line(ops, sup) == ("working", "Sending")


def test_unknown_is_not_a_conflict_and_does_not_end_one(ops, approved, host, sup):
    host.pr = replace(CONFLICT, conflict=None)
    watch_prs(ops, {})
    assert line(ops, sup) == ("need", "Ready to merge") and ops.store.pending(approved) == []
    gave_up(ops, approved, host)
    [item] = ops.store.open_items()
    host.pr = replace(CONFLICT, conflict=None)
    watch_prs(ops, {})
    assert [i["id"] for i in ops.store.open_items()] == [item["id"]]
    host.pr = replace(CONFLICT, conflict=False)
    watch_prs(ops, {})
    assert line(ops, sup) == ("need", "Ready to merge")


@pytest.mark.parametrize("known", [True, False])
def test_merging_a_conflict_says_so_and_the_agent_resolves_it(ops, approved, host, sup, known):
    watch_prs(ops, {})
    host.pr = replace(CONFLICT, conflict=True if known else None)

    def merge(url, commit):
        host.pr = CONFLICT
        raise CabanaError("gh pr: X Pull request is not mergeable: a long text")

    host.merge = merge
    with pytest.raises(CabanaError, match=r"^Not merged. .* conflicts with main\. The agent resol"):
        ops.merge(approved)
    assert ops.store.open_items() == [] and line(ops, sup) == ("working", "Sending")


def test_a_refused_automatic_merge_that_conflicts_goes_to_the_agent(ops, auto, host, sup):
    def merge(url, commit):
        host.pr = CONFLICT
        raise CabanaError("gh pr: X Pull request is not mergeable")

    host.pr, host.merge = replace(CONFLICT, conflict=None), merge
    watch_prs(ops, {})
    [message] = ops.store.pending(auto)
    assert "git merge origin/main" in message["body"] and ops.store.open_items() == []


def test_an_agent_at_work_shows_beside_ready_to_merge(ops, approved, host, sup):
    def shown():
        [t] = view(ops, sup)["tasks"]
        now = [s["name"] for s in t["steps"] if s["state"] == "now"]
        return t["line"], t["agent"] and t["agent"]["line"], bool(t["working_since"]), now

    watch_prs(ops, {})
    assert shown() == ("Ready to merge", None, False, [])
    ops.note(approved, "Also on the phone")
    assert shown() == ("Ready to merge", "Sending", False, ["Make changes"])
    sup.tick()
    watch_prs(ops, {})
    assert shown() == ("Ready to merge", "Working", True, ["Make changes"])
    ops.tell(approved, "Done.")
    assert shown()[1:] == (None, False, [])
    ops.store.withdraw_replies(approved)
    ops.runner.sessions["s1"] = SessionStatus.WORKING  # you wrote in the chat itself
    sup.tick()
    assert shown() == ("Ready to merge", "Working", False, ["Make changes"])


# real GitHub replies, and GitLab's documented fields


def test_real_github_states():
    def read(name):
        return github_status((FIXTURES / f"github_{name}.json").read_text())

    assert (read("open").state, read("open").checks) == ("open", "passed")
    merged = read("merged")
    assert (merged.state, merged.checks) == ("merged", "passed")
    assert datetime.fromisoformat(merged.merged_at).tzinfo
    failed = read("failed")
    assert (failed.state, failed.checks) == ("closed", "failed")
    assert [name for name, _ in failed.failed] == ["fail"]


@pytest.mark.parametrize(
    ("status", "checks"),
    [("success", "passed"), ("failed", "failed"), ("manual", "running"), (None, "none")],
)
def test_gitlab_states(status, checks):
    pipeline = status and {"status": status, "web_url": PR}
    pr = gitlab_status({"state": "opened", "sha": "c1"}, pipeline)
    assert (pr.state, pr.checks) == ("open", checks)


@pytest.mark.parametrize(
    ("mergeable", "conflict"), [("MERGEABLE", False), ("CONFLICTING", True), ("UNKNOWN", None)]
)
def test_github_conflicts(mergeable, conflict):
    assert "mergeable" in forge.GITHUB_STATUS
    raw = json.loads((FIXTURES / "github_open.json").read_text())
    raw["data"]["resource"]["mergeable"] = mergeable
    assert github_status(json.dumps(raw)).conflict is conflict


@pytest.mark.parametrize(
    ("commits", "checked", "files", "no_ci"),
    [
        (10, 0, ["src", "README.md"], True),
        (10, 1, ["src"], False),  # an earlier commit had checks
        (9, 0, ["src"], False),  # too new to tell
        (10, 0, ["src", ".github"], False),  # this change may add the first ones
        (10, 0, [], False),
    ],
)
def test_github_without_ci(commits, checked, files, no_ci):
    raw = json.loads((FIXTURES / "github_open.json").read_text())
    pr = raw["data"]["resource"]
    past = [
        {"statusCheckRollup": {"state": "SUCCESS"} if n < checked else None} for n in range(commits)
    ]
    pr["baseRef"] = {"target": {"oid": "b1", "history": {"nodes": past}}}
    head = pr["commits"]["nodes"][0]["commit"]
    head["tree"] = {"entries": [{"name": f} for f in files]}
    assert github_status(json.dumps(raw)).no_ci is False  # it has a check of its own
    head["statusCheckRollup"] = None
    assert github_status(json.dumps(raw)).no_ci is no_ci


@pytest.mark.parametrize(
    ("fields", "conflict"),
    [
        ({"merge_status": "can_be_merged", "has_conflicts": False}, False),
        ({"merge_status": "cannot_be_merged", "has_conflicts": True}, True),
        ({"merge_status": "cannot_be_merged", "has_conflicts": False}, False),  # another reason
        ({"merge_status": "unchecked", "has_conflicts": False}, None),
        ({"merge_status": "checking", "has_conflicts": False}, None),
        ({"merge_status": "cannot_be_merged_recheck", "has_conflicts": False}, None),
        ({}, None),
    ],
)
def test_gitlab_conflicts(fields, conflict):
    pr = gitlab_status({"state": "opened", "sha": "c1", **fields}, None)
    assert pr.conflict is conflict


@pytest.fixture
def tool(tmp_path, monkeypatch):
    def install(name, reply=""):
        exe = tmp_path / name
        body = 'case "$*" in *--input=-) body=" $(cat)";; esac'
        exe.write_text(
            f'#!/bin/sh\n{body}\nprintf "%s\\n" "$*$body" >> "{tmp_path}/calls"\n{reply}\n'
        )
        exe.chmod(0o755)
        monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
        return lambda: (tmp_path / "calls").read_text().splitlines()

    return install


def test_merge_arguments(ops, tool):
    project = ops.cfg.projects["app"]
    calls = tool("glab", "echo {}")
    forge.forge_for(replace(project, forge="gitlab")).merge(PR, "c1")
    assert calls() == [
        "api --method=GET projects/:id/merge_requests/7",
        (
            "api --method=PUT projects/:id/merge_requests/7/merge --input=- "
            '{"sha": "c1", "squash": true}'
        ),
    ]


@pytest.mark.parametrize(
    ("now", "mutation", "how"),
    [
        ({}, "mergePullRequest", {"mergeMethod": "SQUASH"}),
        ({"isMergeQueueEnabled": True}, "enqueuePullRequest", {}),
        ({"isMergeQueueEnabled": True, "isInMergeQueue": True}, None, None),
        ({"state": "MERGED"}, None, None),  # someone was faster
    ],
)
def test_github_merges_only_the_approved_commit(ops, tool, now, mutation, how):
    pr = {"id": "P1", "state": "OPEN", "isMergeQueueEnabled": False, "isInMergeQueue": False}
    calls = tool("gh", f"echo '{json.dumps({'data': {'resource': pr | now}})}'")
    forge.forge_for(ops.cfg.projects["app"]).merge(PR, "c1")
    sent = [json.loads(c.partition("--input=- ")[2]) for c in calls()]
    assert sent[0]["variables"] == {"url": PR}
    if mutation:
        assert f"{mutation}(input: $input)" in sent[1]["query"]
        what = {"pullRequestId": "P1", "expectedHeadOid": "c1"}
        assert sent[1]["variables"] == {"input": what | how}
    assert len(sent) == (2 if mutation else 1)


@pytest.fixture
def gitlab(ops, tool, tmp_path, monkeypatch):
    """A merge request with these statuses, one after the other, and approvals before and after
    yours."""
    monkeypatch.setattr(forge, "MERGE_WAIT_SECONDS", 0)

    def install(statuses, before=None, after=None, approve="touch"):
        for i, s in enumerate(statuses):
            (tmp_path / f"mr{i}").write_text(json.dumps({"detailed_merge_status": s}))
        (tmp_path / "before").write_text(json.dumps(before or {}))
        (tmp_path / "after").write_text(json.dumps(after or {}))
        calls = tool(
            "glab",
            f"""cd '{tmp_path}'
            case "$*" in
            *PUT*) echo '{{}}' ;;
            *POST*) {approve} approved && echo '{{}}' ;;
            *approvals) if [ -e approved ]; then cat after; else cat before; fi ;;
            *merge_requests/7) n=$(cat n 2>/dev/null || echo 0)
               cat mr$n; [ $n -lt {len(statuses) - 1} ] && echo $((n + 1)) > n; true ;;
            esac""",
        )
        return forge.forge_for(replace(ops.cfg.projects["app"], forge="gitlab")), calls

    return install


CAN = {"user_can_approve": True, "user_has_approved": False, "approvals_left": 1}
DID = {"user_can_approve": False, "user_has_approved": True, "approvals_left": 0}


def test_gitlab_merge_gives_your_approval_first(gitlab):
    host, calls = gitlab(["not_approved", "approvals_syncing", "mergeable"], CAN, DID)
    host.merge(PR, "c1")
    writes = [c for c in calls() if "--method=GET" not in c]
    assert writes == [
        'api --method=POST projects/:id/merge_requests/7/approve --input=- {"sha": "c1"}',
        (
            "api --method=PUT projects/:id/merge_requests/7/merge --input=- "
            '{"sha": "c1", "squash": true}'
        ),
    ]


@pytest.mark.parametrize(
    ("before", "after", "approves", "said"),
    [
        (CAN | {"user_can_approve": False}, None, False, "cannot approve it, and it needs 1 more"),
        (CAN | {"approvals_left": 3}, DID | {"approvals_left": 2}, True, "2 more approvals from"),
        (DID | {"approvals_left": 1}, None, False, "You approved it, and it needs 1 more"),
    ],
)
def test_gitlab_merge_needs_someone_else(gitlab, before, after, approves, said):
    host, calls = gitlab(["not_approved"], before, after)
    with pytest.raises(CabanaError, match=said):
        host.merge(PR, "c1")
    assert any("POST" in c for c in calls()) is approves
    assert not any("PUT" in c for c in calls())


def test_gitlab_refuses_your_approval(gitlab):
    host, calls = gitlab(["not_approved"], CAN, approve="echo 401 >&2; false")
    with pytest.raises(CabanaError, match="did not take your approval"):
        host.merge(PR, "c1")
    assert not any("PUT" in c for c in calls())


@pytest.mark.parametrize(
    ("status", "said", "later"),
    [
        ("draft_status", "it is a draft", False),
        ("locked_paths", "locked paths", False),
        ("checking", "still checking", True),
    ],
)
def test_gitlab_says_why_it_does_not_merge(gitlab, status, said, later):
    host, calls = gitlab([status])
    with pytest.raises(CabanaError, match=said) as e:
        host.merge(PR, "c1")
    assert isinstance(e.value, forge.NotYet) is later
    assert all("--method=GET" in c for c in calls())


def test_gitlab_reads_the_pipeline_of_the_merge_commit(ops, tool):
    mr = {"state": "merged", "sha": "c1", "merge_commit_sha": None, "squash_commit_sha": "s1"}
    mr |= {"merged_at": "2026-01-01T00:00:00Z", "target_branch": "main"}
    pipelines = [{"status": "failed", "web_url": "https://example.com/p/9"}]
    calls = tool(
        "glab",
        f"case \"$*\" in *pipelines*) echo '{json.dumps(pipelines)}';; "
        f"*) echo '{json.dumps(mr)}';; esac",
    )
    project = replace(ops.cfg.projects["app"], forge="gitlab")
    pr = forge.forge_for(project).status(PR)
    assert (pr.checks, pr.failed) == ("failed", [("Pipeline", "https://example.com/p/9")])
    assert calls()[1] == "api --method=GET projects/:id/pipelines?ref=main&per_page=1&sha=s1"


def test_github_log_of_a_failed_job(ops, tool):
    flag = "--allow-escape-sequences"
    calls = tool(
        "gh",
        f"""case "$*" in *{flag}) cat '{FIXTURES / "github_failed_log.txt"}' ;;
        *) echo "the response contains terminal escape sequences; pass {flag}" >&2; exit 1 ;;
        esac""",
    )
    host = forge.forge_for(ops.cfg.projects["app"])
    url = "https://github.com/me/app/actions/runs/5/job/9"
    [log] = host.failed_logs("deploy", url)
    path = "api --hostname=github.com repos/{owner}/{repo}/actions/jobs/9/logs"
    assert calls() == [path, f"{path} {flag}"]
    assert (log.name, log.url) == ("deploy", url)
    assert "##[error]Process completed with exit code 1." in log.text
    assert "\x1b" not in log.text and "2026-12-24T" not in log.text
    assert host.failed_logs("Vercel", "https://vercel.com/me/app/x") == []


def test_gitlab_log_of_each_failed_job(ops, tool):
    jobs = [
        {"id": 4, "name": "lint", "web_url": "https://gitlab.example/j/4", "allow_failure": True},
        {"id": 5, "name": "plan", "web_url": "https://gitlab.example/j/5", "allow_failure": False},
    ]
    trace = r"section_start:17:build\r\033[0K\033[31mboom\033[0m\n"
    calls = tool(
        "glab",
        f"case \"$2\" in *trace) printf '{trace}';; *) echo '{json.dumps(jobs)}';; esac",
    )
    host = forge.forge_for(replace(ops.cfg.projects["app"], forge="gitlab"))
    logs = host.failed_logs("Pipeline", "https://gitlab.example/me/app/-/pipelines/9")
    assert logs == [JobLog("plan", "https://gitlab.example/j/5", "boom")]
    assert calls() == [
        "api --method=GET projects/:id/pipelines/9/jobs?scope%5B%5D=failed&per_page=20",
        "api projects/:id/jobs/5/trace",
    ]


def test_agent_gets_the_whole_long_log_as_a_file(ops, approved, host):
    whole = "\n".join(f"line {n}" for n in range(4000))
    names = ("terraform plan: prod/eu", "apply")
    host.failed_logs = lambda name, url: [JobLog(n, f"{url}/{n[:4]}", whole) for n in names]
    host.pr = PrStatus("merged", "c1", "failed", ago(1), FAILED)
    watch_prs(ops, {})
    ops.resume(approved)
    text = ops.runner.sent[0][1]
    paths = [Path(p) for p in re.findall(r"4000 lines: (\S+)", text)]
    assert [p.name for p in paths] == ["1-terraform-plan-prod-eu.log", "2-apply.log"]
    assert all(p.read_text() == whole for p in paths)
    assert "line 3999" in text and "line 3000" not in text and f"{FAILED[0][1]}/terr" in text
    ops.done(approved, force=True)
    assert not paths[0].exists()


# approval also merges


@pytest.fixture
def auto(ops, approved):
    q = ops._approved(approved)["id"]
    ops.store.set("item", q, payload=json.dumps({"commit": "c1", "auto": True}))
    return approved


@pytest.mark.parametrize("checks", ["passed", "none"])
def test_approved_pr_merges_by_itself_without_a_card(ops, auto, host, sup, checks):
    host.pr = PrStatus("open", "c1", "running")
    watch_prs(ops, {})
    assert host.merged == []
    host.pr = PrStatus("open", "c1", checks)
    watch_prs(ops, {})
    assert host.merged == [(PR, "c1")] and ops.store.open_items() == []
    assert line(ops, sup) == ("working", "Waiting for checks")
    host.pr = PrStatus("merged", "c1", "passed", ago(9999))
    watch_prs(ops, {})
    assert ops.store.task(auto)["state"] == "done"


def test_fresh_approval_waits_for_checks_to_appear(ops, auto, host):
    ops.store.db.execute("UPDATE item SET answered_at = ?", (ago(5),))
    watch_prs(ops, {})
    assert host.merged == []


def test_without_ci_nothing_waits(ops, auto, host):
    ops.store.db.execute("UPDATE item SET answered_at = ?", (ago(5),))
    host.pr = PrStatus("open", "c1", "none", no_ci=True)
    watch_prs(ops, {})
    assert host.merged == []  # GitHub has not worked out the conflicts yet
    host.pr = replace(host.pr, conflict=False)
    watch_prs(ops, {})
    assert host.merged == [(PR, "c1")]
    host.pr = PrStatus("merged", "c1", "none", ago(1), no_ci=True)
    watch_prs(ops, {})
    assert ops.store.task(auto)["state"] == "done"


@pytest.fixture
def unwaited(ops, auto, host):
    """A task that finished right after its merge, because its project has no checks."""
    host.pr = PrStatus("merged", "c1", "none", ago(1), no_ci=True)
    watch_prs(ops, {})
    assert ops.store.task(auto)["state"] == "done"
    return auto


def test_a_late_check_that_fails_reopens_the_task(ops, unwaited, host, sup):
    watch_prs(ops, {})
    host.pr = PrStatus("merged", "c1", "running", ago(9999))  # followed for as long as it runs
    watch_prs(ops, {})
    assert ops.store.task(unwaited)["state"] == "done" and ops.store.open_items() == []
    host.pr = PrStatus("merged", "c1", "failed", ago(9999), FAILED)
    watch_prs(ops, {}), watch_prs(ops, {})
    [item] = view(ops, sup)["items"]
    assert item["failed"] == "Pipeline failed" and line(ops, sup) == ("stopped", "Pipeline failed")
    ops.resume(unwaited)
    assert "npm error: build broke" in ops.runner.sent[0][1]


@pytest.mark.parametrize("checks", ["none", "passed"])
def test_the_late_look_ends(ops, unwaited, host, checks):
    host.pr = PrStatus("merged", "c1", checks, ago(60))
    watch_prs(ops, {})
    assert ops.may_be_late(ops.store.task(unwaited))
    host.pr = PrStatus("merged", "c1", checks, ago(130))
    watch_prs(ops, {})
    host.pr = PrStatus("merged", "c1", "failed", ago(131), FAILED)
    watch_prs(ops, {})
    assert ops.store.task(unwaited)["state"] == "done" and ops.store.open_items() == []


def test_a_task_that_waited_is_not_looked_at_again(ops, auto, host):
    host.pr = PrStatus("merged", "c1", "passed", ago(9999))
    watch_prs(ops, {})
    assert not ops.may_be_late(ops.store.task(auto))


@pytest.mark.parametrize("name", ["github", "gitlab"])
@pytest.mark.parametrize(("seconds", "merged"), [(40, False), (50, True)])
def test_the_wait_for_checks_to_appear(ops, auto, host, name, seconds, merged):
    projects = {"app": replace(ops.cfg.now.projects["app"], forge=name)}
    ops.cfg.now = replace(ops.cfg.now, projects=projects)
    host.pr = PrStatus("open", "c1", "none")
    ops.store.db.execute("UPDATE item SET answered_at = ?", (ago(seconds),))
    watch_prs(ops, {})
    assert bool(host.merged) is merged


def commit(oid, *names):
    contexts = {"nodes": [{"name": n, "conclusion": "SUCCESS"} for n in names]}
    rollup = {"state": "SUCCESS", "contexts": contexts} if names else None
    return {"oid": oid, "statusCheckRollup": rollup}


@pytest.mark.parametrize("merged", [False, True])
@pytest.mark.parametrize(
    ("names", "earlier", "complete"),
    [
        (["a", "b"], [["a", "b"], ["a", "b"]], True),
        (["a"], [["a", "b"], ["a", "b"]], False),  # b is still to come
        (["a"], [["a", "once"], ["a"]], True),
        (["a"], [["a"]], False),  # too little to go by
        (["a"], [["a"], ["a"], [], [], [], ["b"], ["b"]], True),  # b is no longer used
        ([], [["a"], ["a"]], False),
    ],
)
def test_github_checks_are_complete_once_the_usual_ones_ran(merged, names, earlier, complete):
    raw = json.loads((FIXTURES / "github_open.json").read_text())
    pr = raw["data"]["resource"]
    this, past = commit("c1", *names), [commit(f"o{n}", *x) for n, x in enumerate(earlier)]
    if merged:
        pr["mergeCommit"] = this
        pr["baseRef"] = {"target": {"oid": "c1", "history": {"nodes": [this, *past]}}}
    else:
        pr["commits"]["nodes"][0]["commit"] |= this
        nodes = [{"commits": {"nodes": [{"commit": c}]}} for c in past]
        pr["repository"] = {"pullRequests": {"nodes": nodes}}
    assert github_status(json.dumps(raw)).complete is complete


def test_usual_github_checks_that_passed_end_the_wait_but_not_the_look(ops, auto, host, sup):
    ops.store.db.execute("UPDATE item SET answered_at = ?", (ago(20),))
    host.pr = PrStatus("open", "c1", "passed", conflict=False, complete=True)
    watch_prs(ops, {})
    assert host.merged
    host.pr = PrStatus("merged", "c1", "passed", ago(15), complete=True)
    watch_prs(ops, {})
    assert ops.store.task(auto)["state"] == "done" and ops.may_be_late(ops.store.task(auto))
    host.pr = PrStatus("merged", "c1", "failed", ago(30), FAILED)  # one nobody expected
    watch_prs(ops, {})
    assert line(ops, sup) == ("stopped", "Pipeline failed")


def test_how_often_a_pull_request_is_looked_at(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(supervisor.time, "monotonic", lambda: clock[0])
    pace = supervisor.Pace()

    def looks(t, seconds):
        n = 0
        for _ in range(seconds // 5):
            n += pace.due(t)
            clock[0] += 5
        return n

    t = {"id": 1, "state": "active", "pr_url": PR, "pr": '{"checks": "running"}'}
    assert looks(t, 120) == 24 and looks(t, 60) == 4
    t["pr"] = '{"checks": "passed"}'  # it changed, so it is new again
    assert looks(t, 120) == 24 and looks(t, 60) == 2


def test_a_passed_gitlab_pipeline_ends_the_wait(ops, auto, host):
    def push_age(seconds):
        [push] = [i for i in ops.store.answered(auto) if i["kind"] == "push"]
        ops.store.set("item", push["id"], answered_at=ago(seconds))

    projects = {"app": replace(ops.cfg.now.projects["app"], forge="gitlab")}
    ops.cfg.now = replace(ops.cfg.now, projects=projects)
    host.pr = PrStatus("open", "c1", "passed", conflict=False, complete=True)
    push_age(5)
    ops.watch_pr(auto)
    assert not host.merged  # a second pipeline may be about to start
    push_age(20)
    host.pr = replace(host.pr, conflict=None)
    ops.watch_pr(auto)
    assert not host.merged  # GitLab would refuse
    host.pr = replace(host.pr, conflict=False)
    ops.watch_pr(auto)
    assert host.merged
    host.pr = PrStatus("merged", "c1", "none", ago(5))  # not there yet
    ops.watch_pr(auto)
    host.pr = PrStatus("merged", "c1", "running", ago(9999), complete=True)  # as long as it takes
    ops.watch_pr(auto)
    assert ops.store.task(auto)["state"] == "active"
    host.pr = PrStatus("merged", "c1", "passed", ago(5), complete=True)
    ops.watch_pr(auto)
    assert ops.store.task(auto)["state"] == "done"


@pytest.mark.parametrize(
    ("sha", "landed", "complete"),
    [("c1", None, True), ("c0", None, False), ("m1", "m1", True), ("c1", "m1", False)],
)
def test_only_the_pipeline_of_that_commit_ends_the_wait(sha, landed, complete):
    pipeline = {"status": "success", "web_url": PR, "sha": sha}
    pr = gitlab_status({"state": "opened", "sha": "c1"}, pipeline, landed)
    assert pr.complete is complete


EMPTY = "The resulting pipeline would have been empty. Review the rules configuration."
SKIPPED = "The pipeline did not run. Review the workflow:rules configuration for the pipeline."


@pytest.mark.parametrize(
    ("state", "said", "no_ci"),
    [
        ("merged", {"valid": True, "errors": []}, False),  # one is about to appear
        ("merged", {"valid": False, "errors": ["Missing CI config file"]}, True),
        ("merged", {"valid": False, "errors": [EMPTY]}, True),
        ("merged", {"valid": False, "errors": [SKIPPED]}, True),
        ("merged", {"valid": False, "errors": ["jobs config is wrong"]}, False),
        ("merged", None, False),  # GitLab refuses to say
        ("opened", {"valid": False, "errors": ["Missing CI config file"]}, True),
        ("opened", {"valid": False, "errors": [EMPTY]}, False),  # the merge request can have one
    ],
)
def test_gitlab_knows_if_no_pipeline_will_come(ops, tool, state, said, no_ci):
    mr = {"state": state, "sha": "c1", "merge_commit_sha": "m1", "squash_commit_sha": None}
    mr |= {"target_branch": "main", "source_branch": "cabana/T1", "head_pipeline": None}
    lint = f"echo '{json.dumps(said)}'" if said else "exit 1"
    calls = tool(
        "glab",
        f"""case "$*" in
        *ci/lint*) {lint} ;;
        *pipelines*) echo '[]' ;;
        *) echo '{json.dumps(mr)}' ;;
        esac""",
    )
    project = replace(ops.cfg.projects["app"], forge="gitlab")
    pr = forge.forge_for(project).status(PR)
    assert (pr.checks, pr.no_ci) == ("none", no_ci)
    branch = "main" if state == "merged" else "cabana%2FT1"
    assert calls()[-1].endswith(f"dry_run_ref={branch}")


def test_a_pipeline_that_needs_a_click_asks_for_it(ops, approved, host, sup):
    def cards():
        return [(i["title"], i["brief"]) for i in ops.store.open_items(approved)]

    stopped = PrStatus("merged", "c1", "running", ago(9999), manual=PR, manual_jobs=["deploy"])
    host.pr = stopped
    ops.watch_pr(approved)
    ops.watch_pr(approved)
    [(title, brief)] = cards()
    assert title == "The pipeline after the merge waits for you" and "Start `deploy`" in brief
    assert line(ops, sup) == ("need", "Pipeline needs a click")
    ops.dismiss(ops.store.open_items(approved)[0]["id"])
    ops.watch_pr(approved)
    assert not cards() and line(ops, sup) == ("waiting", "Pipeline needs a click")
    host.pr = replace(stopped, manual_jobs=["deploy-prod"])  # the next step
    ops.watch_pr(approved)
    assert "deploy-prod" in cards()[0][1]
    host.pr = PrStatus("merged", "c1", "running", ago(9999))  # you clicked
    ops.watch_pr(approved)
    assert not cards() and line(ops, sup) == ("working", "Pipeline running")
    host.pr = PrStatus("merged", "c1", "passed", ago(9999))
    ops.watch_pr(approved)
    assert ops.store.task(approved)["state"] == "done"


def test_gitlab_names_the_jobs_that_need_a_click(ops, tool):
    mr = {"state": "opened", "sha": "c1", "source_branch": "b"}
    mr["head_pipeline"] = {"id": 9, "status": "manual", "web_url": PR, "sha": "c1"}
    jobs = [{"name": "undo", "allow_failure": True}, {"name": "deploy", "allow_failure": False}]
    tool(
        "glab",
        f"""case "$*" in
        *jobs*) echo '{json.dumps(jobs)}' ;;
        *) echo '{json.dumps(mr)}' ;;
        esac""",
    )
    project = replace(ops.cfg.projects["app"], forge="gitlab")
    pr = forge.forge_for(project).status(PR)
    assert (pr.checks, pr.manual, pr.manual_jobs) == ("running", PR, ["deploy"])


def test_steps_before_the_merge_wait_for_you(ops, approved, host, sup):
    q = ops._approved(approved)["id"]
    payload = {"commit": "c1", "auto": False, "before_merge": "Apply the migration."}
    ops.store.set("item", q, payload=json.dumps(payload))
    watch_prs(ops, {})
    [item] = view(ops, sup)["items"]
    assert "Apply the migration." in item["brief"] and item["ready"] == PR
    assert host.merged == []


def test_failed_merge_reaches_the_queue_and_is_not_repeated(ops, auto, host):
    tries = []

    def merge(url, commit):
        tries.append(url)
        raise CabanaError("gh pr: conflicts")

    host.merge = merge
    for _ in range(3):
        watch_prs(ops, {})
    [item] = ops.store.open_items()
    assert "conflicts" in item["brief"] and len(tries) == 1


@pytest.fixture
def unapproved(host):
    """GitLab wants this many approvals from others."""
    left, merge = [2], host.merge

    def tried(url, commit):
        if left[0]:
            raise forge.NeedsApproval(f"It needs {left[0]} more.")
        merge(url, commit)

    host.merge = tried
    return left


def test_a_merge_waits_for_someone_else_and_asks_once(ops, auto, host, sup, unapproved):
    for _ in range(3):
        watch_prs(ops, {})
    [item] = ops.store.open_items()
    assert "It needs 2 more." in item["brief"] and "ready" not in item["payload"]
    assert line(ops, sup) == ("need", "Needs approval")
    ops.dismiss(item["id"])
    watch_prs(ops, {})
    assert ops.store.open_items() == [] and line(ops, sup) == ("waiting", "Needs approval")
    unapproved[0] = 1
    watch_prs(ops, {})
    [item] = ops.store.open_items()
    assert "It needs 1 more." in item["brief"]
    unapproved[0] = 0
    watch_prs(ops, {})
    assert host.merged == [(PR, "c1")] and ops.store.open_items() == []


def test_merge_by_hand_also_waits_for_someone_else(ops, approved, host, sup, unapproved):
    watch_prs(ops, {})
    with pytest.raises(CabanaError, match="Not merged yet. It needs 2 more"):
        ops.merge(approved)
    watch_prs(ops, {})
    [item] = ops.store.open_items()
    assert "approval" in item["payload"] and "ready" not in item["payload"]
    unapproved[0] = 0
    watch_prs(ops, {})
    assert host.merged == [(PR, "c1")] and ops.store.open_items() == []


def test_a_message_while_it_needs_approval_holds_the_merge(ops, auto, host, sup, unapproved):
    watch_prs(ops, {})
    ops.note(auto, "Wait, why?")
    unapproved[0] = 0
    watch_prs(ops, {})
    [item] = ops.store.open_items()
    assert host.merged == [] and "ready" in item["payload"]


def test_a_check_that_fails_while_it_needs_approval_shows(ops, auto, host, sup, unapproved):
    watch_prs(ops, {})
    host.pr = PrStatus("open", "c1", "failed", None, FAILED)
    watch_prs(ops, {})
    [item] = ops.store.open_items()
    assert "failed" in item["payload"] and line(ops, sup)[1] == "PR checks failed"


def test_an_automatic_merge_that_is_too_early_is_tried_again(ops, auto, host, sup):
    merge = host.merge

    def early(url, commit):
        raise forge.NotYet("still checking")

    host.merge = early
    for _ in range(2):
        watch_prs(ops, {})
        assert ops.store.open_items() == [] and line(ops, sup) == ("working", "Waiting for checks")
    host.merge = merge
    watch_prs(ops, {})
    assert host.merged == [(PR, "c1")]


def test_failed_pr_checks_reach_the_queue_and_the_agent_can_fix_them(ops, auto, host, sup):
    host.pr = PrStatus("open", "c1", "failed", None, FAILED)
    watch_prs(ops, {}), watch_prs(ops, {})
    [item] = view(ops, sup)["items"]
    assert (item["failed"], item["pipeline"]) == ("PR checks failed", FAILED[0][1])
    assert line(ops, sup) == ("stopped", "PR checks failed")
    ops.resume(auto)
    [(_, text)] = ops.runner.sent
    assert "not merged" in text and "npm error: build broke" in text
    watch_prs(ops, {})
    assert ops.store.open_items() == []
    host.pr = PrStatus("open", "c1", "passed")  # the agent is still working on it
    watch_prs(ops, {})
    assert host.merged == []


def test_rerun_of_failed_pr_checks_still_merges(ops, auto, host):
    host.pr = PrStatus("open", "c1", "failed", None, FAILED)
    watch_prs(ops, {})
    host.pr = PrStatus("open", "c1", "passed")
    watch_prs(ops, {})
    assert host.merged == [(PR, "c1")] and ops.store.open_items() == []


@pytest.mark.parametrize("act", [lambda o, t: o.resume(t), lambda o, t: o.note(t, "Wait, why?")])
def test_talking_to_the_agent_after_approval_leaves_the_merge_to_you(ops, auto, host, act):
    host.pr = PrStatus("open", "c1", "running")
    watch_prs(ops, {})
    act(ops, auto)
    host.pr = PrStatus("open", "c1", "passed")
    watch_prs(ops, {})
    assert host.merged == []
    assert [i["title"] for i in ops.store.open_items()] == ["feat: x"]


def test_deployment_cancelled_by_a_newer_merge_is_not_a_failure():
    raw = json.loads((FIXTURES / "github_superseded.json").read_text())
    pr = raw["data"]["resource"]
    assert pr["mergeCommit"]["statusCheckRollup"]["state"] == "FAILURE"
    assert github_status(json.dumps(raw)).checks == "passed"
    tip = pr["baseRef"]["target"]
    tip["statusCheckRollup"]["state"] = "PENDING"
    assert github_status(json.dumps(raw)).checks == "running"
    tip["statusCheckRollup"]["state"] = "FAILURE"
    assert github_status(json.dumps(raw)).checks == "failed"
    pr["baseRef"]["target"] = pr["mergeCommit"]  # nothing newer, so the failure is its own
    assert github_status(json.dumps(raw)).checks == "failed"


@pytest.mark.parametrize(("newest", "checks"), [("success", "passed"), ("failed", "failed")])
def test_gitlab_pipeline_cancelled_by_a_newer_merge(ops, tool, newest, checks):
    mr = {"state": "merged", "sha": "c1", "merge_commit_sha": "m1", "squash_commit_sha": None}
    mr |= {"merged_at": "2026-01-01T00:00:00Z", "target_branch": "main"}
    own = json.dumps([{"status": "canceled", "web_url": "https://example.com/p/1"}])
    new = json.dumps([{"status": newest, "web_url": "https://example.com/p/2"}])
    tool(
        "glab",
        f"case \"$*\" in *sha=m1*) echo '{own}';; *pipelines*) echo '{new}';; "
        f"*) echo '{json.dumps(mr)}';; esac",
    )
    host = forge.forge_for(replace(ops.cfg.projects["app"], forge="gitlab"))
    assert host.status(PR).checks == checks
