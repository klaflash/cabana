# Tasks in the cloud

Type `/cloud` on a new task to run it on Cursor's servers. It keeps working while this computer sleeps or is offline, and its cards wait in `cabana` when you are back. Your projects must be on github.com or gitlab.com, with their base branch pushed, and you need a paid Cursor plan.

- Add a Cursor API key once, under Settings > Models > Cloud or `/setup`. [Create it](https://grok.com/dashboard/api-keys) in Cursor's dashboard and set a spend limit there. `cabana` keeps it in the macOS Keychain and never shows it again.
- Link your Git service to Cursor, or its agents cannot reach your code: in Cursor's dashboard, open [Integrations](https://grok.com/dashboard/integrations), log in to GitHub or GitLab and allow your repositories. Your `gh` or `glab` login on this computer does not count for this. After you create a repository on GitLab, choose Manage > Sync Repos there. Cursor asks for a paid GitLab plan, though a repository in a free account with a trial worked.
- Questions and approvals work as usual. `cabana` runs the project's lint and tests on this computer, so a push request appears only after you reconnect.
- The branch is on GitHub or GitLab before you approve. Nothing is merged until you do, except with automerge.
- Answer in `cabana`. What you type on Cursor's page never reaches it.
- Pick its models in the same place. Unpushed commits on your base branch are not included.
