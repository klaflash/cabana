# Workflows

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
