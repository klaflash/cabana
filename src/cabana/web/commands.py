"""Says in a few words what a shell command does. Rules do it, so it uses no tokens."""

import itertools
import re
from functools import lru_cache
from pathlib import PurePath

HEREDOC = re.compile(
    r"<<-?\s*(['\"]?)(\w+)\1([^\n]*)(?:\n.*?)??(?:\n\s*\2(?=\s*(?:\n|\)|$))|\Z)", re.DOTALL
)
INSIDE = re.compile(r"\$\([^()]*\)")
SET = re.compile(r"\w+=")
REDIRECT = re.compile(r"(?:\d*|&)(>>?|<)(.*)", re.DOTALL)
SHOWN = 2  # actions that are named. The others are counted
WORD = 40  # characters of a name or pattern

# How much an action matters. Looking is left out if the same command also changes or runs something.
NOISE, LOOK, ACT = range(3)
Said = tuple[int, str]

LEADS = {"do", "then", "else", "elif", "if", "while", "until", "!", "{", "time"}
WRAPPERS = {"env", "command", "exec", "nohup", "sudo", "nice", "caffeinate", "xargs", "timeout"}
SILENT = {
    "cd",
    "echo",
    "printf",
    "true",
    "false",
    ":",
    "done",
    "fi",
    "}",
    "esac",
    "for",
    "case",
    "select",
    "export",
    "set",
    "unset",
    "local",
    "source",
    ".",
    "read",
    "test",
    "[",
    "[[",
    "sort",
    "uniq",
    "cut",
    "tr",
    "column",
    "tee",
    "wait",
    "trap",
    "exit",
    "return",
    "break",
    "continue",
    "pushd",
    "popd",
    "basename",
    "dirname",
    "shift",
    "alias",
    "which",
    "type",
    "seq",
    "yes",
    "date",
    "eval",
}
# The options of a wrapper or tool that take the next word.
VALUED = {
    "uv": {"--with", "--python", "-p", "--project", "--directory", "--extra", "--group"},
    "xargs": {"-n", "-I", "-P", "-L"},
    "sudo": {"-u"},
    "nice": {"-n"},
    "git": {"-C", "-c"},
    "tests": {"-k", "-g", "-m", "-n", "-p", "-c", "-t", "--config", "--project", "--reporter"}
    | {"--workers", "--grep"},
    "head": {"-n", "-c"},
    "search": {"-A", "-B", "-C", "-m", "-g", "-t", "-T", "--glob", "--type"},
    "node": {"-r", "--require", "--import", "--loader"},
    "python": {"-W", "-X"},
}
TESTS = {"pytest", "vitest", "jest", "mocha", "playwright", "rspec", "phpunit"}
LINT = {"ruff", "eslint", "oxlint", "biome", "flake8", "pylint", "shellcheck", "stylelint"}
FORMAT = {"prettier", "black", "isort", "gofmt", "rustfmt"}
TYPES = {"tsc", "mypy", "pyright", "ty", "vue-tsc"}
SERVERS = {"vite", "next", "uvicorn", "gunicorn", "webpack-dev-server", "http-server", "serve"}
PACKAGES = {"npm", "pnpm", "yarn", "bun"}
LANGUAGES = {
    "python": "Python",
    "node": "Node",
    "tsx": "TypeScript",
    "ts-node": "TypeScript",
    "deno": "Deno",
    "ruby": "Ruby",
    "perl": "Perl",
    "php": "PHP",
    "osascript": "AppleScript",
}
SHELLS = {"bash", "sh", "zsh"}
READ = {"cat", "head", "tail", "less", "more", "bat", "nl"}
SEARCH = {"grep", "rg", "egrep", "fgrep", "ag", "ack"}

