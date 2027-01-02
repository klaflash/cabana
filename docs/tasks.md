# Working with tasks

## Change a task before it starts

Until a task starts, its page lets you edit its description and pick its workflow. An agent can do it for you, for example if you ask in another chat: `cabana edit T12 --body "..." --workflow simple`. A workflow picked this way counts as your choice, so the lead cannot switch it. `--workflow auto` lets the lead choose again.

It can also wait for another task: type `/after T12` in the bar when you create it, pick that one under "Start after" on its page, or use `cabana new "..." --after T12` or `cabana edit T12 --after T11`. It then starts by itself once the other one is done, which includes its merge and the pipeline after it. If the other one is cancelled, deleted or ends without merging its pull request, a card asks you whether to start it anyway. `--after none` ends the wait.

Or it can start at a set time: type `/at 9am`, `/at tomorrow 14:00` or `/at every weekday 9am` in the bar, use "Start at" on its page, or add `--at 2027-01-05T09:00` to `cabana new` or `cabana edit`. To repeat it, add `--repeat daily`, `weekdays` or `weekly`. Each run is a task of its own, and a copy waits for the next one. To end that, delete the copy or take away its time. `--at none` does that too. `cabana` must be running and the computer awake. If a task is more than 10 minutes late, it does not start: a card asks you whether to start it anyway. Runs missed in a row are one card.

A cheap model scans the text of each saved task in the background and lists on its page what is open, what is decided and what it waits for. The backlog shows "3 questions" or "Ready". Something counts as decided only with a quote from your text, your answers or the project's recorded decisions, such as `CLAUDE.md` or `PLAN.md`. An edit scans it again. The scan does not ask you anything and does not study the code, so a start can still raise questions, also if the task is "Ready". "Answer questions" on its page, or `cabana start T12 --questions`, researches them and asks you now. Then the task goes back to the backlog until you start it. Tasks in the cloud ask only once they start, and repeated tasks are not scanned.

## Take something back

An agent with several questions sends them on one card. You go through them with the arrows, and it gets all answers at once when you submit. In a terminal, answer them with `cabana answer Q31 1a 2b "3 your own words"`.

Answered wrong? Undo opens the card again until the agent's next one, and after that Change decision picks another option on an older question. Revert on a finished task has the agent take back what it merged, and asks you before it pushes, unless `automerge.md` says otherwise.

## When an agent stops early

For example, its plan has no usage left. Its card has "Continue on…". It starts a new chat on another agent, on the same branch. Uncommitted work is committed first, marked as WIP, and the branches of sub-agents are kept and listed for the new agent. In a terminal: `cabana continue T12 codex`. `cabana` never switches by itself.

## Changes across several repositories

One task can change several of your projects. The agent opens the others itself, each with its own folder and branch, and asks you to approve each push. The card names the repository. The pushes run one after another: once one is merged and its pipeline has passed, or if a check failed, the agent goes on by itself until the whole change is done. This does not work for tasks in the cloud.

The agent tests the changes together on this computer first. The first time, it finds out how one project finds the other and saves that in `~/.cabana/config.toml`. Your next card says so. You can also write or change it yourself:

```toml
[projects.web]
finds = {api = "API_DIR"}
```

With the name of an environment variable, `cabana` sets it to the task's folder of that project, also when it runs the tests before a push. Any other text, such as `"the path in settings.json"`, is a hint for the agent.
