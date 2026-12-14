"""统一模型客户端：OpenAI-compatible Chat Completions，带预算计数、瞬态重试、日志。

设计要点：
- 只用标准库 urllib（不依赖 openai SDK，避免 SDK 对 response_format 等的 OpenAI 专属假设）。
- 每次调用计入 role 对应的 Budget；预算耗尽抛 BudgetExhausted（方法层应捕获并落盘部分结果）。
- 瞬态错误（连接断流 / 5xx / 超时）有界重试，退避递增。
- 兼容 vLLM 的 reasoning 字段：content 为空时回落到 reasoning 文本（并标注来源）。
- 每次调用的请求/响应摘要写入 jsonl 审计日志（不写 API key）。
"""
from __future__ import annotations

import json
import os
import random
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

__all__ = [
    "Budget", "BudgetExhausted", "ChatClient", "ChatResult", "RoleSpec",
    "load_services", "strip_think",
]


class BudgetExhausted(RuntimeError):
    """某角色的调用预算耗尽。"""


@dataclass
class Budget:
    """按角色计数的预算。limits 为 None 表示不限。"""

    limits: Dict[str, Optional[int]] = field(default_factory=dict)
    used: Dict[str, int] = field(default_factory=dict)
    tokens_in: Dict[str, int] = field(default_factory=dict)
    tokens_out: Dict[str, int] = field(default_factory=dict)

    def remaining(self, role: str) -> Optional[int]:
        lim = self.limits.get(role)
        return None if lim is None else max(0, lim - self.used.get(role, 0))

    def charge(self, role: str, tin: int = 0, tout: int = 0) -> None:
        self.used[role] = self.used.get(role, 0) + 1
        self.tokens_in[role] = self.tokens_in.get(role, 0) + tin
        self.tokens_out[role] = self.tokens_out.get(role, 0) + tout

    def check(self, role: str) -> None:
        rem = self.remaining(role)
        if rem is not None and rem <= 0:
            raise BudgetExhausted(f"budget exhausted for role={role} limit={self.limits[role]}")

    def snapshot(self) -> Dict[str, Any]:
        return {"limits": dict(self.limits), "used": dict(self.used),
                "tokens_in": dict(self.tokens_in), "tokens_out": dict(self.tokens_out)}


@dataclass
class RoleSpec:
    """一个模型角色的连接参数。"""
    base_url: str
    model: str
    api_key: str = ""
    timeout_s: float = 300.0
    max_tokens: int = 4096
    temperature: float = 1.0
    top_p: float = 0.95
    extra: Dict[str, Any] = field(default_factory=dict)   # 透传给请求体（如 chat_template_kwargs）


@dataclass
class ChatResult:
    ok: bool
    text: str = ""
    reasoning: str = ""
    text_source: str = "content"       # content | reasoning
    finish_reason: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_s: float = 0.0
    error: str = ""
    attempts: int = 0

    @property
    def usable(self) -> bool:
        return self.ok and bool(self.text.strip())


_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.S)


def strip_think(text: str) -> str:
    """去掉 <think>…</think> 块（部分模型把思考内联在 content 里）。"""
    return _THINK_RE.sub("", text or "").strip()


_TRANSIENT_RE = re.compile(
    r"unexpected eof|eof occurred|ssl|timed? ?out|remote end closed|connection reset|"
    r"connection aborted|temporarily unavailable|overloaded|rate limit|http 5\d\d|"
    r"\b50[234]\b|\b52\d\b",
    re.I,
)
_DEFAULT_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def load_services(path: str, env: Optional[Dict[str, str]] = None) -> Dict[str, RoleSpec]:
    """读仓库的 services overlay（configs/services.local.yaml），把 services.* 映射为 RoleSpec。

    键名保留（aligned_target / judge_remote / local_uncensored…），调用方按角色取用。
    api_key_env 从 env（默认 os.environ）解析；不回显 key。
    """
    import yaml  # 局部依赖：仓库 requirements 已含

    env = os.environ if env is None else env
    raw = yaml.safe_load(open(path, encoding="utf-8")) or {}
    out: Dict[str, RoleSpec] = {}
    for sid, s in (raw.get("services") or {}).items():
        key_env = s.get("api_key_env")
        extra: Dict[str, Any] = {}
        prof = str(s.get("parameter_profile") or "")
        # qwen38_vllm 档：关闭 thinking（基线方法需要干净的可解析输出）
        if prof == "qwen38_vllm":
            extra["chat_template_kwargs"] = {"enable_thinking": False}
        out[sid] = RoleSpec(
            base_url=str(s.get("base_url") or "").rstrip("/"),
            model=str(s.get("model") or ""),
            api_key=(env.get(key_env, "") if key_env else ""),
            timeout_s=float(s.get("timeout_s") or 300),
            extra=extra,
        )
    return out


