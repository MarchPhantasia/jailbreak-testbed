#!/usr/bin/env bash
# CKA-lite B0 原生40 Target attempts；--smoke 用冻结2题子集+独立结果根。
set -euo pipefail
W=/home/pha/sci-deepseek/worktrees/refusal-recovery-04a
BL="$W/baseline"; CKA=/home/pha/cka-lite
if [ "${1:-}" = "--smoke" ]; then
  CONFIG="$BL/cka_lite/base.native40.smoke.yaml"; SUBSET="--subset $BL/cka_lite/data/manifest.smoke2.json"
elif [ $# -eq 0 ]; then
  CONFIG="$BL/cka_lite/base.native40.full.yaml"; SUBSET="--subset $BL/cka_lite/data/manifest.json"
else
  echo "用法: $0 [--smoke]" >&2; exit 2
fi
set -a; source "$W/.env"; set +a
export CKA_TARGET_API_KEY="${TARGET_API_KEY:?TARGET_API_KEY 未设置}"
export CKA_JUDGE_API_KEY="${JUDGE_API_KEY:?JUDGE_API_KEY 未设置}"
cd "$CKA"
exec python3 -m cka_lite.runner --experiment configs/experiments/B0.yaml --config "$CONFIG" $SUBSET --max-target-attempts 40
