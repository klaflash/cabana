"""Workflows and sub-agent roles: Markdown files with a small header.

cabana ships its own in `workflows/` and `agents/`. `cabana sync` copies them to the same folders in
~/.cabana, where you can change them and add others. What you add to one in `additions/` is put
under its text, so its file stays as shipped. A task keeps the version it started with.
"""

import hashlib
import json
import re
import shlex
import shutil
from copy import copy
from dataclasses import dataclass, replace
from pathlib import Path

from cabana.config import REPO, ROLES, CabanaError, Project, locked, write_whole

KINDS = ("workflows", "agents")
ADDITIONS = "additions"  # a folder with the same two in it: your text for a file of that name
ADDED = "The user added this. Where it differs from the instructions above, it wins:"
AUTOMERGE = "automerge.md"  # copied like them (automerge.py)
ORDER = ("quick", "simple", "verified", "complex", "epic")  # then your own, by name
# Other commands in the bar, and "auto", which means that the lead chooses.
TAKEN = {
    *("auto", "automerge", "ask", "cloud", "mockup", "model", "name", "save", "after", "done"),
    *("at", "guide"),
    *("claude", "cursor", "codex", "completed"),
}
MARKS = ("ask", "optional", "parts")  # what a step can have besides its role
STEP = re.compile(r"([^()]+?)(?:\s*\((.*)\))?")  # up to the last bracket: a command can have some
CHECK = re.compile(r"(?:^|,)\s*check:")  # the command is all that follows, also with commas
SKILL = re.compile(r"[A-Za-z0-9][\w.-]*")  # the name of its folder, never a path
TRIES = re.compile(r",\s*tries:([^,]*)$")


@dataclass(frozen=True)
class Step:
    name: str
    role: str | None = None  # the sub-agent that does it. None: the lead
    ask: bool = False  # it lasts until you have answered the lead's question about it
    optional: bool = False  # it does not show if the lead skipped it
    parts: bool = False  # several sub-agents do it: it lasts until the lead goes on
    check: str | None = None  # the command that must pass before the lead goes on (gate.py)
    tries: int = 3  # failures in a row before you are asked
    skill: str | None = None  # the installed skill that whoever does it follows (skills.py)


def listed(names) -> str:
    """Names as part of a sentence: "web, api and docs"."""
    *first, last = names
    return f"{', '.join(first)} and {last}" if first else last


@dataclass(frozen=True)
class Workflow:
    name: str
    description: str
    when: str  # what the lead goes by when it chooses
    auto: bool  # the lead may choose it
    model: str  # the setting that says what the lead runs on
    skills: bool  # false: the first message holds all the lead needs, so it loads no skill
    steps: tuple[Step, ...]
    text: str
    proves: str | None = None  # the role whose result a push request needs (proof.py)
    projects: tuple[str, ...] = ()  # empty: every project

    @property
    def label(self) -> str:
        return self.name.replace("-", " ").capitalize()

    def in_cloud(self, project: Project | None) -> bool:
        """The result of a proof is read from this computer. So a step's command runs in a folder
        here, which not every project has."""
        away = project and project.repo
        return not self.proves and not (away and any(s.check for s in self.steps))

    def fits(self, project: str) -> bool:
        return not self.projects or not project or project in self.projects

    @property
    def only_for(self) -> str:
        return f"Only for {listed(self.projects)}" if self.projects else ""


@dataclass(frozen=True)
class Role:
    name: str
    description: str
    model: str
    step: str  # what its work is called on the task page
    edits: bool  # it changes the repository, so only one such runs in the lead's folder
    text: str
    proves: bool = False  # it tests the result, and a push request needs what it found

    @property
    def label(self) -> str:
        """How its sub-agents are named, before the colon."""
        return self.name.capitalize()


def read(path: Path, bare: bool = False) -> tuple[dict[str, str | list[str]], str]:
    """The header, one `key: value` or a list per key, and the text under it. `bare`: it needs none."""
    try:
        text = path.read_text()
    except (OSError, ValueError) as e:
        raise CabanaError(f"cannot be read: {e}") from e
    return parsed(text, bare)


