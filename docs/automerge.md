# Merge routine work without asking

By default, nothing is pushed until you approve. Settings > Workflows has three choices for routine pushes, for all projects or for one:

- **Ask me:** you approve every push.
- **When earned:** a workflow asks you until you have approved 10 of its push requests in a row in a project, without sending one back. From then on, its routine pushes merge by themselves there. Sending one back or reverting one starts the count again. Open a workflow in the settings to see how close it is in each project. `automerge_after` in `config.toml` changes the 10.
- **Automerge:** `cabana` approves all routine push requests itself, and they merge once their checks pass.

For one task, type `/automerge` or `/ask` when you create it, whatever the settings say.

You are still asked if:

- a test fails, also without the change,
- something you asked for failed its test, could not be tested or needs your eye (only in workflows that test it, like `verified`),
- you skipped a failed check or a required step,
- the agent names a major risk, shows a picture or mockup, or lists steps to do before merging,
- it takes back what a finished task merged,
- you wrote to the agent and it has not read that yet, or the push fails.

You can change all but the first three and the last in `~/.cabana/automerge.md`: set a line in its header to `merge` instead of `ask`. A project that is not on GitHub or GitLab follows your automerge setting like any other, unless you set `no_remote: ask`. It counts from the next push request. With `before_merge: merge`, work merges before you have done its steps. If the file has a mistake, everything in it asks, and Settings > Workflows says what is wrong.

Under the header you can add rules in your own words:

```md
- On Wednesdays, merge even if there is a mockup.
- If the change mentions "billing", always ask me.
```

The agent reads them at each push request and knows the day, the time and the project. A rule that applies wins over the header, in either direction, and the card says which one it was. If the agent is not sure, it asks you. It can also misread a rule and merge something you wanted to see. Rules only decide between asking and merging: for anything else, write a workflow.

The agent judges what a major risk is, so a mistake can go live without you seeing it.
