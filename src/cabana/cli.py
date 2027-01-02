import argparse
import json
import re
import shutil
import subprocess
import sys
import tomllib
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from cabana import (
    after,
    automerge,
    cloud,
    config,
    forge,
    local,
    notify,
    projects,
    prompts,
    questions,
    robot,
    schedule,
    service,
    suite,
    takeover,
    update,
    workflows,
)
from cabana.config import CabanaError
from cabana.ops import Ops
from cabana.runner import adapters, chats
from cabana.runner.acp import ADAPTED
from cabana.runner.base import Runner, runner_of
from cabana.runner.both import BothRunners
from cabana.store import Store, parse_id, parse_part, testing
from cabana.supervisor import serve
from cabana.worktree import block_push

HUMAN_ONLY = {
    "start",
    "close",
    "resume",
    "continue",
    "done",
    "answer",
    "followup",
    "approve",
    "merge",
    "message",
    "project",
    "release",
    "serve",
    "service",
    "sync",
    "open",
}


def T(text: str) -> int:
    return parse_id(text, "T")


def Q(text: str) -> int:
    return parse_id(text, "Q")


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cabana")
    sub = p.add_subparsers(dest="cmd", required=True)

    def cmd(name: str, help: str, *args: str):
        c = sub.add_parser(name, help=help)
        for a in args:
            c.add_argument(a)
        return c

    c = cmd("new", "create a task", "title")
    c.add_argument("-p", "--project", help="without it, the one this folder belongs to")
    c.add_argument(
        "--name",
        default="",
        help='what changes and its kind, like "Completed tasks page", up to 28 characters',
    )
    c.add_argument("--body", default="")
    c.add_argument("--link", action="append", default=[])
    c.add_argument("--workflow", help="without it, the agent chooses")
    g = c.add_mutually_exclusive_group()
    g.add_argument("--start", action="store_true")
    g.add_argument("--after", metavar="TASK", help="start it once this one is done")
    g.add_argument("--at", metavar="TIME", help="start it then, like 2027-01-05T09:00")
    c.add_argument("--repeat", choices=schedule.REPEATS, help="with --at: a new task each time")
    c.add_argument("--cloud", action="store_true", help="run it on Cursor's servers")
    g = c.add_mutually_exclusive_group()
    g.add_argument(
        "--automerge",
        action="store_true",
        default=None,
        help="merge routine work without asking you",
    )
    g.add_argument(
        "--ask", dest="automerge", action="store_false", help="ask you before every push"
    )
    c = cmd("ls", "what needs you, then tasks")
    c.add_argument("--all", action="store_true", help="include done tasks")
    cmd("show", "one task", "task")
    cmd("name", "set the task's short feature name", "task", "name")
    c = cmd("edit", "change a task that has not started, if the user asks for it", "task")
    c.add_argument("--title")
    c.add_argument("--body", help="replaces the whole text below the title")
    c.add_argument("--workflow", help="counts as the user's choice. auto: the agent chooses")
    g = c.add_mutually_exclusive_group()
    g.add_argument("--after", metavar="TASK", help="start it once this one is done. none: do not")
    g.add_argument(
        "--at", metavar="TIME", help="start it then, like 2027-01-05T09:00. none: do not"
    )
    c.add_argument("--repeat", choices=schedule.REPEATS, help="with --at: a new task each time")
    c = cmd("link", "save a link on a task", "task", "url")
    c.add_argument("--note", default="")
    c = cmd("links", "search links across tasks")
    c.add_argument("text", nargs="?", default="")
    cmd("start", "start the task's chat", "task")
    c = cmd("close", "close the chat, keep the task", "task")
    g = c.add_mutually_exclusive_group()
    g.add_argument("--waiting", metavar="REASON")
    g.add_argument("--blocked", metavar="REASON")
    c.add_argument("--wake", metavar="DATE")
    c.add_argument("--force", action="store_true")
    cmd("resume", "reopen the chat", "task")
    cmd("continue", "go on with a stopped task on another agent, such as codex", "task", "agent")
    c = cmd("done", "finish the task", "task")
    c.add_argument("--force", action="store_true")
    c = cmd("answer", "answer with an option key or your own text", "item")
    c.add_argument("text", nargs="+", help='for several questions, one each: 1a "2 your own words"')
    cmd("followup", "ask about an item, or one question like Q12.2", "item", "text")
    cmd("message", "send the agent something new", "task", "text")
    cmd(
        "approve",
        "push the approved commit and open its pull request, or merge it if there is no remote",
        "item",
    )
    cmd("merge", "merge the pull request, then watch its pipeline", "task")
    c = sub.add_parser("project", help="manage projects").add_subparsers(dest="sub", required=True)
    c = c.add_parser("add")
    c.add_argument("name")
    c.add_argument("path", type=Path)
    c.add_argument("--base", default="main")
    c.add_argument("--forge", choices=["github", "gitlab"], help="without it, read from origin")
    c.add_argument("--forge-host", help="without it, read from origin")
    c.add_argument("--runner", choices=["ao", "acp"], default="ao", help="what runs its agents")
    for f in ("--test", "--lint", "--setup"):
        c.add_argument(f, action="append", default=[], help="command, repeatable")
    cmd("serve", "run the UI, deliver answers and watch chats")
    cmd("open", "show an item in the browser tab that is already open", "item")
    c = cmd("service", "keep `cabana serve` running after login")
    c.add_argument("action", choices=["install", "uninstall"])
    cmd("sync", "install the skills and apply project settings")
    cmd("release", "publish cabana: move its release branch up to main")
    cmd("doctor", "check this computer")
    cmd("chat", "where a task's chats are stored, to find out what happened in them", "task")
    cmd("context", "agent: print the task", "task")
    cmd("ask", "agent: ask a question, JSON on stdin", "task")
    c = cmd("subagent", "agent: start a helper, its job on stdin", "task")
    c.add_argument("role")
    c.add_argument("doing", help="a few words, shown to the user")
    c.add_argument("--worktree", action="store_true", help="in its own copy, beside other builders")
    c = cmd("reply", "agent: answer a follow-up, text on stdin", "item")
    c.add_argument("--visual", help="a picture to show with it: .html, .png or .svg")
    cmd("tell", "agent: answer a message that needs no work, text on stdin", "task")
    c = cmd("answered", "agent: record an answer the user gave in the chat", "item")
    c.add_argument(
        "text", nargs="+", help='for several questions, one each: 1a "2 their own words"'
    )
    c = cmd("workflows", "list the workflows, and new versions of files you changed")
    c.add_argument("--keep", metavar="FILE", help="stay with your version of a file")
    cmd("workflow", "agent: choose the task's workflow and print it", "task", "name")
    cmd("level", "agent: the old name of `workflow`", "task", "name")  # chats from before know it
    cmd("step", "agent: begin a step of the workflow that you do yourself", "task", "name")
    cmd("check", "agent: run the check of a step that is done", "task", "name")
    cmd("skip-step", "agent: ask the user to skip a required step", "task", "name", "why")
    cmd("parts", "agent: record the parts of a build, `ROUND: name` per line on stdin", "task")
    cmd("decided", "agent: record a decision made alone", "task", "text")
    c = cmd("alone", "run a command, such as all tests, while no other tests run")
    c.add_argument("command", nargs=argparse.REMAINDER)
    cmd("request-push", "agent: ask to push or merge the committed work, JSON on stdin", "task")
    cmd("request-project", "agent: ask to add another repository, JSON on stdin", "task")
    cmd("repo", "agent: open another project's repository for this task", "task", "project")
    c = cmd("finds", "agent: save how a project finds another one on this computer", "task")
    c.add_argument("project")
    c.add_argument("other")
    c.add_argument("how", help="an environment variable, or a few words")
    cmd("worktree-setup", "ao: stop agents in this worktree from pushing")
    cmd("done-step", "agent: finished with nothing to push or merge, summary on stdin", "task")
    return p


