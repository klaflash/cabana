#!/bin/bash
# Take a new Mac from a fresh clone to cabana's page, which sets up the rest. Safe to run again: it
# skips what is done. It asks nothing, so an agent can run it too.
set -euo pipefail
cd "$(dirname "$0")/.."

step() { printf '\n== %s\n' "$1"; }
stop() { printf 'init: %s\n' "$1" >&2; exit 1; }
has() { command -v "$1" >/dev/null; }

[ $# -eq 0 ] || stop "it takes no options. The page asks for the rest."
[ "$(uname)" = Darwin ] || stop "cabana's login services are only written for macOS."
[ -d .git ] || stop "run this in the main checkout, not in a worktree."
case "$PWD/" in # a login service may not read these
  "$HOME"/Desktop/* | "$HOME"/Documents/* | "$HOME"/Downloads/*)
    stop "macOS keeps cabana from running in this folder. Move it to your home folder, then run this again." ;;
esac
has brew || stop "install Homebrew from https://brew.sh and do its \"Next steps\". Then open a new terminal and run this again."

step "Tools"
install() { # command, then what Homebrew calls it
  local tool=$1
  shift
  if has "$tool"; then echo "ok    $tool"; else brew install "$@"; fi
}
install uv uv
install terminal-notifier terminal-notifier
install ao --cask agent-orchestrator

# setup.sh stops if this folder is not on PATH, which only a new terminal would pick up.
tools=$(uv tool dir --bin)
case ":$PATH:" in
  *":$tools:"*) ;;
  *)
    uv tool update-shell
    export PATH="$tools:$PATH"
    echo "Open a new terminal before you use the cabana command."
    ;;
esac

done=yes
scripts/setup.sh || done=

port=$(sed -n 's/^port *= *\([0-9]*\).*/\1/p' "${CABANA_HOME:-$HOME/.cabana}/config.toml" 2>/dev/null || true)
page="http://127.0.0.1:${port:-4317}"
# Homebrew installs the newest versions, so the check can fail on one that is only untested.
curl -fs -o /dev/null "$page" || stop "setup did not finish. Fix what it names above, then run this again."
step "Finish on the page"
[ -n "$done" ] || echo "cabana runs, but the check found the problems above."
echo "$page/#setup"
open "$page/#setup"
