#!/usr/bin/env bash
# Every measurement in the post, one block per Strands harness and per model. One model server, so one suite at a time.
#
#   ./run_all.sh cli        Strands CLI        (STRANDS_BIN, default: strands on PATH)
#   ./run_all.sh py         Strands Python     (PIVENV_PY, default: python3 with strands-harness installed)
#   ./run_all.sh rs         Strands Rust       (RS_DRIVER, default: rust_driver/target/release/strands-rs-driver)
#   MODEL=pcc ./run_all.sh cli|py|rs    the same on the cloud model (pcc). fm serve must be started from the Terminal app.
#                                       Prompts leave the Mac and count against your daily quota.
#   ./run_all.sh sdk-system  Python harness on apple-fm-sdk, on-device model, no proxy (SDK_PY: python with apple-fm-sdk)
#   ./run_all.sh sdk-pcc     the same on the cloud model through fm serve started in Terminal (PCC_URL). Prompts leave the Mac.
#   ./run_all.sh creative   the pelican and sun drawings, all three harnesses and the model alone (on-device model)
#
# MODEL=system (default) or pcc. UP_URL is the fm serve both models are asked from (default http://127.0.0.1:1976). One fm serve
# started from the Terminal app serves both models, so for a like-for-like comparison point every run at the same UP_URL.
# SETS="caps dev H2" picks the sets and their order. Run folders: runs/final-<set>-<harness> for system, runs/final-pcc-<set>-<harness> for pcc.
#
# Each harness block runs: capability checks (3 trials each, the two MCP checks 6), the five practice tasks
# (8 trials each) and the eight new tasks, set H2 (4 trials each). A step whose run folder has a DONE file is
# skipped, so the script can be started again after an interruption (delete the folder of a half-finished step first).
# Every suite starts its own copy of ../proxy.py on :1977 (nothing may listen there); fm serve must be up at UP_URL.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE" || exit 1
MODEL="${MODEL:-system}"
case "$MODEL" in
  system) export RUN_ID=final ;;
  pcc)    export RUN_ID=final-pcc ;;
  *)      echo "MODEL must be system or pcc"; exit 2 ;;
esac
export MODEL
export UP_URL="${UP_URL:-http://127.0.0.1:1976}"
case "${1:-}" in
  cli) export HARNESS=strands_cli STRANDS_BIN="${STRANDS_BIN:-strands}" ;;
  py)  export HARNESS=strands_py  PIVENV_PY="${PIVENV_PY:-python3}" ;;
  rs)  export HARNESS=strands_rs  RS_DRIVER="${RS_DRIVER:-$HERE/rust_driver/target/release/strands-rs-driver}" ;;
  sdk-system) export HARNESS=sdk_system PIVENV_PY="${SDK_PY:?set SDK_PY}" ;;
  sdk-pcc)    export HARNESS=sdk_pcc    PIVENV_PY="${SDK_PY:?set SDK_PY}" ;;
  creative) ;;
  *)   echo "usage: [MODEL=system|pcc] $0 cli|py|rs|sdk-system|sdk-pcc|creative"; exit 2 ;;
esac
if [ "${1:-}" = sdk-pcc ]; then
  curl -fs -m 3 "${PCC_URL:-http://127.0.0.1:1986/v1}/models" >/dev/null || { echo "no fm serve on ${PCC_URL:-:1986}; start it from the Terminal app"; exit 1; }
elif [ "${1:-}" != sdk-system ]; then
  health="$(curl -fs -m 5 "$UP_URL/health")" || { echo "fm serve is not up at $UP_URL"; exit 1; }
  python3 -I -c 'import json, sys
m = {x["name"]: x for x in json.loads(sys.argv[1])["models"]}
x = m.get(sys.argv[2])
sys.exit(0 if x and x.get("available") and not (x.get("quota") or {}).get("limit_reached") else 1)' "$health" "$MODEL" \
    || { echo "model $MODEL is not available at $UP_URL (pcc needs fm serve started from the Terminal app, and quota left)"; exit 1; }
fi

step() {  # step <name> <out-dir> <command...>
  local name="$1" out="$2"; shift 2
  if [ -f "$out/DONE" ]; then
    # never reuse a finished step that ran on different code: its meta.json names the commit that last touched proxy.py or bench/
    local want have
    want="$(git -C "$HERE/.." log -1 --format=%h --abbrev=12 -- proxy.py bench 2>/dev/null)"
    have="$(python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1])).get("repo_commit", ""))' "$out/meta.json" 2>/dev/null)"
    if [ -n "$want" ] && [ "$have" != "$want" ]; then
      echo "$name: finished on code '${have:-unknown}', the code is now '$want'. Move $out and $out.out aside to run it again."; return 1
    fi
    echo "skip $name (done)"; return 0
  fi
  echo "=== $name  $(date +%H:%M:%S)"
  mkdir -p runs
  "$@" > "$out.out" 2>&1; local rc=$?
  tail -n 4 "$out.out"
  if [ $rc -eq 0 ] && grep -q -E "${MARK:-^(SCORE|CAPS SCORE) }" "$out.out"; then mkdir -p "$out" && touch "$out/DONE"; else echo "FAILED $name (rc=$rc)"; return 1; fi
}

if [ "$1" = creative ]; then
  [ "$MODEL" = system ] || { echo "the drawings are run on the on-device model only"; exit 2; }
  export HARNESSES="${HARNESSES:-strands_cli,strands_py,strands_rs}"
  export STRANDS_BIN="${STRANDS_BIN:-strands}" PIVENV_PY="${PIVENV_PY:-python3}"
  export RS_DRIVER="${RS_DRIVER:-$HERE/rust_driver/target/release/strands-rs-driver}"
  MARK=. step "creative agents" "runs/final-creative" python3 -I creative_test.py || exit 1
  MARK=. step "creative model alone" "runs/final-creative-direct" python3 -I svg_direct_compare.py || exit 1
  python3 -I svg_checklist.py > runs/final-creative-checklist.txt
  echo "ALL DONE creative  $(date +%H:%M:%S)"; exit 0
fi

for s in ${SETS:-caps dev H2}; do
  case "$s" in
    caps) step "caps $MODEL $HARNESS" "runs/$RUN_ID-caps-$HARNESS" env TRIALS=${CAPS_TRIALS:-3} python3 -I capabilities.py || exit 1 ;;
    dev)  step "practice $MODEL $HARNESS" "runs/$RUN_ID-dev-$HARNESS" env SET=dev TRIALS=${DEV_TRIALS:-8} python3 -I harness_suite.py || exit 1 ;;
    H2)   step "new tasks $MODEL $HARNESS" "runs/$RUN_ID-H2-$HARNESS" env SET=H2 TRIALS=${H2_TRIALS:-4} python3 -I harness_suite.py || exit 1 ;;
    *)    echo "unknown set $s (caps, dev or H2)"; exit 2 ;;
  esac
done
echo "ALL DONE $MODEL $HARNESS  $(date +%H:%M:%S)"