def list_chats(cfg: config.Config, store: Store, task_id: int) -> None:
    store.task(task_id)
    sessions = store.sessions(task_id)
    if not sessions:
        print(f"T{task_id} has no chat yet.")
    known, own = chats.read(cfg.home), False
    for s in sessions:
        rid = s["runner_id"]
        if store.task(task_id)["cloud"] or runner_of(rid) != "acp":
            place = "Cursor's cloud" if store.task(task_id)["cloud"] else "Orchestrator"
            print(f"{rid} ({s['model']}): in {place}, not in files")
            continue
        for id_, m in known.items():
            if rid in (id_, m.get("parent")):
                own = True
                name = m["name"] if m.get("parent") else "Lead"
                print(f"{name} ({m['model']}, {m['state']}): {chats.folder(cfg.home) / id_}")
    if own:
        print(
            "\nRead messages.jsonl first: a line per message and tool call. The full input and "
            "output of call 0012 is in tools/0012.json, until 30 days after the task ended."
        )


def session_line(s) -> str:
    if not s:
        return "no chat"
    return "chat closed" if s["closed_at"] else f"chat {s['status']} (checked {s['status_at']})"


def point_lines(store: Store, i) -> str:
    """The card's risks and decisions, with the codes the user sees."""
    out = []
    for n, q in enumerate(questions.of(i), 1):
        risks = {"risks": store.risks_in(i["task_id"], q)}
        out += [f"  Question {n}: {q['title']}", *_lines(q["undo"], risks)]
    undo = json.loads(i["payload"] or "{}").get("undo")
    return "\n".join([*out, *_lines(undo, store.card_points(i))])


