## Ship

Ship profile: `vercel-static`

**Integration: branch → reviewed PR → merge on green `CI / ci`.** The agent that opens a pull request owns it: it opens ready work as non-draft and arms native squash auto-merge on the reviewed head with its own session (`gh pr merge <n> --auto --squash --match-head-commit <sha>`, per dotagents `rules/pr-auto-merge.md`), and GitHub merges it once the required checks pass. The merge is attributed to the agent's account, so push workflows start normally. Hold one by converting it to a draft or running `gh pr merge --disable-auto`. Dependabot pull requests are never armed unless John asks. Follow [local release instructions](docs/development.md). Agents never push to `main`, change rulesets, or admin-merge.

Production URL: <https://learnthefar.com>

Production verification follows Vercel READY and the public chapter and quiz behavior smoke.

Local gate before push: `npm run gate`.

The required `ci` job waits for all pull request security scanners. Failed,
cancelled or skipped scans fail `ci` before checkout or dependency installation.
The existing Dependabot `ow-ci` deferral remains in effect.

## Development

```bash
bash scripts/setup-agent-environment.sh # pinned tools, hooks, npm ci; run the export PATH line it prints
npm run dev
```

When starting the Astro CLI in background mode:

```bash
npm run dev -- --background
```

Manage with `npm run dev -- stop`, `npm run dev -- status`, and `npm run dev -- logs`. Default local URL is typically <http://localhost:4321>.

No `.env` is required to run or build the app. `config/mcp/.env.example` is only for the optional ECharts MCP helper.

## Frontend stack

Astro owns routes; Svelte owns interactive islands. Use the installed
shadcn-svelte components for new or replaced standard controls. Reuse `src/lib/components/ui` and
its existing theme in `src/styles/global.css`. Chapter, shelf, quiz, glossary
and home views already use Button, Badge, Progress and Popover in product UI.

`components.json` defines the registry and `$lib` aliases. Use the lockfile's
local shadcn-svelte CLI for component additions and review generated changes.
Keep domain-specific study content and charts as application code. Alternative
stacks and framework migrations require explicit user direction.
Preserve accessible labels, keyboard operation and focus states. Follow Local UI
verification below. The personal `/shadcn-svelte` skill is optional.

## Dependencies / Assets

### No CDN for app assets

Prefer npm packages, files in this repo, and same-origin URLs the build emits. Do not load application CSS, JS, or fonts from a third-party CDN (jsDelivr, unpkg, cdnjs, Google Hosted Libraries, Google Fonts CSS, Tailwind Play CDN, esm.sh, and similar).

Install libraries with npm and import them. Do not add remote `<script src>` or `<link rel="stylesheet">` tags for runtime UI. Self-host fonts with `@fontsource*` — this app already does that for Inter in `src/styles/global.css`.

Study-content hyperlinks (acquisition.gov, eCFR, GAO, and similar) are not app assets. Tooling git/tarball deps (for example `echarts-mcp`) and JSON Schema `$schema` URLs in config files are not runtime CDNs.

## Worktrees

Fresh worktrees run `npm run worktree:init` (repository-owned tool, dependency
and hook setup) via the committed Cursor and Codex setup commands. The app has no required gitignored local configuration, so `.worktreeinclude` is intentionally absent.

## Pre-commit gate

`.git-hooks/pre-commit` sources the repo-owned `gate/gate-lib.sh` and runs the
Bash floor check, staged secrets scan, actionlint, Biome, knip, markdownlint,
yamllint, offline zizmor, cfn-lint, pie-progress, the negative quiz smoke contract, the TypeScript config
consumers, the Vitest unit suite (`npm run test:unit`), `astro check`,
`astro build`, the website update browser contract and isolated hook/bootstrap
fixtures. Pre-push runs pinned gitleaks over outgoing commits only. Semgrep and
OSV-Scanner remain required in CI and available through `npm run check:pre-push`.
Never weaken or skip the gate. The one exception: where
`PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD` is set outside CI and Chromium cannot launch, as
in Claude Duet cloud sessions, the gate skips the two browser contracts with a
warning; CI never skips them.

## Deploy / fork

