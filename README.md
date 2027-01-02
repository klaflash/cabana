<div align="center">

<img src="ui/site/public/robot-tab.png" width="96" alt="">

# Cabana

**Hand it a todo. Agents research, plan and build it, and ask you before anything is pushed.**

[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE) ![Platform: macOS](https://img.shields.io/badge/platform-macOS-lightgrey)

[Website](https://cabana.work) · [Install](#install) · [Documentation](#documentation)

<img src="docs/images/demo.gif" width="800" alt="The queue in Cabana: you pick one of two mockups for a habit streak, then approve a login page whose tests passed. After that, nothing needs you.">

</div>

Cabana runs Claude Code, Codex or Cursor on your to-dos, several at a time. You don't follow their chats. What needs you waits in one queue, as short cards with a recommendation.

## Install

You need a Mac and a subscription to Claude Code, Codex or Cursor.

**With your agent:** copy the prompt from [cabana.work](https://cabana.work) and paste it into a new chat.

**By hand:** install [Homebrew](https://brew.sh), then run this in Terminal:

```sh
cd ~
git clone -b release https://github.com/klaflash/cabana.git
cabana/scripts/init.sh
```

It installs what is missing and opens the setup page, where you connect an agent and choose a repository. See [Install](docs/install.md) for details.

## Features

- **One queue:** questions, mockups and push requests from all tasks in one place.
- **You approve pushes:** each request shows its risks and checks. [Automerge](docs/automerge.md) can handle routine ones.
- **Parallel tasks:** each has its own Git worktree and branch.
- **Your own workflows:** [Markdown files](docs/workflows.md) set the steps, models and checks.
- **Scheduling:** [start a task](docs/tasks.md) at a set time, on repeat or after another one.
- **Away from your desk:** answer [on your phone](docs/phone.md), or run tasks [in Cursor's cloud](docs/cloud.md).

## Documentation

- [Install](docs/install.md)
- [Working with tasks](docs/tasks.md)
- [Workflows](docs/workflows.md)
- [Automerge](docs/automerge.md)
- [Tests before a push](docs/testing.md)
- [Phone](docs/phone.md)
- [Cloud](docs/cloud.md)
- [Updates and maintenance](docs/updates.md)

## License

[MIT](LICENSE). Use it at your own risk.