def _lines(undo: str | None, lists: dict) -> list[str]:
    out = [f"  If wrong: {undo}"] if undo else []
    for name, points in lists.items():
        if points is not None:
            out.append(f"  {name.capitalize()}:{'' if points else ' none'}")
            out += [
                f"    {p['code']} {'(major) ' if p.get('major') else ''}{p['text']}" for p in points
            ]
    return out


def option_lines(options: list[dict], folder: Path) -> list[str]:
    out = []
    for o in options:
        mark = " (recommended)" if o["recommended"] else ""
        out.append(f"  {o['key']}. {o['label']}{mark}: {o['detail']}")
        if o.get("visual"):
            out.append(f"     visual: {folder / o['visual']}")
    return out


def show_item(store: Store, i) -> None:
    folder = config.home_dir() / "files" / f"T{i['task_id']}"
    print(f"\nQ{i['id']} (T{i['task_id']}, {i['kind']}) {i['title']}\n{i['brief']}")
    if problem := json.loads(i["payload"] or "{}").get("problem"):
        print(f"Error: {problem}")
    if i["kind"] == "push":
        p = json.loads(i["payload"])
        ran = [*p["checks"], *(p.get("steps_checked") or [])]
        tests = p.get("tests") or {}
        said = [f"{c} passed" for c in ran]
        said += ["Tests still run"] if testing(i) else []
        passed = ", ".join(said) or "No tests configured"
        size = f"{p['files']} files, +{p['added']} -{p['removed']}"
        print(f"  {passed}. {size}. Commit {p['commit'][:7]}")
        if p.get("approved_as"):
            print(f"  You approved Q{p['approved_as']}. This adds a conflict fix.")
        for name, label in (
            ("flaky", "Passed only on a second try"),
            ("before", "Fails also without this change"),
        ):
            if tests.get(name):
                print(f"  {label}: {', '.join(tests[name])}")
        if p.get("partial"):
            print("  The change is larger than the server shows.")
        for name, label in (
            ("skipped", "Skipped"),
            ("tests_changed", "Tests changed"),
            ("pipeline_changed", "Changes the pipeline that checks it"),
        ):
            if p.get(name):
                print(f"  {label}: {', '.join(p[name])}")
        if proof := p.get("proof"):
            confirmed = sum(x["result"] == "pass" for x in proof["items"])
            print(f"  {proof.get('problem') or f'{confirmed} of {len(proof["items"])} confirmed'}")
            if proof.get("checked"):
                print(f"  Checked at {proof['checked'][:7]}, before the last changes")
            for x in proof["items"]:
                print(f"    {x['result']}: {x['asked']} ({x['from']})")
                if x["result"] != "pass":
                    print(f"      {x['evidence']}")
        if p.get("error"):
            what = "PR" if p.get("pushed") else "Merge" if p.get("local") else "Push"
            print(f"  {what} failed: {p['error']}")
        if p.get("repo"):
            print(f"  Repository: {p['repo']}")
        if p.get("local"):
            print(f"  Merges into local {p['local']}")
        if (rule := p.get("ruling")) and rule["says"] != "none":
            print(f"  Your automerge rule says {rule['says']}: {rule['why']}")
        if p.get("more"):
            print("  More follows after this merge")
        if p.get("before_merge"):
            when = "Do this before you approve" if p.get("local") else "Before merging"
            print(f"  {when}: {p['before_merge']}")
        if p.get("description_extra"):
            where = "commit message" if p.get("local") else "description"
            print(f"  Also in the {where}:\n{p['description_extra']}")
        print(f"  Approve with: cabana approve Q{i['id']}")
    for n, q in enumerate(questions.of(i), 1):
        print(
            "\n".join([f"\n {n}. {q['title']}\n{q['brief']}", *option_lines(q["options"], folder)])
        )
        if q["visual"]:
            print(f"  visual: {folder / q['visual']}")
    if lines := option_lines(json.loads(i["options"]), folder):
        print("\n".join(lines))
    if i["visual"]:
        print(f"  visual: {folder / i['visual']}")
    if lines := point_lines(store, i):
        print(lines)
    for m in store.thread(i["id"]):
        about = f" (question {m['question']})" if m["question"] else ""
        print(f"  {'agent' if m['kind'] == 'reply' else 'you'}{about}: {m['body']}")


