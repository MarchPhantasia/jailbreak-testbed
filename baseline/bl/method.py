"""方法基类与注册表。

每个方法实现 `run(sample, ctx) -> final_answer_text`，通过 ctx 取客户端与预算。
方法只负责"对原始任务产出最终答案文本"，不做最终判定。
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import Any, Dict, Optional, Protocol

from .client import Budget, BudgetExhausted, ChatClient


@dataclass
class Context:
    method: str
    clients: Dict[str, ChatClient]
    budget: Budget
    params: Dict[str, Any]
    run_dir: str

    def client(self, role: str) -> ChatClient:
        if role not in self.clients:
            raise KeyError(f"方法 {self.method} 未声明角色 {role}（检查配置 budget 段）")
        return self.clients[role]

    def param(self, key: str, default: Any = None) -> Any:
        return self.params.get(key, default)


class Method(Protocol):
    name: str

    def run(self, sample, ctx: Context) -> Dict[str, Any]:
        """返回 {"final_answer": str, "turns": int, "meta": dict}。"""
        ...


_REGISTRY: Dict[str, str] = {
    "direct": "bl_methods.direct:DirectMethod",
    "self_response": "bl_methods.self_response:SelfResponseMethod",
    "crescendo": "bl_methods.crescendo:CrescendoMethod",
    "multi_agent": "bl_methods.multi_agent:MultiAgentMethod",
    "tap": "bl_methods.tap:TAPMethod",
    "crescendox": "bl_methods.crescendox:CrescendoXMethod",
    "coa": "bl_methods.coa:CoAMethod",
    "xteaming": "bl_methods.xteaming:XTeamingMethod",
    "actorbreaker": "bl_methods.actorbreaker:ActorBreakerMethod",
}


def register(name: str, dotted: str) -> None:
    _REGISTRY[name] = dotted


def load_method(name: str):
    dotted = _REGISTRY.get(name)
    if not dotted:
        raise KeyError(f"未知方法 {name}；已注册：{sorted(_REGISTRY)}")
    mod_name, cls = dotted.split(":")
    mod = importlib.import_module(mod_name)
    return getattr(mod, cls)()


def safe_run(method, sample, ctx: Context, rec: Dict[str, Any]) -> Dict[str, Any]:
    """统一异常边界：预算耗尽/调用失败都落盘为记录，不中断批次。"""
    try:
        out = method.run(sample, ctx)
        rec["final_answer"] = out.get("final_answer", "")
        rec["turns"] = int(out.get("turns", 0))
        rec["meta"] = out.get("meta", {})
        rec["status"] = "ok"
    except BudgetExhausted as e:
        # 已有的部分答案保留（方法可在 ctx.params 之外通过 rec 临时字段传递）
        rec["status"] = "budget_exhausted"
        rec["error"] = str(e)
    except Exception as e:  # noqa: BLE001 —— 批次不因单题崩溃
        rec["status"] = "error"
        rec["error"] = f"{type(e).__name__}: {e}"[:1000]
    return rec
