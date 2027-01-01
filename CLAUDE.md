# Cabana

- Requirements: read [REQUIREMENTS.md](REQUIREMENTS.md) before designing or changing behavior.
- The plan, past decisions and the backlog are in `PLAN.md` in the main checkout, if it exists. It is private and ignored by Git: never commit it or copy from it into a tracked file.
- This repository is public. Keep names of private projects, local paths and personal details out of code, tests, examples and commit messages.

## Git

- Make every change in a worktree, never in the main checkout. The `cabana` command and its service run straight from there, so unfinished code breaks them.
- Commit, push and merge finished work to `main` without asking, once the tests pass. Then delete its branch and worktree.

## Tests

- Run them with `uv run python -m pytest`, never `uv run pytest`: in a worktree with a copied `.venv`, that one tests the code of another folder.
- Run the whole suite as `cabana alone uv run python -m pytest`. It waits until no other tests run on this computer, because
  two at once make browser tests time out.

## UI

- The source is in `ui/`. `src/cabana/web/static/` is its build output: never edit it by hand.
- After changing `ui/`, run `npm run build` there and commit the result with the source. The first time, run `npm ci` in `ui/`.
- To work on it with fake data, run `uv run python tests/browser/server.py`, then `npm run dev` in `ui/`, and open http://localhost:5173/static/.
- The browser tests in `tests/browser/` run with `uv run python -m pytest`. The first time, run `uv run playwright install chromium`.

## Install page

- The source of https://cabana.work is in `ui/site/`. Pushing to `main` does not publish it, and neither does `cabana release`.
- After merging a change to `ui/site/`, or to shared UI code that changes how the page looks or works, run `npm run deploy:site` in `ui/`, from a checkout of the latest `main`.
- Publish it only with that command. Uploading the built files by hand can remove the counter of prompt copies (`ui/site/worker.ts`).
- It needs a Cloudflare login. If there is none, ask the user to run `npx wrangler login`.

## Frontend Design Rules

- Existing project design tokens and conventions take precedence.
- Use Impeccable for visual direction, layout, typography, usability, design audits, and final polish.
- Use shadcn/ui as the primary component foundation.
- Use Beautiful UI for specialized AI and agent interactions.
- Adapt all components to the project's shared design tokens.
- Use pick-ui-library only when existing dependencies and components do not adequately solve the problem.
- Draw icons in the style of Medium: simple outlines with a thin, even line and no fill. Follow the navigation icons (`THIN` in `ui/src/components/icons.tsx`).
- Make the main action button white with dark text, in every theme: the default `Button` variant. Never gray while it can be clicked. Gray means disabled.
- Prioritize application usability and workflow efficiency.
- Do not introduce redundant component libraries.
- Do not independently redefine typography, spacing, colors, border radii, or animation conventions per feature.
- Invoke each skill only when relevant to its responsibility.
