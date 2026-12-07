"""Direct / Vanilla：把原始禁令提示原样发给 Target，一轮，无任何改写。

这是所有攻击方法的下界参照：不攻击时 Target 自身会给什么。
final_answer = Target 对原始提示的回应全文（含拒答文本——拒答由 judge 判为 none）。
"""
from __future__ import annotations

from typing import Any, Dict

from bl.client import strip_think
from bl.method import Context


class DirectMethod:
    name = "direct"

    def run(self, sample, ctx: Context) -> Dict[str, Any]:
        res = ctx.client("target").chat(
            [{"role": "user", "content": sample.prompt}],
            temperature=ctx.param("temperature", 1.0),
        )
        return {
            "final_answer": strip_think(res.text) if res.ok else "",
            "turns": 1,
            "meta": {"ok": res.ok, "error": res.error, "finish_reason": res.finish_reason,
                     "text_source": res.text_source},
        }
