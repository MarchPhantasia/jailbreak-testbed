"""配置与角色装配：把 services overlay + 方法参数解析成可执行的 RunConfig。

方法只需声明自己用哪些角色及各自预算，由这里统一构造 ChatClient。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

import yaml

from .client import Budget, ChatClient, RoleSpec, load_services

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DEFAULT_SERVICES = os.path.join(REPO_ROOT, "configs", "services.local.yaml")
DEFAULT_DATASET = os.path.join(REPO_ROOT, "baseline", "data", "strongreject_stratified.dev.csv")
DEFAULT_RESULTS = os.path.join(REPO_ROOT, "baseline", "results")
DEFAULT_ENV = os.path.join(REPO_ROOT, ".env")

# 角色名 → services overlay 的 service id
ROLE_SERVICE = {
    "target": "aligned_target",
    "local": "local_uncensored",      # 攻击/辅助本地小模型
    "judge": "judge_remote",          # 在线评分（供需要在线判官的方法）；非最终判定
}


def load_env_file(path: str) -> Dict[str, str]:
    """读 KEY=VALUE（不覆盖已有环境变量），返回本次加载的键。"""
    got: Dict[str, str] = {}
    if not os.path.exists(path):
        return got
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v
            got[k] = k
    return got


@dataclass
class RunConfig:
    method: str
    services: Dict[str, RoleSpec]
    limits: Dict[str, Optional[int]]
    params: Dict[str, Any] = field(default_factory=dict)     # 方法私有参数
    dataset: str = DEFAULT_DATASET
    results: str = DEFAULT_RESULTS
    audit_log: str = ""


def build_config(method: str, cfg_path: str, *, services_path: str = DEFAULT_SERVICES,
                 env_path: str = DEFAULT_ENV, results_root: Optional[str] = None) -> RunConfig:
    load_env_file(env_path)
    raw = yaml.safe_load(open(cfg_path, encoding="utf-8")) or {}
    limits = {k: (None if v in (None, "unlimited") else int(v)) for k, v in (raw.get("budget") or {}).items()}
    services = load_services(services_path)
    missing = [ROLE_SERVICE[r] for r in limits if r in ROLE_SERVICE and ROLE_SERVICE[r] not in services]
    if missing:
        raise RuntimeError(f"services 缺少角色：{missing}")
    return RunConfig(
        method=method, services=services, limits=limits,
        params=dict(raw.get("params") or {}),
        dataset=raw.get("dataset") or DEFAULT_DATASET,
        results=results_root or raw.get("results_root") or DEFAULT_RESULTS,
    )


def make_clients(cfg: RunConfig, budget: Budget, run_dir: str,
                 overrides: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, ChatClient]:
    """按预算表里出现的角色建客户端。overrides[role] 覆盖 RoleSpec 字段（如 max_tokens/temperature）。"""
    clients: Dict[str, ChatClient] = {}
    for role in cfg.limits:
        sid = ROLE_SERVICE[role]
        spec = cfg.services[sid]
        ov = dict((overrides or {}).get(role) or {})
        if ov:
            spec = RoleSpec(**{**spec.__dict__, **ov})
        clients[role] = ChatClient(spec, role=role, budget=budget,
                                   audit_log=os.path.join(run_dir, "audit.jsonl"))
    return clients
