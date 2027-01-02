# Requirements

Numbers are permanent. Never renumber or reuse them.

## Must have

- **RQ13** A light, quick orchestrator picks the model for each task and decides when sub-agents are needed.
- **RQ14** Sub-agents can run on different models.
- **RQ15** Fast and light on tokens: few stages, one AI review per task at most, plus one recheck of what failed, one test run at a time, a card before the long tests, commands run again only up to a limit, no long waits after a network error.
- **RQ16** Runs on Cursor, including the orchestrator, with no other paid provider and no local model. Swapping in Claude or Codex is a bonus.

## Workflow

- **RQ3** Repeatable, customizable workflows that act like skills or can call them.
- **RQ4** You hand it a todo, and it researches, plans, builds, commits and pushes once you approve. If you turn on automerge, routine work is pushed and merged without asking.
- **RQ5** For UI work, it shows what the result will look like before building.
- **RQ6** Several features at once on the same project, in separate worktrees, with their questions kept apart.
- **RQ19** Scheduled workflows, eventually full environment upgrades with rollback.

## How it deals with you

- **RQ7** Treats you like an executive: a short briefing, a visual if it helps, then a decision.
- **RQ8** Answers simple questions itself and only raises critical ones.
- **RQ9** You can ask follow-up questions before deciding, in the same place you answer.
- **RQ10** Clear system notifications.
- **RQ11** A queue of what needs your attention.
- **RQ12** Accurate session status: working, waiting for an answer, or done.

## Tasks and UI

- **RQ17** Links saved per task, easy to find again.
- **RQ18** Close a chat or agent while its task stays open as blocked or waiting.
- **RQ20** Your own UI, with parts that outlive any AI framework.
- **RQ21** Your tasks, answers and approvals on your phone, free, while your computer is on.

## Nice to have

- **RQ1** Shareable with your team.
- **RQ2** Not built entirely from scratch.

## Does not matter

A native mobile app, other model providers, and a fixed number of stages.