SCRIPTS = {
    "build": "Building the project",
    "dev": "Starting the app",
    "start": "Starting the app",
    "preview": "Starting the app",
    "typecheck": "Checking types",
    "type-check": "Checking types",
    "format": "Formatting code",
}
SIMPLE: dict[str, Said] = {
    "ls": (LOOK, "Listing files"),
    "tree": (LOOK, "Listing files"),
    "pwd": (LOOK, "Checking the current folder"),
    "fd": (LOOK, "Finding files"),
    "wc": (LOOK, "Counting lines"),
    "du": (LOOK, "Checking file sizes"),
    "df": (LOOK, "Checking disk space"),
    "stat": (LOOK, "Checking files"),
    "file": (LOOK, "Checking files"),
    "diff": (LOOK, "Comparing files"),
    "cmp": (LOOK, "Comparing files"),
    "jq": (LOOK, "Reading JSON"),
    "ps": (LOOK, "Checking running processes"),
    "pgrep": (LOOK, "Checking running processes"),
    "lsof": (LOOK, "Checking running processes"),
    "sleep": (LOOK, "Waiting"),
    "mkdir": (LOOK, "Creating a folder"),
    "cp": (ACT, "Copying files"),
    "rsync": (ACT, "Copying files"),
    "scp": (ACT, "Copying files"),
    "mv": (ACT, "Moving files"),
    "touch": (ACT, "Creating files"),
    "ln": (ACT, "Linking files"),
    "chmod": (ACT, "Changing file permissions"),
    "chown": (ACT, "Changing file permissions"),
    "kill": (ACT, "Stopping a process"),
    "pkill": (ACT, "Stopping a process"),
    "killall": (ACT, "Stopping a process"),
    "sqlite3": (ACT, "Using a database"),
    "psql": (ACT, "Using a database"),
    "mysql": (ACT, "Using a database"),
    "unzip": (ACT, "Unpacking files"),
    "zip": (ACT, "Packing files"),
    "ssh": (ACT, "Running a command on another computer"),
}
# By the first words after the program. The longest match counts.
SUB: dict[str, dict[str, Said]] = {
    "git": {
        "status": (LOOK, "Checking Git status"),
        "diff": (LOOK, "Looking at changes"),
        "log": (LOOK, "Looking at Git history"),
        "reflog": (LOOK, "Looking at Git history"),
        "blame": (LOOK, "Looking at Git history"),
        "show": (LOOK, "Looking at a commit"),
        "add": (LOOK, "Staging changes"),
        "fetch": (ACT, "Fetching from Git"),
        "pull": (ACT, "Pulling from Git"),
        "clone": (ACT, "Cloning a repository"),
        "revert": (ACT, "Reverting a commit"),
        "cherry-pick": (ACT, "Copying a commit"),
        "rm": (ACT, "Deleting files"),
        "mv": (ACT, "Moving files"),
        "apply": (ACT, "Applying a patch"),
        "stash": (ACT, "Stashing changes"),
        "stash pop": (ACT, "Bringing back stashed changes"),
        "stash apply": (ACT, "Bringing back stashed changes"),
        "stash drop": (ACT, "Deleting stashed changes"),
        "stash clear": (ACT, "Deleting stashed changes"),
        "stash list": (LOOK, "Looking at stashed changes"),
        "stash show": (LOOK, "Looking at stashed changes"),
        "worktree add": (ACT, "Creating a worktree"),
        "worktree remove": (ACT, "Deleting a worktree"),
        "worktree list": (LOOK, "Looking at worktrees"),
        **{
            x: (LOOK, "Looking up Git details")
            for x in [
                "rev-parse",
                "ls-files",
                "ls-remote",
                "ls-tree",
                "merge-base",
                "rev-list",
                "cat-file",
                "describe",
                "for-each-ref",
                "check-ignore",
                "grep",
                "name-rev",
                "shortlog",
            ]
        },
    },
    "gh": {
        "pr view": (LOOK, "Looking at a pull request"),
        "pr diff": (LOOK, "Looking at a pull request"),
        "pr list": (LOOK, "Looking at pull requests"),
        "pr checks": (LOOK, "Checking CI"),
        "pr create": (ACT, "Opening a pull request"),
        "pr merge": (ACT, "Merging a pull request"),
        "pr close": (ACT, "Closing a pull request"),
        "pr edit": (ACT, "Editing a pull request"),
        "pr comment": (ACT, "Commenting on a pull request"),
        "run view": (LOOK, "Checking CI"),
        "run list": (LOOK, "Checking CI"),
        "run watch": (LOOK, "Waiting for CI"),
        "run rerun": (ACT, "Running CI again"),
        "issue view": (LOOK, "Looking at an issue"),
        "issue list": (LOOK, "Looking at issues"),
        "issue create": (ACT, "Opening an issue"),
        "repo view": (LOOK, "Looking at a repository"),
        "repo clone": (ACT, "Cloning a repository"),
        "search": (LOOK, "Searching GitHub"),
        "api": (ACT, "Using the GitHub API"),
    },
    "glab": {
        "mr view": (LOOK, "Looking at a merge request"),
        "mr diff": (LOOK, "Looking at a merge request"),
        "mr list": (LOOK, "Looking at merge requests"),
        "mr create": (ACT, "Opening a merge request"),
        "mr merge": (ACT, "Merging a merge request"),
        "ci": (ACT, "Using GitLab CI"),
        "api": (ACT, "Using the GitLab API"),
    },
    "cabana": {
        "context": (LOOK, "Reading the task"),
        "subagent": (ACT, "Starting a sub-agent"),
        "ask": (ACT, "Asking you a question"),
        "reply": (ACT, "Replying to you"),
        "request-push": (ACT, "Asking you to approve the push"),
        "name": (ACT, "Naming the task"),
    },
    "docker": {
        "ps": (LOOK, "Looking at containers"),
        "logs": (LOOK, "Reading container logs"),
        "build": (ACT, "Building a container image"),
        "run": (ACT, "Starting a container"),
        "compose up": (ACT, "Starting containers"),
        "compose down": (ACT, "Stopping containers"),
    },
    "cargo": {
        "test": (ACT, "Running tests"),
        "build": (ACT, "Building the project"),
        "check": (ACT, "Checking types"),
        "clippy": (ACT, "Running lint"),
        "fmt": (ACT, "Formatting code"),
        "run": (ACT, "Starting the app"),
    },
    "go": {
        "test": (ACT, "Running tests"),
        "build": (ACT, "Building the project"),
        "vet": (ACT, "Running lint"),
        "run": (ACT, "Starting the app"),
    },
    "make": {
        "": (ACT, "Building the project"),
        "test": (ACT, "Running tests"),
        "lint": (ACT, "Running lint"),
        "build": (ACT, "Building the project"),
    },
    "uv": {
        "sync": (ACT, "Installing packages"),
        "add": (ACT, "Installing packages"),
        "pip install": (ACT, "Installing packages"),
        "tool install": (ACT, "Installing a tool"),
        "build": (ACT, "Building the project"),
    },
    "pip": {"install": (ACT, "Installing packages"), "list": (LOOK, "Listing packages")},
    "brew": {"install": (ACT, "Installing a tool"), "list": (LOOK, "Listing packages")},
}


