---
name: save
description: Save a to-do in cabana for later, without starting it. Use only when the user asks to save something for later, in any words, types /save, or wants to change a task that has not started. Never on your own initiative.
---

# Save for later

Save or correct one task. Do not start it, work on it, or change any files.

1. Take the to-do from what the user asked to save. If they did not say what, use what this chat
   was just discussing. If that is unclear, ask what to save.
2. Save it. The title is one line in the user's words. The body holds only what an agent without this
   chat would need: the habit, facts found here, and file paths. Leave the body empty if the title says it all.
   Keep what the user decided in their own words, and mark what you suggest as yours: `cabana` lists afterwards what is
   decided and what is open. Do not ask about open points now.

```sh
title=$(cat <<'EOF'
Show a weekly streak on habit cards
EOF
)
body=$(cat <<'EOF'
What a new agent needs to know.
EOF
)
cabana new "$title" --name "Weekly streak on habit cards" --body "$body"
```

- `--name` is the thing that changes and what kind of thing it is, such as page, button, command, setting
  or bug. Someone who sees only the name in a month must know what it is. Use the words the user would
  search for: "Completed tasks page", not "Completed tasks". At most 28 characters.
- Add `--link URL` for each link that belongs to it.
- `cabana` finds the project from the current folder. If the user named another one, add `-p NAME`. If it
  finds none, it lists the projects. Ask the user which one.
- If the user wants it to start by itself once another task is finished, add `--after T12`. Never do that on your own.
- If the user wants it to start by itself at a set time, add `--at 2027-01-05T09:00`, in local time, and `--repeat daily`,
  `weekdays` or `weekly` if it repeats. Never do that on your own either.
- Never add `--start`.

If the user wants to correct a task that has not started, change it instead of saving a new one. `cabana context T12`
prints it. `--title` and `--body` replace the whole old text. Pass only what changes. Use `--after T11` or
`--after none`, or `--at` with a time or `none`, only if they asked for it, and `--workflow` only if they named one, because it counts as their choice:

```sh
cabana edit T12 --body "$body" --workflow simple
```

Then reply with one line: the task's number and title. If you were in the middle of other work, carry on with it.
