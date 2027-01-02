# Updates and maintenance

- Updates: `cabana` looks for a new release every hour, or on waking if the computer slept through that, and installs it once no agent is working. If you work on `cabana` itself, with a project for it, it updates after each merge instead. By hand: `git pull`, which runs `scripts/setup.sh` by itself.
- Publish a version: `cabana release` moves the `release` branch up to `main` and tags it, like `release-2026-12-30-1743`. To see what a release brought, run `git fetch --tags`, then `git log --oneline <older tag>..<newer tag>`. Never commit to `release` itself.
- To get every merge right away on a computer, run `git switch main && git pull && scripts/setup.sh` in its `cabana` folder. To go back, run `cabana release` first, then `git switch release && git pull && scripts/setup.sh`. Otherwise older code can meet a newer database.
- Check this computer: `cabana doctor`.
- See which version runs: at the top of the settings, or near the end of `cabana doctor`.
- Settings and tasks are in `~/.cabana`. They are never copied between computers.
- Before an upgrade changes the database, `cabana` copies it to `~/.cabana/backups/` and keeps the last 3 copies. The number in the name is the database version. To go back to one, stop `cabana`, switch to the older code, delete `cabana.db-wal` and `cabana.db-shm`, and put the copy in place of `cabana.db`. You lose what happened after the copy.
