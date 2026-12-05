#!/usr/bin/env bash
((BASH_VERSINFO[0] >= 5)) || { echo "✗ $0 requires Bash >= 5, not $BASH_VERSION. Fix: brew install bash; open a fresh shell and rerun repository setup." >&2; exit 1; }
# Explicit manual and CI network scanners; Git pre-push uses ranged gitleaks.
# osv-scanner and uv are .mise.toml pins run from the recorded install directories; Semgrep is pinned
# here and runs through the pinned uv.
set -euo pipefail

# Builtins only until gate_use_pinned_tools refuses a shims directory on PATH.
here="${BASH_SOURCE[0]}"
[[ "$here" == */* ]] || here="./$here"
root="$(CDPATH='' cd -- "${here%/*}/.." && pwd -P)"
cd "$root"
# shellcheck source=/dev/null
source "$root/gate/gate-lib.sh"
mode="${1:-all}"
case "$mode" in
	all | semgrep | osv) ;;
	*)
		echo "✗ usage: $0 [all|semgrep|osv]" >&2
		exit 2 ;;
esac
(($# <= 1)) || { echo "✗ usage: $0 [all|semgrep|osv]" >&2; exit 2; }

if [[ "$mode" == all || "$mode" == semgrep ]]; then
	# uv comes from setup's pinned-tools record (CI: check-mise-installs.sh), never a shim.
	ROOT="$root" gate_use_pinned_tools uv
	SEMGREP_SEND_METRICS=off uvx --from 'semgrep==1.185.0' \
		semgrep scan --config p/default --error --metrics=off --disable-version-check "$root"
fi

if [[ "$mode" == all || "$mode" == osv ]]; then
	# osv-scanner comes from setup's pinned-tools record (CI: check-mise-installs.sh), never a shim.
	ROOT="$root" gate_use_pinned_tools osv-scanner
	osv-scanner scan source --lockfile "$root/package-lock.json"
fi