def state_of(t) -> str:
    return "cancelled" if t["cancelled"] else t["state"]


def list_tasks(store: Store, include_done: bool) -> None:
    items = store.open_items()
    print(f"Needs you: {len(items)}")
    for i in items:
        show_item(store, i)
    if items:
        print(
            '\nAnswer in the chat, or run: cabana answer Q1 a   or   cabana answer Q1 "your own words"'
        )
        if any(questions.of(i) for i in items):
            print('For several questions, answer all: cabana answer Q1 1a 2b "3 your own words"')
        print()
    for m in store.pending():
        if m["error"]:
            print(f"  T{m['task_id']}  not delivered: {m['error']}")
    print("Tasks")
    for t in store.tasks(include_done):
        why = f" on {t['waiting_on']}" if t["waiting_on"] else ""
        if t["starts_after"]:
            why += f", starts after T{t['starts_after']}"
        if t["starts_at"]:
            why += f", starts {schedule.text(t)}"
        print(
            f"  T{t['id']}  {state_of(t)}{why}  {t['name'] or t['title']}  ({session_line(store.session(t['id']))})"
        )


def warn_of_limit(ops: Ops, task_id: int) -> None:
    """Before a start, which goes on all the same."""
    if ops.store.session(task_id):
        return  # the start is refused
    lead = ops.lead(ops.store.task(task_id))
    if limit := ops.store.limit_on(lead["agent"], lead["model"]):
        agent = config.AGENTS.get(limit["agent"], limit["agent"])
        model = f" for {limit['model']}" if limit["model"] else ""
        resets = ""
        if at := limit["resets_at"]:
            resets = (
                f" Its limit resets on {datetime.fromisoformat(at).astimezone():%b %-d at %H:%M}."
            )
        print(
            f"Warning: {agent}'s plan had no usage left{model}.{resets}",
            file=sys.stderr,
        )


def show_task(store: Store, task_id: int) -> None:
    t = store.task(task_id)
    print(
        f"T{t['id']} {t['title']}  [{state_of(t)}]  {t['project'] or 'No project'}  {t['branch'] or ''}"
    )
    if t["name"]:
        print(f"Name: {t['name']}")
    if t["workflow"]:
        whose = "your" if t["workflow_by"] == "user" else "the lead's"
        print(f"Workflow: {t['workflow']}, {whose} choice")
    if t["waiting_on"]:
        print(f"Waiting on: {t['waiting_on']}")
    if t["starts_after"]:
        print(f"Starts after: T{t['starts_after']}")
    if t["starts_at"]:
        print(f"Starts: {schedule.text(t)}")
    if t["wake_at"]:
        print(f"Reminder: {t['wake_at']}")
    print(session_line(store.session(task_id)))
    for x in store.links(task_id):
        print(f"- {x['url']} {x['note']}")
    for path in store.added(task_id):
        print(f"- {path}")
    if t["summary"]:
        print(f"\n{t['summary']}")
    for d in store.points(task_id, "decided"):
        print(f"{d['code']} decided: {d['text']}")
    for i in store.open_items(task_id):
        show_item(store, i)


def project_here(cfg: config.Config) -> str:
    """The project of the current folder, which can be a worktree of its repository."""

    here = projects.git_dir(Path.cwd())
    found = [n for n, p in cfg.projects.items() if here and projects.git_dir(p.path) == here]
    if len(found) != 1:
        known = ", ".join(found or cfg.projects) or "none"
        why = "belongs to several projects" if found else "belongs to no project"
        raise CabanaError(f"This folder {why}. Pick one with -p: {known}.")
    return found[0]


def add_project(cfg: config.Config, runner: Runner, a) -> None:
    path = a.path.expanduser().absolute()
    projects.add(
        *(cfg, runner, path, a.name, a.base, a.forge, a.forge_host),
        test=a.test,
        lint=a.lint,
        setup=a.setup,
        runs_on=a.runner,
    )
    print(f"Added {a.name}.")


def list_workflows(cfg: config.Config) -> None:
    files = workflows.Catalog(cfg.home)
    for w in files.workflows.values():
        only = f" ({w.only_for[0].lower()}{w.only_for[1:]})" if w.only_for else ""
        print(f"{w.name}: {w.description}{'' if w.auto else ' (only you choose it)'}{only}")
    print(f"Files: {cfg.home / 'workflows'} and {cfg.home / 'agents'}")
    for path in [p for kind in workflows.KINDS for p in files.additions(kind)]:
        print(f"Your addition to {path.parent.name}/{path.name}: {path}")
    extra = files.unknown_projects(cfg.now.projects)
    for line in [*files.problems, *extra, *map(workflows.newer, workflows.outdated(cfg.home))]:
        print(line)


