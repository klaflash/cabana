import pytest

from cabana.web.commands import explain

CASES = {
    # one command
    "git log -5 --oneline": "Looking at Git history",
    "git -C /a/b --no-pager diff HEAD": "Looking at changes",
    "git push --force-with-lease origin x": "Force-pushing to Git",
    "git reset --hard origin/main": "Discarding all changes",
    "git checkout -b fix": "Creating branch fix",
    "git checkout -- a.py": "Restoring files",
    "git merge origin/main": "Merging origin/main",
    "git branch -D old": "Deleting a branch",
    "git clean -fd": "Deleting untracked files",
    "git clean -nd": "Listing untracked files",
    "npm ci": "Installing packages",
    "npm run test:browser -- e2e/a.spec.ts": "Running browser tests",
    "npm run icons": "Running the icons script",
    "sed -n 1,20p src/a.py": "Reading a.py",
    "sed -i '' 's/a/b/' src/a.py": "Editing a.py",
    "cat a b c": "Reading 3 files",
    "head -n 5 *.txt": "Reading files",
    "rg -n 'def run' src": "Searching for “def run”",
    "rg 'a|b(c)' src": "Searching files",
    "find . -name '*.pyc' -delete": "Deleting files",
    "find . -name x | xargs -n 1 rm -f": "Deleting files",
    "curl -s http://localhost:8400/x": "Loading localhost:8400",
    "curl -X DELETE https://u:secret@api.test/x": "Sending a request to api.test",
    "node --import tsx a/b.mjs": "Running b.mjs",
    "python3 -c 'import os; os.remove(1)'": "Running a short Python script",
    "echo hi > out.txt": "Writing out.txt",
    "ls 2>/dev/null >&2": "Listing files",
    "mytool sync --all": "Running mytool sync",
    "mytool --help": "Reading the help of mytool",
    # inside another
    "cabana alone uv run --with x python -m pytest -k 'a and b' tests/t.py": "Running tests in t.py",
    "A=1 B='x y' timeout 60 npx tsc -b": "Checking types",
    "bash -lc 'cd /a && npm run lint'": "Running lint",
    "for f in a b; do ruff check $f; done": "Running lint",
    # several
    "cd /a && git add . && git commit -m 'x; rm -rf y' && git status": "Committing changes",
    "npm run lint && npm run build": "Running lint and building the project",
    "git fetch; git merge x; rm a; kill 1": "Fetching from Git, merging x and 2 more",
    "git log | grep x | head": "Looking at Git history",
    # text that is passed on, and comments
    "python3 - <<'E'\ngit push\nE\nls": "Running a short Python script",
    "cat > a.py <<E\nrm -rf /\nE": "Writing a.py",
    "git commit -m \"$(cat <<'EOF'\nDon't; rm x\n\nEOF\n)\" && git push": "Committing changes and pushing to Git",
    "# rm it\nls": "Listing files",
    # nothing to say
    "cd /a": "",
    "": "",
}


@pytest.mark.parametrize(("command", "says"), CASES.items())
def test_explain(command, says):
    assert explain(command) == says


@pytest.mark.parametrize(
    "command",
    ["'", '"$(', "<<", "cat <<E", "a \\", "|&;()", "git", "sed", "xargs", "sh -c", "$(", "curl -X"],
)
def test_broken_commands_do_not_fail(command):
    explain(command)
