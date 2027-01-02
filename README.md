# Cabana

Hand it a todo. Agents research, plan and build it, and it asks you before anything is pushed. macOS only.

## Set up a new computer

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

## Tasks in the cloud

Type `/cloud` on a new task to run it on Cursor's servers. It keeps working while this computer sleeps or is offline, and its cards wait in `cabana` when you are back. Your projects must be on github.com or gitlab.com, with their base branch pushed, and you need a paid Cursor plan.

- Add a Cursor API key once, under Settings > Models > Cloud or `/setup`. [Create it](https://grok.com/dashboard/api-keys) in Cursor's dashboard and set a spend limit there. `cabana` keeps it in the macOS Keychain and never shows it again.
- Link your Git service to Cursor, or its agents cannot reach your code: in Cursor's dashboard, open [Integrations](https://grok.com/dashboard/integrations), log in to GitHub or GitLab and allow your repositories. Your `gh` or `glab` login on this computer does not count for this. After you create a repository on GitLab, choose Manage > Sync Repos there. Cursor asks for a paid GitLab plan, though a repository in a free account with a trial worked.
- Questions and approvals work as usual. `cabana` runs the project's lint and tests on this computer, so a push request appears only after you reconnect.
- The branch is on GitHub or GitLab before you approve. Nothing is merged until you do, except with automerge.
- Answer in `cabana`. What you type on Cursor's page never reaches it.
- Pick its models in the same place. Unpushed commits on your base branch are not included.

## On your phone

Settings > Phone turns on a private address for the page and shows it as a QR code. See your tasks, answer, approve and start new ones from there. They run on this computer.

- It uses [Tailscale](https://tailscale.com/download), which is free for personal use. Install it on this computer and on your phone, and log in to the same account on both.
- It works only while this computer is on and awake. A closed laptop usually sleeps.
- Only your own Tailscale login can open it, also if others share your network. It is never on the public internet.
- Projects, logins and keys can be changed only on the computer itself.

## Merge routine work without asking

By default, nothing is pushed until you approve. Settings > Workflows has three choices for routine pushes, for all projects or for one:

- **Ask me:** you approve every push.
- **When earned:** a workflow asks you until you have approved 10 of its push requests in a row in a project, without sending one back. From then on, its routine pushes merge by themselves there. Sending one back or reverting one starts the count again. Open a workflow in the settings to see how close it is in each project. `automerge_after` in `config.toml` changes the 10.
- **Automerge:** `cabana` approves all routine push requests itself, and they merge once their checks pass.

For one task, type `/automerge` or `/ask` when you create it, whatever the settings say.

You are still asked if:

- a test fails, also without the change,
- something you asked for failed its test, could not be tested or needs your eye (only in workflows that test it, like `verified`),
- you skipped a failed check or a required step,
- the agent names a major risk, shows a picture or mockup, or lists steps to do before merging,
- it takes back what a finished task merged,
- you wrote to the agent and it has not read that yet, or the push fails.

You can change all but the first three and the last in `~/.cabana/automerge.md`: set a line in its header to `merge` instead of `ask`. A project that is not on GitHub or GitLab follows your automerge setting like any other, unless you set `no_remote: ask`. It counts from the next push request. With `before_merge: merge`, work merges before you have done its steps. If the file has a mistake, everything in it asks, and Settings > Workflows says what is wrong.

Under the header you can add rules in your own words:

```md
- On Wednesdays, merge even if there is a mockup.
- If the change mentions "billing", always ask me.
```

The agent reads them at each push request and knows the day, the time and the project. A rule that applies wins over the header, in either direction, and the card says which one it was. If the agent is not sure, it asks you. It can also misread a rule and merge something you wanted to see. Rules only decide between asking and merging: for anything else, write a workflow.

The agent judges what a major risk is, so a mistake can go live without you seeing it.

## Take something back

An agent with several questions sends them on one card. You go through them with the arrows, and it gets all answers at once when you submit. In a terminal, answer them with `cabana answer Q31 1a 2b "3 your own words"`.

Answered wrong? Undo opens the card again until the agent's next one, and after that Change decision picks another option on an older question. Revert on a finished task has the agent take back what it merged, and asks you before it pushes, unless `automerge.md` says otherwise.

## Change a task before it starts

Until a task starts, its page lets you edit its description and pick its workflow. An agent can do it for you, for example if you ask in another chat: `cabana edit T12 --body "..." --workflow simple`. A workflow picked this way counts as your choice, so the lead cannot switch it. `--workflow auto` lets the lead choose again.

It can also wait for another task: type `/after T12` in the bar when you create it, pick that one under "Start after" on its page, or use `cabana new "..." --after T12` or `cabana edit T12 --after T11`. It then starts by itself once the other one is done, which includes its merge and the pipeline after it. If the other one is cancelled, deleted or ends without merging its pull request, a card asks you whether to start it anyway. `--after none` ends the wait.

Or it can start at a set time: type `/at 9am`, `/at tomorrow 14:00` or `/at every weekday 9am` in the bar, use "Start at" on its page, or add `--at 2027-01-05T09:00` to `cabana new` or `cabana edit`. To repeat it, add `--repeat daily`, `weekdays` or `weekly`. Each run is a task of its own, and a copy waits for the next one. To end that, delete the copy or take away its time. `--at none` does that too. `cabana` must be running and the computer awake. If a task is more than 10 minutes late, it does not start: a card asks you whether to start it anyway. Runs missed in a row are one card.

A cheap model scans the text of each saved task in the background and lists on its page what is open, what is decided and what it waits for. The backlog shows "3 questions" or "Ready". Something counts as decided only with a quote from your text, your answers or the project's recorded decisions, such as `CLAUDE.md` or `PLAN.md`. An edit scans it again. The scan does not ask you anything and does not study the code, so a start can still raise questions, also if the task is "Ready". "Answer questions" on its page, or `cabana start T12 --questions`, researches them and asks you now. Then the task goes back to the backlog until you start it. Tasks in the cloud ask only once they start, and repeated tasks are not scanned.

## Your own workflows

A workflow says how the lead works on a task. Each is a Markdown file in `~/.cabana/workflows/`, and its file name is its command: `lock-audit.md` becomes `/lock-audit`. Changes count from the next task you start. A started task keeps the version it began with.

To have an agent write one, type `/workflow` in any Claude Code or Cursor chat and describe it, or ask for an `cabana` workflow in Codex. If the command is missing, run `cabana sync`. To write one yourself:

```md
---
description: Check the lock files
when: The user wants the dependencies checked
model: strong
steps:
  - Look (auditor, ask)
  - Write the report
---
Start an auditor, then ask the user which findings to fix. Report with `cabana done-step TASK`.
```

- `description`: shown in the bar. The only key you need.
- `when`: what the lead goes by when it chooses. Without it, the description. `auto: false` means that only you can choose it.
- `projects`: a list of the projects it is for. Without it, all. The bar grays it out for others. You can also change it under Settings > Workflows, which always shows the list in effect.
- `model`: which model under "Models" the lead runs on: `lead` (the default), `cheap`, `strong`, `review` or `quick`. A workflow on `quick` runs on Cursor, or if Cursor is missing or logged out, on the project's agent. You can also pick Codex for it, which then runs in fast mode. It ends if you pick another model, or Claude Code while you have Cursor.
- `steps`: what the task page shows, before the tests and your approval. In brackets: the sub-agent that does it, `ask` if it lasts until you answer the lead's question about it, `optional` if the lead may skip it, which hides it, and `parts` if several sub-agents do it, one after another or at once. The lead lists them with `cabana parts TASK`, one `ROUND: name` per line.
  - A step is required if its sub-agent does not edit, like `planner` or `reviewer`, and it is not `optional`. `cabana` then refuses the sub-agents of later steps and the push request until that sub-agent has finished, and with `ask` until you have answered too. A review counts only if it started after the build did. If its sub-agent cannot do it, the agent asks you to skip the step, and the push card says if you did. Reverts are exempt, and changes you ask for later do not need these steps again. In the cloud, `cabana` checks this only at the push request.
- `check: COMMAND` and `tries: N`, also in the brackets of a step: `cabana` runs the command, and the lead cannot go past the step until it passes. After 3 failures in a row, or `N`, you are asked. Example: `- Verify (check: npm run e2e, tries: 5)`. `check` comes last in the brackets, with only `tries` after it, so the command can have commas and brackets itself. It runs in the project's folder on committed work, and has 20 minutes. Every push request runs it again if the commit is a new one.
- `skill: NAME`, also in the brackets of a step and before any `check`: whoever does the step follows this installed skill. Example: `- Polish (builder, skill: impeccable)`. A workflow is refused if the task's agent does not have the skill. Each skill is a folder with a `SKILL.md`, directly in one of these, in your home folder or committed on the project's base branch:
  - Claude Code: `.claude/skills`
  - Cursor: `.agents/skills`, `.cursor/skills`, `.claude/skills` or `.codex/skills`
  - Codex: `.agents/skills`

  If you and the project both have it, the project's is used. In the cloud, only the project's count. Skills from plugins never count. `cabana`'s own rules win over a skill: questions come as cards, pushes wait for your approval, and the agent asks before it changes anything else outside the repository, unless the task says to.
- `skills: false`: the lead loads no `cabana` skill first. Only for a file that explains everything itself, like `quick.md`.
- `TASK` in the text becomes the task's ID.

Sub-agent roles are files in `~/.cabana/agents/`, with the keys `description`, `model`, `step` (what its work is called), `edits: true` if it changes the repository, and `proves: true` if it tests the result, like `verifier.md`. Only one that edits runs at a time in the task's folder. More can run beside it with `cabana subagent --worktree`, each in its own copy of the repository.

`/verified` is for a change with several requirements, or one where you would not notice a mistake. A second, cheap agent turns your task, answers and messages into a checklist and tests each item. The lead fixes what failed, that is checked once more, and the push card shows every item with its evidence. It adds screenshots only if the project's README, `CLAUDE.md` or `AGENTS.md` says how to start its app. Your own workflow does the same if it has a step for a role with `proves: true`: `cabana` then refuses a push request until that role has tested the work, and what it found wrong once more. Later changes, such as ones you ask for on the card, are not tested again: the card then says that the work changed since, and it never automerges. Not in the cloud yet.

`cabana workflows` lists them and says what is wrong with a file. An update never replaces a file you changed: it tells you there is a newer version. Delete your copy and run `cabana sync` to get the original back.

To add instructions to a workflow or role and still get its updates, leave its file alone. Write them in a file of the same name under `~/.cabana/additions/`, such as `additions/workflows/simple.md` or `additions/agents/reviewer.md`, with only text and no header. `cabana` puts them under the original text for tasks started from then on, and they win where the two differ. Steps and other header keys cannot be added this way.

Under Settings > Workflows, click a workflow to see its steps, with the tests and the approval that follow in its projects. You can open several to compare them. An arrow on the side leads back to a step that can repeat: a test of the result, a step with a `check`, or one in `parts`. The workflow's name on a task's page or on a card in the queue opens its steps here too. There you also pick the projects of each workflow. For your own, and for one of `cabana`'s that you changed, this edits `projects` in the file. For one you did not change, the list is saved in `~/.cabana/workflow-projects.json`, so the file keeps getting updates. Once you change that file, the saved list moves into it, unless you added `projects` there yourself: then yours counts.

## When an agent stops early

For example, its plan has no usage left. Its card has "Continue on…". It starts a new chat on another agent, on the same branch. Uncommitted work is committed first, marked as WIP, and the branches of sub-agents are kept and listed for the new agent. In a terminal: `cabana continue T12 codex`. `cabana` never switches by itself.

## Tests before a push

A push request shows up as soon as the lint passes, and `cabana` runs the project's `test` commands while you look at it. You can approve before they end: it is pushed or merged only once they pass. If they fail, the card goes away and the agent fixes it. To take an early approval back, write to the agent on the task's page.

If a pull request conflicts with the base branch, the agent resolves it by itself and requests a new push. If you had approved it, and the changed lines and the picture are still the same, it merges once the tests pass, also without automerge. Otherwise you get a new card that names the push you approved. You still get one if it has new major risks or steps to do before merging, if a check was skipped or not confirmed, or if you wrote to the agent in the meantime. You get a card about the conflict only if it stops without resolving it.

Only one push request is tested at a time on this computer, because two test runs slow each other down. Run your own big test runs in the same queue with `cabana alone`, like `cabana alone npm test`.

By default one failed test fails the whole run. With these two settings, `cabana` first runs only the failed tests again:

```toml
[projects.web]
test = ["uv run pytest"]
retest = "uv run pytest {failed}"
failed = '^(?:FAILED|ERROR) (.+?)(?: - .*)?$'
```

- `retest`: how to run only some tests. `{failed}` becomes their names.
- `failed`: a regular expression that finds the names in the output, one per line, in its first group. It must match everything that can fail, or a failure it misses goes unnoticed when the others pass.

If they pass the second time, the run counts as passed and the card names them. If they fail again, `cabana` tries them on the code from before the change. If they fail there too, the card says so and the push can go on. Anything else goes back to the agent, also if more than 10 tests failed.

## Changes across several repositories

One task can change several of your projects. The agent opens the others itself, each with its own folder and branch, and asks you to approve each push. The card names the repository. The pushes run one after another: once one is merged and its pipeline has passed, or if a check failed, the agent goes on by itself until the whole change is done. This does not work for tasks in the cloud.

The agent tests the changes together on this computer first. The first time, it finds out how one project finds the other and saves that in `~/.cabana/config.toml`. Your next card says so. You can also write or change it yourself:

```toml
[projects.web]
finds = {api = "API_DIR"}
```

With the name of an environment variable, `cabana` sets it to the task's folder of that project, also when it runs the tests before a push. Any other text, such as `"the path in settings.json"`, is a hint for the agent.

## Later

- Updates: `cabana` looks for a new release every hour, or on waking if the computer slept through that, and installs it once no agent is working. If you work on `cabana` itself, with a project for it, it updates after each merge instead. By hand: `git pull`, which runs `scripts/setup.sh` by itself.
- Publish a version: `cabana release` moves the `release` branch up to `main` and tags it, like `release-2026-12-30-1743`. To see what a release brought, run `git fetch --tags`, then `git log --oneline <older tag>..<newer tag>`. Never commit to `release` itself.
- To get every merge right away on a computer, run `git switch main && git pull && scripts/setup.sh` in its `cabana` folder. To go back, run `cabana release` first, then `git switch release && git pull && scripts/setup.sh`. Otherwise older code can meet a newer database.
- Check this computer: `cabana doctor`.
- See which version runs: at the top of the settings, or near the end of `cabana doctor`.
- Settings and tasks are in `~/.cabana`. They are never copied between computers.
- Before an upgrade changes the database, `cabana` copies it to `~/.cabana/backups/` and keeps the last 3 copies. The number in the name is the database version. To go back to one, stop `cabana`, switch to the older code, delete `cabana.db-wal` and `cabana.db-shm`, and put the copy in place of `cabana.db`. You lose what happened after the copy.

## License

[MIT](LICENSE). Use it at your own risk.