def needed_adapters(cfg: config.Config) -> list[str]:
    """Those for the projects' own agents, without Orchestrator. Others come with their first task."""
    used = {cfg.harness_for(p.name) for p in cfg.projects.values() if p.runner == "acp"}
    return [kind.ADAPTER for agent, kind in ADAPTED.items() if agent in used]


def sync(cfg: config.Config) -> None:
    for name in workflows.install(cfg.home):
        print(f"Copied {name} to {cfg.home}")
    for name in workflows.outdated(cfg.home):
        print(workflows.newer(name))
    for root in (Path.home() / ".agents/skills", Path.home() / ".claude/skills"):
        root.mkdir(parents=True, exist_ok=True)
        for skill in sorted((config.REPO / "skills").iterdir()):
            link = root / skill.name
            if link.is_symlink() and link.resolve() == skill:
                continue
            if link.exists() or link.is_symlink():
                raise CabanaError(f"{link} already exists and is not ours. Move it first.")
            link.symlink_to(skill)
            print(f"Linked {link}")
    for name in needed_adapters(cfg):
        try:
            if adapters.install(cfg.home, name):
                print(f"Installed {name} {adapters.pinned(name)}")
        except CabanaError as e:  # the next start tries again
            print(e, file=sys.stderr)
    for path in adapters.prune(cfg.home, [kind.ADAPTER for kind in ADAPTED.values()]):
        print(f"Deleted {path.name}, an old version")
    for p in cfg.projects.values():
        try:
            BothRunners(cfg).register(replace(p, harness=cfg.harness_for(p.name)))
        except CabanaError as e:
            raise CabanaError(forge.without_logins(str(e))) from None
        print(f"Applied settings to {p.name}")


def notifier() -> None:
    """Without it, notifications still come, from terminal-notifier."""
    try:
        if robot.build():
            print(f"Made {robot.app()}, which sends the notifications")
        if robot.program().exists() and robot.state(robot.program()) == "not requested yet":
            robot.ask()
            print('macOS asks whether "cabana" may send notifications. Click Allow.')
    except (OSError, subprocess.SubprocessError) as e:
        print(f"Notifications keep the icon of terminal-notifier: {e}", file=sys.stderr)


