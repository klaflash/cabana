---
description: As fast as possible
auto: false
model: quick
skills: false
steps:
  - Build (builder)
---
The user marked this task quick: finish it as fast as you can, with the same quality as any other change.
The time goes into turns and test runs, so save those, not care.

- Everything you need is in this message. Do not load a skill first.
- Use as few turns as you can. Put commands that do not depend on each other in one call, and chain the ones
  that do. Start with one search that finds the code, its tests and its callers together.
- If the task has no short name yet, set it in that first call too.
- Read only what you will change and what depends on it. Then make all edits in one go.
- Make the smallest change that fully solves the task. No plan, sub-agents, progress messages, cleanup or extras.
- Decide open details yourself and list them in `decided`. Ask only if a wrong guess would lose data, open a
  security hole or build the wrong thing.
- Add or update a test if behavior changes, and cover each part of the task. Never weaken one to make it pass.
- Find the related tests by searching all tests for the function, label or text you change, not by their names.
  One you miss costs a second run of the whole suite.
- If users see the change, read the result in place as they would, and follow how the app already shows the
  same kind of thing.
- Update documentation that describes what you change.
- In one call, run the related tests and the lint and print your diff. Read the diff once for mistakes and
  missed cases, and fix what is wrong. Do not run the whole test suite: `cabana` does after `cabana request-push`.
- Then commit in the project's style and request the push, both in one call. Never push yourself.

```sh
git add -A && git commit -qm "Show a weekly streak on habit cards" && cabana request-push TASK <<'EOF'
{
  "title": "Show a weekly streak on habit cards",
  "brief": "What changes for the user, in at most 40 words.",
  "try_it": "How to test it, in one line of at most 20 words. Empty if there is nothing to try.",
  "risks": ["What could go wrong or is untested, worst first. At most 4, of at most 20 words each. [] if none."],
  "decided": ["A choice the user may want to reverse. The same limits."],
  "summary": "### Done\nWhere the task stands, for an agent that continues it."
}
EOF
```

The pull request's description is built only from the brief and the risks, never from commit messages. If the
project requires more in it, such as a ticket line, add `"description_extra"` with that exact text.

If it is rejected, fix what it names and run it again. Once it succeeds, change nothing more and end with one line.
Load the cabana-protocol skill only to ask a question, or when a later message arrives.
