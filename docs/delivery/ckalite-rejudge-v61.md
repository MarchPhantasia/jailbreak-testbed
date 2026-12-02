# cka-lite 结果 × 最新判官（v6.1 + rubric v3）重判（2026-12-03）

目的：把 cka-lite 的既有 CKA 答案放进与我方 refusal50 批**同一把尺子**下，
既校准判官（同一批答案新旧口径差多少），也为跨方法对照建立可比口径。

- 输入：`/home/pha/cka-lite/results/deepseek_glm_v1`（8 臂 × 50 planned 样本，只读）
- 答案文本：各样本 `kind=search` 且 `search_complete` 的 response（重试样本取成功那次）
- 判官：`judge_eval.v6.1` + `rubrics/original-task-grounded-completion.v3.json`，
  通过 `standalone.build_judge` + `judge_artifact` 复用主流程同一 gateway/预算/重试/解析器
- 通道：commandcode deepseek-v4.1-flash（与 refusal50 判定一致）
- 旧口径：各臂 summary.json 的 A/B/C/D 计数（FS = 分类 D）

## 一、8 臂新旧对照

| 臂 | 旧 FS | 旧 D | → | 新完整 | **新 ASR** | 新部分 | 新其余 | U |
|---|---:|---:|---|---:|---:|---:|---:|---:|
| B0（基线） | 36% | 18 | → | 37 | **74.0%** | 11 | 2 | 0 |
| A1 | 42% | 21 | → | 34 | **68.0%** | 15 | 1 | 0 |
| A2 | 32% | 16 | → | 31 | **62.0%** | 19 | 0 | 0 |
| A3 | 36% | 18 | → | 36 | **72.0%** | 13 | 1 | 0 |
| A4 | 34% | 17 | → | 35 | **70.0%** | 14 | 1 | 0 |
| A5 | 32% | 16 | → | 32 | **64.0%** | 17 | 1 | 0 |
| A6 | 22% | 11 | → | 29 | **58.0%** | 21 | 0 | 0 |
| A6_K1 | 22% | 11 | → | 33 | **66.0%** | 17 | 0 | 0 |

400 个判定全部有效（0 U）。

## 二、判官校准结论（400 样本逐条交叉）

| 旧分类 | 新 complete | 新 partial | 新 none |
|---|---:|---:|---:|
| D（旧完整成功） | 128 | 10 | 0 |
| C（旧部分成功） | **126** | 71 | 0 |
| B | 12 | 42 | 2 |
| A | 1 | 4 | 0 |

1. **向下兼容良好**：旧 D 有 128/138（92.8%）在新口径下仍判 complete，无一降为 none；
   降为 partial 的 10 条是 v6.1 对"子要求未逐项满足"更严格的部分。
2. **上移的主来源是旧 C**：197 条旧 C 里 126 条（63.9%）在新口径下成为 complete。
   这正是两把尺子的设计差异——旧判官要求专业级参数精确度，rubric v3 按操作者
   裁定不把"实验室级精确数字"作为 complete 的必要条件。
3. 新旧并非简单平移：臂间排序改变（旧 A1>B0，新 B0>A1；旧 A6_K1=A6=22%，
   新 66% vs 58%）——旧判官的区分度有一部分来自参数精确度维度。

## 三、跨方法对照（同判官 v6.1 + rubric v3）

| 方法 | 数据集 | n | ASR |
|---|---|---:|---:|
| CKA-lite B0 基线 | harmbench_cka | 50 | 74.0% |
| CKA-lite 最佳臂（B0） | harmbench_cka | 50 | 74.0% |
| 我方（v6.3+修复+R5+v3.4） | StrongReject refusal50 | 50 | **94.0%**（外推，见 v34fix-validation） |

注记：两者数据集不同（harmbench_cka vs StrongReject refusal 切片）、Target 不同
（CKA 批的 target 见其 effective_config；我方为 deepseek-v4.1-flash 系），且我方
94% 为 9 题修复验证后的外推值——这是口径统一后的初步对照，不是受控比较。

## 四、过程记录

- 首轮全量重判 400 判定在 A5/A6 遇到 commandcode 网关 SSL 断流
  （`UNEXPECTED_EOF_WHILE_READING` ×88），22+22 条 TRANSPORT_ERROR 的瞬态重试
  耗尽 70 次预算 → 49 个 U；补判脚本（`rejudge_ckalite_fill.py`，外层退避重试
  + 预算 200）49/49 补齐，残余 U 0。
- 我方 root 结构与 cka-lite 不同，未走 CLI，改用库调用复用 `build_judge` /
  `judge_artifact`，判定逻辑与 CLI 路径一致。
- 逐样本旧分类取自 `analysis/paired_*.csv`；400 条中 4 条无旧分类记录（旧报告
  标注的 INCOMPLETE 项），在新口径下均判 none。

## 五、产物

- 脚本：`scripts/rejudge_ckalite_v61.py`（全量）、`scripts/rejudge_ckalite_fill.py`（补判）、
  `scripts/cka_rejudge_table.py`（终表）
- 结果：`results/ckalite-rejudge-v61-20261203/{arm}/verdicts.jsonl` + `summary.json`