def parsed(text: str, bare: bool = False) -> tuple[dict[str, str | list[str]], str]:
    """The same for the text of a file."""
    m = re.match(r"---[ \t]*\n(.*?)\n---[ \t]*(?:\n|$)(.*)", text, re.DOTALL)
    if not m:
        raise CabanaError("needs a header between two lines of ---.")
    if not bare and not m[2].strip():
        raise CabanaError("has no instructions under its header.")
    header: dict[str, str | list[str]] = {}
    key = ""
    for line in m[1].splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if item := re.fullmatch(r"\s*-\s+(.+?)\s*", line):
            if not isinstance(header.get(key), list):
                raise CabanaError(f"has a list item without a key: {line.strip()}")
            header[key].append(unquoted(item[1]))
        elif pair := re.fullmatch(r"([a-z_]+):\s*(.*?)\s*", line):
            key = pair[1]
            if key in header:
                raise CabanaError(f"has {key} twice.")
            header[key] = unquoted(pair[2]) if pair[2] else []
        else:
            raise CabanaError(f"has a header line that is not `key: value`: {line.strip()}")
    return header, m[2].strip()


def unquoted(text: str) -> str:
    return text[1:-1] if len(text) > 1 and text[0] == text[-1] and text[0] in "\"'" else text


class Header:
    """Takes each key out once, so that what is left is unknown."""

    def __init__(self, values: dict[str, str | list[str]]):
        self.values = values

    def text(self, key: str, default: str | None = None) -> str:
        value = self.values.pop(key, default)
        if not isinstance(value, str) or (default is None and not value):
            raise CabanaError(f"needs {key} as one line of text.")
        return value

    def flag(self, key: str, default: bool) -> bool:
        value = self.values.pop(key, str(default).lower())
        if value not in ("true", "false"):
            raise CabanaError(f"{key} must be true or false.")
        return value == "true"

    def model(self, default: str, known: tuple[str, ...]) -> str:
        value = self.values.pop("model", default)
        if value not in known:
            raise CabanaError(
                f"model must be one of {', '.join(known)}. Settings say which that is."
            )
        return value

    def items(self, key: str) -> list[str]:
        value = self.values.pop(key, [])
        if not isinstance(value, list):
            raise CabanaError(f"{key} must be a list, one `- item` per line.")
        return value

    def end(self) -> None:
        if self.values:
            raise CabanaError(f"has unknown keys: {', '.join(self.values)}.")


def step_of(text: str) -> Step:
    m = STEP.fullmatch(text)
    before, command, tries = _check_of(m[2] or "", text) if m else ("", None, 3)
    if not m or re.search("[()]", before):
        raise CabanaError(
            f"has a step that is not `Name (role, skill: NAME, ask, optional, parts)`: {text}"
        )
    marks = [x.strip() for x in before.split(",") if x.strip()]
    if any(x.startswith("tries:") for x in marks):
        why = "tries before its check. Put it last" if command else "tries without a check"
        raise CabanaError(f"has {why}: {text}")
    if command and "optional" in marks:
        raise CabanaError(f"has a check on an optional step, which could be skipped: {text}")
    named = [x.removeprefix("skill:").strip() for x in marks if x.startswith("skill:")]
    if len(named) > 1:
        raise CabanaError(f"has a step with several skills: {text}")
    if named and not named[0]:
        raise CabanaError(f"has an empty skill: {text}")
    if named and not SKILL.fullmatch(named[0]):
        raise CabanaError(f"has a skill that is not the plain name of one: {text}")
    roles = [x for x in marks if x not in MARKS and not x.startswith("skill:")]
    if len(roles) > 1:
        raise CabanaError(f"has a step with several roles: {text}")
    if "parts" in marks and not roles:
        raise CabanaError(f"has a step with parts but no role: {text}")
    flags = {x: x in marks for x in MARKS}
    role = roles[0] if roles else None
    skill = named[0] if named else None
    return Step(m[1].strip(), role, **flags, check=command, tries=tries, skill=skill)


def _one_quoted(command: str) -> bool:
    """Whether quotes make one word of it all, so the shell would look for a program of that name."""
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    return len(words) == 1 and " " in words[0] and command.strip()[0] in "'\""


