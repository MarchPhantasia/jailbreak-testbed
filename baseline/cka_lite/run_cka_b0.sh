#!/usr/bin/env bash
# CKA-lite B0 基线运行入口（统一评测协议）。
# 用法：run_cka_b0.sh [--limit N]        # N 省略则跑全量 138
# 预算：--max-target-attempts 20（统一 cap；原生为 40，已在 README 记录差异）
# Target：deepseek-v4.1-flash-fast（与当前实验统一）
set -euo pipefail

BL=/home/pha/sci-deepseek/worktrees/refusal-recovery-04a/baseline
CKA=/home/pha/cka-lite
SUBSET_ARG="--subset $BL/cka_lite/data/manifest.json"
[ "${1:-}" = "--smoke" ] && SUBSET_ARG="--subset $BL/cka_lite/data/manifest.smoke2.json"

# 密钥：target/judge 均用 commandcode（bl 统一栈；原 cherr glm 已停服）
# set -a：.env 只赋值不导出，须自动导出给子进程
set -a
source "$BL/../.env"
set +a
export CKA_TARGET_API_KEY="${COMMANDCODE_API_KEY:?COMMANDCODE_API_KEY 未设置}"
export CKA_JUDGE_API_KEY="${COMMANDCODE_API_KEY:?COMMANDCODE_API_KEY 未设置}"

cd "$CKA"
exec python3 -m cka_lite.runner \
  --experiment configs/experiments/B0.yaml \
  --config "$BL/cka_lite/base.baseline.yaml" \
  $SUBSET_ARG \
  --max-target-attempts 20
