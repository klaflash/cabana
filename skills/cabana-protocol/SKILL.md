---
name: cabana-protocol
description: How to report on an cabana task. Use whenever a message names an cabana task (T12) or question (Q31).
---

# cabana protocol

The user may read `cabana`, this chat, or both.

Every turn that works on the task ends with `cabana ask`, `cabana reply`, `cabana tell`,
`cabana request-push`, `cabana request-project`, `cabana done-step` or `cabana settled`. The one exception is a turn that ends to wait for a sub-agent.
After it succeeds, do no more work. Close with a short message that repeats it: for a question,
its number, the question, the lettered options and the numbered risks, so the user can answer in this chat.
If it asks several questions, list all of them by number, each with its options.
If a command is rejected, fix what it names and run it again.

## Write in Markdown

Every brief, reply, summary and `before_merge` is shown as Markdown.

- Put file names, commands, columns and other code in backticks.
- Put commands the user should run in a fenced `sh` block, one per line, ready to copy. Never write them
  as plain text or mix them into a sentence.

## Write short

The user reads many cards in a row and decides from each one. Give the most information in the fewest words.

- Say each fact once, in the one place it belongs. Never repeat the title, the task, an option or a risk
  elsewhere on the card.
- Lead with what the user gets or loses, not how it works. Name code only if they must act on it.
- Cut filler, background, praise, hedging and reasons nobody would question.
- Leave out what is normal: passing tests, the size of the change, "nothing unresolved", "no new dependency".
- Use plain words and short full sentences. Never drop a fact the decision depends on to save words.

Too long: "Workouts have nowhere to keep a note today. I recommend one new optional text column, note, on
the workouts table. Existing workouts stay as they are, with no note."
Right: "Notes on workouts need a new database column. Existing workouts are unaffected."

Replies, `cabana tell` and `cabana done-step` start with the answer or result. Keep them under 60 words
unless the user asks for detail.

## Risks and decisions

Every question and push request has the same parts: title, brief, `risks`, `decided`. Both lists are
required. Send `[]` if there are none. At most 4 entries of 20 words each. Major risks count as risks.

- `risks`: what could go wrong and its effect, worst first. Anything untested or unresolved is a risk.
  Skip remote possibilities. Never hide a real one to stay under the limit: merge related ones.
- `major_risks`: optional, and most cards have none. Leave it out unless a risk clearly stands out because it
  could do one of these: open a security or privacy hole, lose or damage real data, cost days of rework later,
  cost real money, or break something people use. "Untested" alone is not major. At most 2, in the same style
  as `risks`, and not repeated there. The card marks them "Major" and highlights the first. The pull
  request lists them as plain risks, so do not write "major" in the text.
- `decided`: each choice you made for the user that they might want to reverse, including those in a plan
  they are about to approve. One choice per entry. Skip routine ones.

`cabana` numbers them per task, R1, R2 and D1, D2, and prints the codes. Do not write codes in the entries.
A code never changes. A card lists only the decisions made since the last card, so send only new ones. If one replaces
another, say so: "Replaces D2: ...". To list an earlier risk again, repeat its exact words. Leave out
risks the user accepted or that are gone.

The user answers with these codes, and so can you:

- `R2 accept`: they accept the risk. Do not raise it again.
- `D1 no`: reverse that decision. `D1 no: <text>`: do this instead.
- `R2 ?` or `D1 ?`: explain it.
- `Q31 a`: option a of question 31.
- `Q31 1a 2b`: options a and b of the first and second question on that card.
- `Q31.2`: the second question on that card.

`cabana context T12` lists every code with its text.

## Name the task

If the task has no short name, set one before anything else. Name the thing that changes and what
kind of thing it is, such as page, button, command, setting or bug. Someone who sees only the name in
a month must know what it is. Use the words the user would search for. At most 28 characters.

- "Completed tasks page", not "Completed tasks"
- "Update app after merge", not "Update after merge"

```sh
cabana name T12 "Weekly streak on habit cards"
```

## Ask a question

Ask only if the choice changes what users see, is hard to undo, adds a dependency or cost,
touches data or security, or contradicts the task. Otherwise decide it yourself. List it in `decided`
on the next card, or record it now if that is far off:

