# Learn The FAR

A local-first flashcard app for studying the Federal Acquisition Regulation (FAR). Built as a pure static site with Astro, Svelte 5, shadcn-svelte, Tailwind CSS, and TypeScript.

Progress lives only in the browser (`localStorage`). There is no account or application backend.

Live site: <https://learnthefar.com>

## Quick start

Requirements: Git, Bash 5+ (macOS: `brew install bash`) and Python 3.11+. On
macOS, install mise first; on Linux, setup installs a pinned, checksum-verified
mise. Setup installs the pinned Node, uv, gitleaks, jq, zizmor and OSV-Scanner
from `.mise.toml` and `mise.lock`.

```bash
git clone https://github.com/jsolly/learn-the-far.git
cd learn-the-far
bash scripts/setup-agent-environment.sh
# run the export PATH=… line setup prints
npm run dev
```

Setup prints one `export PATH=…` line that puts the pinned tools first on PATH.
Run it in each new shell before `npm run dev` or the gate. See
[development and release](docs/development.md#pinned-tools).

Open the URL Astro prints (typically <http://localhost:4321>).

| Command | Action |
| :-- | :-- |
| `npm ci` | Install dependencies from the lockfile |
| `npm run dev` | Start the local dev server |
| `npm run check` | Biome lint + Astro/Svelte type checks |
| `npm run check:lint` | Biome lint (error on warnings) |
| `npm run check:fix` | Auto-fix Biome issues |
| `npm run format` | Format with Biome |
| `npm run check:knip` | Unused files/exports/deps |
| `npm run check:md` | markdownlint |
| `npm run check:yaml` | yamllint --strict (needs `uv`) |
| `npm run build` | Build the static app to `dist/` |
| `npm run preview` | Preview the production build locally |
| `npm run check:actions` | Lint GitHub Actions workflows |

Optional (Cursor only): `npm run mcp:echarts` starts a project-local Apache ECharts MCP server. Copy `config/mcp/.env.example` to `.env` and fill Baidu BOS credentials if you use that server to publish chart images. The app itself does **not** need `.env` to build or run.

## Architecture

- **Static SPA** — `npm run build` emits `dist/`; Vercel serves that directory (`vercel.ts`).
- **Svelte islands** — interactive study/quiz UI under `src/components/app/`.
- **FAR content** — chapters and decks live under `src/lib/far/` (shelves, glossary, questions). Source links point at [acquisition.gov](https://www.acquisition.gov/browse/index/far).
- **Routes** — home (`/`) plus shareable learn routes (`/learn/[unit]/`, `/learn/[unit]/[chapter]/`).
- **State** — quiz progress and reading state in `localStorage` only (`src/lib/local-storage.ts`, `src/lib/reading-storage.ts`).

No env vars are required for the production app. Site URL for the sitemap is set in `config/app/astro.ts` (`site`).

### Performance measurements

The production site uses Vercel Speed Insights to collect page performance
measurements. Query strings and fragments are removed from page URLs before
collection. Quiz answers, progress and reading state stay in browser storage and
are not sent by this integration. Collection starts only on the canonical
`learnthefar.com` host while the browser is online. Local development and preview
hosts do not initialize it.

## Deploy your own copy (Vercel)

This project is designed to fork and redeploy with zero backend setup.

1. Fork (or clone) the repository on GitHub.
2. In [Vercel](https://vercel.com), **Add New Project** → import the fork.
3. Leave Framework Preset as Astro (or Other). Build settings are already in `vercel.ts`:
   - **Build Command:** `npm run build`
   - **Output Directory:** `dist`
4. Deploy. No environment variables are required for the app.
5. (Optional) Attach a custom domain in the Vercel project settings.

### Pointing the site at your domain

If you are not deploying to `learnthefar.com`, update:

| File | What to change |
| :-- | :-- |
| `config/app/astro.ts` | `site: 'https://your-domain.example'` |
| `public/robots.txt` | Sitemap URL host |
| `vercel.ts` | `www` → apex redirect `has` / `destination` hosts (or remove that redirect) |

Production for this repo stays Git-connected: pushes to `main` deploy automatically after CI. Vercel's Git integration also builds a Preview for a pushed branch named `preview/**` (`vercel.ts` `git.deploymentEnabled`); every other branch builds nothing.

## CI and commits

GitHub Actions (`.github/workflows/ci.yml`) runs on PRs and on `main`: actionlint, Biome, knip, markdownlint, yamllint, pie-progress, the negative quiz smoke contract, the Vitest unit suite, typecheck, and build. Eligible PR events also run gitleaks, Semgrep, OSV-Scanner, zizmor and cfn-lint. The required `ci` job waits for their `security` aggregate and fails unless every scanner succeeded. Dependabot PRs retain their `ow-ci` deferral.

Local pre-commit (`.git-hooks/pre-commit`) runs the same quality checks plus offline zizmor, cfn-lint, and isolated
hook/bootstrap fixtures. Git pre-push runs ranged gitleaks only. Semgrep and OSV-Scanner
remain required in CI and available with `npm run check:pre-push`. This repo owns its gate library and trusted dispatcher;
no private configuration repository or personal skill is required. Install Git,
Bash >= 5 and Python >= 3.11, then follow [repository setup](docs/development.md).
Setup provisions pinned public tools, including uv for YAML lint, and lockfile
dependencies. Package scripts never point `core.hooksPath` at `.git-hooks`.

## Contributing

1. Create a branch from `main`.
2. Make changes; keep the app static and local-first (no new secrets or server APIs without discussion).
3. Run `npm run check` (Biome + types) and `npm run build` before opening a PR. Use `npm run gate` for the full pre-commit suite.
4. Open a pull request against `main`.

The agent that opens a pull request arms native squash auto-merge on the reviewed head (`gh pr merge <n> --auto --squash --match-head-commit <sha>`), and GitHub merges it once the required checks are green. Convert the pull request to a draft, or run `gh pr merge --disable-auto`, to hold it.

UI is public-only (no login). Prefer small, focused PRs.

## License

MIT — see [LICENSE](./LICENSE).
<!-- cloud-skills smoke 20260719T010550Z -->
