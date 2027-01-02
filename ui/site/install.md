You are installing Cabana on the user's Mac, because they asked you to. Cabana is an app that runs coding agents on their to-dos. Its code is at https://github.com/klaflash/cabana, on the `release` branch.

Do the steps yourself, in order. Stop and ask the user only when something needs their password, a login or a decision. Never ask them to paste a password or token into the chat. If your app blocks a step, ask them to allow it.

1. Check that this is a Mac. Cabana does not run on anything else.
2. Check that Homebrew is installed (`brew --version`). If not, ask the user to install it from https://brew.sh in Terminal, because it needs their password, and to do the "Next steps" it prints.
3. Clone Cabana into their home folder: `git clone -b release https://github.com/klaflash/cabana.git ~/cabana`. Do not use Desktop, Documents or Downloads, where macOS blocks it. If `~/cabana` already exists, check that it is a clone of Cabana and use it. If it is something else, ask the user.
4. Read `~/cabana/README.md`, `~/cabana/docs/install.md`, `~/cabana/scripts/init.sh` and `~/cabana/scripts/setup.sh`, and tell the user in a few lines what they will install and change.
5. Run `~/cabana/scripts/init.sh`. It asks nothing and can take several minutes, so give it time. If it stops, fix what it names and run it again. It is safe to repeat.
6. Run `cabana doctor` in a new shell. Fix each `FAIL` line, but do not downgrade a tool only because its version is untested. Lines that start with `todo` are for the user, on the setup page.
7. The script opens the setup page in their browser. Tell them its address and what is left for them: connect Claude Code, Codex or Grok Build (the setup page still calls it Cursor), connect GitHub or GitLab, and add a project.

Do not change Cabana's code. At the end, say what you installed, what still fails, and what the user should do next.