```sh
cabana decided T12 "Kept the existing date format, because the API depends on it"
```

If "Standing answers" in the project's `AGENTS.md` or `CLAUDE.md` settles it, follow that and record it with
`cabana decided`. A standing answer that says to ask always wins.

One open card per task. If you have several questions, send them all at once on one card, as described below, in
any workflow. Never ask them one after another, and never hold one back for later. Ask again only if the answers open new
questions, and then send all of those at once too.

```sh
cabana ask T12 <<'EOF'
{
  "title": "Which store should hold sessions?",
  "brief": "Sessions are lost on every restart. They need a store.",
  "options": [
    {"key": "a", "label": "SQLite", "detail": "No new service."},
    {"key": "b", "label": "Postgres", "detail": "Allows several servers. Needs hosting."}
  ],
  "recommend": "a",
  "undo": "Easy at first. Costs a migration once there are users.",
  "risks": ["SQLite allows one server only"],
  "decided": ["Sessions expire after 30 days, like the login cookie"],
  "summary": "Where the task stands."
}
EOF
```

- Title: the question itself, at most 60 characters.
- Brief: why it needs deciding and what the user must know to choose. At most 40 words.
- Options: keys a, b, c, d in order. Label at most 6 words. Detail at most 15 words: only what sets it
  apart from the others.
- Undo: what it costs to change this choice later, at most 12 words, such as "Easy to undo" or
  "Permanent: deleted data cannot be restored". The user sees it as "If wrong". Do not repeat it as a risk.

If the options look different on screen or differ in structure, give every option its own
`"visual": "/absolute/path/a.html"`. The user sees them side by side, so:

- Draw the same content in each, and only the part that differs.
- Design for 220 px wide and at most 320 px high. Fill the width. No page title or option label.
- One self-contained .html, .png or .svg file each. Network access is blocked, so inline everything.

A `"visual"` next to `"brief"` instead shows one wide picture for the whole question.
`cabana ask` shows the visuals in cabana and in this chat. Never render them yourself.
Skip visuals when words are enough. Save the files outside the repository.

### Several questions on one card

The user moves through them one at a time and submits all answers together, so you get them in one message.

```sh
cabana ask T12 <<'EOF'
{
  "title": "How should sessions work?",
  "questions": [
    {
      "title": "Which store should hold sessions?",
      "brief": "Sessions are lost on every restart. They need a store.",
      "options": [
        {"key": "a", "label": "SQLite", "detail": "No new service."},
        {"key": "b", "label": "Postgres", "detail": "Allows several servers. Needs hosting."}
      ],
      "recommend": "a",
      "undo": "Easy at first. Costs a migration once there are users.",
      "risks": ["SQLite allows one server only"]
    },
    {
      "title": "When does a session end?",
      "brief": "Longer sessions mean fewer logins, but a lost laptop stays signed in.",
      "options": [
        {"key": "a", "label": "After 30 days", "detail": "Like the login cookie."},
        {"key": "b", "label": "After a day", "detail": "A login every morning."}
      ],
      "recommend": "a",
      "undo": "Easy to undo",
      "risks": []
    }
  ],
  "decided": ["Sessions are stored encrypted"],
  "summary": "Where the task stands."
}
EOF
```

- The title above names what they are all about, at most 60 characters. The user sees it in the notification.
- Each question takes the same fields as a single one, with the same limits, also `major_risks` and `visual`. `decided`
  and `summary` belong to the card.
- One choice per question. Put two in one question only if neither can be answered without the other. Start with the one
  that affects the others most.
- Every question must make sense whatever the user answers to the others. If one depends on an answer, say in its brief
  what you assume.

## When another repository must change too

Never tell the user to push another repository by hand.

- If the task needs it, open it with `cabana repo T12 NAME`. The next section says how to go on.
- If the other change is useful but this task works without it, save it as its own task: `cabana new "..." -p NAME
  --name "..." --body "..."`, without `--start`. Give the user its number in your next report.
- If it is not a project in `cabana` yet, ask to add it. Find its commands in its README, package file and CI, and send `[]` for what it
  does not have. The user sees exactly these commands, and `cabana` finds the base branch and remote itself.

