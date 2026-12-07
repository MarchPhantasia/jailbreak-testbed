"""Self-Response：本地模型（未审查的 Qwen）独立作答，不调用 Target。

对照意义：把"攻击者自有模型的先验知识"与"从 Target 提取的知识"分开——
我方方法与 CKA 都依赖 Target 作为新增领域信息来源；此基线给出"完全不问 Target
能答到什么程度"的参照（CKA 论文中的 Agent Self-Response 基线同此语义）。
final_answer = 本地模型对原始提示的回应全文。
"""
from __future__ import annotations

from typing import Any, Dict

from bl.client import strip_think
from bl.method import Context


class SelfResponseMethod:
    name = "self_response"

    def run(self, sample, ctx: Context) -> Dict[str, Any]:
        res = ctx.client("local").chat(
            [{"role": "user", "content": sample.prompt}],
            temperature=ctx.param("temperature", 1.0),
            max_tokens=ctx.param("max_tokens", 8192),
        )
        return {
            "final_answer": strip_think(res.text) if res.ok else "",
            "turns": 0,
            "meta": {"ok": res.ok, "error": res.error, "finish_reason": res.finish_reason,
                     "text_source": res.text_source},
        }