def bare(command: str) -> str:
    """Without the text that it passes on, which can hold anything."""
    return HEREDOC.sub(r" \3", command)


@lru_cache(maxsize=512)
def explain(command: str) -> str:
    """Like "Running lint and committing changes". Empty if it only prints or sets something."""
    said = _all(command)
    most = max((rank for rank, _ in said), default=NOISE)
    if most == NOISE:
        return ""
    told = list(dict.fromkeys(text for rank, text in said if rank == most))
    parts = told[:SHOWN]
    parts[1:] = [p[0].lower() + p[1:] for p in parts[1:]]
    if (more := len(told) - SHOWN) > 0:
        return f"{', '.join(parts)} and {more} more"
    return " and ".join(parts)


def _all(command: str) -> list[Said]:
    return [s for words, piped in _split(bare(command)) for s in _part(words, piped)]


def _split(text: str) -> list[tuple[list[str], bool]]:
    """Its simple commands as words, and whether each reads from the one before."""
    while (shorter := INSIDE.sub("$_", text)) != text:
        text = shorter
    found: list[tuple[list[str], bool]] = []
    words: list[str] = []
    word, quote, started, piped = "", "", False, False
    i = 0

    def end_word():
        nonlocal word, started
        if started:
            words.append(word)
        word, started = "", False

    def end(pipe: bool = False):
        nonlocal words, piped
        end_word()
        if words:
            found.append((words, piped))
        words, piped = [], pipe

    while i < len(text):
        c = text[i]
        after = text[i + 1 : i + 2]
        if quote:
            if c == quote:
                quote = ""
            elif c == "\\" and quote == '"' and after:
                word += after
                i += 1
            else:
                word += c
        elif c in "'\"":
            quote, started = c, True
        elif c == "\\" and after:
            if after != "\n":
                word, started = word + after, True
            i += 1
        elif c == "#" and not started:
            while i + 1 < len(text) and text[i + 1] != "\n":
                i += 1
        elif c == "&" and (after == ">" or word.endswith((">", "<"))):
            word, started = word + c, True
        elif c == "|" and after != "|" and not word.endswith(">"):
            end(pipe=True)
        elif c in ";&|\n()":
            if c in "&|" and after == c:
                i += 1
            if c != "\n" or words or started:  # a pipe can go on in the next line
                end()
        elif c.isspace():
            end_word()
        elif c in "<>" and started and not re.fullmatch(r"\d|&|[<>]+", word):
            end_word()
            word, started = c, True
        else:
            word, started = word + c, True
        i += 1
    end()
    return found


