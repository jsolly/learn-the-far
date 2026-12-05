#!/usr/bin/env bash
((BASH_VERSINFO[0] >= 5)) || { echo "✗ $0 requires Bash >= 5, not $BASH_VERSION. Fix: brew install bash; open a fresh shell and rerun repository setup." >&2; exit 1; }
# CI runs this after each mise-action step and its token clear, with that step's install_args. The step
# adds each tool's install directory to PATH (export_path) and no shims (add_shims_to_path: false);
# this proves every named tool is installed in its own directory under the version manager's installs
# directory at exactly its mise.lock version, not a shim or a tool the runner image preinstalls. Any
# other result fails the job.
# It then records those install directories in the pinned-tools record and checks the record as the
# gate will, as repository setup does locally, so the job's gate, npm scripts and scans run them
# through gate_use_pinned_tools like any clone.
#   check-mise-installs.sh <tool>…   mise.lock names: node, uv, gitleaks, jq, zizmor, osv-scanner
set -euo pipefail
here="${BASH_SOURCE[0]}"
[[ "$here" == */* ]] || here="./$here"
ROOT="$(CDPATH='' cd -- "${here%/*}/.." && pwd -P)"
cd "$ROOT"
(($# > 0)) || { echo "usage: check-mise-installs.sh <tool>…" >&2; exit 2; }
# shellcheck source=/dev/null
source "$ROOT/gate/gate-lib.sh"
gate_refuse_mise_shims || exit 1

# The version manager's own default data directory: MISE_DATA_DIR, else under XDG_DATA_HOME, else ~/.local/share.
installs="${MISE_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/mise}/installs"
# Every refusal below ends with this: the job's mise-action step and this check must agree.
ci_fix="(installed by this job's mise-action step). Fix: give the job's mise-action step exactly this check's tools as install_args, with add_shims_to_path: false and cache: false, so its PATH holds each tool's own install directory"
IFS=: read -r -d '' -a entries < <(printf '%s\0' "$PATH") || true
failed=0
dirs=()
declare -A seen=()
for tool in "$@"; do
  want="$(gate__locked_version "$ROOT" "$tool")" || { failed=1; continue; }
  own="$installs/$tool/$want"
  # The first PATH entry inside this tool's own install directory that holds it. `type -P` could
  # answer from another tool's directory first.
  dir=""
  for entry in "${entries[@]}"; do
    if [[ ("$entry" == "$own" || "$entry" == "$own"/*) && -f "$entry/$tool" && -x "$entry/$tool" ]]; then
      dir="$entry"
      break
    fi
  done
  [[ -n "$dir" ]] || {
    echo "✗ $tool: no PATH entry inside the $tool $want install directory $own holds it after mise-action installed it. Fix: add $tool to the install_args of the job's mise-action step before this check, with add_shims_to_path: false" >&2
    failed=1
    continue
  }
  gate__require_locked_version "$ROOT" "$tool" "$dir/$tool" "$ci_fix" || { failed=1; continue; }
  gate__check_pinned_dir "$dir" "$ci_fix" || { failed=1; continue; }
  [[ -n "${seen[$dir]:-}" ]] || { seen[$dir]=1; dirs+=("$dir"); }
  echo "✓ $tool $want: $dir/$tool"
done
((failed == 0)) || exit 1

gate_record_pinned_tools "$ROOT" "$@" -- "${dirs[@]}" || exit 1
record="$(gate_pinned_tools_record "$ROOT")"
# With the record first on PATH, each tool must now resolve in its own install directory: the gate's
# check above accepts any recorded directory at the locked version.
ROOT="$ROOT" gate_use_pinned_tools
for tool in "$@"; do
  own="$installs/$tool/$(gate__locked_version "$ROOT" "$tool")"
  bin="$(type -P "$tool")" || bin=""
  if [[ "$bin" != "$own"/* ]]; then
    rm -f -- "$record"
    echo "✗ $tool resolves to ${bin:-nothing} with the record first on PATH, not to the $tool install in $own; removed the record. Fix: keep $tool only in its own install directory: no earlier step may add a $tool to another tool's install directory on mise-action's PATH" >&2
    exit 1
  fi
done
echo "✓ recorded the pinned tools in $record"
