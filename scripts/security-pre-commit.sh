#!/usr/bin/env bash
((BASH_VERSINFO[0] >= 5)) || { echo "✗ $0 requires Bash >= 5, not $BASH_VERSION. Fix: brew install bash; open a fresh shell and rerun repository setup." >&2; exit 1; }
# Offline commit scanners: zizmor (no GitHub API) and cfn-lint. No AWS credentials.
# zizmor and uv are .mise.toml pins run from the recorded install directories; cfn-lint is pinned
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
	all | zizmor | cfn-lint) ;;
	*)
		echo "✗ usage: $0 [all|zizmor|cfn-lint]" >&2
		exit 2 ;;
esac

if [[ "$mode" == all || "$mode" == zizmor ]]; then
	# zizmor comes from setup's pinned-tools record (CI: check-mise-installs.sh), never a shim.
	ROOT="$root" gate_use_pinned_tools zizmor
	zizmor --offline --color never "$root"
fi

if [[ "$mode" == all || "$mode" == cfn-lint ]]; then
	# uv comes from setup's pinned-tools record (CI: check-mise-installs.sh), never a shim.
	ROOT="$root" gate_use_pinned_tools uv
	templates=()
	while IFS= read -r -d '' file; do
		if grep -q 'AWSTemplateFormatVersion' "$file"; then
			templates+=("$file")
		fi
	done < <(git ls-files -z -- '*.json' '*.yml' '*.yaml')
	if [[ ${#templates[@]} -eq 0 ]]; then
		echo "✗ no tracked CloudFormation templates found" >&2
		exit 1
	fi
	uvx --from 'cfn-lint==1.60.0' cfn-lint --format parseable "${templates[@]}"
fi