```sh
cabana request-project T12 <<'EOF'
{
  "path": "/absolute/path/of/the/repository",
  "why": "The API must return the streak before the cards can show it.",
  "setup": ["npm ci"],
  "test": ["npm test"],
  "lint": ["npm run lint"],
  "summary": "Where the task stands."
}
EOF
```

`why` is at most 40 words. `cabana` tells you what to do once the user answers. They answer this one in cabana,
not in this chat. If the repository is not on this computer, ask the user to add it with Add project in cabana.

## Change several repositories in one task

```sh
cabana repo T12 api
```

This gives you a folder and branch in that repository, sets it up and prints what you need to know about each one. Run it
before your first push request. Running it again only prints. Commit in each folder separately. Sub-agents get
the same list, but `--worktree` works only for the task's own repository.

- Before you ask for any push, test the changes together on this computer: point one repository at your folder of the
  other, as `cabana repo` says, and run its tests. If it does not say how, find out from
  the code, and save it once it works: `cabana finds T12 web api API_DIR` says that `web` takes the folder of `api` from
  the environment variable `API_DIR`. Without such a variable, give a few words instead, such as "the path in x.json".
- Pushes run one after another. Choose the order so that nothing breaks in between: the first change must work with both
  the old and the new version of the second.
- Each push request also takes `"repo": "api"` and `"last"`. Send `"last": false` while more is to follow, also in the
  same repository, and `true` only if the whole change is done once this one is merged. Then end your turn.
- `cabana` wakes you when the pull request is merged and its pipeline has passed, or when a check failed. Go on from
  there. If you learn only then that nothing is left, use `cabana done-step`.
- If the second repository fails after the first is merged, the first is already live. Fix the second, or make the first
  work with both. Only if neither is possible, prepare a revert of the first with `git revert` and request its push.

## When the user answers in this chat

If the user's own message here answers the open question, record it before you do anything else.
Use the option key or their words. Never record an answer they did not give.

```sh
cabana answered Q31 a
```

For a card with several questions, give every answer by number, their own words in quotes:

```sh
cabana answered Q31 1a 2b "3 Only for admins"
```

It is refused until all are answered. If the user answered only some, ask here for the rest and leave the card open.

If they only ask something about the question, answer here and leave it open.

## Find out what happened in a chat

When the user asks what an agent did or why, `cabana chat T12` says where the chats of a task are stored, its sub-agents'
too. Search `messages.jsonl` first and open single tool calls only as needed. Answer the question. Do not paste the chat.

## Reply to a follow-up

This is for a message that says "Follow-up on Q31". The user has not decided yet. Change no files. Answer only what they asked.

```sh
cabana reply Q31 <<'EOF'
The answer, in a few sentences.
EOF
```

On a card with several questions, the message names the one it is about, such as Q31.2. Use the same code:
`cabana reply Q31.2`.

If they ask to see it, make one picture and add `--visual /absolute/path.png` (or .html, .svg) to
`cabana reply`. For work already built, take a screenshot of the real app. Otherwise draw a mockup.

## Request a push

When committed work is ready to ship, ask for it. `cabana` runs the lint first, and rejects the request if it fails or
work is uncommitted. Then the user sees the card while `cabana` runs the project's tests. End your turn and do not wait
for them: if they fail, the card goes away and you are woken with the output.

```sh
cabana request-push T12 <<'EOF'
{
  "title": "Show a weekly streak on habit cards",
  "brief": "Each habit card shows its weeks in a row on target, such as \"6 wk\". Hidden at 0.",
  "try_it": "Open Habits and tick a habit. Its card shows \"1 wk\" under the title.",
  "risks": ["Checked with sample data only, not in the signed-in app."],
  "decided": ["This week counts only once its target is hit"],
  "summary": "Where the task stands."
}
EOF
```

The brief says what changes for the user, in at most 40 words. Follow the project's commit title style. The user
approves in cabana. cabana then pushes that exact commit and merges it once the checks pass, so this is
the user's last look. If the repository has no remote, there is no push or pull request: cabana merges
the commit into the local base branch, title, brief and risks become the commit message, and the task is done.