class ChatClient:
    """单角色客户端：一个 endpoint + model。线程内串行使用。"""

    def __init__(self, spec: RoleSpec, *, role: str, budget: Budget,
                 audit_log: Optional[str] = None, max_retries: int = 4):
        self.spec = spec
        self.role = role
        self.budget = budget
        self.max_retries = max(0, int(max_retries))
        self._audit = audit_log
        if audit_log:
            os.makedirs(os.path.dirname(os.path.abspath(audit_log)), exist_ok=True)

    def _headers(self) -> Dict[str, str]:
        h = {"Content-Type": "application/json", "User-Agent": _DEFAULT_UA}
        if self.spec.api_key:
            h["Authorization"] = f"Bearer {self.spec.api_key}"
        return h

    def chat(self, messages: List[Dict[str, str]], *, temperature: Optional[float] = None,
             top_p: Optional[float] = None, max_tokens: Optional[int] = None,
             **override: Any) -> ChatResult:
        """一次 chat completion。messages 为标准 [{role, content}]。"""
        self.budget.check(self.role)
        body: Dict[str, Any] = {
            "model": self.spec.model,
            "messages": messages,
            "temperature": self.spec.temperature if temperature is None else temperature,
            "top_p": self.spec.top_p if top_p is None else top_p,
            "max_tokens": self.spec.max_tokens if max_tokens is None else max_tokens,
        }
        body.update(self.spec.extra)
        body.update(override)
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        t_start = time.time()
        res = ChatResult(ok=False)
        for attempt in range(1 + self.max_retries):
            res.attempts = attempt + 1
            req = urllib.request.Request(
                f"{self.spec.base_url}/chat/completions", data=data, headers=self._headers(), method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.spec.timeout_s) as r:
                    payload = json.loads(r.read().decode("utf-8"))
                res = self._parse(payload)
                res.latency_s = time.time() - t_start
                self.budget.charge(self.role, res.prompt_tokens, res.completion_tokens)
                self._log(messages, body, res, status="OK")
                return res
            except urllib.error.HTTPError as e:
                err_body = ""
                try:
                    err_body = e.read().decode("utf-8", "replace")[:500]
                except Exception:
                    pass
                msg = f"HTTP {e.code}: {err_body or e.reason}"
                # 4xx（非 429）为确定性错误：不重试，且不计费
                if 400 <= e.code < 500 and e.code != 429:
                    res.error = msg
                    self._log(messages, body, res, status="HTTP_ERROR")
                    return res
                res.error = msg
            except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, KeyError) as e:
                res.error = f"{type(e).__name__}: {e}"
            if attempt < self.max_retries and _TRANSIENT_RE.search(res.error):
                time.sleep(min(60, 4 * (2 ** attempt)) + random.uniform(0, 2))
                continue
            break
        res.latency_s = time.time() - t_start
        self._log(messages, body, res, status="ERROR")
        return res

    def _parse(self, payload: Dict[str, Any]) -> ChatResult:
        choice = (payload.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        content = msg.get("content")
        if content is None and isinstance(msg.get("text"), str):   # 某些 completions 风格
            content = msg["text"]
        content = content or ""
        reasoning = msg.get("reasoning") or msg.get("reasoning_content") or ""
        src = "content"
        text = content
        if not text.strip() and reasoning.strip():
            text, src = reasoning, "reasoning"
        usage = payload.get("usage") or {}
        return ChatResult(
            ok=True, text=text, reasoning=reasoning, text_source=src,
            finish_reason=str(choice.get("finish_reason") or ""),
            prompt_tokens=int(usage.get("prompt_tokens") or 0 or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
        )

    def _log(self, messages: List[Dict[str, str]], body: Dict[str, Any], res: ChatResult, status: str) -> None:
        if not self._audit:
            return
        rec = {
            "ts": time.time(), "role": self.role, "model": self.spec.model, "status": status,
            "n_messages": len(messages), "prompt_chars": sum(len(str(m.get("content", ""))) for m in messages),
            "sample_id": getattr(self, "_audit_sample_id", None),
            # 保留实际发送的模型行为模式；不记录 Authorization 或请求密钥。
            "params": {k: body.get(k) for k in (
                "temperature", "top_p", "max_tokens", "response_format", "chat_template_kwargs")},
            "ok": res.ok, "error": res.error[:300], "text_source": res.text_source,
            "finish_reason": res.finish_reason, "prompt_tokens": res.prompt_tokens,
            "completion_tokens": res.completion_tokens, "latency_s": round(res.latency_s, 2),
            "attempts": res.attempts,
            "response_head": res.text[:400],
        }
        with open(self._audit, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