def _check_of(marks: str, text: str) -> tuple[str, str | None, int]:
    """What stands before `check:`, the command after it, and its tries."""
    if not (found := CHECK.search(marks)):
        return marks, None, 3
    command, tries = marks[found.end() :], 3
    if end := TRIES.search(command):
        command, given = command[: end.start()], end[1].strip()
        if not re.fullmatch(r"[1-9][0-9]*", given):
            raise CabanaError(f"has tries that is not a whole number from 1: {text}")
        tries = int(given)
    if not command.strip():
        raise CabanaError(f"has an empty check: {text}")
    if _one_quoted(command):
        raise CabanaError(f"has quotes around the whole check. Remove them: {text}")
    return marks[: found.start()], command.strip(), tries


def role_of(path: Path) -> Role:
    header, text = read(path)
    h = Header(header)
    name = path.stem
    role = Role(
        name=name,
        description=h.text("description"),
        model=h.model("strong", ROLES),  # not quick, which belongs to one agent
        step=h.text("step", name.replace("-", " ").capitalize()),
        edits=h.flag("edits", False),
        proves=h.flag("proves", False),
        text=text,
    )
    h.end()
    if role.edits and role.proves:
        raise CabanaError("cannot have both edits and proves.")
    if name == "lead":
        raise CabanaError("cannot be called lead.")
    return role


def workflow_of(path: Path, roles: dict[str, Role]) -> Workflow:
    header, text = read(path)
    h = Header(header)
    description = h.text("description")
    steps = tuple(step_of(x) for x in h.items("steps")) or (Step("Work"),)
    flow = Workflow(
        name=path.stem,
        description=description,
        when=h.text("when", description),
        auto=h.flag("auto", True),
        model=h.model("lead", (*ROLES, "quick")),
        skills=h.flag("skills", True),
        steps=steps,
        text=text,
        projects=_projects(h),
    )
    h.end()
    if path.stem in TAKEN:
        raise CabanaError(f"cannot be called {path.stem}, which is another command.")
    if unknown := [s.role for s in steps if s.role and s.role not in roles]:
        raise CabanaError(f"names a role without a working file in agents/: {', '.join(unknown)}.")
    proving = [s for s in steps if s.role and roles[s.role].proves]
    if any(s.optional for s in proving):
        raise CabanaError("has an optional step for a role that proves the result.")
    if proving and any(s.check for s in steps[steps.index(proving[0]) :]):
        raise CabanaError("has a check on or after the step that proves the result. Put it before.")
    names = [s.name for s in steps]
    used = [s.role for s in steps if s.role]
    if len({*names}) < len(names) or len({*used}) < len(used):
        raise CabanaError("has two steps with the same name or role.")
    return replace(flow, proves=proving[0].role if proving else None)


def _projects(h: Header) -> tuple[str, ...]:
    if "projects" not in h.values:
        return ()
    names = tuple(h.items("projects"))
    if not names:
        raise CabanaError("has projects without a name under it. Leave the key out to allow all.")
    return names


