# Install

You need a Mac with [Homebrew](https://brew.sh) and a subscription to Cursor, Claude Code or Codex. The easy way is [cabana.work](https://cabana.work): it gives you a prompt that lets your agent do the rest. By hand, run this in Terminal:

```sh
cd ~
git clone -b release https://github.com/klaflash/cabana.git
cabana/scripts/init.sh
```

It installs what is missing and opens the setup page. There you connect an agent, choose a repository, which `cabana` clones, and type a first task. `init.sh` is safe to run again. If it stops, it says what to fix.

Do not clone into Desktop, Documents or Downloads: macOS keeps login services out of them.

Left to you:

- To get `cabana` as an app in the Dock, open its page in Safari and pick File > Add to Dock.
- Once `cabana` is running, press ⌘K, type `/guide` and press Enter to see how it works. `/setup` opens the setup page again.
- Homebrew installs the newest versions. If the check notes that another version of `cursor-agent` was last tested, yours is untested but may work.
