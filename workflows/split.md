---
description: Settle the design, then build in parts
when: Too much for one builder, such as a change across many modules or about 15 files or more. Its work splits into parts that build on each other.
steps:
  - Plan (planner, ask)
  - Build (builder, parts)
  - Review (reviewer, optional)
  - Fix review findings
---
One builder would fill its context and get worse. Here each part gets a fresh builder, one after another. The user
must not wait for a long build and then find it half wrong, so settle the whole design with them first.

## 1. Plan

1. Start researchers for what you do not know yet. Several can run at once on separate questions, each saving to
   its own file.
2. If a choice that is the user's would change the whole plan, ask it now with `cabana ask`.
3. Start a planner. Ask it to split the work into parts. For UI work, also ask for a mockup.
4. Read `plan.md` and every part. Look for gaps, choices left open and parts that do not fit together. Fix them
   in the files yourself.
5. Ask the user with `cabana ask` to approve the full design: what they get and the number of parts in the brief, its
   risks in `risks`, and each choice the plan makes for them in `decided`. Give real alternatives as options. If there is
   only one sensible way, offer "Build it" and "Do not build it". For UI work, attach the mockup as the visual. Put
   the path of `plan.md` in the summary.

Put their answer in the plan. If it opens a new question, ask that too. Start no builder while anything about the
design is open.

If the plan turns out to need only one part, build it with one builder. The rest stays the same.

## 2. Build

For each part, in order:

1. Start a new builder. Give it the paths of `plan.md` and its part file, and what earlier builders reported that it
   must know. Do not edit files while it runs.
2. When it has finished, check that its work is committed and its related tests passed. Do not read the whole diff:
   the review does.
3. Settle what it recommends or left open:
   - If it changes neither what the user gets nor a later part, decide it yourself. Record it with
     `cabana decided`, so the user sees it at the end.
   - Otherwise ask the user with `cabana ask` before the next part starts.
4. Update `plan.md` and the later part files with what changed. Mark the part as done in `plan.md`, with its
   commits, so a new lead can continue from there.

If a builder stops before its part is finished, start a new one for the rest of it.

## 3. Review

Start one reviewer after the last part. Give it the path of `plan.md`, and ask it to go through the change part by part
and then check that the parts work together. Fix the real problems yourself, once, then commit. If the fixes are large,
give them to a new builder. There is no second review. List anything unresolved in the `risks` of the push request,
then run `cabana request-push`.
