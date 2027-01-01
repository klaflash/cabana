"""The requests of `forge.py` with a token and without a repository on this computer, against a server
that stands in for GitHub and GitLab."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from cabana import config, forge
from cabana.config import CabanaError, Project
from cabana.forge_http import Http, RateLimited, TokenRefused, Unreachable, _address

TOKEN = "token_never-shown-anywhere"
GH, GL = "repos/me/app", "projects/me%2Fapp"
PR = "https://example.com/me/app/pull/7"
A, B = "a" * 40, "b" * 40


class Server:
    """`answers` has the status, body and headers by method and path. `seen` has what was asked."""

    def __init__(self):
        self.answers, self.seen = {}, []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                key = f"{self.command} {self.path[1:]}"
                outer.seen.append((key, body, self.headers.get("Authorization")))
                found = outer.answers.get(key, (404, {"message": f"Not Found {TOKEN}"}))
                if isinstance(found, list):
                    found = found.pop(0)
                status, said, headers = (*found, {})[:3]
                data = said.encode() if isinstance(said, str) else json.dumps(said).encode()
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = answer

            def log_message(self, *args):
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, args=(0.01,), daemon=True).start()

    def sent(self):
        return [(key, body) for key, body, _ in self.seen]


@pytest.fixture
def server(monkeypatch):
    def local(*args, **kw):
        pytest.fail(f"ran {args}")

    monkeypatch.setattr(forge, "run", local)  # no git, gh or glab
    s = Server()
    yield s
    assert {auth for key, _, auth in s.seen if "signed" not in key} <= {f"Bearer {TOKEN}"}
    s.http.shutdown()
    s.http.server_close()


def host(server, kind, url=None):
    project = Project("app", Path("/nowhere"), forge=kind)
    api = Http(kind, "example.com", "me/app", TOKEN, url or server.url)
    return {"github": forge.GitHub, "gitlab": forge.GitLab}[kind](project, api)


def test_addresses():
    assert _address("github", "github.com") == "https://api.github.com"
    assert _address("github", "corp.ghe.com") == "https://api.corp.ghe.com"
    assert _address("github", "git.corp.example") == "https://git.corp.example/api/v3"
    assert _address("gitlab", "gitlab.com") == "https://gitlab.com/api/v4"
    api = Http("github", "git.corp.example", "me/app", TOKEN)
    assert api._request("POST", "graphql").full_url == "https://git.corp.example/api/graphql"


PAIRS = [
    (
        "github",
        f"GET {GH}/pulls?state=open&head=me:cabana/T1",
        (f"POST {GH}/pulls", {"head": "cabana/T1", "base": "main", "title": "t", "body": "b"}),
        (f"PATCH {GH}/pulls/7", {"title": "t", "body": "b"}),
    ),
    (
        "gitlab",
        f"GET {GL}/merge_requests?state=opened&source_branch=cabana%2FT1",
        (
            f"POST {GL}/merge_requests",
            {"source_branch": "cabana/T1", "target_branch": "main"}
            | {"title": "t", "description": "b"},
        ),
        (f"PUT {GL}/merge_requests/7", {"title": "t", "description": "b"}),
    ),
]


@pytest.mark.parametrize(("kind", "find", "create", "update"), PAIRS)
def test_a_pull_request_is_opened_found_and_changed(server, kind, find, create, update):
    made = {"html_url": PR, "web_url": PR}
    server.answers = {find: [(200, []), (200, [made])], create[0]: (201, made)}
    server.answers[update[0]] = (200, made)
    h = host(server, kind)
    assert h.find_pr("cabana/T1") is None
    assert h.create_pr("cabana/T1", "main", "t", "b") == PR
    assert h.find_pr("cabana/T1") == PR
    h.update_pr(PR, "t", "b")
    assert server.sent() == [(find, None), create, (find, None), update]


def ref(tip):
    """GitHub also lists the branches that only begin with the name."""
    tips = {"T12": B} | ({"T1": tip} if tip else {})
    return 200, [{"ref": f"refs/heads/cabana/{k}", "object": {"sha": v}} for k, v in tips.items()]


def branch(tip):
    return (200, {"commit": {"id": tip}}) if tip else (404, {"message": "404 Branch Not Found"})


TIP = {
    "github": (f"GET {GH}/git/matching-refs/heads/cabana/T1", ref),
    "gitlab": (f"GET {GL}/repository/branches/cabana%2FT1", branch),
}


@pytest.mark.parametrize("kind", ["github", "gitlab"])
def test_the_commit_of_a_branch(server, kind):
    path, at = TIP[kind]
    server.answers = {path: [at(None), at(A), (404, {"message": "404 Project Not Found"})]}
    h = host(server, kind)
    assert h.tip("cabana/T1") is None and h.tip("cabana/T1") == A
    with pytest.raises(CabanaError, match="Project"):  # says nothing about the branch
        h.tip("cabana/T1")


def test_a_new_branch(server):
    gh, gl = f"POST {GH}/git/refs", f"POST {GL}/repository/branches"
    server.answers = {gh: (201, {}), gl: (201, {})}
    for kind in ("github", "gitlab"):
        host(server, kind).create_branch("cabana/T1", A)
    assert server.sent() == [
        (gh, {"ref": "refs/heads/cabana/T1", "sha": A}),
        (gl, {"branch": "cabana/T1", "ref": A}),
    ]


@pytest.mark.parametrize("kind", ["github", "gitlab"])
def test_a_branch_is_deleted_only_at_this_commit(server, kind):
    path, at = TIP[kind]
    gone, other, same = at(None), at(B), at(A)
    delete = f"DELETE {GL}/repository/branches/cabana%2FT1"
    server.answers = {path: [gone, other, same], delete: (204, "")}
    server.answers |= {f"GET {GH}": (200, {"node_id": "R1"}), "POST graphql": (200, {"data": {}})}
    h = host(server, kind)
    assert h.delete_branch("cabana/T1", A) is True
    assert h.delete_branch("cabana/T1", A) is False
    assert len(server.seen) == 2  # nothing was deleted
    assert h.delete_branch("cabana/T1", A) is True
    last, body = server.sent()[-1]
    if kind == "gitlab":
        assert last == delete
        return
    update = {"name": "refs/heads/cabana/T1", "beforeOid": A, "afterOid": "0" * 40}
    assert body["variables"]["input"] == {"repositoryId": "R1", "refUpdates": [update]}


def test_github_refuses_to_merge_another_commit(server):
    pr = {"id": "P1", "state": "OPEN", "isMergeQueueEnabled": False, "isInMergeQueue": False}
    refused = {"data": None, "errors": [{"message": "Head branch was modified."}]}
    server.answers = {"POST graphql": [(200, {"data": {"resource": pr}}), (200, refused)]}
    with pytest.raises(CabanaError, match="Head branch was modified"):
        host(server, "github").merge(PR, A)
    want = {"pullRequestId": "P1", "expectedHeadOid": A, "mergeMethod": "SQUASH"}
    assert server.sent()[1][1]["variables"]["input"] == want


def test_gitlab_merges_the_commit(server):
    mr = f"{GL}/merge_requests/7"
    server.answers = {f"GET {mr}": (200, {"detailed_merge_status": "mergeable"})}
    server.answers[f"PUT {mr}/merge"] = (200, {})
    host(server, "gitlab").merge(PR, A)
    assert server.sent()[-1] == (f"PUT {mr}/merge", {"sha": A, "squash": True})


def test_the_state_of_a_pull_request(server):
    raw = json.loads((Path(__file__).parent / "fixtures/forge/github_open.json").read_text())
    server.answers = {"POST graphql": (200, raw)}
    assert host(server, "github").status(PR) == forge.github_status(json.dumps(raw))


def test_a_log_at_another_address_does_not_get_the_token(server):
    path = f"{GH}/actions/jobs/9/logs"
    server.answers = {f"GET {path}": (302, "", {"Location": f"{server.url}/signed?sig=s3cret"})}
    server.answers["GET signed?sig=s3cret"] = (200, "\ufeff2026-12-24T20:42:29.5Z \x1b[31mboom")
    h, url = host(server, "github"), "https://github.com/me/app/actions/runs/5/job/9"
    [log] = h.failed_logs("ci", url)
    assert log.text == "boom" and server.seen[-1][2] is None
    del server.answers["GET signed?sig=s3cret"]
    with pytest.raises(CabanaError, match="did not give the log") as e:
        h.failed_logs("ci", url)
    assert "s3cret" not in str(e.value)


def test_gitlab_logs(server):
    jobs = [{"id": 5, "name": "plan", "web_url": "u", "allow_failure": False}]
    path = f"{GL}/pipelines/9/jobs?scope%5B%5D=failed&per_page=20"
    server.answers = {f"GET {path}": (200, jobs), f"GET {GL}/jobs/5/trace": (200, "boom\n")}
    found = host(server, "gitlab").failed_logs("Pipeline", "https://example.com/pipelines/9")
    assert found == [forge.JobLog("plan", "u", "boom")]


@pytest.mark.parametrize(
    ("answer", "error", "said"),
    [
        ((401, {"message": "Bad credentials"}), TokenRefused, "Bad credentials"),
        ((403, {"message": "No"}), CabanaError, r"No \(HTTP 403\)"),
        ((403, {"message": "Slow"}, {"x-ratelimit-remaining": "0"}), RateLimited, "Slow"),
        ((429, {"error": "Slow"}), RateLimited, "Slow"),
        ((422, {"message": "Bad", "errors": [{"message": "Why"}]}), CabanaError, "Bad; Why"),
        ((400, {"message": {"base": ["taken"]}}), CabanaError, "taken"),
        ((502, "<html>"), Unreachable, "no reason given"),
        ((200, "<html>"), Unreachable, "other than an answer"),
        ((301, "", {"Location": "https://elsewhere.example/x"}), CabanaError, "renamed"),
        ((404, {"message": f"Not Found {TOKEN}"}), CabanaError, r"Not Found \*\*\*"),
    ],
)
def test_what_goes_wrong_is_said_without_the_token(server, answer, error, said):
    server.answers = {f"GET {GH}": answer}
    with pytest.raises(CabanaError, match=said) as e:
        host(server, "github").check()
    assert type(e.value) is error or said == "renamed"
    assert TOKEN not in str(e.value) and e.value.__cause__ is None
    assert len(server.seen) == 1


def test_offline(server):
    with pytest.raises(Unreachable, match="could not be reached") as e:
        host(server, "gitlab", "http://127.0.0.1:1").check()
    assert TOKEN not in str(e.value)


def test_a_change_on_github(server):
    def file(name, status, patch, **kw):
        said = {"filename": name, "status": status, "additions": 1, "deletions": 0, "sha": "s"}
        return said | ({} if patch is None else {"patch": patch}) | kw

    files = [
        file(
            "a.py",
            "modified",
            "@@ -1,2 +1,2 @@ def a\n same\n-old\n+new\n\\ No newline at end of file",
        ),
        file("b.png", "added", None),
        file("c.py", "renamed", None, previous_filename="old.py"),
    ]
    at = f"GET {GH}/compare/rel%2F1...{A}"
    server.answers = {
        at: [(200, {"ahead_by": 2, "files": files}), (200, {"ahead_by": 1, "files": files * 100})]
    }
    change = host(server, "github").compare("rel/1", A)
    assert change.commits == 2 and change.complete
    assert [(f.state, f.old, f.lines) for f in change.files] == [
        ("M", "a.py", ["-old", "+new"]),
        ("A", "b.png", ["is s"]),
        ("R", "old.py", ["is s"]),
    ]
    assert not host(server, "github").compare("rel/1", A).complete


def test_a_change_on_gitlab(server):
    def file(diff, **kw):
        flags = dict.fromkeys(
            ("new_file", "deleted_file", "renamed_file", "too_large", "collapsed")
        )
        names = {"new_path": "a", "old_path": "a", "a_mode": "100644", "b_mode": "100644"}
        return {"diff": diff, **flags, **names, **kw}

    diffs = [
        file("@@ -1 +1,2 @@\n same\n-old\n+new\n+more\n"),
        file("Binary files a/a and b/a differ\n", new_file=True),
    ]
    said = {"commits": [1, 2], "diffs": diffs, "compare_timeout": False}
    at = f"GET {GL}/repository/compare?from=main&to={A}&straight=false"
    large = said | {"diffs": [file("", too_large=True)]}
    server.answers = {at: [(200, said), (200, large), (200, said | {"compare_timeout": True})]}
    change = host(server, "gitlab").compare("main", A)
    assert change.commits == 2 and change.complete
    text, binary = change.files
    assert (text.state, text.added, text.removed) == ("M", 2, 1)
    assert text.lines == ["mode 100644 100644", "-old", "+new", "+more"]
    assert binary.state == "A" and binary.lines is None
    assert not host(server, "gitlab").compare("main", A).complete
    assert not host(server, "gitlab").compare("main", A).complete


def test_files_on_github(server):
    found = [
        {"name": n, "type": t, "sha": n} for n, t in (("a", "dir"), ("b", "symlink"), ("c", "file"))
    ]
    server.answers = {
        f"GET {GH}/contents/.claude/skills?ref={A}": (200, found),
        f"GET {GH}/contents/README.md?ref={A}": (200, {"type": "file"}),
        f"GET {GH}/git/blobs/c": (200, {"content": "aGkK\n", "encoding": "base64"}),
    }
    at = host(server, "github")
    entries = at.entries(A, ".claude/skills")
    assert [e.kind for e in entries.values()] == ["folder", "link", "file"]
    assert at.blob(entries["c"].id) == "hi\n"
    assert at.entries(A, "README.md") == at.entries(A, "gone") == {}


def test_files_on_gitlab(server):
    def page(n, *names):
        ask = f"ref={A}&path=.claude%2Fskills&per_page=100&page={n}"
        said = [{"name": x, "mode": m, "id": x} for x, m in names]
        return {f"GET {GL}/repository/tree?{ask}": (200, said)}

    many = [(f"s{n}", "040000") for n in range(100)]
    server.answers = page(1, *many) | page(2, ("link", "120000"), ("file", "100755"))
    server.answers[f"GET {GL}/repository/blobs/file/raw"] = (200, "hi")
    at = host(server, "gitlab")
    entries = at.entries(A, ".claude/skills")
    assert len(entries) == 102 and entries["link"].kind == "link"
    assert at.blob(entries["file"].id) == "hi"
    assert at.entries(A, "gone") == {}


def test_a_project_that_is_only_on_the_server(server, monkeypatch):
    models = "[models]\n" + "".join(f'{x} = "m"\n' for x in ("lead", "cheap", "strong", "review"))
    home = config.parse(Path("/x"), f'{models}[projects.app]\nrepo = "me/app"\n')
    project = home.now.project("app")
    assert project.path == config.NOWHERE
    assert forge.repo_url(project) == "https://github.com/me/app"
    with pytest.raises(CabanaError, match="nothing can reach it"):
        forge.forge_for(project)
    monkeypatch.setattr(forge, "away", lambda p: Http("github", "x", p.repo, TOKEN, server.url))
    assert forge.forge_for(project).api.repo == "me/app"
    with pytest.raises(CabanaError, match="either a path or a repo"):
        config.parse(Path("/x"), f'{models}[projects.app]\nrepo = "me/app"\npath = "/y"\n')
