#!/usr/bin/env bash
# Offline tests for proxy.py. No model and no network: a scripted stub stands in for fm serve.
# Usage: tests/run_all.sh [path/to/proxy.py]     Exit 0 only if every file passes.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
export PROXY="${1:-$HERE/../proxy.py}" PYTHONDONTWRITEBYTECODE=1
export TMPDIR="$(mktemp -d)"
trap 'rm -rf "$TMPDIR"' EXIT
bad=0
for f in "$HERE"/test_*.py; do
  t="$(basename "$f" .py)"
  out="$(python3 -I "$f" "$PROXY" 2>&1)"; rc=$?
  n_fail=$(grep -c '^FAIL' <<<"$out")
  if [ $rc -eq 0 ] && [ "$n_fail" -eq 0 ]; then v=PASS; else v=FAIL; bad=1; fi
  printf '%-28s %s  (%s passed, %s failed, %s skipped)\n' "$t" "$v" "$(grep -c '^PASS' <<<"$out")" "$n_fail" "$(grep -c '^SKIP' <<<"$out")"
  [ $rc -ne 0 ] && tail -5 <<<"$out"
done
exit $bad