Static Vercel deploy only — see README **Deploy your own copy**. For a different domain, update `config/app/astro.ts` `site`, `public/robots.txt`, and `vercel.ts` host redirects. No production secrets or server env vars.

**Vercel Previews only for `preview/` branches.** Production Git deploys stay on `main`. Vercel's Git integration builds a Preview for a pushed branch named `preview/**` (`vercel.ts` `git.deploymentEnabled`); every other branch builds nothing. The branch's stable Vercel URL tracks its latest push. Agents create or push a `preview/` branch only when John asks, through `/preview-link`.

## Documentation

- Project README: [README.md](./README.md)
- Astro docs: <https://docs.astro.build>

Useful Astro guides:

- [Routing](https://docs.astro.build/en/guides/routing/)
- [Astro components](https://docs.astro.build/en/basics/astro-components/)
- [Framework components](https://docs.astro.build/en/guides/framework-components/)
- [Content collections](https://docs.astro.build/en/guides/content-collections/)
- [Styling](https://docs.astro.build/en/guides/styling/)

## Local UI verification

No auth — public UI only. Smoke the changed routes on desktop and mobile widths; confirm the browser console is clean.

- **Dev server:** `npm run dev -- --background` (or `npm run dev`).
- **Auth:** none — public pages only.

## Production smoke

The **Production smoke** workflow is a separate post-deployment gate. It waits
for the intended production release and verifies the public browser flow with
`npm run smoke:production`. The URL is pinned in
`scripts/production-smoke-scenario.mts`; regenerate its preserved `.mjs` consumer
with `npm run generate:test-fixtures`. The workflow uses no deployment secrets.
Vercel Git deployment and the existing PR CI checks remain unchanged.

The release process must wait for the exact release's Production smoke run to succeed and
record its URL. Missing, failed, cancelled, skipped or timed-out runs are not
success. If the automatic trigger is missing, dispatch the workflow on `main`
with the full expected release SHA and a unique request ID, then follow that
specific run. The workflow runs the release's own `scripts/check-mise-installs.sh`, so
a dispatch works only for releases from 2026-12-05 onward that contain it.
Preserve `production-smoke-artifacts/` diagnostics when a check fails.

## Verified-tree CI

PRs run the full CI suite. Post-merge CI reuses a successful PR run only when
its recorded checkout tree exactly matches the landed tree, using
the repo-owned `scripts/ci-verified-tree.sh`. Missing proof runs full CI;
manual runs always validate. Job names and deployment triggers stay intact.
Canonical contract: [local CI helper](scripts/ci-verified-tree.sh).

## Dependabot CI

Dependabot PR events allocate no validation runners until an explicitly
authorized maintenance run applies the `ow-ci` label. Only that `labeled` event
runs the real `ci` check. Later Dependabot pushes defer again until maintenance
removes and re-adds the label for the new head. Deferred runs report `ci-deferred`
and cannot satisfy required `ci`. Skipped or absent checks never authorize a
merge. See the repository CI workflow and [release instructions](docs/development.md).

## Git hooks

This repo owns `gate/gate-lib.sh` and `scripts/repo-hooks.py`. Run reviewed
`scripts/setup-agent-environment.sh` on main to install its outside-worktree
pre-commit and pre-push dispatcher. Never set hooksPath to `.git-hooks`: a branch could then
register executable hooks. See [development and release](docs/development.md).

## Configuration

Move optional top-level tracked settings into `config/<domain>/` or their owner;
keep existing nested configuration with its component. Test configuration may live
under `tests/`. Give each setting one owner. CLI commands select their owners
explicitly; native adapters require a named active consumer. See
[configuration guidance](config/README.md) for domains, native exceptions and
verification. This repository owns them.

## Repository ownership

This repo maintains its executable helpers, agent instructions and workflow
contracts. Changes in another repo do not automatically rewrite this one. A
cross-repository migration needs the user's explicit scope, independent review,
and a separate verified PR in each affected repository.

## Agent environment

Use this repository's AGENTS.md and [development guide](docs/development.md).
Run its reviewed `scripts/setup-agent-environment.sh` for pinned tools and hooks.
No private configuration repo, external instruction import or global skill is
required. Optional personal skills do not change this repository's authority.
