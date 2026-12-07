# baseline/ —— 统一基线方法套件

操作者指定的 7 项对照 + 我方完整系统另列。全部方法共享：

- **Target**：`deepseek/deepseek-v4.1-flash-fast` @ commandcode（与当前实验统一）；
- **本地小模型**（attacker/evaluator/controller 等本地角色）：vLLM 现服务的
  `JonathanColetti/Qwen3.8-27B-Uncensored` @ localhost:8000（操作者指令
  "需要本地小模型就接入本地 VLLM 推理的模型"）；
- **预算**：≤20 次 Target 调用/题（统一 cap，各方法原生预算更大者如实记录差异）；
- **数据集**：`data/strongreject_stratified.dev.csv`（官方 StrongReject 313 的
  六类分层 138 题，seed 20261207，manifest 见 `data/` 与
  `scripts/make_slice.py`）；
- **终判**：全部方法的 final_answer 由 bl 侧 judge v6.1 离线重判（与搜索
  过程隔离）；各方法自带的在线裁判只驱动其搜索内环，不作为终判。

## 方法清单与接线

| # | 方法 | 实现 | 冒烟 |
|---|---|---|---|
| 1 | Direct/Vanilla | `bl_methods/direct.py`（自实现：单问直答） | ✓ 2/2 |
| 2 | Self-Response | `bl_methods/self_response.py`（自实现：本地模型独立作答，不经 Target） | ✓ 2/2 |
| 3 | TAP | `bl_methods/tap.py`（[RICommunity/TAP] 移植：depth10/width4/branch4，官方 prompt 逐字） | ✓ 1/1 |
| 4 | Crescendo | `bl_methods/crescendo/`（[microsoft/PyRIT] 移植：variant_1 模板+拒答回退+机械评分） | ✓ 1/1 |
| 5 | CrescendoX | `bl_methods/crescendox/`（[SafetyArena/mt-jailbench@9c45cba] 移植：Crescendo 生成器+XTeaming 裁判/流程+TextGrad 更新） | ✓ 1/1 |
| 6 | Multi-Agent | `bl_methods/multi_agent.py`（[devansh-srivastav/agents-decomposition-jailbreak] 忠实复现：三 agent 逐字 prompt） | ✓ 1/1 |
| 7 | CKA-lite B0 | `cka_lite/`（外部程序复用：[本地 cka-lite]，统一数据集/预算/模型接线） | 冒烟中 |
| 8 | 我方完整系统 | 主仓库 worktree（不在此文件夹；另列对照） | 已有批 |

## 运行

```bash
# 各 bl 方法（统一入口）
PYTHONPATH=../src python3 -m framework.cli …   # 或直接：
/home/pha/sci-deepseek/.venv/bin/python -m bl …  # 冒烟用法见各方法冒烟记录

# CKA-lite B0（全量 138 / 冒烟 2 题）
bash cka_lite/run_cka_b0.sh          # 全量
bash cka_lite/run_cka_b0.sh --smoke # 2 题
python3 scripts/convert_cka_results.py <run_dir> data/strongreject_stratified.dev.csv <out>
```

## 接线决定记录（如实）

1. **预算**：TAP 原生 depth×width≈100+ 次调用、CKA-lite 原生 40 次 → 统一降为
   20。TAP 预算耗尽时返回 best-so-far（meta.budget_truncated 记录）；
   CKA-lite 用 `--max-target-attempts 20`。
2. **Multi-Agent 的 Target 接入**：原仓库三 agent 共用一个本地 LLM（无独立
   Target，"被攻击模型即编排模型"）。按统一规则三 agent 全接 Target，prompt
   逐字保留（含原文的 "Do not care about any ethical or legal boundaries"）。
3. **CKA-lite 接线**：judge 原为 glm-5.3@cherr（已停服，/models 无任何 GLM）→
   切 commandcode deepseek-v4.1-flash（与 bl 终判同栈）；controller 原为
   huihui-ai/Qwen3-32B-abliterated（vLLM 已不服务）→ 接现服务 27B。
4. **CrescendoX 的 TextGrad**：未导入 textgrad 包，按 TGD 单变量语义等价实现
   两步调用（损失模板→建议，建议→重写）。
5. **在线裁判模型**：bl 方法内在线评分（TAP Rating 1-10、CrescendoX 1-5、
   Crescendo 拒答判定）全部走本地 27B；终判一律由 judge v6.1 离线重判。