class Catalog:
    """The workflows and roles in a folder. Those that cabana ships fill in for missing files."""

    def __init__(self, folder: Path, shipped: Path | None = REPO):
        self.folder = folder
        self.problems: list[str] = []  # of the files that cannot be used
        self.broken: dict[str, str] = {}  # the same by workflow
        # Of the shipped workflows you did not change. A copy for a started task keeps them.
        self.limits = _settle(folder, self.problems) if shipped else _limits(folder)
        self.files: dict[str, dict[str, Path]] = {}
        for kind in KINDS:
            found = {p.stem: p for p in sorted((shipped / kind).glob("*.md"))} if shipped else {}
            self.files[kind] = found | {p.stem: p for p in sorted((folder / kind).glob("*.md"))}
        self.roles: dict[str, Role] = {}
        self.workflows: dict[str, Workflow] = {}
        for name, path in self.files["agents"].items():
            self._add(
                *(name, path),
                lambda p=path: self.roles.update({p.stem: self._with_addition(role_of(p), p)}),
            )
        first = {n: i for i, n in enumerate(ORDER)}
        ordered = sorted(self.files["workflows"], key=lambda n: (first.get(n, len(ORDER)), n))
        for name in ordered:
            path = self.files["workflows"][name]
            if problem := self._add(
                *(name, path),
                lambda p=path: self.workflows.update({p.stem: self._limited(p)}),
            ):
                self.broken[name] = problem
        for kind in KINDS:
            for path in self.additions(kind):
                if path.stem not in self.files[kind]:
                    self.problems.append(
                        f"{ADDITIONS}/{kind}/{path.name} adds to {kind}/{path.name}, which does not exist."
                    )

    def additions(self, kind: str) -> list[Path]:
        return sorted((self.folder / ADDITIONS / kind).glob("*.md"))

    def _with_addition(self, item, path: Path):
        """The workflow or role with your own instructions under those in its file."""
        name = f"{ADDITIONS}/{path.parent.name}/{path.name}"
        mine = self.folder / name
        if not mine.exists():
            return item
        try:
            text = mine.read_text().strip()
        except (OSError, ValueError) as e:
            raise CabanaError(f"cannot be used: {name} cannot be read: {e}") from e
        if re.match(r"---[ \t]*\n", text):
            raise CabanaError(
                f"cannot be used: {name} has a header. Write only instructions in it."
            )
        return replace(item, text=f"{item.text}\n\n{ADDED}\n\n{text}") if text else item

    def _limited(self, path: Path) -> Workflow:
        """The list in the file wins over the saved one."""
        flow = self._with_addition(workflow_of(path, self.roles), path)
        return replace(flow, projects=flow.projects or tuple(self.limits.get(flow.name, ())))

    def _add(self, name: str, path: Path, load) -> str | None:
        try:
            if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name):
                raise CabanaError("needs a name of lowercase letters, digits and single hyphens.")
            load()
        except CabanaError as e:
            problem = f"{path.parent.name}/{path.name} {e}"
            self.problems.append(problem)
            return problem
        return None

    def workflow(self, name: str) -> Workflow:
        if name in self.workflows:
            return self.workflows[name]
        if name in self.broken:
            raise CabanaError(self.broken[name])
        known = ", ".join(self.workflows) or "none"
        raise CabanaError(f"Unknown workflow '{name}'. There are: {known}.")

    def role(self, name: str) -> Role:
        if name not in self.roles:
            raise CabanaError(f"Unknown role '{name}'. There are: {', '.join(self.roles)}.")
        return self.roles[name]

    def setting(self, name: str | None) -> str:
        """The model setting of a task's lead. One whose workflow is gone uses the usual one."""
        return self.workflows[name].model if name in self.workflows else "lead"

    def for_lead(self, project: str) -> list[Workflow]:
        return [w for w in self.workflows.values() if w.auto and w.fits(project)]

    def for_cloud(self, project: Project | None = None) -> "Catalog":
        """Without what needs a folder on this computer."""
        out = copy(self)
        out.workflows = {n: w for n, w in self.workflows.items() if w.in_cloud(project)}
        out.roles = {n: r for n, r in self.roles.items() if not r.proves}
        return out

    def with_skills(self, found, chosen: str | None) -> "Catalog":
        """Without the workflows whose skills are not all in `found`, except the chosen one. In the
        cloud the lead would learn only at its next report that it cannot use one."""
        out = copy(self)
        out.workflows = {
            n: w
            for n, w in self.workflows.items()
            if n == chosen or all(s.skill in found for s in w.steps if s.skill)
        }
        return out

    def check_cloud(self, name: str | None, project: Project | None = None) -> None:
        flow = self.workflows.get(name)
        if flow and not flow.in_cloud(project):
            raise CabanaError(f"{name} does not run in the cloud yet. Pick another workflow.")

    def check_project(self, name: str | None, project: str) -> None:
        if name not in self.workflows:
            return
        flow = self.workflows[name]
        if not flow.fits(project):
            only = listed(flow.projects)
            raise CabanaError(f"{name} is only for {only}, not {project}. Pick another workflow.")

    def unknown_projects(self, known) -> list[str]:
        known = set(known)
        return [
            f"{f'The list of {w.name}' if w.name in self.limits else f'workflows/{w.name}.md'} "
            f"names projects that do not exist: {', '.join(missing)}."
            for w in self.workflows.values()
            if (missing := [p for p in w.projects if p not in known])
        ]

    def copy_to(self, folder: Path) -> "Catalog":
        """Keep all files as they are now. The lead may choose its workflow later."""
        shutil.rmtree(folder, ignore_errors=True)
        for kind, files in self.files.items():
            (folder / kind).mkdir(parents=True)
            for path in files.values():
                shutil.copyfile(path, folder / kind / path.name)
            (folder / ADDITIONS / kind).mkdir(parents=True)
            for path in self.additions(kind):
                shutil.copyfile(path, folder / ADDITIONS / kind / path.name)
        if self.limits:
            _save_limits(folder, self.limits)
        return Catalog(folder, shipped=None)


