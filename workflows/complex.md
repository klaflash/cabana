---
description: Plan, build and review
when: Several parts, unfamiliar code, a choice between approaches, or a mockup or open look to settle first.
steps:
  - Plan (planner, ask, optional)
  - Build (builder)
  - Review (reviewer, optional)
  - Fix review findings
---
## 1. Plan

1. Start a researcher only for what you do not know yet. Several can run at once on separate
   questions, each saving to its own file.
2. Start a planner. For UI work, ask it for a mockup. UI work is when the user asks for one, or the look is
   open and hard to judge from words.
3. Ask the user once with `cabana ask`: the approach in the brief, its risks in `risks`, and each
   choice the plan makes for the user in `decided`. Give real alternatives as options. If there is only one
   sensible way, offer "Build it" and "Do not build it". For UI work, attach the mockup as the visual. Put the
   path of `plan.md` in the summary.

If the answer changes the plan, update `plan.md` yourself. Do not start a second planner for it.

## 2. Build

Start one builder and give it the path of the plan. Do not edit files while it runs.

## 3. Review

Start one reviewer when the builder has committed. Fix the real problems yourself, once, then commit. There is
no second review. List anything unresolved in the `risks` of the push request, then run `cabana request-push`.
