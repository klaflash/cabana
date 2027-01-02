"""What you and the agent can do to a task. Shared by the CLI, the supervisor and the UI."""

import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from fnmatch import fnmatchcase
from pathlib import Path
from typing import TYPE_CHECKING

from cabana import (
    after,
    attached,
    automerge,
    away,
    cloud,
    config,
    earned,
    forge,
    gate,
    local,
    needed,
    projects,
    prompts,
    proof,
    questions,
    repos,
    revert,
    scan,
    schedule,
    skills,
)
from cabana.config import FAST_MODE, CabanaError, Config, Project, agents_known, locked
from cabana.runner import chats
from cabana.runner.base import (
    FINISHED,
    RUNNING,
    Runner,
    RunnerError,
    SessionLost,
    SessionStatus,
    Subagent,
)
from cabana.runner.cursor_cloud import CursorCloud
from cabana.skills import Skill
from cabana.store import Store, automatic, now, older_than, testing
from cabana.workflows import Catalog, Step, Workflow, listed
from cabana.worktree import block_push, git, worktree_for

if TYPE_CHECKING:
    from cabana.suite import Pipeline

VISUALS = (".html", ".png", ".svg")
CHECK_SECONDS = 20 * 60
SETTLE_SECONDS = 45  # for checks to appear. They did within 20 on GitHub and 1 on GitLab
SECOND_SECONDS = 15  # a new pull request can get more checks than its commit had
LATE_SECONDS = 120  # after a merge, keep looking for a check this long, also once the task is done
IN_USE = timedelta(hours=1)  # how long a merged branch waits for its folder to go
KEEP_DETAILS = timedelta(days=30)  # after its task ended, for the tool details of a chat
REJECTED = "Push request rejected. "
INTERRUPT_SECONDS = 10  # for an interrupted agent to stop working
SEND_BYTES = 4000  # of messages that go out as one
CLOUD_LOG = (
    20_000  # characters of a failed log for an agent in the cloud, which cannot read files here
)
LOG_END = 30  # lines of a failed log to show. The agent searches the file for the rest
BRIEF_WORDS = 40
POINT_WORDS = 20
UNDO_WORDS = 12
TITLE_LIMIT = 60  # characters of a question's title
MAX_POINTS = 4  # major risks count as risks
MAX_MAJOR = 2  # more would stop standing out
LOADED = {SessionStatus.WORKING, SessionStatus.IDLE}


def run_check(
    tree: Path,
    command: str,
    env: dict[str, str] | None = None,
    what: str = "Push request rejected",
    then: str = "Fix it, commit and retry.",
) -> None:
    """Run one of the project's own commands. Raises with the end of its output. `env` is added to
    the current environment."""
    try:
        p = subprocess.run(
            command,
            shell=True,  # written by the user in config.toml
            cwd=tree,
            env={**os.environ, **env} if env else None,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            errors="replace",
            timeout=CHECK_SECONDS,
        )
    except subprocess.TimeoutExpired as e:
        raise CabanaError(f"{what}: `{command}` ran over {CHECK_SECONDS // 60} minutes.") from e
    if p.returncode:
        raise CabanaError(f"{what}: `{command}` failed. {then}\n{p.stdout.strip()[-3000:]}")


def card_problems(title: str, title_limit: int, brief: str, points: dict[str, list]) -> list[str]:
    """What makes a card slow to read. Raises if a list is not a list of text."""
    problems = []
    if not 0 < len(title.strip()) <= title_limit:
        problems.append(f"title is {len(title)} characters, limit {title_limit}")
    if not 0 < len(brief.split()) <= BRIEF_WORDS:
        problems.append(f"brief is {len(brief.split())} words, limit {BRIEF_WORDS}")
    for name, texts in points.items():
        if not isinstance(texts, list) or not all(isinstance(x, str) for x in texts):
            raise CabanaError(f"{name} must be a list of text, or [] if there are none.")
        if len(texts) > (limit := MAX_MAJOR if name == "major_risks" else MAX_POINTS):
            problems.append(f"{len(texts)} {name}, limit {limit}. Merge related ones")
        for n, x in enumerate(texts, 1):
            if not 0 < len(x.split()) <= POINT_WORDS:
                problems.append(f"{name} {n} is {len(x.split())} words, limit {POINT_WORDS}")
    every = len({*points["risks"], *points["major_risks"]})
    if len(points["risks"]) <= MAX_POINTS < every:
        problems.append(
            f"{every} risks with the major ones, limit {MAX_POINTS}. Merge related ones"
        )
    return problems