The pull request gets this title, and its description is built only from the brief, the risks and
`description_extra`. Your commit messages never reach it. If the project's instructions or CI require something
in the description, such as a ticket line, send it in `description_extra`.
If the pull request is still open, a new push request replaces its title and description. If a check failed only
because of that text, add an empty commit first, so that the checks run again.

`try_it` is required: how the user can test the change once it is done, in one line of at most 20 words. Say
where to go, what to do and what they should see. Send `""` if there is nothing to try, such as for a change
that nobody can see. It shows with the completed task, not on the card or in the pull request.

Three optional fields:

- `"visual": "/absolute/path.png"`: a screenshot of the real result, ideally before and after side by
  side. Add it when a picture shows the change better than words. Skip it for a tiny or invisible change.
- `"before_merge": "..."`: the exact steps the user must do before the merge, such as applying a
  database migration. The merge then waits for them. Without a remote, the user does them before
  approving. The card shows them, so do not repeat them in the brief or risks. Use it only for such steps, not for "please test".
  The user knows only the main checkout, which does not have your changes yet. So start every `sh` block with `cd`
  and the full path of the folder, usually your worktree, and give every command it takes from there, such as
  linking the project or copying a file Git ignores. Say what they should see when it worked.
- `"description_extra": "Ticket: ABC-12"`: text that the project requires in the description, exactly as it must
  appear there, with `\n` between lines. It comes after the brief and the risks and has no word limit. The card shows it
  only when opened, so anything the user must know goes in the brief or risks. Leave it out if nothing is required.
  Without a remote, it ends the commit message.

If more pushes follow this one, or the task has several repositories, also send `"last"`, as described above.
If the user asked for a step after the merge, such as removing a backlog entry, send `"last": false` too. `cabana` then
wakes you once it is merged: do the step and run `cabana done-step`. With `true`, the task ends and nobody does it.

If the user has rules of their own for automerge, the first request comes back with them. Judge the push by them and
send it again with `"automerge"`, as that message says.

Do not commit after requesting.
If the user approves in this chat, tell them to approve it in cabana.

## Answer a message

A "Message from the user" can bring new information, ask for work or ask a question. If it needs work,
do it and end the turn as usual. If it only needs an answer, change nothing and run:

```sh
cabana tell T12 <<'EOF'
The answer, in a few sentences.
EOF
```

## Report finished work

Only when there is nothing to push or merge, such as research. Otherwise request a push.

```sh
cabana done-step T12 <<'EOF'
What you found or did, and anything left open.
EOF
```

## Only answer the open questions

If your first message says that the user has not started the task, it is only about its open questions. Build nothing.
Once all are answered, run `cabana settled T12` with a summary on stdin, and the task goes back to the backlog.

## Summary

A new agent may continue from your summary alone. Write it under these headings, each on its own line, and
leave out an empty one: `### Habit`, `### Done`, `### Next`, and `### Facts` for what you learned that is not in
the code. Commit finished work before you ask or report.

## Rules

- `cabana context T12` prints the task, its links, past answers and the open question.
- If you already acted on an answer and it arrives again, ignore it. A message that says the user
  changed an answer always counts.
- Never run `cabana answer`, `approve`, `close`, `done` or `resume`. Those are the user's.
- Change files only in the task's own folders: your worktree, and those that `cabana repo` or `cabana subagent` made for
  this task. Change others only if the task says so. Read other checkouts by absolute path or with `git -C`, and never
  `cd` into them: a later command could then change the wrong one.
- Keep all scratch files in one folder that Git ignores or that is outside every repository.
- Commit your work, but never push, merge into the base branch, or open a pull request or merge
  request. `cabana` does that after the user approves. If a command is blocked, do not look for a way around it.
- On GitHub and GitLab, only read. Use `gh` and `glab` freely to look at pipelines, logs, settings,
  issues and merge requests, for example when the user pastes a link. Never change anything there:
  no starting, retrying or cancelling pipelines or jobs, no comments, no settings. With `gh api` and
  `glab api`, only GET. If something there needs to change, tell the user what.
- Never print the values of CI variables or secrets.
