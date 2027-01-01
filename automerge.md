---
# What automerge does with a push that is not routine: "ask" shows you a card, "merge" merges it without asking.
# This counts only where automerge is on, under Settings > Workflows or with /automerge. It applies from the next push
# request. If a push matches several lines, one "ask" is enough to ask you.
#
# A message the agent has not read yet always asks, because merging would lose it. So does a push that failed.

# The agent names a major risk
major_risk: ask
# It shows a picture or mockup, as for UI changes
visual: ask
# It takes back what a finished task merged
revert: ask
# The project is not on GitHub or GitLab, so it merges into your local base branch. That puts nothing online
no_remote: merge

# ######################################################################################################################
# WARNING: with "merge" here, work goes live BEFORE you have done the steps it needs, and nothing stops to remind you.
# If a step is a database migration or a new secret, the live app can break until you do it.
# Leave this on "ask" unless no project of yours needs such steps. A rule of your own below can also merge such work.
# ######################################################################################################################
# It lists steps to do before merging
before_merge: ask
---
<!--
Write your own rules below this comment, in plain words. The agent that did the work reads them at each push request
and decides whether one applies. A rule of yours wins over the lines above, in either direction. The card shows which
one it went by. Rules can only decide between asking you and merging. Examples:

- On Wednesdays, merge even if there is a mockup.
- If the change mentions "billing", always ask me.
-->