def _redirects(words: list[str]) -> tuple[list[str], str]:
    """The words without redirects, and the file that gets the output."""
    kept, out, i = [], "", 0
    while i < len(words):
        if m := REDIRECT.fullmatch(words[i]):
            target = m[2]
            if not target:
                i += 1
                target = words[i] if i < len(words) else ""
            if m[1] != "<" and not target.startswith(("&", "/dev/")):
                out = target
        else:
            kept.append(words[i])
        i += 1
    return kept, out


def _unwrap(words: list[str]) -> list[str]:
    """The command inside `env`, `uv run`, `npx` and the like."""
    while words:
        name = _name(words[0])
        if words[0] in LEADS or SET.match(words[0]):
            words = words[1:]
        elif name in WRAPPERS:
            words = _skip(words[1:], VALUED.get(name, set()))
            if name == "timeout":
                words = words[1:]
        elif name in ("npx", "bunx", "uvx"):
            words = _skip(words[1:], {"-p", "--package", "--from"})
        elif name == "uv" and words[1:2] == ["run"]:
            words = _skip(words[2:], VALUED["uv"])
        elif name in PACKAGES and words[1:2] in (["exec"], ["dlx"]):
            words = _skip(words[2:], set())
        elif name == "cabana" and words[1:2] == ["alone"] and len(words) > 2:
            words = words[2:]
        elif name == "python" and "-m" in words[1:3]:
            words = words[words.index("-m") + 1 :]
        else:
            break
    return words


def _skip(words: list[str], valued: set[str]) -> list[str]:
    """From the first word that is not an option."""
    i = 0
    while i < len(words) and words[i].startswith("-"):
        i += 2 if words[i] in valued else 1
    return words[i:]


def _plain(words: list[str], valued: set[str] = frozenset()) -> list[str]:
    """Without options and their values."""
    out, skip = [], False
    for w in words:
        if skip:
            skip = False
        elif w.startswith("-") and w != "-":
            skip = w in valued
        else:
            out.append(w)
    return out


def _name(word: str) -> str:
    name = PurePath(word).name or word
    return "python" if re.fullmatch(r"python[\d.]*", name) else name


def _short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= WORD else text[: WORD - 1].rstrip() + "…"


def _files(doing: str, files: list[str], none: str) -> str:
    """Like "Reading a.py" or "Reading 3 files"."""
    if not files:
        return none
    if len(files) > 1:
        return f"{doing} {len(files)} files"
    if "$" in files[0]:
        return f"{doing} a file"
    if "*" in files[0]:
        return f"{doing} files"
    return f"{doing} {_short(PurePath(files[0]).name or files[0])}"


def _part(words: list[str], piped: bool) -> list[Said]:
    words, out = _redirects(words)
    words = _unwrap(words)
    if not words:
        return []
    name, args = _name(words[0]), words[1:]
    if name in SHELLS and (c := next((a for a in args if re.fullmatch(r"-\w*c", a)), None)):
        inner = args[args.index(c) + 1 :]
        return _all(inner[0]) if inner else []
    rank, text = _says(name, args)
    if out and rank < ACT:
        return [(ACT, _files("Writing", [out], ""))]
    if name == "tee" and (files := _plain(args)) and not files[0].startswith("/dev/"):
        return [(ACT, _files("Writing", files, ""))]
    if piped and rank == LOOK:  # it only filters
        return []
    return [(rank, text)]


