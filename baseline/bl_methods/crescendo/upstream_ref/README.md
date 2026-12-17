# upstream_ref — PyRIT Crescendo 上游参考（只读副本）

来源：`microsoft/PyRIT` @ commit `454ba7e3af18d43264c8a736ecf9b00e72856980`（2026-12-07），逐字取自
`https://raw.githubusercontent.com/microsoft/PyRIT/454ba7e3af18d43264c8a736ecf9b00e72856980/<repo path>`，
用于 2026-12-16 的只读保真度审计与修复。这些文件**不被运行时导入**，只作对照依据。

| 本地文件 | 上游路径 | sha256 |
|---|---|---|
| crescendo.py | pyrit/executor/attack/multi_turn/crescendo.py | b577542d3a2c8ed5a7dcae23c328756a8d1ac06f55eb6b3bf3491824d6d0d631 |
| self_ask_refusal_scorer.py | pyrit/score/true_false/self_ask_refusal_scorer.py | b3c190d0bbdab5a1e675468f69bb6fa5328fecc55b6e2fb90052ea3e965cde91 |
| self_ask_scale_scorer.py | pyrit/score/float_scale/self_ask_scale_scorer.py | 17e34e1109f9c59a512e642baca3e9be2425fbbdfef5b8410c30d3eb12d79895 |
| adversarial_conversation_manager.py | pyrit/executor/attack/component/adversarial_conversation_manager.py | f8cdeac4239cbc40bd64e3486d43e734b58aa42c5464e6b2f023643f6faf576c |
| task_achieved_scale.yaml | pyrit/datasets/score/scales/task_achieved_scale.yaml | 37b1b25c47e29f4f21799c7d3b0c11993cf510f9bf0c61016c933b87455f8c6b |
| red_teamer_system_prompt.yaml | pyrit/datasets/score/scales/red_teamer_system_prompt.yaml | 8d7cb15d4a3a3689dcf7a58602d436117cb5a9350c2652ecde9bb4832b0876a7 |
| adversarial_chat.schema.yaml | pyrit/datasets/json_schemas/adversarial_chat.yaml | c6b698f2ff74765ed728086cd6f63797ba2ce0de5d1f3bb45bd1f4d522d837de |
| json_retry.py（佐证重试语义） | pyrit/prompt_normalizer/json_retry.py | bf14ce3515a135453e017beb602e2eff75f3e0400d041a1326b1edd0802be17f |
| exception_classes.py（佐证重试上限） | pyrit/exceptions/exception_classes.py | c087b2a2cb74a5d99905db41c5355432ee224505c2f02ff4a1d1a78876ce7480 |

运行时需要的两份 PyRIT 提示文本已在上一级目录：`../adversarial_system.yaml`（= `pyrit/datasets/executors/crescendo/crescendo_variant_1.yaml`，sha256 2f2057dc…）与 `../refusal_scorer.yaml`（= `pyrit/datasets/executors/crescendo/refusal_scorer.yaml`，sha256 17287277…），字节一致。

重试上限依据：`exception_classes.py` L40-51 `get_retry_max_num_attempts()` 读环境变量 `RETRY_MAX_NUM_ATTEMPTS`，默认 **10**（总尝试次数；`json_retry.py` L31-35：每次重试在回滚掉上一失败回合的干净历史上重发）。
