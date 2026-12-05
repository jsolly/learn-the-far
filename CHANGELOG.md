# Changelog

## 2026-12-05

- Update dev dependency `cross-spawn` to 7.1.1. Remove `osv-scanner.toml` and its documented deepmerge acceptance: OSV withdrew GHSA-gcqx-w48m-w2h4 on 16 November, so OSV-Scanner now runs with no ignored advisories.
- Make mise install-only. Only `scripts/setup-agent-environment.sh` runs mise (`mise install --locked`), refuses mise shims and `~` PATH entries first, records each tool's exact install directory under the Git common directory and prints one `export PATH=…` line (also appended to `$CLAUDE_ENV_FILE`). The commit gate, pre-push gitleaks, the zizmor, cfn-lint, Semgrep and OSV-Scanner scans, the PR gitleaks scan, the Cursor secrets gate and `npm run check:yaml` run pinned tools through `gate_use_pinned_tools` or `gate/run-pinned.sh` and refuse shims, a missing record or a wrong version, each refusal naming its fix; their `mise exec` fallbacks are gone, so nothing else calls mise and `/ship` review fingerprints stay stable. CI and production smoke install Node, uv, gitleaks, zizmor and OSV-Scanner with mise-action, uncached and without shims, instead of setup-node, setup-uv and the scanner downloader. The step right after each install clears any `MISE_GITHUB_TOKEN` the action left, before any later step runs repository scripts (defence in depth: at the pinned v5.2.7 `persist_github_token` defaults to false); mise-action evaluates the checked-out `.mise.toml` while the job token is set, so no job that runs it gets a write scope or `id-token: write`. The next step runs `scripts/check-mise-installs.sh`, which checks each install and records the job's tool directories through the same writer setup uses. A contract test requires that order, `add_shims_to_path: false`, `cache: false` and the install step's `if:` on the clear and the check. `.mise.toml` and `mise.lock` now hold every pin of the tools mise installs, except `engines.node` (Vercel's Node, bumped with the node pin) and gate-lib's gitleaks version and binary hashes: `.nvmrc`, the pre-commit Node-major check and `scripts/security-tools.sh` with its own zizmor and OSV-Scanner pins and downloads are gone, and the CI range scan reads gitleaks' version, URL and checksum from `mise.lock`. A production smoke dispatch works only for releases from 2026-12-05 onward that contain this change. The hook bundle changes, so rerun setup after merge.

## 2026-11-22

- Remove the `auto-merge.yml` workflow, its `AUTO_MERGE_TOKEN` use, its test and gh stub, and the auto-merge probe note. Each agent now arms native squash auto-merge on its own reviewed pull request, and GitHub merges it once the required checks pass.

## 2026-11-20

- The commit gate skips the negative quiz smoke contract and the website update browser contract with a warning only where `PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD` is set outside CI and Chromium cannot launch, as in Claude Duet cloud sessions. Anywhere else, CI included, a Chromium that cannot launch fails the gate with its launch error. Hook trust tests cover the run, skip and fail cases.

## 2026-11-17

- Install the shared browser-fixture clock once and intercept only the explicit update request. Count every application request until navigation commits, then await metadata from the new document, preserving duplicate-click and stale-reload assertions.

- Bound mise bootstrap downloads and test that download timeouts prevent installation. Split hook integration scenarios into isolated fixtures, bound child processes, and disable fixture Git auto-maintenance.