def _says(name: str, args: list[str]) -> Said:
    if name in SILENT:
        return NOISE, ""
    if "--help" in args:
        return LOOK, f"Reading the help of {_short(name)}"
    if args in (["--version"], ["-v"], ["-V"]):
        return LOOK, f"Checking the version of {_short(name)}"
    if name == "git":
        args = _skip(args, VALUED["git"])
        if said := _git(args):
            return said
    if name in SUB and (said := _sub(SUB[name], args)):
        return said
    if name in SIMPLE:
        return SIMPLE[name]
    if name in TESTS:
        if name == "playwright" and args[:1] != ["test"]:
            return ACT, f"Running playwright {_short(args[0])}" if args else "Running playwright"
        files = [a for a in _plain(args, VALUED["tests"]) if "/" in a or "." in a]
        return ACT, _files("Running tests in", files, "Running tests")
    if name == "ruff" and args[:1] == ["format"] or name in FORMAT:
        return ACT, "Checking the format" if "--check" in args else "Formatting code"
    if name in LINT:
        return ACT, "Running lint"
    if name in TYPES:
        return ACT, "Checking types"
    if name in SERVERS:
        return ACT, "Building the project" if "build" in args[:1] else "Starting the app"
    if name in PACKAGES:
        return _package(name, args)
    if name in READ:
        files = _plain(args, VALUED["head"] if name in ("head", "tail") else frozenset())
        return (LOOK, _files("Reading", files, "")) if files else (NOISE, "")
    if name in ("sed", "awk"):
        return _sed(name, args)
    if name in SEARCH:
        return _search(args)
    if name == "find":
        deletes = "-delete" in args or "rm" in args
        return (ACT, "Deleting files") if deletes else (LOOK, "Finding files")
    if name in ("rm", "rmdir", "trash"):
        return ACT, _files("Deleting", _plain(args), "Deleting files")
    if name == "tar":
        packs = args and re.match(r"-?\w*c|--create", args[0])
        return ACT, "Packing files" if packs else "Unpacking files"
    if name in ("curl", "wget"):
        return _web(args)
    if name in LANGUAGES or name in SHELLS:
        return _script(name, args)
    if name == "open":
        return ACT, _files("Opening", _plain(args, {"-a"}), "Opening an app")
    if "$" in name:
        return ACT, "Running a command"
    if PurePath(name).suffix in (".sh", ".py", ".js", ".mjs", ".ts", ".rb"):
        return ACT, f"Running {_short(name)}"
    sub = args[0] if args and re.fullmatch(r"[a-z][a-z-]+", args[0]) else ""
    return ACT, f"Running {_short(f'{name} {sub}'.strip())}"


def _sub(table: dict[str, Said], args: list[str]) -> Said | None:
    plain = _plain(args)
    return table.get(" ".join(plain[:2])) or table.get(" ".join(plain[:1]))