def _since(tree: Path, base: str, alone: bool) -> str:
    """The branch's own changes, as Git names them: since the base branch, or the local one if there
    is no remote."""
    try:
        if not alone:
            git(tree, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{base}")
            base = f"origin/{base}"
    except CabanaError:
        pass
    return f"{base}...HEAD"


def diff_size(tree: Path, base: str, alone: bool = False) -> dict[str, int]:
    """What the branch adds to the base branch."""
    text = git(tree, "diff", "--shortstat", _since(tree, base, alone))
    counts = {}
    for key, word in (("files", "file"), ("added", "insertion"), ("removed", "deletion")):
        m = re.search(rf"(\d+) {word}", text)
        counts[key] = int(m[1]) if m else 0
    return counts


def changed_lines(tree: Path, base: str, commit: str) -> list[str]:
    """What a commit adds to and removes from the base branch, by file, without where in the file.
    So it stays the same if the base branch changed something else."""
    since = _since(tree, base, False).removesuffix("HEAD") + commit
    how = ("-U0", "--binary", "--no-renames", "--no-color", "--no-ext-diff", "--no-textconv")
    lines = git(tree, "diff", *how, since).split("\n")
    return [x for x in lines if not x.startswith(("@@ ", "index "))]


TEST_FOLDERS = {"tests", "__tests__"}
TEST_FILES = ("test_*", "*_test.*", "*.test.*", "*.spec.*", "conftest.py")


def file_states(tree: Path, base: str, alone: bool = False) -> list[tuple[str, str]]:
    """Each file that the branch changes, with A, M or D. A renamed one is a new and a deleted one."""
    how = ("--name-status", "--no-renames", "-z")
    parts = git(tree, "diff", *how, _since(tree, base, alone)).split("\0")
    return list(zip(parts[::2], parts[1::2], strict=False))


PIPELINE_FILES = (".github/*", ".gitlab/*", ".gitlab-ci.yml")


def pipeline_changed(files: list[tuple[str, str]]) -> list[str]:
    """What can change the checks that a pipeline runs, also new files."""
    return sorted({f for _, f in files if any(fnmatchcase(f, x) for x in PIPELINE_FILES)})


def tests_changed(files: list[tuple[str, str]]) -> list[str]:
    """The tests that the branch changed or deleted, which can make a check pass. Not new ones."""
    out = []
    for state, name in files:
        *folders, file = name.split("/")
        test = TEST_FOLDERS & set(folders) or any(fnmatchcase(file, x) for x in TEST_FILES)
        if state in ("M", "D") and test:
            out.append(name)
    return sorted(out)


def visual_path(value) -> Path | None:
    if not value:
        return None
    path = Path(value).resolve() if isinstance(value, str) else None
    if path is None or not path.is_file() or path.suffix not in VISUALS:
        raise CabanaError(f"visual must be an existing .html, .png or .svg file: {value}")
    return path


def _question(q: dict) -> dict:
    """What an agent sent for one question. Raises if a part is missing or not text."""
    recommend = q["recommend"]
    out = {k: q[k] for k in ("title", "brief", "undo")}
    out["options"] = [
        {"key": o["key"], "label": o["label"], "detail": o.get("detail", "")} for o in q["options"]
    ]
    texts = [recommend, *out.values(), *(v for o in out["options"] for v in o.values())]
    if not all(isinstance(x, str) for x in texts if x is not out["options"]):
        raise CabanaError("Every value must be text.")
    out["undo"] = out["undo"].strip()
    for o, given in zip(out["options"], q["options"], strict=True):
        o["key"] = o["key"].lower()
        o["recommended"] = o["key"] == recommend.lower()
        o["visual"] = given.get("visual")
    return out | {
        "visual": q.get("visual"),
        "risks": q["risks"],
        "major_risks": q.get("major_risks", []),
    }


def _question_problems(q: dict, decided: list) -> list[str]:
    points = {"risks": q["risks"], "decided": decided, "major_risks": q["major_risks"]}
    problems = card_problems(q["title"], TITLE_LIMIT, q["brief"], points)
    if not 0 < (n := len(q["undo"].split())) <= UNDO_WORDS:
        problems.append(f"undo is {n} words, limit {UNDO_WORDS}")
    options = q["options"]
    for o in options:
        for part, limit in (("label", 6), ("detail", 15)):
            if (n := len(o[part].split())) > limit:
                problems.append(f"option {o['key']}'s {part} is {n} words, limit {limit}")
    if not 2 <= len(options) <= 4:
        problems.append(f"{len(options)} options, need 2 to 4")
    keys = [o["key"] for o in options]
    if keys != list("abcd")[: len(keys)]:  # also the shortcut in the UI, and a file name
        problems.append("option keys must be a, b, c, d in order")
    if not any(o["recommended"] for o in options):
        problems.append("recommend must be one option key")
    return problems


def checks_name(projects: Iterable[Project], gated: bool) -> str | None:
    """What the step is called in which cabana runs the projects' commands, or those of the
    workflow's own checks. None if there are none."""
    found = [p for p in projects if p.test or p.lint]
    if found:
        return "Run tests" if any(p.test for p in found) else "Run lint"
    return "Run checks" if gated else None


def lacks_folder(steps: str) -> bool:
    """Whether a block of commands for the user does not say first where to run it."""
    for block in re.findall(
        r"^\s*```(?:sh|bash|zsh|shell)\s*\n(.*?)^\s*```", steps, re.MULTILINE | re.DOTALL
    ):
        lines = [x.strip() for x in block.splitlines()]
        first = next((x for x in lines if x and not x.startswith("#")), "")
        if not re.match(r"cd [\"']?[/~]", first):
            return True
    return False


class Ops:
    def __init__(
        self,
        cfg: Config,
        store: Store,
        runner: Runner,
        cloud: CursorCloud | None = None,
        pipeline: "Pipeline | None" = None,
    ):
        """With a `pipeline`, every task must run in the cloud."""
        self.cfg, self.store, self.runner = cfg, store, runner
        self.cloud, self.pipeline = cloud or CursorCloud(), pipeline

    # chats
    def start(self, task_id: int, settle: bool = False) -> str:
        """`settle`: only to ask you what is open. Then it goes back to the backlog."""
        t = self.store.task(task_id)
        if t["state"] == "done":
            raise CabanaError(f"T{task_id} is done.")
        if self.store.session(task_id):
            raise CabanaError(f"T{task_id} already has a chat. Use `cabana resume T{task_id}`.")
        if not t["project"]:
            raise CabanaError(f"T{task_id} has no project. Pick one on its page first.")
        if (
            not t["cloud"]
            and not t["lead_agent"]
            and self.files(task_id).setting(t["workflow"]) == "quick"
        ):
            config.check_cursor()  # only now, so the bar can still show the old answer
        if settle and t["cloud"]:
            raise CabanaError("A task in the cloud asks its questions when it starts.")
        kept = self._kept_files(task_id)
        files = Catalog(self.cfg.home).copy_to(kept)  # later changes are for later tasks
        t = self.store.task(task_id)  # from here on it cannot be edited, but it could until now
        try:
            self.store.set("task", task_id, settling=int(settle))
            files.check_project(t["workflow"], t["project"])
            if t["cloud"]:
                files.check_cloud(t["workflow"], self.cfg.project(t["project"]))
                # It checks the skills on the newest base branch.
                return self._started(task_id, cloud.start(self, task_id))
            if self.cfg.project(t["project"]).repo:
                raise CabanaError(f"{t['project']} is not on this computer. Start it in the cloud.")
            try:
                found = self.check_skills(task_id)
            except CabanaError:
                project = self.cfg.project(t["project"])
                if local.no_remote(project.path):
                    raise
                with suppress(CabanaError):  # offline, the reason above says more
                    cloud.fetch(project.path, project.base)  # it can be new there
                found = self.check_skills(task_id)
            first = prompts.start(self.store, task_id, files, self._setup(t), found)
            return self._started(task_id, self._spawn(task_id, first))
        except BaseException:
            if not self.store.session(task_id):
                self.store.set("task", task_id, settling=0)
                shutil.rmtree(kept, ignore_errors=True)
            raise

    def _started(self, task_id: int, runner_id: str) -> str:
        with self.store.tx():
            if not self.store.task(task_id)["settling"]:  # else it still starts when you said
                schedule.carry_on(self, self.store.task(task_id))  # you started it early
                self.store.set("task", task_id, starts_after=None, starts_at=None)
            self.store.withdraw_start(task_id)
        return runner_id

    def settled(self, task_id: int, summary: str) -> None:
        """The lead has no questions left. The supervisor puts the task back once its turn is over."""
        if not summary.strip():
            raise CabanaError("The summary is empty.")
        self._refuse_old_text(task_id)
        with self.store.tx():
            if not self._named_task(task_id)["settling"]:
                raise CabanaError(f"T{task_id} has started. Carry on with the task.")
            if any(i["kind"] == "decision" for i in self.store.open_items(task_id)):
                raise CabanaError(f"T{task_id} has an open question. End your turn.")
            self.store.withdraw_replies(task_id)
            self.store.set("task", task_id, settling=2, summary=summary)
            self.store.turn_worked(task_id)

    def put_back(self, task_id: int) -> None:
        """Make a task whose questions are answered one that has not started, with the answers. Its
        chat and folder go, because the start works on the code as it is then."""
        chat = self.store.session(task_id)["runner_id"]
        self._stop_subagents(task_id, chat)
        try:
            left = self._clear(task_id)
        except CabanaError as e:
            left = f"Its folder or branch could not be deleted: {forge.without_logins(str(e))}"
        if left:
            self.runner.discard(chat)
        left = [*([left] if left else []), *self._clear_repos(task_id)]
        chats.prune(self.cfg.home, {chat})
        with self.store.tx():
            t = self.store.task(task_id)
            # A branch that had to stay is still in use in its folder, so the start needs another.
            branch = f"{t['branch']}-next" if left else None
            self.store.forget_sessions(task_id)
            self.store.set("task", task_id, settling=0, branch=branch)
            self.store.event(task_id, "stage", "")
            self._note_kept(task_id, left)
            scan.settle(self.store, t)
            shutil.rmtree(self._kept_files(task_id), ignore_errors=True)

    def _refuse_while_settling(self, t) -> None:
        if t["settling"]:
            raise CabanaError(
                f"The user has not started T{t['id']}, only asked for its open questions. Build "
                f"nothing. Once all are answered, run `cabana settled T{t['id']}`."
            )

    def _kept_files(self, task_id: int) -> Path:
        return self.cfg.home / "files" / f"T{task_id}" / "started-with"

    def files(self, task_id: int) -> Catalog:
        """The workflows and roles of a task: as they were when it started, or as they are now."""
        kept = self._kept_files(task_id)
        return Catalog(kept, shipped=None) if kept.is_dir() else Catalog(self.cfg.home)

    def check_skills(
        self, task_id: int, steps: Iterable[Step] | None = None, agent: str | None = None
    ) -> dict[str, Skill]:
        """The skills that these steps name, by name. Raises if the task's agent, or the one given,
        lacks one. Without steps, those of the task's workflow. A task without a project is checked
        when it starts."""
        t = self.store.task(task_id)
        if steps is None:
            flow = self.files(task_id).workflows.get(t["workflow"])
            steps = flow.steps if flow else ()
        names = dict.fromkeys(s.skill for s in steps if s.skill)
        if not names or not t["project"]:
            return {}
        project, s = self.cfg.project(t["project"]), self.store.session(task_id)
        agent = agent or (s["agent"] if s and s["agent"] else self.lead(t)["agent"])
        return {n: skills.find(n, project, agent, bool(t["cloud"])) for n in names}

    def found_skills(
        self, task_id: int, steps: Iterable[Step], agent: str | None = None
    ) -> dict[str, Skill]:
        """The same without those that the agent lacks, for a task that must go on."""
        found = {}
        for step in steps:
            with suppress(CabanaError):
                found |= self.check_skills(task_id, [step], agent)
        return found

    def choose_workflow(self, task_id: int, name: str) -> str:
        """The lead's own choice. Returns what the lead must do."""
        flow = self.files(task_id).workflow(name)
        if not flow.auto:
            raise CabanaError(f"Only the user chooses {name}.")
        t = self.store.task(task_id)
        self.files(task_id).check_project(name, t["project"])
        if t["cloud"]:
            self.files(task_id).check_cloud(name, self.cfg.project(t["project"]))
        now_on = self.files(task_id).workflows.get(t["workflow"])
        if now_on and now_on.proves and name != now_on.name and proof.runs(self.store, task_id):
            raise CabanaError(f"T{task_id} has been checked, so it stays on {now_on.name}.")
        if now_on and name != now_on.name and not revert.running(self.store, t):
            for s in gate.checked(now_on):
                if any(not r["passed"] for r in gate.runs(self.store, task_id, s)):
                    raise CabanaError(f"T{task_id} failed {s.name}, so it stays on {now_on.name}.")
            files = self.files(task_id)
            roles = {s.role for s in needed.steps(flow, files)}
            # If you set the workflow, the store says so below.
            if t["workflow_by"] != "user" and (
                lost := [s.name for s in needed.steps(now_on, files) if s.role not in roles]
            ):
                raise CabanaError(
                    f"T{task_id} stays on {now_on.name}, because {name} has no {listed(lost)}."
                )
        try:
            found = self.check_skills(task_id, flow.steps)
        except CabanaError as e:
            raise CabanaError(
                f"{name} cannot be used here. {e} Choose another workflow, and say so in `decided`."
            ) from e
        self.store.choose_workflow(task_id, name)
        must = needed.steps(flow, self.files(task_id))
        return prompts.instructions(flow, task_id, found, bool(t["cloud"]), must)

    def step(self, task_id: int, name: str) -> None:
        """The lead begins a step that cabana cannot see by itself."""
        t = self.store.task(task_id)
        flow = self._flow(t)
        steps = [s.name for s in flow.steps]
        if name not in steps:
            raise CabanaError(f"Unknown step '{name}'. {flow.name} has: {', '.join(steps)}.")
        self._refuse_past_a_check(t, flow, steps.index(name))
        self._refuse_without(t, steps.index(name))
        self.store.event(task_id, "step", name)

    def _flow(self, t) -> Workflow:
        if not t["workflow"]:
            raise CabanaError(f"Choose the workflow first, with `cabana workflow T{t['id']} NAME`.")
        return self.files(t["id"]).workflow(t["workflow"])

    def _refuse_past_a_check(self, t, flow: Workflow, n: int) -> None:
        """The lead begins the workflow's step number `n`."""
        first = gate.first_unsettled(self.store, t["id"], flow)
        if first is not None and n > first and not revert.running(self.store, t):
            step = flow.steps[first]
            raise CabanaError(
                f"{step.name} has not passed yet. Commit, then run `{gate.command(t['id'], step)}`."
            )

    def _lacking(self, t, before: int | None = None) -> list[str]:
        """What the task's required steps still need, or only those before step number `before`."""
        files = self.files(t["id"])
        flow = files.workflows.get(t["workflow"])
        must = [s for s in needed.steps(flow, files) if s in flow.steps[:before]] if flow else []
        if not must or revert.running(self.store, t):
            return []
        ran = needed.helpers(self.store, t["id"], [] if t["cloud"] else self.runner.subagents())
        why = ((s, needed.lacks(self.store, t["id"], flow, files, s, ran)) for s in must)
        return [f"{s.name}: {x}" for s, x in why if x]

    def _refuse_without(self, t, before: int | None = None, rejected: str = "") -> None:
        if lacking := self._lacking(t, before):
            raise CabanaError(
                f"{rejected}{t['workflow']} requires a step that is not done. {'; '.join(lacking)}. Do that "
                "first. If its sub-agent failed twice or cannot start, ask the user with "
                f'`cabana skip-step T{t["id"]} STEP "why"`.'
            )

    def skip_step(self, task_id: int, name: str, why: str) -> int:
        """The lead cannot get a required step done. Only you can skip it."""
        why = " ".join(why.split())
        if not 0 < (n := len(why.split())) <= BRIEF_WORDS:
            raise CabanaError(f"why is {n} words, limit {BRIEF_WORDS}.")
        t = self._named_task(task_id)
        must = {s.name: s for s in needed.steps(self._flow(t), self.files(task_id))}
        if name not in must:
            known = ", ".join(must) or "none"
            raise CabanaError(f"'{name}' is not a required step. The required ones: {known}.")
        if needed.skipped(self.store, task_id, must[name]):
            raise CabanaError(f"The user skipped {name}. Go on.")
        if not any(x.startswith(f"{name}: ") for x in self._lacking(t)):
            raise CabanaError(f"{name} is done. Go on.")
        with self.store.tx():
            self._agent_task(task_id)
            if any(i["kind"] == "decision" for i in self.store.open_items(task_id)):
                raise CabanaError(f"T{task_id} already has an open question. End your turn.")
            item_id = self.store.add_item(
                task_id,
                "decision",
                f"Go on without {name}?",
                why,
                payload=json.dumps({"needed": name}),
                options=prompts.skip_options(must[name]),
            )
            self.store.turn_worked(task_id)
        return item_id

    def check(self, task_id: int, name: str) -> str:
        """Run the check of a step that the lead has done. Returns what to tell the lead, or raises
        with the end of the output."""
        t = self._named_task(task_id)
        if t["cloud"]:
            raise CabanaError("cabana runs the checks of a cloud task at its push request.")
        flow = self._flow(t)
        known = ", ".join(s.name for s in gate.checked(flow)) or "none"
        step = next((s for s in flow.steps if s.name == name), None)
        if not step:
            raise CabanaError(f"Unknown step '{name}'. The steps with a check: {known}.")
        if not step.check:
            raise CabanaError(f"{name} has no check. The steps with one: {known}.")
        if revert.running(self.store, t):
            return "A revert needs no checks. Go on."
        if gate.skipped(self.store, task_id, step):
            raise CabanaError(f"The user skipped {name}. Go on.")
        if any(i["kind"] == "decision" for i in self.store.open_items(task_id)):
            raise CabanaError(f"T{task_id} has an open question. End your turn.")
        chat = self.store.session(task_id)
        commits = self._commits(t, "Commit it first, so that what is checked is what you push")
        if gate.passed(self.store, task_id, step, commits):
            return f"{name} already passed at this commit. Go on."
        then = f"Fix the cause, commit and run `{gate.command(task_id, step)}` again."
        self._run_step(t, chat, step, self._folders(t), commits, name, then)
        return f"{name} passed. Go on."

    def _run_step(
        self,
        t,
        chat,
        step: Step,
        folders: dict[str, Path],
        commits: dict[str, str],
        what: str,
        then: str,
    ) -> None:
        """Run a step's check and save the result. If it fails, raise `gate.CheckFailed` with `then`,
        or ask the user after the last try. `chat` is the one that wanted it, as it was then."""
        task_id = t["id"]
        if t["project"] not in folders:
            raise CabanaError(f"{what}: no worktree has T{task_id}'s branch.")
        env = None
        if len(folders) > 1:
            env = repos.variables(self.cfg.project(t["project"]), folders)
        failed = None
        try:
            run_check(folders[t["project"]], step.check, env, what, "")
        except CabanaError as e:
            failed = str(e)
        self._still_on(task_id, chat)
        saved = {"step": step.name, "command": step.check, "passed": not failed, "commits": commits}
        if not failed:
            self._unchanged(folders, commits, "The check left it", f"{what}. ")
            with self.store.tx():
                self._still_on(task_id, chat)
                self.store.event(task_id, "check", json.dumps(saved | {"output": ""}))
            return
        first, more, output = failed.partition("\n")
        said = first.strip().removeprefix(f"{what}: ")
        output = output if more else said  # over the time limit, which leaves no output
        item = None
        with self.store.tx():
            self._still_on(task_id, chat)
            self.store.event(task_id, "check", json.dumps(saved | {"output": output}))
            n = gate.failures(self.store, task_id, step)
            if n >= step.tries:
                self.store.withdraw(task_id, "decision")
                item = self.store.add_item(
                    task_id,
                    "decision",
                    f"{step.name} failed" + (f" {n} times" if n > 1 else ""),
                    prompts.check_brief(step.check, output),
                    payload=json.dumps({"check": {"step": step.name, "command": step.check}}),
                    options=prompts.check_options(step),
                )
                self.store.turn_worked(task_id)
        text = f"{what}, try {n} of {step.tries}: {said}"
        shown = f"\n{output}" if more and output else ""
        if item:
            text += f"{shown}\nThe user was asked as Q{item}. End your turn now."
        else:
            text += f" {then}{shown}"
        raise gate.CheckFailed(text, item)

    def _still_on(self, task_id: int, chat) -> None:
        """Raises if you ended the task, or stopped or replaced its chat, since `chat` was read."""
        self._agent_task(task_id)
        s = self.store.session(task_id)
        if chat and (s["id"], s["stops"]) != (chat["id"], chat["stops"]):
            raise CabanaError(prompts.STOPPED)  # also if you wrote to it again since

    def parts(self, task_id: int, text: str) -> int:
        """The lead split a step into parts, one `ROUND: name` per line. This replaces an earlier
        split. Returns how many there are."""
        t = self.store.task(task_id)
        flow = self.files(task_id).workflows.get(t["workflow"])
        if not flow or not any(s.parts for s in flow.steps):
            raise CabanaError("This task's workflow has no step with parts.")
        parts = []
        for line in filter(str.strip, text.splitlines()):
            m = re.fullmatch(r"\s*(\d+):\s*(\S.*?)\s*", line)
            if not m:
                raise CabanaError(f"Send one `ROUND: name` per line, not: {line.strip()}")
            parts.append({"round": int(m[1]), "name": m[2]})
        if not parts:
            raise CabanaError("Send the parts on stdin, one `ROUND: name` per line.")
        self.store.event(task_id, "parts", json.dumps(parts))
        return len(parts)

    def assign(self, task_id: int, project: str) -> str | None:
        """Give a task saved without a project its project. It does not start.
        If its workflow is not for that project, the workflow is cleared and its label returned."""
        self.cfg.project(project)  # refuses an unknown one
        with self.store.tx():
            t = self.store.task(task_id)
            if t["state"] == "done":
                raise CabanaError(f"T{task_id} is done.")
            if t["project"]:
                raise CabanaError(f"T{task_id} is already in {t['project']}.")
            dropped = None
            flow = Catalog(self.cfg.home).workflows.get(t["workflow"]) if t["workflow"] else None
            if flow and not flow.fits(project):
                dropped = flow.label
                self.store.set("task", task_id, project=project, workflow=None, workflow_by=None)
            else:
                self.store.set("task", task_id, project=project)
            return dropped

    def _editable(self, task_id: int):
        """The task, if it has not started. Its files are copied as soon as it starts, which can be
        minutes before it has a chat."""
        t = self.store.task(task_id)
        if t["state"] == "done":
            raise CabanaError(f"T{task_id} is done.")
        if self.store.session(task_id):
            raise CabanaError(f"T{task_id} has started, so it cannot be edited.")
        if self._kept_files(task_id).is_dir():
            raise CabanaError(f"T{task_id} is starting, so it cannot be edited.")
        return t

    def describe(
        self,
        task_id: int,
        title: str | None = None,
        body: str | None = None,
        files: list[str] | None = None,
    ) -> None:
        """Change what a task that has not started asks for, also while only its questions are asked.
        Call it in a transaction."""
        t = self.store.task(task_id)
        asking = t["state"] != "done" and t["settling"] and self.store.session(task_id)
        if not asking:
            self._editable(task_id)
        before = scan.mark(self.store, t)
        if title is not None:
            if not title.strip():
                raise CabanaError("A task needs a title.")
            self.store.set("task", task_id, title=title.strip())
        if body is not None:
            self.store.set("task", task_id, body=body)
        if files is not None:
            attached.replace(self.store, task_id, files)
        if asking and scan.mark(self.store, self.store.task(task_id)) != before:
            # Its questions were about the old text, so the chat asks again what is still open.
            self.store.withdraw(task_id, "decision", "stopped")
            self.store.withdraw_replies(task_id)
            self.store.set("task", task_id, settling=1)
            if not self._edit_on_its_way(task_id):
                self.store.add_message(task_id, "answer", prompts.edited(task_id))
            self.store.release(task_id)

    def _edit_on_its_way(self, task_id: int):
        told = prompts.edited(task_id)
        return next((m for m in self.store.pending(task_id) if m["body"] == told), None)

    def _refuse_old_text(self, task_id: int) -> None:
        """The chat reports on a text that you edited during its turn. It hears so right here."""
        if m := self._edit_on_its_way(task_id):
            self.store.set("message", m["id"], delivered_at=now(), error=None)
            raise CabanaError(prompts.edited(task_id))

    def pick_workflow(self, task_id: int, name: str | None) -> None:
        """Your choice for a task that has not started, which the lead cannot change. None: the lead
        chooses. One on the quick model drops the model you picked, and an agent without a quick
        one, like in the bar. Call it in a transaction."""
        t = self._editable(task_id)
        if name:
            files = self.files(task_id)
            setting = files.workflow(name).model  # refuses an unknown one
            files.check_project(name, t["project"])
            if t["cloud"]:
                files.check_cloud(name, self.cfg.projects.get(t["project"]))
            if setting == "quick":
                now, agent = self.cfg.now, t["lead_agent"]
                stays = not t["cloud"] and agent and now.quick_on(agent, t["project"])
                self.store.set("task", task_id, lead=None, lead_agent=agent if stays else None)
        by = "user" if name else None
        self.store.set("task", task_id, workflow=name or None, workflow_by=by)
        self.check_skills(task_id)

    def pick_lead(self, task_id: int, agent: str, model: str) -> None:
        """Choose the agent and lead model of a task that has not started. What is the same as the
        project's stays unset, so the task follows the settings. A workflow on the quick model ends
        if the task moves to another model, or to an agent without a quick one. Call it in a transaction."""
        if not model.strip():
            raise CabanaError("Pick a model.")
        t = self.store.task(task_id)
        if t["state"] == "done":
            raise CabanaError(f"T{task_id} is done.")
        if self.store.session(task_id):
            raise CabanaError(f"T{task_id} has started, so its lead model cannot change.")
        settings = self.cfg.now
        if t["cloud"]:
            return self._pick_cloud_lead(t, agent, model, settings.cloud)
        label = agents_known(settings).get(agent)
        if not label:
            raise CabanaError(f"Unknown agent '{agent}'.")
        pick = {"agent": agent, "model": model}
        setting = self.files(task_id).setting(t["workflow"])
        ends = setting == "quick" and (
            pick != settings.standard(t["project"], "quick", agent)
            or not settings.quick_on(agent, t["project"])
            and agent != settings.standard(t["project"], "quick")["agent"]
        )
        if ends:
            setting = "lead"
        standard = settings.standard(t["project"], setting, agent)["model"]
        if not standard:
            raise CabanaError(f"No standard models for {label}. Set them under Models.")
        lead = model if model != standard else None
        own = lead or agent != settings.standard(t["project"], setting)["agent"]
        self.store.set("task", task_id, lead=lead, lead_agent=agent if own else None)
        if ends:
            self.store.set("task", task_id, workflow=None, workflow_by=None)

    def _pick_cloud_lead(self, t, agent: str, model: str, models: dict[str, str]) -> None:
        """The same in the cloud, which has its own models. Its sub-agents stay on those."""
        if agent != self.cloud.agent:
            raise CabanaError(f"A task in the cloud runs on {self.cloud.label}.")
        setting = self.files(t["id"]).setting(t["workflow"])
        if setting == "quick" and model != models["quick"]:
            setting = "lead"
            self.store.set("task", t["id"], workflow=None, workflow_by=None)
        own = model != models[setting]
        self.store.set(
            "task", t["id"], lead=model if own else None, lead_agent=agent if own else None
        )

    def delete(self, task_id: int) -> None:
        """Remove a task that has not started. It has no chat, folder or branch yet."""
        with self.store.tx():
            if self.store.task(task_id)["state"] == "done":
                raise CabanaError(f"T{task_id} is done.")
            if self.store.session(task_id):
                raise CabanaError(f"T{task_id} has started, so it cannot be deleted.")
            for t in self.store.waiting_to_start(task_id):
                after.ask(self, t, "was deleted")
            self.store.delete_task(task_id)

    def lead(self, t) -> dict[str, str]:
        """What a task that has not started will run on. No model if its agent has none set."""
        setting = self.files(t["id"]).setting(t["workflow"])
        if t["cloud"]:
            return {"agent": self.cloud.agent, "model": t["lead"] or self.cfg.now.cloud[setting]}
        standard = self.cfg.now.standard(t["project"], setting, t["lead_agent"])
        return standard | ({"model": t["lead"]} if t["lead"] else {})

    def _setup(self, t, agent: str | None = None) -> Project:
        """The task's project on the task's agent. After the start that changes only if you continue
        a stopped task on another `agent`, so the lead and its sub-agents always run on the same
        one."""
        s = self.store.session(t["id"])
        now = self.cfg.now
        if t["cloud"]:
            if t["project"] not in now.projects:
                return now.project(t["project"])  # refuses it
            project = now.projects[t["project"]]
            return replace(project, harness=self.cloud.agent, models=now.cloud)
        if agent:
            s = None  # a new chat
        agent = agent or (s and s["agent"]) or t["lead_agent"]
        if not agent:
            setting = self.files(t["id"]).setting(t["workflow"])
            agent = now.standard(t["project"], setting)["agent"]
        return now.project(t["project"], agent)

    def branch_name(self, t) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", t["title"].lower()).strip("-")[:40].strip("-")
        return t["branch"] or f"cabana/T{t['id']}-{slug}".rstrip("-")

    def _spawn(self, task_id: int, prompt: str, agent: str | None = None) -> str:
        """`agent` is one that the task moves to, with its standard model."""
        t = self.store.task(task_id)
        project = self._setup(t, agent)
        branch = self.branch_name(t)
        own = not agent and t["lead"] and t["lead_agent"] == project.harness
        setting = self.files(task_id).setting(t["workflow"])
        standard = self.cfg.now.standard(t["project"], setting, project.harness)["model"]
        model = t["lead"] if own else standard
        name = f"T{task_id} {t['name'] or t['title']}"
        started = now()
        fast = setting == "quick" and project.harness in FAST_MODE
        runner_id = self.runner.start(project, name, prompt, model, branch, fast)
        with self.store.tx():
            s = self.store.add_session(task_id, runner_id, model, project.harness)
            if any(i["created_at"] >= started for i in self.store.open_items(task_id)):
                self.store.set("session", s, turn_open=0)  # it reported before we got here
                self.store.fill_model(task_id, model)
            self.store.set("task", task_id, branch=branch)
            if agent:
                self.store.set("task", task_id, lead=None, lead_agent=agent)
        return runner_id

    def _reopen(self, task_id: int, text: str | None) -> None:
        """Load the task's chat and give it text. Falls back to a new chat on the same branch."""
        s = self.store.session(task_id)
        if s is None:
            raise CabanaError(f"T{task_id} has no chat. Use `cabana start T{task_id}`.")
        rid = s["runner_id"]
        try:
            status = self.runner.status_of(rid)
            if status is SessionStatus.GONE:
                raise SessionLost(f"{rid} is gone.")
            if self._block_push(task_id) and status in LOADED:
                self.runner.stop(rid)  # a chat reads the rule only when it starts
                status = SessionStatus.STOPPED
            if status not in LOADED:
                self.runner.resume(rid)
                status = SessionStatus.IDLE
            if text:
                self.runner.send(rid, text)
        except SessionLost as e:
            if not text:
                raise CabanaError(f"{e} A new chat starts when you answer the open item.") from e
            self._replace(task_id, rid, text)
            return
        with self.store.tx():
            self.store.set("session", s["id"], closed_at=None, status=status, status_at=now())

    def _block_push(self, task_id: int) -> bool:
        """For worktrees made before cabana did this. New ones get it before their chat starts."""
        t = self.store.task(task_id)
        tree = worktree_for(self.cfg.project(t["project"]).path, t["branch"])
        return bool(tree and tree.exists() and block_push(tree))

    def _replace(self, task_id: int, old_id: str, text: str) -> None:
        self._stop_subagents(task_id, old_id)  # they would keep editing the worktree
        t = self.store.task(task_id)
        repo = self.cfg.project(t["project"]).path
        tree = worktree_for(repo, t["branch"])
        if tree and git(tree, "status", "--porcelain").strip():
            raise CabanaError(
                f"T{task_id}'s chat is lost and its worktree has uncommitted work: {tree}. "
                "Commit it there, then resume again."
            )
        self.runner.discard(old_id)
        if tree and tree.exists():
            git(repo, "worktree", "remove", str(tree))  # refuses if anything is uncommitted
        files = self.files(task_id)
        flow = files.workflows.get(t["workflow"])
        found = self.found_skills(task_id, flow.steps if flow else ())
        first = prompts.handoff(self.store, task_id, files, self._setup(t), text, found)
        self._spawn(task_id, first)
        self.store.event(task_id, "chat", f"{old_id} could not be resumed. Started a new chat.")

    def resume(self, task_id: int) -> None:
        if self.store.task(task_id)["state"] == "done":
            raise CabanaError(f"T{task_id} is done.")
        waiting = any(i["kind"] in ("decision", "push") for i in self.store.open_items(task_id))
        # With an open question, an undelivered answer or an open PR, there is nothing to tell the
        # agent. For a PR, you say in the chat what to change.
        quiet = waiting or self.store.pending(task_id) or self.store.pr_open(task_id)
        text = None if quiet else prompts.resume(task_id)
        away = self.store.task(task_id)["cloud"]
        before = self.store.session(task_id)
        if broken := self.store.pipeline_item(task_id):
            t = self.store.task(task_id)
            project = self._last_pushed(t)
            place = self._place(t, project.name)
            if "conflict" in json.loads(broken["payload"]):
                text = prompts.fix_conflict(task_id, project.base, place)
            else:
                logs = self._failed_logs(project, broken, whole=away)
                text = prompts.fix_pipeline(broken, project.base, logs, not away, place)
        if not away:
            if text and before and before["stopped"]:  # `deliver` says it for one in the cloud
                text = prompts.together([text], stopped=True)
            with locked(self.cfg.home, f"task-{task_id}"):
                self._reopen(task_id, text)
        with self.store.tx():
            stopped = before and self._stop_since(before)  # while the chat loaded, so it stands
            if not stopped:
                self.store.release(task_id)
            self._activate(task_id)
            self._stop_auto_merge(task_id)  # you may ask for changes in the chat, unseen by cabana
            ready = self.store.ready_item(task_id)  # opening the chat does not change the PR
            self.store.withdraw(task_id, "stopped", "reminder")
            if ready:
                self.store.set("item", ready["id"], state="open")
            if away:  # sent like an answer, so it also arrives after an outage
                self._in_use(task_id)
                if text:
                    self.store.add_message(task_id, "answer", text)
            elif text and not stopped:
                self.store.open_turn(self.store.session(task_id)["id"])
            s = self.store.session(task_id)
            if s and not (stopped or text or self.store.pending(task_id)):
                self.store.set("session", s["id"], stopped=0)  # you go on in the chat itself

    # stopping
    def stop(self, task_id: int) -> None:
        """End the agent's turn, and hold what waits for it until you write or answer again."""
        with self.store.tx():
            if self.store.task(task_id)["state"] == "done":
                raise CabanaError(f"T{task_id} is done.")
            if not self.store.session(task_id):
                raise CabanaError(f"T{task_id} has no chat yet.")
            self.store.halt(task_id)
        self.cut_off(task_id)

    def cut_off(self, task_id: int) -> None:
        """The runner's part of a stop. Call it after your own transaction called `Store.halt`."""
        with locked(self.cfg.home, f"task-{task_id}"):  # after a delivery that is under way
            self._cut(task_id)

    def _cut(self, task_id: int) -> None:
        s = self.store.session(task_id)
        if not s or s["closed_at"]:
            return
        if self.store.task(task_id)["cloud"]:
            try:
                cloud.cancel(self, s)
            except CabanaError:  # it still works, so you can press Stop again
                self.store.set("session", s["id"], status=SessionStatus.WORKING, status_at=now())
                raise
            return
        rid = s["runner_id"]
        try:
            try:
                helpers = self.runner.subagents(rid)
                loaded = self.runner.interrupt(rid)
                stuck = loaded and not self._settles(rid)
            except SessionLost:
                raise
            except RunnerError:
                loaded = stuck = True
            if stuck:  # so end its process
                self.runner.stop(rid)
            if stuck or not loaded:  # only an interrupt ends its sub-agents
                self._stop_subagents(task_id, rid)
            else:
                self._note_cancelled(task_id, helpers)
        except SessionLost:
            pass  # there is nothing left to stop

    def _settles(self, runner_id: str) -> bool:
        """Whether an interrupted chat stops working in time."""
        for second in range(INTERRUPT_SECONDS + 1):
            if second:
                time.sleep(1)
            if self.runner.status_of(runner_id) is not SessionStatus.WORKING:
                return True
        return False

    def _stop_since(self, before):
        """The chat that you stopped since `before` was read, if you did. Another chat may have
        replaced that one meanwhile."""
        old, new = self.store.chat(before["id"]), self.store.session(before["task_id"])
        if old["stops"] > before["stops"]:
            return old
        return new if new["id"] != old["id"] and new["stops"] else None

    def _stop_auto_merge(self, task_id: int) -> None:
        """You are not done with this pull request after all, so leave the merge to you."""
        if self.store.pr_open(task_id):
            push = self._approved(task_id)
            p = json.loads(push["payload"])
            if p.get("keeps"):  # the agent resolves a conflict, and may now do more than that
                self.store.set("item", push["id"], payload=json.dumps(p | {"keeps": False}))
            if p.get("auto"):
                self.store.set("item", push["id"], payload=json.dumps(p | {"auto": False}))
                if not self.store.pipeline_item(task_id):
                    self.store.set("task", task_id, pr=None)  # the next check puts it in the queue

    def _approved(self, task_id: int):
        """The last push you approved."""
        if pushes := [i for i in self.store.answered(task_id) if i["kind"] == "push"]:
            return pushes[-1]
        raise CabanaError(f"T{task_id} has no approved push.")  # you used Undo meanwhile

    def _before_conflict(self, task_id: int, project: str):
        """The push you approved, if the agent was then sent to resolve its conflict."""
        try:
            push = self._approved(task_id)
        except CabanaError:
            return None
        p = json.loads(push["payload"])
        yours = not p.get("automatic") or p.get("approved_as")
        same = (p.get("repo") or self.store.task(task_id)["project"]) == project
        return push if p.get("resolving") and yours and same else None

    def _same_change(
        self, push, lines: Callable[[str], list[str]], commit: str, visual: Path | None
    ) -> bool:
        """Whether a commit has the changed lines and the picture of a push you approved. `lines`
        gives what a commit changes."""
        old = self.cfg.home / "files" / f"T{push['task_id']}" / (push["visual"] or "")
        try:
            if bool(push["visual"]) != bool(visual):
                return False
            if visual and old.read_bytes() != visual.read_bytes():
                return False
            return lines(json.loads(push["payload"])["commit"]) == lines(commit)
        except (CabanaError, OSError, UnicodeDecodeError):  # it cannot be compared, so you look
            return False

    def _merge_lock(self, task_id: int):
        """Held around each merge of the task's pull request, so that Undo and Change decision can
        stop one. Take it before the task's lock, never after."""
        return locked(self.cfg.home, f"merge-{task_id}")

    # several repositories
    def _pushed_to(self, t, payload: dict) -> tuple[Project, str]:
        """The project and branch of a push request."""
        name = payload.get("repo") or t["project"]
        branch = {r["project"]: r["branch"] for r in self.store.repos(t["id"])}.get(name)
        return self.cfg.project(name), branch or t["branch"]

    def _last_pushed(self, t) -> Project:
        """The project of the last push you approved."""
        push = self.store.shipped(t["id"])
        return self._pushed_to(t, json.loads(push["payload"] or "{}") if push else {})[0]

    def _folders(self, t) -> dict[str, Path]:
        """The task's folder in each of its repositories, by project. Its own comes first."""
        out = {}
        if t["branch"] and not t["cloud"]:
            own = worktree_for(self.cfg.project(t["project"]).path, t["branch"])
            out = {t["project"]: own} if own else {}
        return out | {r["project"]: Path(r["folder"]) for r in self.store.repos(t["id"])}

    def _place(self, t, name: str) -> str:
        """Which folder a message is about. Empty if the task has only one."""
        folder = self._folders(t).get(name) if self.store.repos(t["id"]) else None
        return f"{name}, in {folder}" if folder else ""

    def checks_step(self, t) -> str | None:
        """What the step before your approval is called, in which cabana runs the commands. None if
        there are none."""
        names = [t["project"], *(r["project"] for r in self.store.repos(t["id"]))]
        found = [p for n in names if (p := self.cfg.projects.get(n)) and (p.test or p.lint)]
        return checks_name(found, bool(self._gated(t)))

    def _gated(self, t) -> tuple[Step, ...]:
        """The steps with a check that the task must pass. A revert needs none."""
        if revert.running(self.store, t):
            return ()
        return gate.checked(self.files(t["id"]).workflows.get(t["workflow"]))

    def open_repo(self, task_id: int, name: str) -> str:
        """Give the lead a folder in another project's repository. Returns what it must know."""
        t = self._named_task(task_id)
        if t["cloud"]:
            raise CabanaError("A task in the cloud changes one repository.")
        own, project = self.cfg.project(t["project"]), self.cfg.project(name)
        if name == own.name or project.path.resolve() == own.path.resolve():
            raise CabanaError(f"{name} is this task's own repository. Work in your own folder.")
        if name not in [r["project"] for r in self.store.repos(task_id)]:
            branch = self.branch_name(t)
            folder = self.cfg.home / "files" / f"T{task_id}" / "repos" / name
            repos.create(project, branch, folder)
            try:
                for command in project.setup:
                    run_check(folder, command, None, f"{name} was not opened", "Then retry.")
                with self.store.tx():
                    self._agent_task(task_id)  # you may have ended it during the setup
                    self.store.add_repo(task_id, name, branch, folder)
            except BaseException:
                repos.undo(project, branch, folder)
                raise
        return prompts.opened(task_id, name, self._repo_lines(self.store.task(task_id)))

    def save_finds(self, task_id: int, name: str, other: str, how: str) -> str:
        """The lead found out how one of the task's projects finds another. Every later task that
        changes both uses it, so your next card shows it. Returns the code of that decision."""
        t, how = self._agent_task(task_id), how.strip()
        names = [t["project"], *(r["project"] for r in self.store.repos(task_id))]
        if name == other or not {name, other} <= set(names):
            raise CabanaError(f"Name two of this task's repositories: {', '.join(names)}.")
        if not 0 < (n := len(how.split())) <= UNDO_WORDS or not how.isprintable():
            raise CabanaError(f"Send one line of at most {UNDO_WORDS} words, not {n}.")
        if repos.is_variable(how) and how in os.environ:
            raise CabanaError(f"{how} is already set for other things. Use the variable of {name}.")
        config.save_finds(self.cfg.home, name, other, how)
        way = f"`{how}`" if repos.is_variable(how) else how
        with self.store.tx():
            text = f"Saved for later tasks: {name} finds {other} by {way}"
            return self.store.add_point(task_id, "decided", text)

    def _repo_lines(self, t) -> list[str]:
        """What an agent must know about each repository of the task. Empty if there is only one."""
        if not self.store.repos(t["id"]):
            return []
        folders = self._folders(t)
        known = {n: self.cfg.project(n) for n in folders}
        out = [prompts.repo_line(p, folders[n], repos.base_ref(p)) for n, p in known.items()]
        ways = [
            prompts.finds_line(p.name, other, how, folders[other], repos.is_variable(how))
            for p in known.values()
            for other, how in p.finds.items()
            if other in folders and other != p.name
        ]
        return out + (ways or [prompts.FINDS_UNKNOWN])

    def _merged_commits(self, t, name: str) -> set[str]:
        """The approved commits that are in this repository's base branch, also after a squash."""
        pushes = [json.loads(i["payload"] or "{}") for i in revert.merged_pushes(self, t)]
        return {p["commit"] for p in pushes if (p.get("repo") or t["project"]) == name}

    def _unfinished(self, t, besides: str) -> list[str]:
        """The task's other repositories that hold work which is not merged yet."""
        out = []
        for name, folder in self._folders(t).items():
            if name == besides or not folder.exists():
                continue
            project = self.cfg.project(name)
            tip = git(folder, "rev-parse", "HEAD").strip()
            new = tip not in self._merged_commits(t, name)
            size = diff_size(folder, project.base, local.no_remote(project.path))
            if git(folder, "status", "--porcelain").strip() or (new and size["files"]):
                out.append(name)
        return out

    def _settle_other(self, t, name: str) -> None:
        """Pull requests run in turn. Raises while one in another repository is not over."""
        push = self.store.shipped(t["id"])
        p = json.loads(push["payload"] or "{}") if push else {}
        other = p.get("repo") or t["project"]
        if not push or p.get("local") or p.get("over") or other == name:
            return
        state = forge.forge_for(self.cfg.project(other)).status(t["pr_url"]).state
        if state == "closed":
            return
        if not p.get("more"):  # the lead has more to do after all, so its merge ends nothing
            self.store.set("item", push["id"], payload=json.dumps(p | {"more": True}))
        if state == "open":
            raise CabanaError(
                f"Push request rejected: the pull request in {other} is still open: {t['pr_url']}. "
                "Finish that one first, or ask the user to merge or close it."
            )
        if self.watched(self.store.task(t["id"])):
            raise CabanaError(
                f"Push request rejected: the pipeline in {other} is not over yet. Say so with "
                f"`cabana tell T{t['id']}`. cabana wakes you with its result."
            )
        # You merged it yourself while nothing watched it.
        self.store.set("item", push["id"], payload=json.dumps(p | {"more": True, "over": True}))

    def _wakes(self, task_id: int, payload: dict) -> bool:
        """The lead hears how this push ended, without waiting for you."""
        return bool(payload.get("more") or self.store.repos(task_id))

    def _hand_back(self, task_id: int, push, pr) -> None:
        """Tell the lead how its pull request or the pipeline after the merge ended, so that it goes
        on by itself. Each new push still needs your approval."""
        t = self.store.task(task_id)
        p = json.loads(push["payload"])
        project, branch = self._pushed_to(t, p)
        merged, failed = pr.state == "merged", pr.checks == "failed"
        # A lead at work could be changing that very folder.
        fresh = merged and not self.store.busy(task_id)
        fresh = fresh and repos.restart(project, branch, p["commit"])
        place = self._place(t, project.name) or f"{project.name}, in your folder"
        if failed:
            names = "\n".join(f"- {n} {url}".rstrip() for n, url in pr.failed)
            item = {"task_id": task_id, "payload": json.dumps({"failed": pr.failed})}
            logs = self._failed_logs(project, item)
            kind = "stopped" if merged else "reminder"
            brief = names or "No failed check was named."
            text = prompts.fix_pipeline(
                {"kind": kind, "brief": brief}, project.base, logs, True, place, fresh
            )
        else:
            text = prompts.next_part(task_id, place, project.base, t["pr_url"], pr.checks, fresh)
        with self.store.tx():
            current = self.store.task(task_id)
            if current["pr_url"] != t["pr_url"] or not self.watched(current):
                return  # you or the agent moved on during the requests
            p = json.loads(self.store.item(push["id"])["payload"]) | {"auto": False}
            self.store.set("item", push["id"], payload=json.dumps(p | {"over": merged}))
            known = {"state": pr.state, "checks": pr.checks}
            self.store.set("task", task_id, pr=json.dumps(known))
            self.store.withdraw_ready(task_id)
            self.store.add_message(task_id, "answer", text, push["id"])
            self._activate(task_id)

    def _clear_repos(self, task_id: int) -> list[str]:
        """Delete the task's folders and branches in other repositories. Says what stays, and why."""
        t, out = self.store.task(task_id), []
        for r in self.store.repos(task_id):
            name, branch, folder = r["project"], r["branch"], Path(r["folder"])
            where = f"Folder: {folder}. Branch: {branch}."
            try:
                repo, ref = self.cfg.project(name).path, f"refs/heads/{branch}"
                tip = git(repo, "for-each-ref", "--format=%(objectname)", ref).strip()
                changes = ("status", "--porcelain", "--untracked-files=all")
                if folder.exists() and git(folder, *changes).strip():
                    out.append(f"{name} was kept, because it has uncommitted changes. {where}")
                    continue
                known = not tip or tip in self._merged_commits(t, name)
                if not known and not self._saved(self.cfg.project(name), branch, tip):
                    out.append(
                        f"{name} was kept, because it has commits that are not merged. {where}"
                    )
                    continue
                if worktree_for(repo, branch):
                    git(repo, "worktree", "remove", str(folder), timeout=repos.ADD_SECONDS)
                if tip:
                    git(repo, "branch", "-D", branch)
            except CabanaError as e:
                out.append(f"{name} was not deleted: {forge.without_logins(str(e))} {where}")
        return out

    def _note_kept(self, task_id: int, kept: list[str]) -> None:
        if kept:
            self.store.event(task_id, "kept", " ".join(kept))

    def _log_folder(self, task_id: int) -> Path:
        return self.cfg.home / "files" / f"T{task_id}" / "logs"

    def _failed_logs(self, project: Project, item, whole: bool = False) -> str:
        """Save the failed jobs' whole logs for the agent, which cannot read them itself. With
        `whole`, the text holds as much of each as fits, for an agent that cannot read the files."""
        host, out = forge.forge_for(project), []
        folder = self._log_folder(item["task_id"])
        shutil.rmtree(folder, ignore_errors=True)  # from an earlier failure
        folder.mkdir(parents=True, mode=0o700)  # logs can hold more than they should
        for name, url in json.loads(item["payload"]).get("failed", []):
            try:
                logs = host.failed_logs(name, url)
                if not logs:
                    out.append(f"### {name}\n{url}\nNo log found on GitHub or GitLab.")
            except CabanaError as e:  # a missing log must not hold up the fix
                out.append(f"### {name}\n{url}\nCould not read this log: {e}")
                continue
            for log in logs:
                slug = re.sub(r"[^A-Za-z0-9]+", "-", log.name).strip("-")[:40]
                path = folder / f"{len(out) + 1}-{slug}.log"
                path.write_text(log.text)
                if whole:
                    out.append(f"### {log.name}\n{log.url}\n{log.text[-CLOUD_LOG:]}")
                    continue
                lines = log.text.split("\n")
                end = "\n".join(lines[-LOG_END:])[-3000:]
                out.append(
                    f"### {log.name}\n{log.url}\nWhole log, {len(lines)} lines: {path}\n"
                    f"It ends with:\n{end}"
                )
        return "\n\n".join(out)

    def close(
        self,
        task_id: int,
        state: str | None = None,
        reason: str | None = None,
        wake_at: str | None = None,
        force: bool = False,
    ) -> None:
        self.store.task(task_id)
        if wake_at:
            try:
                wake_at = datetime.fromisoformat(wake_at).astimezone().isoformat()
            except ValueError as e:
                raise CabanaError("--wake needs a date like 2027-01-05 or 2027-01-05T09:00.") from e
        s = self.store.session(task_id)
        if s and not s["closed_at"] and self.store.task(task_id)["cloud"]:
            if s["turn_open"] and not force:
                raise CabanaError(f"T{task_id} is working. Add --force to interrupt it.")
            cloud.stop(self, s)
        elif s and not s["closed_at"]:
            status = self.runner.status_of(s["runner_id"])
            if status in (SessionStatus.WORKING, SessionStatus.STARTING) and not force:
                raise CabanaError(f"T{task_id} is working. Add --force to interrupt it.")
            if status not in (SessionStatus.GONE, SessionStatus.STOPPED):
                self.runner.stop(s["runner_id"])
            self._stop_subagents(
                task_id, s["runner_id"]
            )  # after the lead, so it cannot start another
        with self.store.tx():
            if s and not s["closed_at"]:
                self.store.set("session", s["id"], closed_at=now(), turn_open=0)
            changes = {}
            if state:
                changes = {"state": state, "waiting_on": reason}
            if wake_at:
                changes["wake_at"] = wake_at
            if changes:
                self.store.set("task", task_id, **changes)

    def _stop_subagents(self, task_id: int, runner_id: str) -> None:
        for a in self.runner.subagents(runner_id):
            if a.state not in FINISHED:
                try:
                    self.runner.stop(a.id)
                except SessionLost:  # it ended by itself
                    continue
                self._note_cancelled(task_id, [a])

    def _note_cancelled(self, task_id: int, helpers: list[Subagent]) -> None:
        """`helpers` as they were before the stop. The runner may say later that they are done."""
        for a in helpers:
            if a.state in RUNNING:
                self.store.event(task_id, "cancelled", a.id)

    def done(self, task_id: int, force: bool = False, answered: bool = False) -> None:
        """`answered`: only if nothing you wrote still waits for the agent."""
        if answered and self.store.pending(task_id):
            return
        self.close(task_id, "done", force=force)
        with self.store.tx():
            if answered and self.store.pending(task_id):
                return  # its delivery opens the chat again
            self._finish(task_id)
        self._delete_branch(task_id)
        self._note_kept(task_id, self._clear_repos(task_id))

    def cancel(self, task_id: int) -> None:
        """Stop a started task and end it without counting it as completed. Its folder and branch
        go too, unless they hold work that is saved nowhere else. A cancelled revert only goes back
        to the task as it was done."""
        t = self.store.task(task_id)
        if t["state"] == "done":
            raise CabanaError(f"T{task_id} is done.")
        if not self.store.session(task_id):
            raise CabanaError(f"T{task_id} has not started. Delete it instead.")
        if self.merged(t):
            raise CabanaError(f"T{task_id} is already merged. Mark it done instead.")
        reverting = revert.running(self.store, t)
        self.close(task_id, force=True)
        with self.store.tx():
            if reverting:
                revert.restore(self, task_id)
            else:
                self.store.set("task", task_id, cancelled=1)
            self._finish(task_id)
        try:
            kept = self._clear(task_id)
        except CabanaError as e:  # the task is cancelled either way
            kept = f"Its folder or branch could not be deleted: {forge.without_logins(str(e))}"
        self._note_kept(task_id, [*([kept] if kept else []), *self._clear_repos(task_id)])

    def merged(self, t) -> bool:
        """Its last pull request is merged, and nothing was to follow."""
        if json.loads(t["pr"] or "{}").get("state") != "merged":
            return False
        push = self.store.shipped(t["id"])
        p = json.loads(push["payload"] or "{}") if push else {}
        return not (p.get("over") or p.get("local"))

    def _clear(self, task_id: int) -> str | None:
        """Delete a cancelled task's folder, branch and chat. If that could lose work, say what
        stays and where. Ignored files, like installed packages, do not count as work."""
        t = self.store.task(task_id)
        if t["cloud"]:
            return cloud.clear(self, t)
        project, branch = self.cfg.project(t["project"]), t["branch"]
        repo, ref = project.path, f"refs/heads/{branch}"
        tree = worktree_for(repo, branch)
        tip = git(repo, "for-each-ref", "--format=%(objectname)", ref).strip()
        if not tree:  # the agent may have switched its folder to another branch
            return f"Branch {branch} was kept, because its folder was not found." if tip else None
        where = f"Folder: {tree}. Branch: {branch}."
        stay = "The folder and branch were kept, because"
        if tree.exists():
            if (tree / ".git").is_dir():
                return f"{stay} the branch is checked out in your own folder. {where}"
            if git(tree, "status", "--porcelain", "--untracked-files=all").strip():
                return f"{stay} there are uncommitted changes. {where}"
        merged = tip in self._merged_commits(t, project.name)  # also after a squash
        if not (merged or self._saved(project, branch, tip)):
            return f"{stay} some commits are not merged or on the server. {where}"
        self.runner.discard(self.store.session(task_id)["runner_id"])  # can remove the folder too
        if worktree_for(repo, branch):
            git(repo, "worktree", "remove", str(tree))  # refuses if anything is uncommitted
        if git(repo, "for-each-ref", ref):
            git(repo, "branch", "-D", branch)
        return None

    def _in_base(self, project: Project, tip: str) -> bool:
        """Every commit up to this one is also in the base branch."""
        bases = (f"refs/heads/{project.base}", f"refs/remotes/origin/{project.base}")
        known = git(project.path, "for-each-ref", "--format=%(refname)", *bases).split()
        return git(project.path, "rev-list", "--count", tip, "--not", *known).strip() == "0"

    def _saved(self, project: Project, branch: str, tip: str) -> bool:
        """Every commit of the branch is also in the base branch, or on the server right now."""
        if self._in_base(project, tip):
            return True
        try:
            return forge.has_commit(project.path, tip, branch)
        except CabanaError:  # no server, or it cannot be reached
            return False

    def _delete_branch(self, task_id: int) -> None:
        """Delete a merged pull request's branch here and on the server, unless it has commits you
        did not approve. The task may have gone on after the merge, without another push. It is done
        either way, so a failure is only noted."""
        t = self.store.task(task_id)
        if json.loads(t["pr"] or "{}").get("state") != "merged":
            return
        p = json.loads((self.store.shipped(task_id) or self._approved(task_id))["payload"])
        if p.get("local"):
            return
        name, commit = p.get("repo") or t["project"], p["commit"]
        others = {r["project"]: r["branch"] for r in self.store.repos(task_id)}
        branch, kept, in_use = others.get(name, t["branch"]), [], False
        try:
            project = self.cfg.project(name)
            if t["cloud"]:
                deleted = forge.forge_for(project).delete_branch(branch, commit)
            else:
                deleted = forge.delete_branch(project.path, commit, branch)
            if not deleted:
                kept.append("on the server: it has other commits")
        except CabanaError as e:
            kept.append(f"on the server: {forge.without_logins(str(e))}")
        try:
            project = self.cfg.project(name)
            repo, ref = project.path, f"refs/heads/{branch}"
            tip = git(repo, "for-each-ref", "--format=%(objectname)", ref).strip()
            if name in others or not tip:
                pass  # `_clear_repos` deletes it with its folder
            elif tip != commit and not self._in_base(project, tip):
                kept.append("here: it has other commits")
            elif worktree_for(repo, branch):
                in_use = True
            else:
                git(repo, "branch", "-D", branch)
        except CabanaError as e:
            kept.append(f"here: {e}")
        for why in kept:
            self.store.event(task_id, "branch", f"{branch} was not deleted {why}")
        if in_use:  # last, because a later "branch" event says what came of it
            self.store.event(task_id, "in_use", tip)

    def clear_branches(self) -> None:
        """Delete the branches of finished tasks that were still checked out then."""
        for e in self.store.branches_in_use():
            task_id, commit = e["task_id"], e["body"]
            branch, why = self.store.task(task_id)["branch"], None
            try:
                repo = self.cfg.project(self.store.task(task_id)["project"]).path
                ref = f"refs/heads/{branch}"
                tip = git(repo, "for-each-ref", "--format=%(objectname)", ref).strip()
                if tip and tip != commit:
                    why = "it has other commits"
                elif tip and self._clear_folder(task_id, repo, branch, e["created_at"]):
                    git(repo, "branch", "-D", branch)
                elif tip and worktree_for(repo, branch):
                    if not older_than(e["created_at"], IN_USE):
                        continue
                    why = "its folder is still there"
                elif tip:
                    git(repo, "branch", "-D", branch)
            except CabanaError as err:
                why = str(err)
            said = f"was not deleted here: {why}" if why else "was deleted here"
            self.store.event(task_id, "branch", f"{branch} {said}")

    def _clear_folder(self, task_id: int, repo: Path, branch: str, since: str) -> bool:
        """Remove the folder of a finished chat, unless it has uncommitted work. One for a task in
        the cloud is yours, perhaps to look at its branch, so it stays for a while."""
        s, tree = self.store.session(task_id), worktree_for(repo, branch)
        if not s or not tree or (tree / ".git").is_dir():
            return False
        if self.store.task(task_id)["cloud"] and not older_than(since, IN_USE):
            return False
        if git(tree, "status", "--porcelain").strip():
            return False
        self.runner.discard(s["runner_id"])  # can remove the folder too
        if worktree_for(repo, branch):
            git(repo, "worktree", "remove", str(tree))
        return True

    def forget_details(self) -> None:
        """Delete the tool details of cabana's own chats a while after their task ended. They are
        large and can hold secrets. The messages stay."""
        leads = {
            s["runner_id"]
            for t in self.store.tasks(include_done=True)
            if t["state"] == "done" and t["done_at"] and older_than(t["done_at"], KEEP_DETAILS)
            for s in self.store.sessions(t["id"])
        }
        chats.prune(self.cfg.home, leads)

    def _finish(self, task_id: int) -> None:
        self.store.set(
            "task",
            task_id,
            state="done",
            waiting_on=None,
            wake_at=None,
            starts_after=None,
            starts_at=None,
            repeats=None,
            settling=0,
            done_at=self.store.task(task_id)["done_at"] or now(),
        )
        self.store.withdraw(task_id, "decision", "push", "finished", "stopped", "reminder")
        self.store.drop_pending(task_id, "task done")
        if self.store.events(task_id, "stage"):
            self.store.event(task_id, "stage", "")  # the last step's time ends here
        shutil.rmtree(self._log_folder(task_id), ignore_errors=True)

    def _activate(self, task_id: int) -> None:
        if self.store.task(task_id)["state"] in ("waiting", "blocked"):
            self.store.set("task", task_id, state="active", waiting_on=None, wake_at=None)

    # your side of a question
    def answer(
        self, item_id: int, text: str, each: list[dict] | None = None, yours: bool = True
    ) -> None:
        """`each` has one answer per question, as `questions.answers` returns them, for a card with
        several. Without it, the text must name every one. `yours`: not cabana's own answer."""
        if not text.strip() and each is None:
            raise CabanaError("The answer is empty.")
        landed = self._landed(item_id)
        added = self._add_requested(item_id, text)
        with self.store.tx():
            item = self._open_item(item_id)
            task_id = item["task_id"]
            lost = earned.at_stake(self, [item]) if item["kind"] == "push" and yours else []
            full = self._save_answer(item, text, each)
            about = json.loads(item["payload"] or "{}")
            check, skip = about.get("check"), about.get("needed")
            stops = (check or skip) and gate.picked(self.store.item(item_id)) == "c"
            if stops:
                if self.store.session(task_id):
                    self.store.halt(task_id)
            else:
                told = (
                    self._check_answer(item_id, check)
                    if check
                    else prompts.skip_answer(self.store.item(item_id), skip)
                    if skip
                    else prompts.answer(item, full, added)
                )
                self.store.add_message(task_id, "answer", told, item_id)
                self.store.release(task_id)
                if landed:
                    self._tell_landed(item, landed)
                self._activate(task_id)
            if item["kind"] == "push":
                note = {"lost": lost[0] if lost else None} if yours else {"by_cabana": True}
                self.store.set("item", item_id, payload=json.dumps(about | note))
        if stops and not self.store.task(task_id)["cloud"]:  # there, its turn is over
            self.cut_off(task_id)

    def _save_answer(self, item, text: str, each: list[dict] | None = None) -> str:
        """Returns the answer in full."""
        changes = {}
        if questions.of(item):
            each = questions.parse(item, text) if each is None else questions.check(item, each)
            full = questions.together(item, each)
            changes["payload"] = json.dumps(json.loads(item["payload"]) | {"answers": each})
        elif each is not None:
            raise CabanaError(f"Q{item['id']} asks only one question.")
        else:
            full = prompts.option_text(item, text)
        values = {"state": "answered", "answer": full, "answered_at": now()}
        self.store.set("item", item["id"], **values, **changes)
        return full

    def _check_answer(self, item_id: int, check: dict) -> str:
        """What the agent hears once you answered the card about a failed check."""
        item = self.store.item(item_id)
        t = self.store.task(item["task_id"])
        steps = gate.checked(self.files(t["id"]).workflows.get(t["workflow"]))
        same = (s for s in steps if (s.name, s.check) == (check["step"], check["command"]))
        step = next(same, Step(check["step"], check=check["command"]))
        return prompts.check_answer(item, step, bool(t["cloud"]))

    def _add_requested(self, item_id: int, text: str) -> str | None:
        """Add the project that the agent asked for, if you picked that. Returns its name. If it
        fails, the card stays open."""
        item = self._open_item(item_id)
        p = json.loads(item["payload"] or "{}").get("project")
        # The page sends the option's text, with anything you typed below it.
        yes = prompts.option_text(item, "a")
        if not p or prompts.option_text(item, text).partition("\n\n")[0] != yes:
            return None
        self.cfg.reload()
        path = Path(p["path"])
        if name := projects.added_as(self.cfg, path):
            return name  # you added it yourself meanwhile
        commands = {k: p[k] for k in projects.COMMANDS}
        projects.add(*(self.cfg, path, p["name"], p["base"], p["forge"], p["host"]), **commands)
        return p["name"]

    def _landed(self, item_id: int) -> str | None:
        """The commit on the local base branch, if cabana stopped between merging and finishing."""
        item = self.store.item(item_id)
        p = json.loads(item["payload"] or "{}")
        if not (p.get("local") and p.get("landed")):
            return None
        repo = self._pushed_to(self.store.task(item["task_id"]), p)[0].path
        try:
            return p["landed"] if local.contains(repo, p["local"], p["landed"]) else None
        except CabanaError:  # must not hold up your answer
            return None

    def _tell_landed(self, item, sha: str) -> None:
        t = self.store.task(item["task_id"])
        project, _ = self._pushed_to(t, json.loads(item["payload"]))
        body = prompts.landed(item, project, sha, self._place(t, project.name))
        if any(m["body"] == body for m in self.store.pending(item["task_id"])):
            return  # you answered between the merge and the check after it
        self.store.add_message(item["task_id"], "answer", body, item["id"])

    def approve(self, item_id: int) -> str:
        """Push the commit you approved and open its pull request, or without a remote merge it into
        the local base branch. Safe to repeat after a failure."""
        item = self._open_item(item_id)
        if item["kind"] != "push":
            raise CabanaError(f"Q{item_id} is a {item['kind']} item. There is nothing to push.")
        if self._approve_early(item_id):
            return ""
        item = self._open_item(item_id)  # its tests may have ended in between
        task_id, p = item["task_id"], json.loads(item["payload"])
        t = self.store.task(task_id)
        project, branch = self._pushed_to(t, p)
        if not p.get("pushed"):
            into = project.base if local.no_remote(project.path) else None
            if p.get("local") != into:
                p.pop("error", None)  # it was about the other way
                self.store.set("item", item_id, payload=json.dumps(p | {"local": into}))
                raise CabanaError(
                    "The remote or base branch changed after this request. "
                    "Check the card and approve again."
                )
            if into:
                return self._merge_local(item_id, project, branch)
        host = forge.forge_for(project)
        # After Undo, you can still have merged its pull request on the website.
        again = bool(p.get("undone") and t["pr_url"])
        landed = again and host.status(t["pr_url"]).state == "merged"
        if not p.get("pushed") and not landed:
            if t["cloud"]:
                if not (tip := cloud.tip(project, branch)):
                    raise CabanaError(f"Not pushed. {branch} is no longer on the server.")
            else:
                tip = git(project.path, "rev-parse", f"refs/heads/{branch}").strip()
            if tip != p["commit"]:
                moved = f"The branch moved from {p['commit'][:7]} to {tip[:7]} after this request."
                self.answer(item_id, f"{moved} Check the new commits.", yours=False)
                raise CabanaError(f"Not pushed. {moved} The agent will request it again.")
        try:
            text = (item["title"], self._message(item))
            url = t["pr_url"] if landed else host.find_pr(branch)
            if not p.get("pushed") and not landed:
                if url:  # before the push, because the checks it starts can read the text
                    host.update_pr(url, *text)
                if not t["cloud"]:  # its agent pushed this commit
                    forge.push(project.path, p["commit"], branch)
                p["pushed"] = True
            url = url or host.create_pr(branch, project.base, *text)
        except CabanaError as e:
            self.store.set("item", item_id, payload=json.dumps(p | {"error": str(e)}))
            raise
        with self.store.tx():
            before, last = self.store.task(task_id), self.store.shipped(task_id)
            if last and before["pr_url"] != url and self.merged(before):
                # Its pull request merged and the task went on, such as after a failed pipeline.
                over = json.loads(last["payload"] or "{}") | {"over": True}
                self.store.set("item", last["id"], payload=json.dumps(over))
            self.store.set("task", task_id, pr_url=url, pr=None)
            self.store.withdraw_ready(task_id)
            self.store.add_link(task_id, url, "PR")
            if self.store.item(item_id)["state"] != "open":
                return url  # you asked for changes meanwhile, so the task goes on
            # Approved by itself, it does not wait for the steps: automerge.md allows that.
            p["auto"] = not p.get("before_merge") or bool(p.get("automatic"))
            p.pop("undone", None)
            self.store.set(
                "item",
                item_id,
                state="answered",
                answer=f"Approved. {url}",
                answered_at=now(),
                payload=json.dumps(p),
            )
            self.store.release(task_id)
            self.store.withdraw(task_id, "stopped")
            self.store.drop_pending(task_id, "push approved")  # it would reopen the chat
        try:
            self.close(task_id, force=True)  # the task stays open until you mark it done
        except (
            CabanaError
        ) as e:  # the runner is down. The PR is open, so only the chat is left over
            self.store.event(task_id, "chat", f"Not closed after the push: {e}")
        return url

    def _approve_early(self, item_id: int) -> bool:
        """Note your approval if the tests still run. `approve_routine` goes on once they pass."""
        with self.store.tx():
            item = self._open_item(item_id)
            if not testing(item):
                return False
            p = json.loads(item["payload"]) | {"approved": True}
            self.store.set("item", item_id, payload=json.dumps(p))
        return True

    def approve_routine(self) -> None:
        """Go on with the push requests that no longer wait for you, once their tests have passed.
        One that fails becomes a card."""
        for i in self.store.open_items():
            if not automatic(i) or testing(i):
                continue
            try:
                with locked(self.cfg.home, "work", shared=True):  # an update waits for it
                    self.approve(i["id"])
            except Exception as e:  # any failure must reach you
                with self.store.tx():
                    item = self.store.item(i["id"])
                    if item["state"] == "open":
                        p = json.loads(item["payload"])
                        p.pop("automatic", None)
                        p.pop("approved", None)
                        p.setdefault("error", str(e))
                        self.store.set("item", i["id"], payload=json.dumps(p))
                if not isinstance(e, CabanaError):
                    raise
                print(f"T{i['task_id']}: not merged by itself: {e}", file=sys.stderr, flush=True)

    def _automerges(self, task_id: int, project: str) -> bool:
        t = self.store.task(task_id)
        if t["automerge"] is not None:
            return bool(t["automerge"])
        return earned.merges(self.cfg.now, earned.streaks(self), project, t["workflow"])

    def _routine(
        self,
        task_id: int,
        project: str,
        payload: dict,
        visual,
        judged: str = "",
        approved: bool = False,
    ) -> bool:
        """Whether a push request can go ahead without you. `judged`: your own rules, as the agent
        read them. `approved`: you approved the same change before a conflict."""
        if not approved and not self._automerges(task_id, project):
            return False
        # What you wrote to the agent while it worked would be lost with its chat.
        if self.store.pending(task_id):
            payload["review_reason"] = "The agent has not read your latest message yet."
            return False
        if why := proof.unconfirmed(payload.get("proof")):  # your own rules cannot override it
            payload["review_reason"] = why
            return False
        if skipped := payload.get("skipped"):  # neither can they override this
            payload["review_reason"] = f"You skipped {listed(skipped)}."
            return False
        if approved:
            return True
        if payload.get("pipeline_changed"):  # its checks could pass because of that
            payload["review_reason"] = "It changes the pipeline that checks it."
            return False
        if payload.get("partial"):
            payload["review_reason"] = "It is too large for the server to show all of it."
            return False
        found = {
            "major_risk": payload["major"],
            "visual": visual,
            "before_merge": payload["before_merge"],
            "revert": payload.get("reverts"),
            "no_remote": payload.get("local"),
        }
        rules = automerge.load(self.cfg.home)
        reason = automerge.review_reason(rules, judged, payload.get("ruling"), found)
        if reason is not None:
            payload["review_reason"] = reason
        return reason is None

    def _merge_local(self, item_id: int, project: Project, branch: str) -> str:
        """Merge the approved commit into the local base branch, and finish the task unless more is
        to follow."""
        repo, base = project.path, project.base
        with locked(self.cfg.home, "merge"):  # two approvals at once run in turn
            item = self._open_item(item_id)
            task_id, p = item["task_id"], json.loads(item["payload"])
            # If cabana stopped right after an earlier merge, only the task is left to finish.
            if not (p.get("landed") and local.contains(repo, base, p["landed"])):
                tip = git(repo, "rev-parse", f"refs/heads/{branch}").strip()
                if tip != p["commit"]:
                    moved = (
                        f"The branch moved from {p['commit'][:7]} to {tip[:7]} after this request."
                    )
                    self.answer(item_id, f"{moved} Check the new commits.", yours=False)
                    raise CabanaError(f"Not merged. {moved} The agent will request it again.")
                ref = f"refs/heads/{base}"
                p["landed_on"] = git(repo, "for-each-ref", "--format=%(objectname)", ref).strip()
                try:
                    p["landed"] = local.build(
                        project, p["commit"], f"{item['title']}\n\n{self._message(item)}"
                    )
                    with self.store.tx():
                        self._open_item(item_id)  # you may have asked for changes meanwhile
                        self.store.set("item", item_id, payload=json.dumps(p))
                    local.move(repo, base, p["landed"])
                except local.Conflict as e:
                    more = f" and {len(e.files) - 10} more" if len(e.files) > 10 else ""
                    files = f" in {', '.join(e.files[:10])}{more}" if e.files else ""
                    how = "rebase" if project.merge == "rebase" else "merge"
                    said = f"It conflicts with {base}{files}."
                    self.answer(
                        item_id,
                        f"{said} Run `git {how} {base}` on this branch and resolve it. "
                        f"Do not change {base} itself.",
                        yours=False,
                    )
                    raise CabanaError(f"Not merged. {said} The agent will request it again.") from e
                except CabanaError as e:
                    with self.store.tx():
                        if self.store.item(item_id)["state"] == "open":
                            p["error"] = str(e)
                            self.store.set("item", item_id, payload=json.dumps(p))
                    raise
            said = f"Merged into {base} as {p['landed'][:7]}."
            more, told = p.get("more"), ""
            if more and self.store.item(item_id)["state"] == "open":
                place = self._place(self.store.task(task_id), project.name)
                place = place or f"{project.name}, in your folder"
                fresh = repos.restart(project, branch, p["commit"])
                told = prompts.next_part(task_id, place, base, None, "none", fresh)
            with self.store.tx():
                current = self.store.item(item_id)
                late = current["state"] != "open"  # you did something else during the merge
                if current["state"] == "answered":
                    self._tell_landed(current, p["landed"])
                if not late and more:
                    self._answer_merged(item_id, p | {"over": True}, said)
                    self.store.add_message(task_id, "answer", told, item_id)
                    self._activate(task_id)
                elif not late:
                    self._finish_merged(item_id, p, said)
            if late:
                raise CabanaError(
                    f"{said} Q{item_id} was answered or closed meanwhile, and that still applies."
                )
        if more:
            return said  # the chat goes on
        try:
            self.close(task_id, force=True)
        except CabanaError as e:  # the runner is down. Only the chat is left over
            self.store.event(task_id, "chat", f"Not closed after the merge: {e}")
        self._note_kept(task_id, self._clear_repos(task_id))
        t, s = self.store.task(task_id), self.store.session(task_id)
        if s and branch == t["branch"]:
            self.store.event(task_id, "in_use", p["commit"])  # `clear_branches` deletes both
        return said

    def _answer_merged(self, item_id: int, p: dict, said: str) -> None:
        p.pop("error", None)
        values = {"answer": said, "answered_at": now(), "payload": json.dumps(p)}
        self.store.set("item", item_id, state="answered", **values)
        task_id = self.store.item(item_id)["task_id"]
        self.store.end_turn(task_id)
        self.store.release(task_id)

    def _finish_merged(self, item_id: int, p: dict, said: str) -> None:
        self._answer_merged(item_id, p, said)
        self._finish(self.store.item(item_id)["task_id"])

    def merge(self, task_id: int) -> None:
        """Merge the pull request, but only the commit you approved. `watch_pr` does the rest."""
        t = self.store.task(task_id)
        if t["state"] == "done" or not self.store.pr_open(task_id):
            raise CabanaError(f"T{task_id} has no approved pull request to merge.")
        approved = self._approved(task_id)
        project, _ = self._pushed_to(t, json.loads(approved["payload"]))
        host = forge.forge_for(project)
        pr = host.status(t["pr_url"])
        if pr.state == "closed":
            raise CabanaError("Not merged. The pull request was closed.")
        conflict = pr.state == "open" and bool(pr.conflict)
        if pr.state == "open" and not conflict:
            if pr.checks in ("running", "failed"):
                state = "are still running" if pr.checks == "running" else "failed"
                raise CabanaError(f"Not merged. The pull request's checks {state}.")
            with self._merge_lock(task_id):
                if not self.store.pr_open(task_id):  # you used Undo meanwhile
                    raise CabanaError(f"T{task_id} has no approved pull request to merge.")
                approved = self._approved(task_id)
                try:
                    host.merge(t["pr_url"], json.loads(approved["payload"])["commit"])
                    self._record_merge(task_id)
                except forge.NeedsApproval as e:
                    with self.store.tx():  # you asked for the merge, so it needs no second click
                        p = json.loads(self.store.item(approved["id"])["payload"]) | {"auto": True}
                        self.store.set("item", approved["id"], payload=json.dumps(p))
                        self._wait_for_approval(task_id, str(e))
                    raise CabanaError(f"Not merged yet. {e} cabana merges it after that.") from e
                except CabanaError:
                    if not self._conflicts(host, t["pr_url"]):
                        raise
                    conflict = True
        try:
            self.watch_pr(task_id)
        except CabanaError:  # the next check tries again
            pass
        if conflict:
            said = f"Not merged. The pull request conflicts with {project.base}."
            if self.store.busy(task_id):
                said += " The agent resolves it and asks for a new push."
            raise CabanaError(said)

    def _conflicts(self, host, url: str) -> bool:
        """Whether a refused merge was a conflict the server had not reported before."""
        try:
            return bool(host.status(url).conflict)
        except CabanaError:
            return False

    def watch_pr(self, task_id: int) -> None:
        """Read the pull request and merge it if your approval said so. Once merged, finish the
        task, wake the lead if it has more to do, or report the failed pipeline."""
        t = self.store.task(task_id)
        project, _ = self._pushed_to(t, json.loads(self._approved(task_id)["payload"]))
        host = forge.forge_for(project)
        pr = host.status(t["pr_url"])
        with self.store.tx():
            current = self.store.task(task_id)
            if current["pr_url"] != t["pr_url"] or not self.watched(current):
                return  # you or the agent moved on during the request
            checks = pr.checks
            push = self._approved(task_id)
            approval = json.loads(push["payload"])
            # Checks take a moment to appear after a push or merge, and not all at once.
            since = datetime.fromisoformat(pr.merged_at or push["answered_at"])
            age = datetime.now(UTC) - since
            settled = age > timedelta(seconds=SETTLE_SECONDS)
            # The server refuses to merge until it has worked out the conflicts.
            ready = pr.state == "merged" or pr.conflict is False
            settled |= pr.no_ci and ready
            second = pr.state != "merged" and age < timedelta(seconds=SECOND_SECONDS)
            settled |= pr.complete and checks == "passed" and ready and not second
            waiting = pr.state != "closed" and checks in ("passed", "none") and not settled
            if waiting:
                checks = "running"
            known = {"state": pr.state, "checks": checks} | ({"waiting": True} if waiting else {})
            conflict = pr.conflict
            if conflict is None:  # being worked out again, so what was known still counts
                conflict = json.loads(current["pr"] or "{}").get("conflict", False)
            if conflict := conflict and pr.state == "open":
                # Checks often do not run at all now. While the agent works, you are not asked.
                known = {"state": "open", "conflict": True, "asked": not self.store.busy(task_id)}
                if known["asked"] and self._resolve_conflict(task_id, push, project):
                    return
            elif pr.manual and pr.state != "closed":
                known["manual"] = pr.manual_jobs
            elif (
                pr.state == "open"
                and approval.get("auto")
                and checks in ("passed", "none")
                and (said := json.loads(current["pr"] or "{}").get("approval"))
            ):
                # Only a merge finds out about approvals, so until the next try the last one counts.
                known["approval"] = said
            info = json.dumps(known)
            wakes = checks == "failed" and not conflict and "manual" not in known
            wakes = wakes and pr.state != "closed" and self._wakes(task_id, approval)
            if info != current["pr"] and not wakes:
                self.store.set("task", task_id, pr=info)
                self.store.withdraw_ready(task_id)
                if conflict:
                    if known["asked"]:
                        self._report_conflict(task_id, project.base)
                elif "manual" in known:
                    self._report_manual(task_id, pr)
                elif pr.state == "open" and checks == "failed":
                    self._report_failed(
                        task_id,
                        "reminder",
                        "PR checks failed",
                        "The pull request's checks failed",
                        pr,
                    )
                elif pr.state == "open" and checks != "running" and not approval.get("auto"):
                    steps = approval.get("before_merge")
                    said = (
                        "The pull request's checks passed."
                        if checks == "passed"
                        else "The pull request has no checks."
                    )
                    self._ready(task_id, push, f"Do this first:\n\n{steps}" if steps else said)
            merge = (
                pr.state == "open"
                and not conflict
                and checks in ("passed", "none")
                and bool(approval.get("auto"))
            )
            if wakes and info == current["pr"]:
                return  # it was told, and is at work on it
            if not merge and not wakes and (pr.state != "merged" or checks == "running"):
                return
            if checks == "failed" and not wakes:
                if not self.store.pipeline_item(task_id):
                    title = "The pipeline failed after the merge"
                    self._report_failed(task_id, "stopped", "Pipeline failed", title, pr)
                return
        if merge:
            self._auto_merge(task_id, push, host, t["pr_url"])
            return
        if wakes:
            self._hand_back(task_id, push, pr)
            return
        if self._wakes(task_id, approval):
            # What follows builds on this one, or the folders go, so do not miss a late check.
            if not (pr.no_ci or pr.complete or age >= timedelta(seconds=LATE_SECONDS)):
                return
            if approval.get("more"):
                self._hand_back(task_id, push, pr)
            else:
                self.done(task_id, answered=True)
            return
        if self.store.pending(task_id):
            return  # the agent has to hear it first
        # On GitLab, one status covers all jobs. Anything else can still get a check.
        sure = project.forge == "gitlab" and pr.complete
        if pr.no_ci or (age < timedelta(seconds=LATE_SECONDS) and not sure):
            self.store.set("task", task_id, pr=json.dumps(known | {"late": True}))
        self.done(task_id, answered=True)  # refuses while the agent works, and is tried again

    def _ready(self, task_id: int, push, brief: str) -> None:
        payload = json.dumps(
            {"label": "Ready to merge", "ready": self.store.task(task_id)["pr_url"]}
        )
        self.store.add_item(task_id, "reminder", push["title"], brief, payload=payload)

    def _report_failed(self, task_id: int, kind: str, label: str, title: str, pr) -> None:
        names = "\n".join(f"- {n} {url}".rstrip() for n, url in pr.failed)
        first = next((url for _, url in pr.failed if url), self.store.task(task_id)["pr_url"])
        payload = json.dumps({"label": label, "failed": pr.failed, "url": first})
        names = names or "No failed check was named."
        self.store.add_item(task_id, kind, title, names, payload=payload)

    def _report_manual(self, task_id: int, pr) -> None:
        jobs = ", ".join(f"`{j}`" for j in pr.manual_jobs)
        start = f"Start {jobs}" if jobs else "Start its manual job"
        when = "after the merge" if pr.state == "merged" else "before the merge"
        payload = json.dumps({"label": "Pipeline needs a click", "manual": pr.manual})
        self.store.add_item(
            task_id,
            "reminder",
            f"The pipeline {when} waits for you",
            f"{start} on GitLab. `cabana` then follows the pipeline to its end.",
            payload=payload,
        )

    def _wait_for_approval(self, task_id: int, said: str) -> None:
        """Ask once for someone else's approval. `watch_pr` keeps trying the merge."""
        t = self.store.task(task_id)
        pr = json.loads(t["pr"] or "{}")
        if pr.get("approval") == said:
            return
        known = {"state": "open", "checks": pr.get("checks", "passed"), "approval": said}
        self.store.set("task", task_id, pr=json.dumps(known))
        self.store.withdraw_ready(task_id)
        payload = json.dumps({"label": "Needs approval", "approval": t["pr_url"]})
        self.store.add_item(
            task_id,
            "reminder",
            "The pull request needs someone else's approval",
            f"{said} `cabana` merges it after that.",
            payload=payload,
        )

    def _resolve_conflict(self, task_id: int, push, project: Project) -> bool:
        """Have the agent resolve it, once per approved push. False leaves it to you: the agent
        already tried, or you stopped it. Call it in a transaction."""
        p, s = json.loads(push["payload"]), self.store.session(task_id)
        if p.get("resolving") or not s or s["held_at"]:
            return False
        # `keeps`: your approval also counts for the same change without the conflict.
        p |= {"keeps": bool(p.get("auto")), "auto": False, "resolving": True}
        self.store.set("item", push["id"], payload=json.dumps(p))
        known = {"state": "open", "conflict": True, "asked": False}
        self.store.set("task", task_id, pr=json.dumps(known))
        self.store.withdraw_ready(task_id)
        place = self._place(self.store.task(task_id), project.name)
        text = prompts.fix_conflict(task_id, project.base, place)
        self.store.add_message(task_id, "answer", text, push["id"])
        self._activate(task_id)
        return True

    def _report_conflict(self, task_id: int, base: str) -> None:
        url = self.store.task(task_id)["pr_url"]
        payload = {"label": "PR conflicts", "failed": [], "url": url, "conflict": True}
        self.store.add_item(
            task_id,
            "reminder",
            f"The pull request conflicts with {base}",
            "Both changed the same lines since this branch started, and the agent stopped before it "
            f"resolved that. It can try again: bring in `{base}`, resolve it and ask for a new push.",
            payload=json.dumps(payload),
        )

    def _record_merge(self, task_id: int) -> None:
        """Call it under the merge lock, so that whoever waited for it sees the merge."""
        self.store.withdraw_ready(task_id)
        merged = json.dumps({"state": "merged", "checks": "running", "waiting": True})
        self.store.set("task", task_id, pr=merged)

    def _auto_merge(self, task_id: int, push, host, url: str) -> None:
        with self._merge_lock(task_id):
            current = self.store.item(push["id"])
            p = json.loads(current["payload"])
            if current["state"] != "answered" or not p.get("auto"):
                return  # you used Undo or wrote to the agent since the check
            try:
                host.merge(url, p["commit"])
            except forge.NeedsApproval as e:
                with self.store.tx():
                    # You may have written to the agent meanwhile, which leaves the merge to you.
                    if json.loads(self.store.item(push["id"])["payload"]).get("auto"):
                        self._wait_for_approval(task_id, str(e))
                return
            except forge.NotYet:  # the next check tries again
                waiting = json.dumps({"state": "open", "checks": "running", "waiting": True})
                self.store.set("task", task_id, pr=waiting)
                return
            except CabanaError as e:  # trying again by itself would not help
                if not self._conflicts(host, url):
                    with self.store.tx():
                        p = json.loads(self.store.item(push["id"])["payload"]) | {"auto": False}
                        self.store.set("item", push["id"], payload=json.dumps(p))
                        self.store.withdraw_ready(task_id)
                        self._ready(task_id, push, f"It could not be merged automatically:\n\n{e}")
                    return
            else:
                self._record_merge(task_id)
                return
        self.watch_pr(task_id)  # a conflict. It can come back here, so not under the lock

    def may_be_late(self, t) -> bool:
        """It finished without waiting for checks, so one may still appear."""
        return t["state"] == "done" and bool(json.loads(t["pr"] or "{}").get("late"))

    def look_again(self, task_id: int) -> None:
        """Follow a check that appeared after the task was done. If it fails, reopen the task."""
        t = self.store.task(task_id)
        pr = forge.forge_for(self._last_pushed(t)).status(t["pr_url"])
        age = datetime.now(UTC) - datetime.fromisoformat(pr.merged_at or t["done_at"])
        early = pr.checks != "failed" and age < timedelta(seconds=LATE_SECONDS)
        if pr.checks == "running" or early:
            return
        with self.store.tx():
            if not self.may_be_late(self.store.task(task_id)):
                return
            info = json.dumps({"state": "merged", "checks": pr.checks})
            self.store.set("task", task_id, pr=info)
            if pr.checks == "failed":
                self.store.set("task", task_id, state="active", done_at=None)
                title = "The pipeline failed after the merge"
                self._report_failed(task_id, "stopped", "Pipeline failed", title, pr)

    def watched(self, t) -> bool:
        """Its pull request is the next thing to happen. A failed pipeline may be run again."""
        if t["state"] == "done" or not t["pr_url"]:
            return False
        return self.store.pr_open(t["id"]) or self.store.pipeline_item(t["id"]) is not None

    def dismiss(self, item_id: int) -> None:
        with self.store.tx():
            item = self._open_item(item_id)
            if item["kind"] != "reminder":
                raise CabanaError(f"Q{item_id} is a {item['kind']} item. It cannot be dismissed.")
            self.store.set("item", item_id, state="withdrawn")

    def followup(self, item_id: int, text: str, question: int | None = None) -> None:
        """`question` is the number of the one it is about, on a card with several."""
        if not text.strip():
            raise CabanaError("The question is empty.")
        with self.store.tx():
            item = self._open_item(item_id)
            self.store.add_message(
                item["task_id"], "followup", text, item_id, questions.number(item, question)
            )

    def note(self, task_id: int, text: str) -> int:
        """Send the agent something new. It arrives when the current turn ends. Returns the
        message's ID."""
        if not text.strip():
            raise CabanaError("The message is empty.")
        for i in self.store.open_items(task_id):
            if automatic(i) and testing(i):  # its card is gone, so this is how you change your mind
                self.answer(i["id"], text.strip())
                return self.store.pending(task_id)[-1]["id"]
        with self.store.tx():
            if self.store.task(task_id)["state"] == "done":
                raise CabanaError(f"T{task_id} is done.")
            if not self.store.session(task_id):
                raise CabanaError(f"T{task_id} has no chat yet. Start it first.")
            self._refuse_past_a_card(task_id)
            self._stop_auto_merge(task_id)
            message = self.store.add_message(task_id, "note", text.strip())
            self.store.release(task_id)
            if not self.store.pipeline_item(task_id):
                self.store.withdraw(task_id, "stopped")
            self.store.withdraw_replies(task_id)
            self._activate(task_id)
        return message

    def _refuse_past_a_card(self, task_id: int) -> None:
        for i in self.store.open_items(task_id):
            if i["kind"] in ("decision", "push", "finished"):
                raise CabanaError(f"Q{i['id']} is waiting for you. Write it there.")

    @staticmethod
    def held(s, message) -> bool:
        """Whether a waiting message stays until you write or answer again, because you stopped
        the chat `s`. A follow-up that you wrote since goes out."""
        if not (s and s["held_at"]):
            return False
        return not (message["kind"] == "followup" and message["created_at"] > s["held_at"])

    def _yours(self, message_id: int):
        """A note or follow-up of yours, also if it went out or you took it back."""
        m = self.store.one(
            "SELECT * FROM message WHERE id = ? AND kind IN ('note', 'followup')", message_id
        )
        if m is None:
            raise CabanaError("No such message.")
        return m

    def unsend(self, message_id: int) -> None:
        """Take back a message of yours before it goes out."""
        task_id = self._yours(message_id)["task_id"]
        # A stop does not end a delivery that is under way, so wait for that.
        with locked(self.cfg.home, f"task-{task_id}"), self.store.tx():
            m = self._yours(message_id)
            if m["delivered_at"] or m["unsent"]:
                raise CabanaError("Already sent.")
            if m["tried_at"] and not self.held(self.store.session(m["task_id"]), m):
                raise CabanaError("It may already have reached the agent.")
            self.store.set("message", message_id, unsent=1)

    def send_now(self, message_id: int) -> None:
        """Stop the agent, then give it this message of yours, with those that go with it
        (`Store.due`)."""
        task_id = self._yours(message_id)["task_id"]
        with locked(self.cfg.home, f"task-{task_id}"):
            with self.store.tx():
                m = self._yours(message_id)
                if m["delivered_at"] or m["unsent"]:
                    return  # meanwhile, so the agent can carry on
                if m["kind"] == "note":
                    self._refuse_past_a_card(task_id)
                s = self.store.session(task_id)
                at_work = s["status"] in (SessionStatus.WORKING, SessionStatus.STARTING)
                at_work = at_work or s["turn_open"]
                if at_work:
                    self.store.halt(task_id, hold=False)
                    if m["kind"] == "followup":  # it goes alone, and what is held stays
                        self.store.set("session", s["id"], held_at=s["held_at"])
                elif m["kind"] == "note":
                    self.store.release(task_id)
            if at_work:
                self._cut(task_id)
            self._send(task_id, message_id)

    def tell(self, task_id: int, text: str) -> int:
        """The agent's answer to a message that asked for no work. It changes nothing else."""
        if not text.strip():
            raise CabanaError("The reply is empty.")
        with self.store.tx():
            self._agent_task(task_id)
            notes = self.store.notes(task_id)
            title = (
                " ".join(attached.words(notes[-1]["body"]).split())
                if notes
                else "Message from the agent"
            )
            self.store.withdraw_replies(task_id)
            self.store.turn_worked(task_id)
            return self.store.add_item(
                task_id,
                "reminder",
                title if len(title) <= 80 else f"{title[:79]}…",
                text,
                payload=json.dumps({"label": "Reply", "reply": True}),
            )

    def _open_item(self, item_id: int):
        item = self.store.item(item_id)
        if item["state"] != "open":
            raise CabanaError(f"Q{item_id} is already {item['state']}.")
        return item

    # delivery
    def turn(self, task_id: int) -> tuple | None:
        """Which turn of which chat is the last one."""
        s = self.store.session(task_id)
        return (s["id"], s["turn_at"]) if s else None

    def send(self, task_id: int, upto: int | None = None, seen: tuple | None = None) -> None:
        """Deliver what is due (`Store.due`). Without `upto`, it leaves this to a delivery or a stop
        that is under way. `seen` is the `turn` that the caller knows to be over."""
        with locked(self.cfg.home, f"task-{task_id}", wait=upto is not None) as free:
            if not free or (seen and self.turn(task_id) != seen):
                return
            s = self.store.session(task_id)
            if upto is None and s and s["turn_open"] and self.store.task(task_id)["cloud"]:
                return  # Cursor would refuse it
            self._send(task_id, upto)

    def _send(self, task_id: int, upto: int | None) -> None:
        """`send`, for who holds the task's lock."""
        with self.store.tx():
            messages = self.store.due(task_id, upto)
            if not messages:
                return
            if self.store.task(task_id)["cloud"] and any(m["tried_at"] for m in messages):
                # Cursor's newer turn would count for all of these, so only retry what it had.
                messages = [m for m in messages if m["tried_at"]]
            s, count = self.store.session(task_id), 1
            while count < len(messages):
                if len(self._joined(messages[: count + 1], s).encode()) > SEND_BYTES:
                    break
                count += 1
            messages = messages[:count]
            for m in messages:
                self.store.set("message", m["id"], tried_at=now())
        try:
            self.deliver(messages)  # the rows from before, which say what was tried already
        except CabanaError as e:
            with self.store.tx():
                for m in messages:
                    self.store.set("message", m["id"], error=str(e))
            raise

    def deliver(self, messages: list) -> None:
        """Give the agent these messages of one task as one text, which begins its next turn. Only
        for `_send`, under the task's lock."""
        task_id = messages[0]["task_id"]
        before = self.store.session(task_id)
        text = self._joined(messages, before)
        if self.store.task(task_id)["cloud"]:
            cloud.deliver(self, messages, text)
            return
        self._reopen(task_id, text)
        with self.store.tx():
            self.sent(messages, before)

    def sent(self, messages: list, before) -> None:
        """Record that these went out. `before` is the chat as it was when they left. Call it in a
        transaction."""
        task_id = messages[0]["task_id"]
        for m in messages:
            self.store.set("message", m["id"], delivered_at=now(), error=None)
        s = self.store.session(task_id)
        if stopped := self._stop_since(before):  # while they were on their way
            held = stopped["held_at"]
            self.store.halt(task_id, hold=bool(held))
        else:
            held = self.store.chat(before["id"])["held_at"]
            self.store.open_turn(s["id"], nudged=messages[0]["kind"] == "nudge")
        self.store.set("session", s["id"], held_at=held)  # since you stopped, also in a new chat

    def _joined(self, messages: list, s) -> str:
        # While the rest is held, a follow-up must not tell the agent to carry on. The delivery that
        # releases the rest says that you stopped it. A closed chat had no turn to stop.
        stopped = bool(s and s["stopped"] and not s["held_at"] and not s["closed_at"])
        return prompts.together([self._text(m) for m in messages], stopped)

    def _text(self, message) -> str:
        if message["kind"] == "followup":
            item = self.store.item(message["item_id"])
            return prompts.followup(item, message["body"], message["question"])
        if message["kind"] == "note":
            return prompts.note(self.store, message["task_id"], message["body"])
        return message["body"]

    # the agent's side
    def ask(self, task_id: int, raw: str) -> int:
        """One question, or several that you answer together on one card."""
        shape = (
            "title, brief, options [{key, label, detail}], recommend, undo, risks [text] and "
            "optional visual and major_risks [text]"
        )
        try:
            q = json.loads(raw)
            several = "questions" in q
            summary, decided = q["summary"], q["decided"]
            title = q["title"]
            asked = [_question(x) for x in (q["questions"] if several else [q])]
        except (ValueError, KeyError, TypeError) as e:
            raise CabanaError(
                f"Invalid question ({type(e).__name__}: {e}). Send JSON with {shape}, and also "
                "decided [text] and summary. For several questions, send title, questions [{"
                f"{shape}}}], decided [text] and summary."
            ) from e
        if not all(isinstance(x, str) for x in (title, summary)):
            raise CabanaError("Every value must be text.")
        problems = []
        if several:
            if not 0 < len(title.strip()) <= TITLE_LIMIT:
                problems.append(f"title is {len(title)} characters, limit {TITLE_LIMIT}")
            if len(asked) < 2:
                problems.append("questions needs at least 2. Send a single one without the list")
        for n, x in enumerate(asked, 1):
            # Decisions belong to the card, so they count once.
            found = _question_problems(x, decided if n == 1 else [])
            problems += [f"question {n}: {p}" if several else p for p in found]
        if not summary.strip():
            problems.append("summary is empty")
        if problems:
            raise CabanaError("Question rejected: " + "; ".join(problems) + ".")
        sources = [
            (visual_path(x["visual"]), [visual_path(o["visual"]) for o in x["options"]])
            for x in asked
        ]
        self._refuse_old_text(task_id)
        with self.store.tx():
            self._named_task(task_id)
            if any(i["kind"] == "decision" for i in self.store.open_items(task_id)):
                raise CabanaError(f"T{task_id} already has an open question. End your turn.")
            brief = "" if several else asked[0]["brief"]
            item_id = self.store.add_item(task_id, "decision", title, brief)
            for text in decided:
                self.store.add_point(task_id, "decided", text)
            for n, (x, (wide, own)) in enumerate(zip(asked, sources, strict=True), 1):
                points = {k: x.pop(k) for k in ("risks", "major_risks")}
                x |= self._number(task_id, points | {"decided": []})
                name = f"Q{item_id}-q{n}" if several else f"Q{item_id}"
                x["visual"] = self._keep(task_id, name, wide)
                for o, source in zip(x["options"], own, strict=True):
                    o["visual"] = self._keep(task_id, f"{name}-{o['key']}", source)
            if several:
                values = {"payload": json.dumps({"questions": asked})}
            else:
                x = asked[0]
                payload = {k: x[k] for k in ("risks", "major", "undo")}
                values = {"payload": json.dumps(payload), "visual": x["visual"]}
                values["options"] = json.dumps(x["options"])
            self.store.set("item", item_id, **values)
            self.store.set("task", task_id, summary=summary)
            self.store.turn_worked(task_id)
        return item_id

    def request_project(self, task_id: int, raw: str) -> int:
        """Ask you to add a repository that the task also needs. cabana writes the card itself, so
        it shows exactly what your approval adds."""
        try:
            q = json.loads(raw)
            path, why, summary = q["path"], q["why"], q["summary"]
            commands = {k: q[k] for k in projects.COMMANDS}
            name = q.get("name") or ""
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise CabanaError(
                f"Invalid project request ({type(e).__name__}: {e}). Send JSON with path, why, "
                "setup [command], test [command], lint [command], summary and optional name."
            ) from e
        if not all(isinstance(x, str) for x in (path, why, summary, name)):
            raise CabanaError("Every value must be text.")
        # A line break or a hidden character could make the card show something else.
        why = " ".join(why.split())
        if not (why + path).isprintable():
            raise CabanaError("path and why must be plain text on one line.")
        for key, given in commands.items():
            if not isinstance(given, list) or not all(
                isinstance(c, str) and c.strip() and c.isprintable() for c in given
            ):
                raise CabanaError(f"{key} must be a list of one-line commands, or [].")
        if not 0 < (n := len(why.split())) <= BRIEF_WORDS:
            raise CabanaError(f"Project request rejected: why is {n} words, limit {BRIEF_WORDS}.")
        if not summary.strip():
            raise CabanaError("Project request rejected: summary is empty.")
        self._named_task(task_id)
        found = projects.check(self.cfg, path)
        name, base, remote = name or found["name"], found["base"], found["remote"]
        config.check_name(name)
        if name in self.cfg.projects:
            raise CabanaError(f"Another project is called {name}. Send a different name.")
        if not base or remote["state"] not in ("found", "none"):
            problem = remote["problem"] or "It has no branch to merge into."
            raise CabanaError(
                f"{problem} Ask the user to add {found['path']} with Add project in cabana."
            )
        project = {
            "path": str(Path(path).expanduser().resolve()),
            "name": name,
            "base": base,
            "forge": remote["forge"] or None,
            "host": remote["host"] or None,
            **{k: [c.strip() for c in given] for k, given in commands.items()},
        }
        payload = {"project": project, "undo": "Easy to undo: remove it from `config.toml`"}
        with self.store.tx():
            self._agent_task(task_id)
            if any(i["kind"] == "decision" for i in self.store.open_items(task_id)):
                raise CabanaError(f"T{task_id} already has an open question. End your turn.")
            item_id = self.store.add_item(
                task_id,
                "decision",
                f"Add {name} to cabana?",
                prompts.project_brief(why, found["path"], project),
                payload=json.dumps(payload),
                options=prompts.PROJECT_OPTIONS,
            )
            self.store.set("task", task_id, summary=summary)
            self.store.turn_worked(task_id)
        return item_id

    def decided(self, task_id: int, text: str) -> str:
        """Record a decision the agent made alone. Returns its code."""
        if not 0 < (n := len(text.split())) <= POINT_WORDS:
            raise CabanaError(f"The decision is {n} words, limit {POINT_WORDS}.")
        with self.store.tx():
            self.store.task(task_id)
            return self.store.add_point(task_id, "decided", text)

    def _number(self, task_id: int, points: dict[str, list[str]]) -> dict:
        """Save a card's risks and decisions. Returns what the card must remember."""
        for text in points["decided"]:
            self.store.add_point(task_id, "decided", text)
        major, other = (
            [self.store.add_point(task_id, "risk", text) for text in points[name]]
            for name in ("major_risks", "risks")
        )
        return {"risks": list(dict.fromkeys(major + other)), "major": major}

    def _message(self, item) -> str:
        """The pull request's text, or the end of the commit message without a remote."""
        parts = [item["brief"]]
        if risks := self.store.card_points(item)["risks"]:
            parts.append("Risks:\n" + "\n".join(f"- {r['text']}" for r in risks))
        if extra := json.loads(item["payload"]).get("description_extra"):
            parts.append(extra)
        return "\n\n".join(parts)

    def subagent(
        self, task_id: int, role: str, doing: str, job: str, parent: str, worktree: bool = False
    ) -> None:
        """Start a helper for the lead's chat, on the model configured for its role. In its own
        worktree it can edit beside others, and the lead brings its commits over."""
        files = self.files(task_id)
        does = files.role(role)
        editors = {r.label for r in files.roles.values() if r.edits}
        provers = {r.label for r in files.roles.values() if r.proves}
        doing = " ".join(doing.split())
        if not doing or not job.strip():
            raise CabanaError("Say what it is doing in a few words, and send its job on stdin.")
        if does.proves and worktree:
            raise CabanaError(f"The {role} checks your own folder. Start it without --worktree.")
        t = self._named_task(task_id)
        flow = files.workflows.get(t["workflow"])
        at = next((n for n, s in enumerate(flow.steps if flow else ()) if s.role == role), None)
        # Once the build is under way, what a required step looks at must not change under it.
        after = flow.steps[:at] if at and flow.steps[at] in needed.steps(flow, files) else ()
        building = {files.roles[s.role].label for s in after if s.role} & editors
        for a in self.runner.subagents():
            if a.id == parent:
                raise CabanaError("Only the lead starts sub-agents. Do this work yourself.")
            busy = a.parent == parent and a.state not in FINISHED
            other = a.name.partition(": ")[0]
            if busy and does.edits and other in editors and not worktree:
                raise CabanaError(f"{other} is already running. End your turn and wait for it.")
            # What it tests must not change under it.
            clash = provers if does.edits else provers | editors if does.proves else building
            if busy and other in clash:
                raise CabanaError(f"{other} is still running. End your turn and wait for it.")
        skill = ""
        if at is not None:
            self._refuse_without(t, at)
            self._refuse_past_a_check(t, flow, at)
            try:  # it can be gone since the start
                found = self.check_skills(task_id, [flow.steps[at]])
            except CabanaError as e:
                raise CabanaError(f"{e} Ask the user what to do, with `cabana ask`.") from e
            skill = "".join(map(prompts.helper_skill, found.values()))
        splits = flow and any(s.parts and s.role == does.name for s in flow.steps)
        if worktree and splits and not self.store.events(task_id, "parts"):
            raise CabanaError(
                "First record all parts of the plan in order, so the user sees what is to come: "
                f"`cabana parts T{task_id}` with one `ROUND: name` per line on stdin. "
                'Then start each builder as "part N: name".'
            )
        folder = self._work(task_id)
        folder.mkdir(parents=True, exist_ok=True)
        project = self._setup(t)
        run, checks = None, ""
        if does.proves:
            commits = self._commits(t, "Commit it first, so that what is checked is what you push")
            for s in self._gated(t) if at is not None else ():  # all come before it
                if not gate.settled(self.store, task_id, s, commits):
                    raise CabanaError(
                        f"{s.name} has not passed at this commit. Run `{gate.command(task_id, s)}`."
                    )
            run, failed = proof.next_run(self.store, task_id, folder, commits)
            file = proof.path(folder, run["n"])
            file.unlink(missing_ok=True)
            checks = prompts.checklist(self.store, task_id, file, failed)
        others = [] if worktree else self._repo_lines(t)
        brief = prompts.subagent(
            *(self.store, task_id, does, project, folder, job, worktree, others),
            proof=checks,
            skill=skill,
        )
        model = project.models[does.model]
        self.runner.start_subagent(project, f"{does.label}: {doing}", brief, model, worktree)
        if run:
            self.store.event(task_id, "proof", json.dumps(run))

    def _work(self, task_id: int) -> Path:
        """Where the task's agents keep their notes."""
        return self.cfg.home / "files" / f"T{task_id}" / "work"

    def _proof(self, t, project: str, commit: str) -> dict | None:
        """What the push card shows of the tests against your request, if the workflow has them."""
        files = self.files(t["id"])
        flow = files.workflows.get(t["workflow"])
        if not flow or not flow.proves or t["cloud"] or revert.running(self.store, t):
            return None
        role, s = files.role(flow.proves), self.store.session(t["id"])
        busy = s and any(
            a.parent == s["runner_id"]
            and a.state not in FINISHED
            and a.name.partition(": ")[0] == role.label
            for a in self.runner.subagents()
        )
        return proof.of_push(self.store, t, self._work(t["id"]), project, commit, role, bool(busy))

    def _keep(self, task_id: int, name: str, source: Path | None) -> str | None:
        """Copy a visual into cabana's own folder, so it outlives the worktree."""
        if source is None:
            return None
        folder = self.cfg.home / "files" / f"T{task_id}"
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, folder / (name + source.suffix))
        return name + source.suffix

    def reply(
        self, item_id: int, text: str, visual: str | None = None, question: int | None = None
    ) -> None:
        if not text.strip():
            raise CabanaError("The reply is empty.")
        source = visual_path(visual)
        with self.store.tx():
            item = self._open_item(item_id)
            self._agent_task(item["task_id"])
            question = questions.number(item, question)
            thread = self.store.thread(item_id)
            if question is None and thread and thread[-1]["kind"] == "followup":
                question = thread[-1]["question"]  # the agent left out the number
            message = self.store.add_message(item["task_id"], "reply", text, item_id, question)
            if source:  # a new name each time, because the page keeps a picture it has loaded
                name = self._keep(item["task_id"], f"Q{item_id}-{message}", source)
                if question:
                    payload = json.loads(item["payload"])
                    payload["questions"][question - 1]["visual"] = name
                    self.store.set("item", item_id, payload=json.dumps(payload))
                else:
                    self.store.set("item", item_id, visual=name)
            self.store.turn_worked(item["task_id"])

    def answered(self, item_id: int, text: str) -> None:
        """The user answered in the chat itself. Record it. There is nothing to deliver."""
        if not text.strip():
            raise CabanaError("The answer is empty.")
        with self.store.tx():
            item = self._open_item(item_id)
            if item["kind"] != "decision":
                raise CabanaError(
                    f"Q{item_id} is a {item['kind']} item. Only the user can answer it."
                )
            if "project" in json.loads(item["payload"] or "{}"):
                raise CabanaError(
                    f"Q{item_id} adds a project. Tell the user to answer it in cabana, then end your turn."
                )
            if what := {"check", "needed"} & json.loads(item["payload"] or "{}").keys():
                about = "a failed check" if "check" in what else "skipping a step"
                raise CabanaError(
                    f"Q{item_id} is about {about}. Tell the user to answer it in cabana, then "
                    "end your turn."
                )
            task_id = item["task_id"]
            self._agent_task(task_id)
            full = self._save_answer(item, text)
            self.store.event(task_id, "chat", f"Q{item_id} was answered in the chat: {full}")
            self._in_use(task_id)
            if s := self.store.session(task_id):
                self.store.open_turn(s["id"])

    def _in_use(self, task_id: int) -> None:
        """You used the chat directly, so it is open even if cabana had closed it."""
        self._activate(task_id)
        if s := self.store.session(task_id):
            self.store.set("session", s["id"], closed_at=None)

    def done_step(self, task_id: int, summary: str) -> int:
        if not summary.strip():
            raise CabanaError("The summary is empty.")
        left = self._not_passed(self.store.task(task_id))
        with self.store.tx():
            t = self._named_task(task_id)
            self._refuse_while_settling(t)
            self._refuse_while_asked(task_id)
            self.store.withdraw(task_id, "finished", "decision", "push")
            self._in_use(task_id)
            self.store.set("task", task_id, summary=summary)
            self.store.turn_worked(task_id)
            brief = f"{summary}\n\nDid not pass: {', '.join(left)}." if left else summary
            title = f"Finished: {t['name'] or t['title']}"
            return self.store.add_item(task_id, "finished", title, brief)

    def _not_passed(self, t) -> list[str]:
        """The checks that neither passed at the current commits nor were skipped."""
        if not (steps := self._gated(t)):
            return []
        commits = None
        if not t["cloud"]:  # there, they are not known here, so any pass counts
            try:
                commits = {n: self._head(tree) for n, tree in self._folders(t).items()}
            except CabanaError:  # a folder is gone
                commits = {}
        return [s.name for s in steps if not gate.settled(self.store, t["id"], s, commits)]

    def _refuse_while_asked(self, task_id: int) -> None:
        """A failed check or a step to skip waits for you. The agent must not get around that card."""
        if item := gate.waiting(self.store, task_id):
            raise CabanaError(f"Q{item['id']} waits for the user. End your turn.")

    def request_push(self, task_id: int, raw: str) -> int:
        try:
            q = json.loads(raw)
            title, brief, summary = q["title"], q["brief"], q["summary"]
            try_it, before_merge = q["try_it"], q.get("before_merge") or ""
            extra = q.get("description_extra") or ""
            name, last = q.get("repo"), q.get("last")
            points = {n: q[n] for n in ("risks", "decided")} | {
                "major_risks": q.get("major_risks", [])
            }
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise CabanaError(
                f"Invalid push request ({type(e).__name__}: {e}). "
                'Send JSON with title, brief, try_it ("" if nothing to try), risks [text], '
                "decided [text], summary and optional visual, before_merge, description_extra and "
                "major_risks [text]."
            ) from e
        texts = (title, brief, try_it, summary, before_merge, extra)
        if not all(isinstance(x, str) for x in texts):
            raise CabanaError("Every value must be text.")
        problems = card_problems(title, 80, brief, points)
        if "\n" in title.strip():
            problems.append("title must be one line")
        if "\n" in try_it.strip():
            problems.append("try_it must be one line")
        if (n := len(try_it.split())) > POINT_WORDS:
            problems.append(f"try_it is {n} words, limit {POINT_WORDS}")
        if not summary.strip():
            problems.append("summary is empty")
        if problems:
            raise CabanaError("Push request rejected: " + "; ".join(problems) + ".")
        visual = visual_path(q.get("visual"))
        t = self._named_task(task_id)
        self._refuse_while_settling(t)
        self._refuse_while_asked(task_id)
        self._refuse_without(t, rejected=REJECTED)
        chat = self.store.session(task_id)
        several = self._which_repo(t, name, last)
        name, more = name or t["project"], last is False
        project, _ = self._pushed_to(t, {"repo": name})
        if several:
            self._settle_other(t, name)
            if not more and (left := self._unfinished(t, besides=name)):
                raise CabanaError(
                    f"Push request rejected: {', '.join(left)} still has work that is not merged. "
                    'Send "last": false, or remove that work.'
                )
        judged, ruling = "", None
        if self._automerges(task_id, name):
            judged = automerge.load(self.cfg.home).text
            ruling = automerge.verdict(judged, name, q.get("automerge")) if judged else None
        # Without a folder here, `there` has what the server says, and `tree` is None.
        there = cloud.work(self, t, q["commit"]) if project.repo else None
        with nullcontext() if there else self._tree(t, q) as tree:
            if not t["cloud"] and lacks_folder(before_merge):
                raise CabanaError(
                    "Push request rejected: in before_merge, start every `sh` block with `cd` and the "
                    f"full path of the folder it runs in. The work is in {tree}. The user does not know "
                    "that folder, and the main checkout does not have your changes. Add every other "
                    "command it takes there too, such as linking or logging in."
                )
            alone = local.no_remote(project.path)
            if there:
                commit, size, states = there.commit, there.size(), there.states()

                def lines(c: str) -> list[str]:
                    return away.lines(project, c)
            else:
                self._clean(tree, "Commit or remove it, then retry", REJECTED)
                commit = self._head(tree)
                size = diff_size(tree, project.base, alone)
                states = file_states(tree, project.base, alone)

                def lines(c: str) -> list[str]:
                    return changed_lines(tree, project.base, c)

            if not size["files"]:
                raise CabanaError(
                    "Push request rejected: the branch changes nothing. Use `cabana done-step`."
                )
            proven = self._proof(t, name, commit)
            earlier = self._before_conflict(task_id, name)
            same = earlier and self._same_change(earlier, lines, commit, visual)
            folders, commits = {name: tree}, {name: commit}
            gated = self._gated(t)
            if gated and not t["cloud"]:
                folders = self._folders(t)
                commits = self._commits(t, "Commit or remove it, then retry", REJECTED)
            due = [s for s in gated if not gate.settled(self.store, task_id, s, commits)]
            lint = [] if self.pipeline else project.lint  # the pipeline runs it with the tests
            session = self.store.session(task_id)
            if session and (lint or due):
                self.store.set("session", session["id"], checks_pid=os.getpid())  # shown as a step
                self.store.stage(task_id, self.checks_step(t) or "")  # may end before the next tick
            try:
                if t["cloud"] and (lint or due):  # the folder is new
                    for command in project.setup:
                        run_check(tree, command)
                env = repos.variables(project, self._folders(t)) if several else None
                for command in lint:
                    run_check(tree, command, env)
                left = "The lint commands left it"
                if tree:
                    self._unchanged({name: tree}, {name: commit}, left, REJECTED)
                for s in due:
                    what = f"Push request rejected: {s.name}"
                    then = "Fix the cause, commit and request the push again."
                    self._run_step(t, chat, s, folders, commits, what, then)
            finally:
                if session:
                    self.store.set("session", session["id"], checks_pid=None)
            payload = {
                "commit": commit,
                "checks": ["Lint"] if lint else [],
                **size,
            }
            payload |= {"try_it": try_it.strip(), "before_merge": before_merge.strip()}
            if (
                project.test or project.lint and self.pipeline
            ):  # they run while you look at the card (suite.py)
                payload["tests"] = {"state": "waiting"}
            if extra.strip():
                payload["description_extra"] = extra.strip()
            if self.pipeline:
                payload["pipeline_changed"] = pipeline_changed(states)
            if there and not there.change.complete:
                payload["partial"] = True
            if gated:
                skips = [s for s in gated if gate.skipped(self.store, task_id, s)]
                payload["steps_checked"] = [s.name for s in gated if s not in skips]
                payload["skipped"] = [s.name for s in skips]
                payload["tests_changed"] = tests_changed(states)
            files = self.files(task_id)
            must = needed.steps(files.workflows.get(t["workflow"]), files)
            if left := [s.name for s in must if needed.skipped(self.store, task_id, s)]:
                payload["skipped"] = list(dict.fromkeys([*left, *payload.get("skipped", [])]))
            if ruling:
                payload["ruling"] = ruling
            if proven:
                payload["proof"] = proven
            if alone:
                payload["local"] = project.base
            if several:
                payload["repo"] = name
            if more:
                payload["more"] = True
        with self.store.tx():
            self._still_on(task_id, chat)  # you may have marked it done during the tests
            if revert.running(self.store, self.store.task(task_id)):
                payload["reverts"] = True
            self.store.withdraw(task_id, "finished", "decision", "push", "stopped")
            self.store.withdraw_ready(task_id)
            self._in_use(task_id)
            self.store.set("task", task_id, summary=summary)
            self.store.turn_worked(task_id)
            payload |= self._number(task_id, points)
            kept = False
            if earlier:
                old = json.loads(self.store.item(earlier["id"])["payload"])  # you may have written
                payload["approved_as"] = old.get("approved_as") or earlier["id"]
                kept = bool(same and old.get("keeps")) and not payload["before_merge"]
                kept = kept and set(payload["major"]) <= set(old.get("major") or [])
            if self._routine(task_id, name, payload, visual, judged, kept):
                payload["automatic"] = True
            item_id = self.store.add_item(
                task_id, "push", title.strip(), brief, payload=json.dumps(payload)
            )
            self.store.set("item", item_id, visual=self._keep(task_id, f"Q{item_id}", visual))
            if proven:
                for x in proven["items"]:
                    shot = Path(x["screenshot"]) if x["screenshot"] else None
                    x["screenshot"] = self._keep(task_id, f"Q{item_id}-proof-{x['n']}", shot)
                self.store.set("item", item_id, payload=json.dumps(payload))
            return item_id

    def _which_repo(self, t, name, last) -> bool:
        """Whether the task has several repositories. Raises if the request does not say which one it
        is for, or whether more follows."""
        names = [t["project"], *(r["project"] for r in self.store.repos(t["id"]))]
        if len(names) == 1:
            if name not in (None, t["project"]):
                raise CabanaError(
                    f"Push request rejected: open {name} first, with `cabana repo T{t['id']} {name}`."
                )
            if last not in (None, True) and (last is not False or t["cloud"]):
                raise CabanaError("Push request rejected: last must be true or left out.")
            return False
        if name not in names:
            raise CabanaError(f"Push request rejected: repo must be one of {', '.join(names)}.")
        if not isinstance(last, bool):
            raise CabanaError(
                "Push request rejected: last must be true if the whole change is done once this is "
                "merged, else false."
            )
        return True

    @contextmanager
    def _tree(self, t, q: dict, name: str = "checks") -> Iterator[Path]:
        """The folder with the committed work: the agent's own, or a new one with this name if it
        works elsewhere."""
        if t["cloud"]:
            with cloud.tree(self, t, q["commit"], name) as tree:
                yield tree
            return
        project, branch = self._pushed_to(t, {"repo": q.get("repo")})
        tree = worktree_for(project.path, branch) if branch else None
        if tree is None:
            raise CabanaError(f"Push request rejected: no worktree has T{t['id']}'s branch.")
        yield tree

    def chat_url(self, t, s) -> str | None:
        """Where the task's chat opens, if it is in the cloud."""
        return self.cloud.url(s["runner_id"]) if t["cloud"] else None

    def _clean(self, tree: Path, hint: str, what: str = "") -> None:
        if changes := git(tree, "status", "--porcelain").rstrip():
            raise CabanaError(f"{what}There is uncommitted work. {hint}.\n{changes[:1000]}")

    @staticmethod
    def _head(tree: Path) -> str:
        return git(tree, "rev-parse", "HEAD").strip()

    def _commits(self, t, hint: str, what: str = "") -> dict[str, str]:
        """The commit of each of the task's folders. Raises if one has uncommitted work."""
        out = {}
        for name, tree in self._folders(t).items():
            self._clean(tree, hint, what)
            out[name] = self._head(tree)
        return out

    def _unchanged(
        self, folders: dict[str, Path], commits: dict[str, str], left: str, what: str
    ) -> None:
        """Raises if commands that ran in these folders changed something. `left` says which did."""
        for name, tree in folders.items():
            self._clean(tree, left, what)
            if self._head(tree) != commits[name]:
                raise CabanaError(f"{what}The branch moved during the checks. Retry.")

    def _agent_task(self, task_id: int):
        t = self.store.task(task_id)
        if t["state"] == "done":
            raise CabanaError(f"T{task_id} is done. End your turn.")
        if (s := self.store.session(task_id)) and s["stopped"]:
            raise CabanaError(prompts.STOPPED)
        return t

    def _named_task(self, task_id: int):
        t = self._agent_task(task_id)
        if not t["name"]:
            raise CabanaError(
                f"T{task_id} has no short name. {prompts.name_it(task_id)} Then retry."
            )
        return t
