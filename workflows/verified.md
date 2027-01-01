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
2. Make the change, add tests, run the tests related to it and the lint, and commit.
3. Read your own diff once, next to the task and each answer and message from the user. For every single thing they
   asked for or chose, find where the diff does it, and look at the result where you can. Fix what is missing, what
   differs and any other real problem, then commit.
4. Start the verifier, end your turn, and change nothing while it runs. It gets the task and every answer from `cabana`
   and writes its own checklist, so say only how to reach the change:

   ```sh
   cabana subagent TASK verifier "checking the result" <<'JOB'
   The change is in the export command. `uv run app export` runs it.
   JOB
   ```

5. If items failed, fix them once, commit and start the verifier again. It then checks only those.
6. Change nothing more and run `cabana request-push`, also if something still fails. The card shows every item with its
   evidence, so do not repeat them in `risks`. Never edit the verifier's result.

The verifier runs once per task, plus the one recheck in step 5. After that, for changes the user asks for, failed tests or
a merge conflict: fix it, run the related tests, check your diff against their words yourself, commit and request the push
again. Start the verifier again only if they asked for something new that is large enough to be a task of its own.