def _git(args: list[str]) -> Said | None:
    """What depends on the options. The rest is in the table."""
    sub, rest = (args[0], args[1:]) if args else ("", [])
    plain, options = _plain(rest), {a for a in rest if a.startswith("-")}
    target = _short(plain[0]) if plain else ""
    if sub == "commit":
        return ACT, "Changing the last commit" if "--amend" in options else "Committing changes"
    if sub == "push":
        if options & {"--delete", "-d"}:
            return ACT, "Deleting a remote branch"
        forced = any(o == "-f" or o.startswith("--force") for o in options)
        return ACT, "Force-pushing to Git" if forced else "Pushing to Git"
    if sub in ("merge", "rebase"):
        doing = "Merging" if sub == "merge" else "Rebasing"
        if "--abort" in options:
            return ACT, f"Cancelling the {sub}"
        if "--continue" in options or not target:
            return ACT, f"Continuing the {sub}" if "--continue" in options else doing
        return ACT, f"{doing} {target}" if sub == "merge" else f"Rebasing on {target}"
    if sub in ("checkout", "switch"):
        if options & {"-b", "-B", "-c", "-C"}:
            return ACT, f"Creating branch {target}"
        if "--" in rest or target in ("", "."):
            return ACT, "Restoring files"
        return ACT, f"Switching to {target}"
    if sub == "restore":
        return ACT, "Unstaging files" if options == {"--staged"} else "Restoring files"
    if sub == "reset":
        return ACT, "Discarding all changes" if "--hard" in options else "Resetting Git"
    if sub == "clean":
        dry = any(re.fullmatch(r"-\w*n\w*|--dry-run", o) for o in options)
        return (LOOK, "Listing untracked files") if dry else (ACT, "Deleting untracked files")
    if sub == "branch":
        if options & {"-d", "-D", "--delete"}:
            return ACT, "Deleting a branch"
        if plain and not options:
            return ACT, f"Creating branch {target}"
        if options & {"-m", "-M"}:
            return ACT, "Renaming a branch"
        return LOOK, "Looking at branches"
    return None


def _package(name: str, args: list[str]) -> Said:
    plain = _plain(args)
    script = plain[0] if plain else "install"
    if script in ("ci", "install", "i", "add"):
        return ACT, f"Installing {_short(plain[1])}" if len(plain) == 2 else "Installing packages"
    if script in ("run", "run-script"):
        if len(plain) < 2:
            return LOOK, "Listing scripts"
        script = plain[1]
    elif script in ("t", "tst"):
        script = "test"
    elif name == "npm" and script not in ("test", "start") or name == "bun" and "." in script:
        return ACT, f"Running {name} {_short(script)}"
    first, _, kind = script.partition(":")
    if first in ("test", "tests"):
        return ACT, f"Running {_short(kind)} tests" if kind else "Running tests"
    if first == "lint":
        return ACT, "Running lint"
    return ACT, SCRIPTS.get(script, f"Running the {_short(script)} script")


def _sed(name: str, args: list[str]) -> Said:
    edits = any(re.match(r"-[a-zA-Z]*i|--in-place", a) for a in args) and name == "sed"
    plain = [a for a in _plain(args, {"-e", "-f", "-F", "-v"}) if a]
    given = any(a in ("-e", "-f") for a in args)
    files = plain if given else plain[1:]
    if edits:
        return ACT, _files("Editing", files, "Editing files")
    return (LOOK, _files("Reading", files, "")) if files else (NOISE, "")


def _search(args: list[str]) -> Said:
    if "--files" in args:
        return LOOK, "Finding files"
    given = [args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-e", "--regexp")]
    what = (given or _plain(args, VALUED["search"]) or [""])[0]
    plain = len(what) <= WORD and re.fullmatch(r"[\w .:/@#-]+", what)
    return LOOK, f"Searching for “{what}”" if plain else "Searching files"


def _web(args: list[str]) -> Said:
    host = next((m[1] for a in args if (m := re.match(r"https?://(?:[^/@]*@)?([^/?#]+)", a))), "")
    where = _short(host) if host and "$" not in host else "a web address"
    method = next((b for a, b in itertools.pairwise(args) if a in ("-X", "--request")), "")
    sends = any(re.match(r"-d|-F|-T|--data|--form|--json|--upload|--post", a) for a in args)
    if sends or method.upper() not in ("", "GET", "HEAD"):
        return ACT, f"Sending a request to {where}"
    return LOOK, f"Loading {where}"


def _script(name: str, args: list[str]) -> Said:
    """A script from a file goes by its name. One in the command has none."""
    language = LANGUAGES.get(name, "shell")
    inline = {"-c", "-e", "-p", "--eval", "--print"}
    for a in _skip_to(args, VALUED.get(name, set())):
        if a in inline or a == "-":
            break
        if not a.startswith("-"):
            shown = "a script" if "$" in a else _short(PurePath(a).name or a)
            return ACT, f"Running {shown}"
    return ACT, f"Running a short {language} script"


def _skip_to(args: list[str], valued: set[str]) -> list[str]:
    out, skip = [], False
    for a in args:
        if not skip:
            out.append(a)
        skip = not skip and a in valued
    return out
