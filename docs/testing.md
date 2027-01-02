# Tests before a push

A push request shows up as soon as the lint passes, and `cabana` runs the project's `test` commands while you look at it. You can approve before they end: it is pushed or merged only once they pass. If they fail, the card goes away and the agent fixes it. To take an early approval back, write to the agent on the task's page.

If a pull request conflicts with the base branch, the agent resolves it by itself and requests a new push. If you had approved it, and the changed lines and the picture are still the same, it merges once the tests pass, also without automerge. Otherwise you get a new card that names the push you approved. You still get one if it has new major risks or steps to do before merging, if a check was skipped or not confirmed, or if you wrote to the agent in the meantime. You get a card about the conflict only if it stops without resolving it.

Only one push request is tested at a time on this computer, because two test runs slow each other down. Run your own big test runs in the same queue with `cabana alone`, like `cabana alone npm test`.

By default one failed test fails the whole run. With these two settings, `cabana` first runs only the failed tests again:

```toml
[projects.web]
test = ["uv run pytest"]
retest = "uv run pytest {failed}"
failed = '^(?:FAILED|ERROR) (.+?)(?: - .*)?$'
```

- `retest`: how to run only some tests. `{failed}` becomes their names.
- `failed`: a regular expression that finds the names in the output, one per line, in its first group. It must match everything that can fail, or a failure it misses goes unnoticed when the others pass.

If they pass the second time, the run counts as passed and the card names them. If they fail again, `cabana` tries them on the code from before the change. If they fail there too, the card says so and the push can go on. Anything else goes back to the agent, also if more than 10 tests failed.