def doctor(cfg: config.Config) -> bool:
    ok = True
    new = not cfg.projects  # the setup page still shows what is left

    def check(good: bool, text: str, later: bool = False) -> None:
        nonlocal ok
        ok &= good or later
        print(("ok    " if good else "todo  " if later else "FAIL  ") + text)

    def run(*args: str) -> str:
        try:
            p = subprocess.run(args, check=False, capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as e:
            return f"error: {e}"
        return p.stdout or p.stderr

    pinned = tomllib.loads((config.REPO / "versions.toml").read_text())
    cursor = cfg.now.models_on("cursor") is not None
    if new and cursor and not shutil.which("cursor-agent"):
        check(False, "an agent (choose one on the page)", later=True)
        cursor = False
    # Both update often, so another version than the tested one is only worth a note.
    versions = [("ao", "version"), *([("cursor-agent", "--version")] if cursor else [])]
    for tool, arg in versions:
        found = run(tool, arg).strip()
        note = "" if found.startswith(pinned[tool]) else f" (last tested: {pinned[tool]})"
        works = re.match(r"\d+(\.\d+)+", found) is not None
        check(works, f"{tool} {found[:40] or 'printed no version'}{note}")
    for name in needed_adapters(cfg):
        there = adapters.program(cfg.home, name).exists()
        check(there, f"{name} {adapters.pinned(name)} (cabana sync)")
    if left := adapters.old(cfg.home, [kind.ADAPTER for kind in ADAPTED.values()]):
        megabytes = sum(map(adapters.size, left)) / 1e6
        check(
            True, f"old adapter versions take {megabytes:.0f} MB (cabana sync deletes unused ones)"
        )
    said = run("cursor-agent", "--list-models") if cursor else ""
    listed = {line.split(" - ")[0] for line in said.splitlines()}
    if cursor and cfg.harness == "cursor":
        for role in config.ROLES:
            check(cfg.models[role] in listed, f"{role} model {cfg.models[role]}", later=new)
    for p in cfg.projects.values():
        for role in config.ROLES if cfg.harness_for(p.name) == "cursor" else ():
            if model := p.models.get(role):
                check(model in listed, f"{p.name} {role} model {model}")
    for role, model in cfg.agents.get("cursor", {}).items():
        check(model in listed, f"cursor {role} model {model}")
    if cursor:
        quick = cfg.quick["cursor"]
        check(quick in listed, f"quick model {quick}", later=new)
    if used := {cfg.harness, *cfg.agents, *(cfg.harness_for(p) for p in cfg.projects)} - {"cursor"}:
        try:  # these agents have no model list to check against
            agents = {
                a["id"]: a for a in json.loads(run("ao", "agent", "ls", "--json"))["supported"]
            }
        except (ValueError, KeyError, TypeError):
            agents = {}
        for h in sorted(used):
            status = agents.get(h, {}).get("authStatus")
            # "configured" means ao found a login but has not verified it.
            unsure = "login not verified, " if status == "configured" else ""
            check(
                status in ("authorized", "configured"),
                f"{h} is installed and logged in ({unsure}its model names are not checked)",
                later=new,
            )
    check(shutil.which("cabana") is not None, "cabana is on PATH")
    for name in ("cabana-protocol", "cabana-feature", "save", "workflow"):
        for root in (".agents", ".claude"):
            found = (Path.home() / root / "skills" / name).exists()
            check(found, f"skill {name} in ~/{root} (cabana sync)")
    for problem in [*workflows.Catalog(cfg.home).problems, automerge.load(cfg.home).problem]:
        if problem:
            check(False, problem)
    for p in cfg.projects.values():
        check(p.path.is_dir(), f"project {p.name} at {p.path}")
        if p.runner == "acp" and cursor and cfg.harness_for(p.name) == "cursor":
            works = "ACP" in run("cursor-agent", "acp", "--help")
            check(works, f"{p.name} can run without Orchestrator (cursor-agent acp)")
        try:
            alone = p.path.is_dir() and local.no_remote(p.path)
        except CabanaError:
            alone = False
        if alone:
            try:
                local.check(p)
                check(True, f"{p.name} can merge into local {p.base}")
            except CabanaError as e:
                check(False, f"{p.name} can merge into local {p.base} ({e})")
            continue
        try:
            forge.forge_for(p).check()
            check(True, f"{p.name} can reach {p.forge_host}")
        except (CabanaError, OSError) as e:
            check(False, f"{p.name} can reach {p.forge_host} ({e})")
    check(shutil.which("terminal-notifier") is not None, "terminal-notifier (brew install)")
    by = "cabana" if robot.sender() != robot.TOOL else robot.TOOL
    allowed = by == "cabana" or robot.state(by) == "authorized"
    check(allowed, f"{by} allowed in System Settings > Notifications", later=new)
    check(service.loaded(), "login service (cabana service install)")
    running = service.running(cfg.home)
    check(running, "cabana serve is running")
    if running and (commit := service.commit(cfg.home)) and (here := update.commit()):
        note = "" if commit == here else f", not {update.name(here)} (cabana service install)"
        check(not note, f"it runs {update.name(commit)}{note}")
    return ok


def alone(command: list[str]) -> int:
    """Run a command in the same queue as the tests of push requests. Returns its exit code."""
    command = command[1:] if command[:1] == ["--"] else command
    if not command:
        raise CabanaError("Say which command, like `cabana alone npm test`.")
    home = config.home_dir()
    try:
        with config.locked(home, suite.LOCK, wait=False) as free:
            if free:
                return subprocess.call(command)
        print("Other tests are running. Waiting for them.", file=sys.stderr, flush=True)
        with config.locked(home, suite.LOCK):
            return subprocess.call(command)
    except FileNotFoundError as e:
        raise CabanaError(f"{e.filename} was not found.") from e


def run(a) -> None:
    if a.cmd == "alone":
        raise SystemExit(alone(a.command))
    if a.cmd in HUMAN_ONLY and config.own_chat():
        raise CabanaError(f"`cabana {a.cmd}` is for the user, not an agent.")
    cfg = config.load()
    store = Store(cfg.home / "cabana.db")
    ops = Ops(cfg, store, BothRunners(cfg))
    match a.cmd:
        case "new":
            if a.repeat and not a.at:
                raise CabanaError("--repeat needs --at with a time.")
            project = a.project or project_here(cfg)
            cfg.project(project)
            if a.automerge and config.own_chat():
                raise CabanaError("`--automerge` is for the user, not an agent.")
            if a.workflow:
                files = workflows.Catalog(cfg.home)
                files.workflow(a.workflow)  # refuses an unknown one
                files.check_project(a.workflow, project)
            if a.cloud:
                cloud.ready(ops, project)
                workflows.Catalog(cfg.home).check_cloud(a.workflow)
            with store.tx():
                task_id = store.new_task(
                    *(a.title, project, a.body),
                    name=a.name,
                    workflow=a.workflow,
                    cloud=a.cloud,
                    automerge=a.automerge,
                )
                for url in a.link:
                    store.add_link(task_id, url)
                ops.check_skills(task_id)
                if a.after:
                    after.choose(ops, task_id, T(a.after))
                if a.at:
                    schedule.choose(ops, task_id, a.at, a.repeat)
            print(f"T{task_id}")
            if a.start:
                warn_of_limit(ops, task_id)
                print(f"Started {ops.start(task_id)}")
        case "ls":
            list_tasks(store, a.all)
        case "show":
            show_task(store, T(a.task))
        case "name":
            if config.own_chat() and store.task(T(a.task))["name"]:
                raise CabanaError(f"{a.task} already has a name. Keep it.")
            store.rename(T(a.task), a.name)
        case "edit":
            if a.repeat and a.at in (None, "none"):
                raise CabanaError("--repeat needs --at with a time.")
            if {a.title, a.body, a.workflow, a.after, a.at} == {None}:
                raise CabanaError(
                    "Say what to change: --title, --body, --workflow, --after or --at."
                )
            with store.tx():
                ops.describe(T(a.task), a.title, a.body)
                if a.workflow is not None:
                    ops.pick_workflow(T(a.task), None if a.workflow == "auto" else a.workflow)
                if a.after is not None:
                    after.choose(ops, T(a.task), None if a.after == "none" else T(a.after))
                if a.at is not None:
                    schedule.choose(ops, T(a.task), None if a.at == "none" else a.at, a.repeat)
            print(prompts.context(store, T(a.task)))
        case "link":
            store.add_link(T(a.task), a.url, a.note)
        case "links":
            for x in store.find_links(a.text):
                print(f"T{x['task_id']} {x['name'] or x['title']}: {x['url']} {x['note']}".rstrip())
        case "start":
            warn_of_limit(ops, T(a.task))
            print(f"Started {ops.start(T(a.task))}")
        case "close":
            state = "waiting" if a.waiting else "blocked" if a.blocked else None
            if a.wake and not state:
                raise CabanaError("--wake needs --waiting or --blocked.")
            ops.close(T(a.task), state, a.waiting or a.blocked, a.wake, a.force)
        case "resume":
            ops.resume(T(a.task))
        case "continue":
            print(f"Started {takeover.start(ops, T(a.task), a.agent)}")
        case "done":
            ops.done(T(a.task), a.force)
        case "answer" | "followup":
            if a.cmd == "answer":
                ops.answer(Q(a.item), answer_text(store, a))
                if lost := json.loads(store.item(Q(a.item))["payload"] or "{}").get("lost"):
                    print(f"Automerge is off for {lost['workflow']} in {lost['project']}.")
            else:
                item_id, question = parse_part(a.item)
                ops.followup(item_id, a.text, question)
            if not service.running(cfg.home):
                print("Saved. It is sent when `cabana serve` runs.")
        case "message":
            ops.note(T(a.task), a.text)
            print("Saved. It is sent when the agent is free.")
        case "approve":
            said = ops.approve(Q(a.item))
            item = store.item(Q(a.item))
            p = json.loads(item["payload"])
            waits = p.get("before_merge")
            if testing(item):
                print("Approved. It goes on once its tests pass.")
            elif p.get("local"):
                print(said)
                if store.task(item["task_id"])["state"] == "done":
                    print(f"T{item['task_id']} is done.")
            else:
                then = f"Before merging: {waits}" if waits else "It merges when its checks pass."
                print(f"Pushed. {said}\n{then}")
        case "merge":
            ops.merge(T(a.task))
            print("Merged. The task finishes when the pipeline passes.")
        case "worktree-setup":
            block_push(Path.cwd())
        case "project":
            add_project(cfg, ops.runner, a)
        case "serve":
            ops.runner.log = True
            serve(ops)
        case "open":
            notify.open_item(Q(a.item), cfg.port)
        case "service":
            if a.action == "install":
                service.install(cfg.home)
                print(f"Running at http://127.0.0.1:{cfg.port}, and after every login.")
            else:
                service.uninstall(cfg.home)
                print("Removed.")
        case "workflows":
            if a.keep:
                workflows.keep(cfg.home, a.keep)
            list_workflows(cfg)
        case "sync":
            sync(cfg)
            notifier()
        case "release":
            titles = update.release()
            for t in titles:
                print(f"- {t}")
            print("Released." if titles else "Nothing new to release.")
        case "doctor":
            if not doctor(cfg):
                raise SystemExit(1)
        case "chat":
            list_chats(cfg, store, T(a.task))
        case "context":
            print(prompts.context(store, T(a.task)))
        case (
            "ask"
            | "request-push"
            | "request-project"
            | "repo"
            | "finds"
            | "done-step"
            | "decided"
            | "reply"
            | "tell"
            | "answered"
            | "workflow"
            | "level"
            | "step"
            | "check"
            | "skip-step"
            | "parts"
            | "subagent"
        ):
            agent(store, ops, a)


def answer_text(store: Store, a) -> str:
    """Only a card with several questions takes several answers."""
    item_id = Q(a.item)
    if len(a.text) > 1 and not questions.of(store.item(item_id)):
        raise CabanaError(f"Q{item_id} takes one answer. Put your own words in quotes.")
    return "\n".join(a.text)


def agent(store: Store, ops: Ops, a) -> None:
    task_id = store.item(parse_part(a.item)[0])["task_id"] if "item" in a else T(a.task)
    if runner_id := config.own_chat():
        own = store.one("SELECT task_id FROM session WHERE runner_id = ?", runner_id)
        if own and own["task_id"] != task_id:
            raise CabanaError(f"This chat belongs to T{own['task_id']}, not T{task_id}.")
    if a.cmd == "ask":
        item_id = ops.ask(task_id, sys.stdin.read())
        shown = ops.show(item_id) if runner_id else ""
        print(point_lines(store, store.item(item_id)))
        print(f"Asked Q{item_id}.{shown} End your turn now.")
    elif a.cmd == "request-push":
        item_id = ops.request_push(task_id, sys.stdin.read())
        tested = testing(store.item(item_id))
        does = "merges" if json.loads(store.item(item_id)["payload"]).get("local") else "pushes"
        print(point_lines(store, store.item(item_id)))
        runs = " cabana runs the tests now and wakes you if they fail." if tested else ""
        print(
            f"Requested as Q{item_id}. The user approves and cabana {does}.{runs} End your turn now."
        )
    elif a.cmd == "request-project":
        item_id = ops.request_project(task_id, sys.stdin.read())
        print(f"Asked Q{item_id}. The user answers in cabana. End your turn now.")
    elif a.cmd == "repo":
        print(ops.open_repo(task_id, a.project))
    elif a.cmd == "finds":
        code = ops.save_finds(task_id, a.project, a.other, a.how)
        print(f"Saved, and recorded as {code}. Carry on with the task.")
    elif a.cmd == "done-step":
        print(f"Reported as Q{ops.done_step(task_id, sys.stdin.read())}. End your turn now.")
    elif a.cmd == "subagent":
        if not runner_id:
            raise CabanaError("`cabana subagent` only works inside a task's chat.")
        ops.subagent(task_id, a.role, a.doing, sys.stdin.read(), runner_id, a.worktree)
        print(
            "Started. Start others that can run beside it, or end your turn. "
            "You are woken with the result."
        )
    elif a.cmd == "tell":
        print(f"Sent as Q{ops.tell(task_id, sys.stdin.read())}. End your turn now.")
    elif a.cmd == "reply":
        item_id, question = parse_part(a.item)
        ops.reply(item_id, sys.stdin.read(), a.visual, question)
        print("Sent. End your turn now.")
    elif a.cmd == "answered":
        ops.answered(Q(a.item), answer_text(store, a))
        print("Recorded. Carry on with the task.")
    elif a.cmd in ("workflow", "level"):
        print(f"Recorded. Follow this now:\n\n{ops.choose_workflow(task_id, a.name)}")
    elif a.cmd == "step":
        ops.step(task_id, a.name)
        print("Recorded. Carry on with the task.")
    elif a.cmd == "check":
        print(ops.check(task_id, a.name))
    elif a.cmd == "skip-step":
        print(f"Asked Q{ops.skip_step(task_id, a.name, a.why)}. End your turn now.")
    elif a.cmd == "parts":
        print(f"Recorded {ops.parts(task_id, sys.stdin.read())} parts. Carry on with the task.")
    else:
        print(f"Recorded as {ops.decided(task_id, a.text)}. Carry on with the task.")


def main() -> None:
    try:
        run(parser().parse_args())
    except CabanaError as e:
        sys.exit(f"cabana: {e}")
    except KeyboardInterrupt:
        sys.exit(130)
