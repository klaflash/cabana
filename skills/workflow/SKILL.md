---
name: workflow
description: Create or change one of the user's own cabana workflows, the files that say how an agent works on a task. Use only when the user asks to make or change a workflow for cabana, or types /workflow. Never on your own initiative, and not to choose the workflow of a task.
---

# Create or change a workflow

Write one workflow file, or one addition to a shipped one, for the user. Do not start a task, and do not change any repository.

## 1. Look at what exists

Run `cabana workflows`. It lists the workflows, the folders their files are in, and what is wrong with them. Read the one
closest to what the user wants, as an example.

- To change one of the user's own, edit its file.
- `quick`, `simple`, `verified`, `complex` and `epic` come with cabana, and so do the roles `builder`, `planner`,
  `researcher`, `reviewer` and `verifier`. Never edit those files: a changed file gets no more updates.
  - If more instructions are enough, write an addition (see below). The name stays the same and updates still arrive.
  - To change its steps or another header key, or to remove or rewrite much of its text, copy it under a new name and
    change the copy. Tell the user that the copy gets no updates.
- Never overwrite another workflow. If the name exists, pick another one.

### Write an addition

Save it beside the `workflows` folder, as `additions/workflows/NAME.md` or `additions/agents/NAME.md`, with the name of the
shipped file. If the file exists, keep what is in it and add to it. It has no header, only instructions:

```md
- Compare each new button with the existing ones before you request a push.
```

cabana puts it under the shipped text, and it wins where the two differ. It counts in every project, so name the project
in the text if it is for one only. An addition to a role counts in each workflow that uses the role. Then go to step 4.

## 2. Ask what is missing

Take all you can from what the user said. Ask the rest in one go, and only what changes the file:

- **Who may choose it.** Always ask this for a new workflow, unless the user already said it:
  - Only the user picks it (recommended): `auto: false`.
  - The lead, the agent that runs a task, may also choose it by itself. Say the risk: it can then run on a real task
    before anyone has tested it. The user can also allow it later, after a first try.
- **Which projects it is for**, if it names a command or skill that only some projects have. The names are the
  `[projects.NAME]` headings in `config.toml`, beside the `workflows` folder.
- What happens in a step, if you cannot tell from their words.

Do not ask for a name, a model or wording. Choose those yourself.

## 3. Write the file

Save it as `NAME.md` in the `workflows` folder that `cabana workflows` printed. The name becomes its command, `/NAME`: lowercase
letters, digits and single hyphens.

```md
---
description: Mockup first, then build, polish and test
when: The task changes how a page looks
auto: false
projects:
  - my-app
steps:
  - Mockup (ask)
  - Build (builder)
  - Polish (skill: impeccable)
  - Verify (check: npm run e2e, tries: 5)
---
1. Draw a mockup and ask the user once with `cabana ask`. Attach it as the visual.
2. Start a builder with the chosen mockup. Do not edit files while it runs.
3. Polish the result with the skill, then commit.
4. Run `cabana check TASK Verify`. Fix what fails.
5. Run `cabana request-push`. Anything you could not do or check goes in `risks`.
```

The header has one `key: value` per line. Lists have one `- item` per line.

- `description`: the only required key. A few words, shown in the bar.
- `when`: what the lead goes by when it chooses. Make it different from the other workflows. Not needed with `auto: false`.
- `auto: false`: only the user can choose it. Without it, the lead can too.
- `projects`: leave it out for all projects.
- `model`: `lead` (the default), `cheap`, `strong`, `review` or `quick`. Settings say which model each one is. Never
  write a model's name.
- `steps`: what the task page shows. Two steps cannot have the same name or role. In the brackets, separated by commas:
  - A role: that sub-agent does the step. Without one, the lead does it.
  - `ask`: the step lasts until the user has answered the lead's question about it.
  - `optional`: the lead may skip it. Not together with `check`.
  - `parts`: several sub-agents of the role do it.
  - `skill: NAME`: whoever does the step follows that installed skill. Check that it exists for the user's agent, in
    `~/.claude/skills` for Claude Code, `~/.agents/skills` for Codex, either one for Cursor, or the same folder in the
    project. Skills from plugins do not count.
  - `check: COMMAND`: cabana runs it in the project, and the lead cannot go on until it passes. Put it last, with only
    `tries: N` after it, and no quotes around it. Use a command that exists in the project.

The text under the header tells the lead what to do. It is required. `TASK` becomes the task's ID.

- Cover each step in order, and what the lead does itself.
- Leave out what every workflow already has: how to ask, test, push and start sub-agents.
- The user's approval of the push always follows, so do not add a step for it.
- End with `cabana request-push`, or with `cabana done-step TASK` if nothing changes in a repository.

Add a role only if none of the existing ones fits. It is a file in the `agents` folder:

```md
---
description: Checks the lock files for known problems
model: cheap
step: Audit
---
You are the auditor. Read the lock files and list each package with a known problem. Change no files.
```

Its `model` is one of those above except `quick`. Add `edits: true` if it changes the repository, or `proves: true` if it tests
the result, never both.

## 4. Check it and report

Run `cabana workflows` again. If it names a problem with your file, fix it and run it again.

For an addition, reply with what you added, to which workflow or role, and the path of the file. Say that it counts for
tasks started from now on.

Otherwise, reply with the command, the steps in order, who can choose it, the projects, and the path of the file. Say that
it counts for tasks started from now on, and suggest trying it on a small task first.
