#!/bin/bash
# Set up cabana on this Mac, or update it after a `git pull`. Safe to run again.
# It installs no other tools and asks nothing. It names what is missing and stops.
# On a new computer, run scripts/init.sh instead, which installs them and then runs this.
set -euo pipefail
cd "$(dirname "$0")/.."

step() { printf '\n== %s\n' "$1"; }
stop() { printf 'setup: %s\n' "$1" >&2; exit 1; }

[ "$(uname)" = Darwin ] || stop "the login services are only written for macOS."

step "Tools"
missing=0
need() { # name, how to get it
  if command -v "$1" >/dev/null; then echo "ok    $1"; else echo "FAIL  $1: $2"; missing=1; fi
}
pinned() { sed -n "s/^$1 = \"\([^\"]*\)\".*/\1/p" versions.toml; }
need git "xcode-select --install"
need uv "brew install uv"
need terminal-notifier "brew install terminal-notifier"
need ao "brew install --cask agent-orchestrator (tested: $(pinned ao))"
[ "$missing" = 0 ] || stop "run scripts/init.sh, which installs what is missing."

step "cabana"
uv sync --locked --quiet
uv tool install --quiet --reinstall-package cabana --editable .
tools=$(uv tool dir --bin)
case ":$PATH:" in
  *":$tools:"*) ;;
  *) stop "$tools is not on PATH. Run \`uv tool update-shell\`, open a new terminal and run this again." ;;
esac
cabana ls >/dev/null # creates the config on first use
echo "Config: ${CABANA_HOME:-$HOME/.cabana}/config.toml"

step "Orchestrator service"
if ao service status --json | grep -q '"installed": *true'; then
  echo "Already installed."
else
  # The service copies these when it is installed.
  AO_TELEMETRY_REMOTE=off DO_NOT_TRACK=1 AO_VERSION_REFRESH=off ao service install
fi

step "Skills and project settings"
cabana sync

step "cabana service"
cabana service install

step "Update after each pull"
hook=$(git rev-parse --git-path hooks/post-merge)
if [ -e "$hook" ] && ! grep -q "Added by cabana" "$hook"; then
  echo "$hook exists and is not ours. After each pull, run scripts/setup.sh yourself."
else
  mkdir -p "$(dirname "$hook")"
  # Agents' worktrees share this hook, and there .git is a file.
  cat >"$hook" <<'HOOK'
#!/bin/sh
# Added by cabana's scripts/setup.sh.
[ -d .git ] || exit 0
case "$(git branch --show-current)" in main | release) ;; *) exit 0 ;; esac
exec scripts/setup.sh
HOOK
  chmod +x "$hook"
  echo "Added $hook"
fi

step "Check"
if ! cabana doctor; then
  stop "fix the FAIL lines above, then run this again."
fi
cat <<'END'

Ready. The page shows what is left to set up.
END
