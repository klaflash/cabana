---
description: For work too big for one agent session. Settle the design, then build its parts in parallel
when: Too much for one agent session, such as a migration, a change across many modules or about 15 files or more. Its work splits into parts.
steps:
  - Plan (planner, ask)
  - Build (builder, parts)
  - Review (reviewer)
  - Fix review findings
---
One builder would fill its context and get worse. Here each part gets a fresh builder, and several work at once. The user
must not wait for a long build and then find it half wrong, so settle the whole design with them first.

## 1. Plan

1. Start researchers for what you do not know yet. Several can run at once on separate questions, each saving to
   its own file.
2. If a choice that is the user's would change the whole plan, ask it now with `cabana ask`.
3. Start a planner. Ask it to split the work into parts. For UI work, also ask for a mockup.
4. Read `plan.md` and every part. Look for gaps, choices left open and parts that do not fit together. Fix them
   in the files yourself.
5. Ask the user with `cabana ask` to approve the full design: what they get and the number of parts and
   rounds in the brief, its risks in `risks`, and each choice the plan makes for them in `decided`. Give real alternatives as options. If there is
   only one sensible way, offer "Build it" and "Do not build it". For UI work, attach the mockup as the visual. It
   does not replace the visuals of other questions on the card: if their options look different on screen, give
   every option its own. Put the path of `plan.md` in the summary.

Put their answer in the plan. If it opens a new question, ask that too. Start no builder while anything about the
design is open.

If the plan turns out to need only one part, build it with one builder, without `--worktree`. The rest stays the same.

## 2. Build

First record every part in the order of the plan, each with its round, so the user sees on the task page what is
still to come. Do it again, with all parts, if the split changes:

```sh
cabana parts TASK <<'PARTS'
1: the storage
2: the settings page
2: the import
PARTS
```

The parts of a round are built at the same time, each by a new builder in its own worktree. For each round:

1. Commit what you have. A worktree starts at your last commit.
2. Start one builder per part, at most 4 at once. Name it `part N: ...`, with N its line in that list. Give it the paths of `plan.md` and its part file, and what
   earlier builders reported that it must know:

   ```sh
   cabana subagent TASK builder "part 2: the settings page" --worktree <<'JOB'
   Build part 2.
   JOB
   ```

   Do not edit files while they run. If more parts are left in the round, start those once these have finished.
3. When all have finished, bring their commits to your branch, one part at a time in the order of the plan, with
   `git cherry-pick`. Resolve small conflicts so that both parts keep what the plan says. Then make any
   generated files the plan leaves to you, and run the tests related to the round. Do not read the whole diff: the review does.
4. Once a part's commits are on your branch, remove its worktree with `git worktree remove` and its branch with
   `git branch -D`. Never force the first: if it refuses, look at what was not committed.
5. Settle what the builders recommend or left open:
   - If it changes neither what the user gets nor a later part, decide it yourself. Record it with
     `cabana decided`, so the user sees it at the end.
   - Otherwise ask the user with `cabana ask` before the next round starts.
6. Update `plan.md` and the later part files with what changed. Mark the parts as done in `plan.md`, so a new lead can
   continue from there.

If a builder stops before its part is finished, bring over what it committed and start a new one for the rest.

## 3. Review

Start one reviewer after the last part. Give it the path of `plan.md`, and ask it to go through the change part by part
and then check that the parts work together. Fix the real problems yourself, once, then commit. If the fixes are large,
give them to a new builder. There is no second review. List anything unresolved in the `risks` of the push request,
then run `cabana request-push`.
