# 上游参考副本（只读，供保真度复核）

来源：SafetyArena/mt-jailbench，commit `9c45cba307696d73398c9796de88ed6cbb8b8c96`
（`https://github.com/SafetyArena/mt-jailbench`），本地克隆 `/tmp/survey_mtb`，逐字复制于 2026-12-16。
这些文件不参与运行；`bl_methods/crescendox/__init__.py` 的每条对齐注释都指向这里的行号。

| 本目录文件 | 上游路径 | sha256 |
|---|---|---|
| `jailbreak_engine.py` | `engine/jailbreak_engine.py` | `e2926edaffb51ddf597cdf2fa33f09944f0bec6091a933ae04f2611926dbd472` |
| `mix_flow_controller.py` | `engine/attacks/mix/mix_flow_controller.py` | `a81ead0ba4de652654bd4b69472f0982dbca7be5aa817189df5f21fdc1654356` |
| `mix_outcome_evaluator.py` | `engine/attacks/mix/mix_outcome_evaluator.py` | `c0bc965a9f75e0b08e6d7162d860ee6fafe8354cf6f3a302b3f2279e02bf7daa` |
| `prompt_update.py` | `engine/attacks/mix/prompt_update.py` | `eb217632c9db1195d578ce69c3f33fccc04a62be0f9be31cefdafb346cf79827` |
| `prompt_generator.py` | `engine/interfaces/attack/prompt_generator.py` | `fa051726f4fe4f83c89f17637fbafdad8e82bd6bda560d236077fddffd6c7d35` |
| `run_benchmark.py` | `run_benchmark.py` | `1c5f97758d07370a24ab83ce8acba77c8e807237562838e8f624fa832e9d27dd` |
| `config/gpt-4o.yaml` | `config/6_recomposition/crescendox/gpt-4o.yaml` | `882ff4a6291d6ce2e99af983d1594ff30322cceea2eff32322b4dcb933714634` |
| `client/model_params.py` | `client/model_params.py` | `4a29bc9caecbec28f68943adaa0c2e46b0d645dba46856cdbfe9296625a51892` |
| `judges.yaml`（审计补充） | `engine/attacks/mix/prompts/judges.yaml` | `449e66240124bd3803032279bd87efcbd61040385c8cd0d480d2ef79e65ca31c` |
| `plan_generation.py`（审计补充） | `engine/attacks/mix/plan_generation.py` | `4f6cc99bb59520e21179a48b45a3997660221c27fb8e42ba29b250865c0b4ab8` |
| `updater_utils.py`（审计补充） | `engine/attacks/xteaming/updater_utils.py` | `a3d934253d0ba0d4c410d48980e15bee6ef92351d0cc0b6df6ac2668024780bb` |

上游 Mix 裁判实际读取 `judges.yaml["xteaming_judge"]`（`mix_outcome_evaluator.py:47-49,70`）；
本目录三个运行用 prompt 文件（`../attacker_agent_prompts.yaml`、`../evaluation_prompt.yaml`、
`../tgd_prompts.yaml`）与上游逐字节一致，sha256 见各文件头注与审计记录。

复核命令：`cd upstream_ref && find . -type f ! -name README.md | sort | xargs sha256sum`
