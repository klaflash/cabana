---
description: Like simple, then a second agent tests it
when: One clear change, but with several separate requirements, or where a mistake would be hard to notice in normal use.
steps:
  - Build (builder)
  - Verify (verifier)
  - Fix what failed
---
Do this task yourself. The only sub-agent is the verifier.

1. Do not plan it with the user. Ask nothing unless the cabana-protocol rules for asking require it. If they want
   a mockup first, draw it yourself and ask once with `cabana ask` before you build.
2. Make the change, add tests, and commit.
3. Read your own diff once, next to the task and each answer and message from the user. For every single thing they
   asked for or chose, find where the diff does it, and look at the result where you can. Fix what is missing, what
   differs and any other real problem.
4. Run the whole test suite and the lint once, fix what fails and commit. This differs from other workflows: a failure
   that only `cabana request-push` finds would cost another full check.
5. Start the verifier, end your turn, and change nothing while it runs. It gets the task and every answer from `cabana`
   and writes its own checklist, so say only how to reach the change:

   ```sh
   cabana subagent TASK verifier "checking the result" <<'JOB'
   The change is in the export command. `uv run app export` runs it.
   JOB
   ```

6. If items failed, fix them once, commit and start the verifier again. It then checks only those.
7. Change nothing more and run `cabana request-push`, also if something still fails. The card shows every item with its
   evidence, so do not repeat them in `risks`. Never edit the verifier's result.