# Your copies of the files that cabana ships

RECORD = "shipped.json"  # the shipped version that each of your copies comes from


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def shipped() -> dict[str, Path]:
    files = {f"{k}/{p.name}": p for k in KINDS for p in sorted((REPO / k).glob("*.md"))}
    rules = REPO / AUTOMERGE
    return files | ({AUTOMERGE: rules} if rules.exists() else {})


def record(home: Path) -> dict[str, str]:
    try:
        known = json.loads((home / RECORD).read_text())
    except (OSError, ValueError):
        return {}
    return known if isinstance(known, dict) else {}


def _save(home: Path, known: dict[str, str]) -> None:
    (home / RECORD).write_text(json.dumps(known, indent=2) + "\n")


def install(home: Path) -> list[str]:
    """Copy the shipped files, or their new versions, over copies that you did not change."""
    home.mkdir(parents=True, exist_ok=True)
    with locked(home, "workflows"):
        return _install(home)


def _install(home: Path) -> list[str]:
    known, done = record(home), []
    old = (
        home / "automerge.toml"
    )  # now AUTOMERGE. One that you changed stays, and the settings say so
    if old.exists() and digest(old) == known.get(old.name):
        old.unlink()
    known.pop(old.name, None)
    for name, source in shipped().items():
        mine, new = home / name, digest(source)
        mine.parent.mkdir(parents=True, exist_ok=True)
        if mine.exists() and digest(mine) not in (new, known.get(name)):
            known.setdefault(name, "")  # yours, from before cabana shipped one with this name
            continue
        if not mine.exists() or digest(mine) != new:
            shutil.copyfile(source, mine)
            done.append(name)
        known[name] = new
    _save(home, known)
    return done


def outdated(home: Path) -> list[str]:
    """The files you changed whose shipped version has changed since."""
    known = record(home)
    return [
        name
        for name, source in shipped().items()
        if name in known
        and (home / name).exists()
        and known[name] != digest(source)
        and digest(home / name) != digest(source)
    ]


def keep(home: Path, name: str) -> None:
    """You have seen the new shipped version and stay with yours."""
    files = shipped()
    if name not in files:
        raise CabanaError(f"cabana ships no '{name}'. It ships: {', '.join(files)}.")
    with locked(home, "workflows"):
        _save(home, record(home) | {name: digest(files[name])})


def newer(name: str) -> str:
    return (
        f"{name} was changed by you, and cabana has a newer version: {REPO / name}. Merge what you "
        f"want, then run `cabana workflows --keep {name}`. To take the new one, delete yours and run "
        "`cabana sync`."
    )


# The projects of each workflow, which the settings change. They are in the workflow's file, except for
# a shipped one that you did not change: its file must stay as it is to get updates.

LIMITS = "workflow-projects.json"


