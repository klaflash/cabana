Install Cabana on this Mac. Cabana is an app that runs coding agents on my to-dos. Its code is at https://github.com/klaflash/cabana, on the `release` branch.

Do the steps yourself, in order. Stop and ask me only when something needs my password, a login or a decision. Never ask me to paste a password or token into this chat.

1. Check that this is a Mac. Cabana does not run on anything else.
2. Check that Homebrew is installed (`brew --version`). If not, ask me to install it from https://brew.sh in Terminal, because it needs my password, and to do the "Next steps" it prints.
3. Clone Cabana into my home folder: `git clone -b release https://github.com/klaflash/cabana.git ~/cabana`. Do not use Desktop, Documents or Downloads, where macOS blocks it. If `~/cabana` already exists, check that it is a clone of Cabana and use it. If it is something else, ask me.
4. Read `~/cabana/README.md`, `~/cabana/scripts/init.sh` and `~/cabana/scripts/setup.sh`, and tell me in a few lines what they will install and change.
5. Run `~/cabana/scripts/init.sh`. It asks nothing and can take several minutes, so give it time. If it stops, fix what it names and run it again. It is safe to repeat.
6. Run `cabana doctor` in a new shell. Fix each `FAIL` line, but do not downgrade a tool only because its version is untested. Lines that start with `todo` are for me, on the setup page.
7. The script opens the setup page in my browser. Tell me its address and what is left for me: connect Cursor, Claude Code or Codex, connect GitHub or GitLab, and add a project.

Do not change Cabana's code. At the end, say what you installed, what still fails, and what I should do next.
