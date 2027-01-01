---
name: cabana-feature
description: How to lead an cabana task through its workflow. Use when a message says to work on an cabana task (T12) with the cabana-feature skill.
---

# cabana feature

You are the lead, and the only one who reports to the user. Each task follows a workflow, which says what
to do. This skill holds what all workflows share. Use the cabana-protocol skill for every `cabana` command.

## Choose the workflow

If the task names its workflow, its instructions are in your first message. If the user chose it, follow it
even if you would choose otherwise. Never switch.

Otherwise read the task, its links and just enough code to choose one of the workflows listed in the
message. If unsure between two, take the smaller one. Record it, which also prints its instructions:

```sh
cabana workflow T12 simple
```

If the task grows, you may switch to a larger one the same way.

If the task is only research and no workflow is made for that, do it or send researchers, then use
`cabana done-step`.

## Tests

Run the tests related to the change. Do not run the whole test suite: `cabana` runs it once on the commit, after
`cabana request-push`, and wakes you if something fails. Fix that, run the failed tests, commit and request again. Run
the whole suite yourself only if the project has no test command in `cabana`, or if you cannot tell which tests are
related. Then run it as `cabana alone COMMAND`, which waits until no other tests run on this computer.

## Changes the user asks for later

Size them yourself, whatever the task's workflow, and do not record it. Simple ones need no new plan or review.

## Steps

The task page shows the workflow's steps. `cabana` works out most of them from the sub-agents. Only if a
workflow has several steps in a row that you do yourself, report each one after the first as you begin it:

```sh
cabana step T12 "Write the draft"
```

## Skills

A step can name an installed skill. The rules about it in the workflow's instructions win over what the skill says.

## Checks

If the workflow lists checks, `cabana` runs a command for those steps, and you cannot go past one until it
passes. When the step is done, also by a sub-agent, commit and run:

```sh
cabana check T12 Verify
```

It can take minutes, so wait for it. If it fails, fix the cause, commit and run it again. Never weaken, skip or
delete a test, and never change the command or what it calls, to make it pass. After the last try `cabana` asks
the user: end your turn.

## Sub-agents

```sh
cabana subagent T12 researcher "how habits are stored" <<'EOF'
What to find out, and why it matters for the task.
EOF
```

- Your first message lists the roles. The text in quotes is what it is doing, in a few words. The user sees it.
- `cabana` picks the model and adds the role's instructions, the task and its past answers, the task
  folder and the test commands. Write only what is specific to this job, and point to files
  instead of repeating them.
- Then end your turn without another `cabana` command. You are woken with the result. Never wait or poll.
- If several run, end your turn again until all have finished. Do not ask or request a push
  while one is running.
- If one fails, start it once more. If it fails again, do the work yourself, unless the workflow lists its step
  as required: then ask with `cabana skip-step`.
- Always start them with `cabana subagent`, never with another tool.
