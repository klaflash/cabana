---
description: Lead works alone
when: One clear change with no design choice. A visual fix with one clear result is simple too.
steps:
  - Build (builder)
---
Do this task yourself, without sub-agents.

1. Do not plan it with the user. Ask nothing unless the cabana-protocol rules for asking require it. If they want
   a mockup first, draw it yourself and ask once with `cabana ask` before you build.
2. Make the change, add tests, run the tests related to it and the lint, and commit.
3. Read your own diff once, next to the task and each answer and message from the user. For every single thing they
   asked for or chose, find where the diff does it, and look at the result where you can. Fix what is missing, what
   differs and any other real problem, then commit.
4. Run `cabana request-push`. Anything you could not do or check goes in `risks`.