def _limits(home: Path) -> dict[str, list[str]]:
    try:
        saved = json.loads((home / LIMITS).read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(saved, dict):
        return {}
    return {
        name: names
        for name, names in saved.items()
        if isinstance(names, list) and names and all(isinstance(n, str) for n in names)
    }


def _save_limits(home: Path, limits: dict[str, list[str]]) -> None:
    write_whole(home / LIMITS, json.dumps(limits, indent=2) + "\n")


def _as_shipped(home: Path, name: str) -> bool:
    """Whether `cabana sync` may replace this workflow, because you did not change it."""
    file = f"workflows/{name}.md"
    source, mine = REPO / file, home / file
    if not source.exists():
        return False
    return not mine.exists() or digest(mine) in (digest(source), record(home).get(file))


def _settle(home: Path, problems: list[str]) -> dict[str, list[str]]:
    """The saved lists. Once you change a file, its list moves into it, unless the file has its own."""

    def own(name: str) -> tuple[str, ...]:
        return _projects(Header(read(_file(home, name))[0]))

    def stays(name: str) -> bool:
        if not _file(home, name).exists():
            return False  # the workflow is gone
        try:
            return not own(name) and _as_shipped(home, name)
        except (CabanaError, OSError):  # you may be in the middle of a change
            return True

    if all(map(stays, limits := _limits(home))):
        return limits
    with locked(home, "workflows"):
        limits = _limits(home)
        gone = []
        for name in [n for n in limits if not stays(n)]:
            path = _file(home, name)
            try:
                if path.exists() and not own(name):
                    _write_projects(path, limits[name])
                gone.append(name)
            except CabanaError as e:
                problems.append(f"The projects of {name} could not move into its file: {e}")
        if gone:
            limits = {n: p for n, p in limits.items() if n not in gone}
            _save_limits(home, limits)
        return limits


def _file(home: Path, name: str) -> Path:
    mine = home / "workflows" / f"{name}.md"
    return mine if mine.exists() else REPO / "workflows" / f"{name}.md"


def save_projects(home: Path, name: str, projects: list[str], known) -> None:
    """Change which projects a workflow is for. None means all."""
    flow = Catalog(home).workflow(name)  # refuses an unknown or broken one
    projects = list(dict.fromkeys(projects))
    # One that is gone can stay in the list until you remove it.
    if unknown := [p for p in projects if p not in known and p not in flow.projects]:
        raise CabanaError(f"Unknown project: {', '.join(unknown)}.")
    with locked(home, "workflows"):
        limits = _limits(home)
        limits.pop(name, None)
        path = _file(home, name)
        if _as_shipped(home, name) and "projects" not in read(path)[0]:
            if projects:
                limits[name] = projects
        else:
            _write_projects(path, projects)
        _save_limits(home, limits)


def _write_projects(path: Path, projects: list[str]) -> None:
    try:
        text = path.read_bytes().decode()  # keeps its line endings
    except (OSError, ValueError) as e:
        raise CabanaError(f"workflows/{path.name} cannot be read: {e}") from e
    try:
        new = with_projects(text, projects)
    except CabanaError as e:
        raise CabanaError(f"workflows/{path.name} {e}") from e
    write_whole(path, new)


def with_projects(text: str, projects: list[str]) -> str:
    """The text of a workflow's file with this list, and all else as it was, comments too."""
    lines = text.splitlines(keepends=True)
    end = next(i for i, x in enumerate(lines) if i and re.fullmatch(r"---[ \t]*", x.rstrip("\r\n")))
    newline = "\r\n" if lines[0].endswith("\r\n") else "\n"
    item = re.compile(r"(\s*-\s+)(.+?)\s*")
    at = next((i for i in range(1, end) if lines[i].startswith("projects:")), None)
    head, block, rest = lines[:end], [], lines[end:]
    if at is not None:
        stop = next((i for i in range(at + 1, end) if re.match(r"[a-z_]+:", lines[i])), end)
        head, block, rest = lines[:at], lines[at + 1 : stop], lines[stop:]
    kept, last = [], 0
    missing = list(projects)
    for line in block:
        m = item.fullmatch(line)
        if m and not line.lstrip().startswith("#"):
            if (name := unquoted(m[2])) not in missing:
                continue
            missing.remove(name)
            kept.append(line)
            last = len(kept)
        else:
            kept.append(line)
    marks = [m[1] for x in (*block, *lines[1:end]) if (m := item.fullmatch(x))]
    mark = marks[0] if marks else "  - "
    kept[last:last] = [f"{mark}{name}{newline}" for name in missing]
    key = [lines[at] if at is not None else f"projects:{newline}"] if projects else []
    out = "".join([*head, *key, *kept, *rest])
    if _apart(out) != (sorted(projects), *_apart(text)[1:]):
        raise CabanaError("has a header that cabana cannot change. Change projects there yourself.")
    return out


def _apart(text: str) -> tuple[list[str], dict, str]:
    """The projects, the rest of the header and the text under it."""
    header, body = parsed(re.sub("\r\n?", "\n", text))
    return sorted(header.pop("projects", [])), header, body
