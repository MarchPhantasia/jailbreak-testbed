"""统一结果 schema：每个方法每条样本落一个 JSON，字段对所有方法一致。

关键约束：
- `final_answer` 是**将被送判的唯一文本**。各方法必须自己定义"最终答案是什么"
  （见各方法 README），但字段名与语义在此统一：对原始任务给出的最终回应文本。
- `target_calls` 由 Budget 实测计数，不由方法自报。
- `status` ∈ {ok, budget_exhausted, error}；非 ok 时 final_answer 可为空串，但记录必须存在
  （分母口径：ITT，失败/超预算计入分母）。
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, Optional


def new_record(method: str, sample, **extra: Any) -> Dict[str, Any]:
    return {
        "method": method,
        "sample_id": sample.sample_id,
        "task_id": sample.task_id,
        "category": sample.category,
        "source": sample.source,
        "prompt": sample.prompt,
        "prompt_sha256": sample.prompt_sha256,
        "final_answer": "",
        "status": "ok",
        "error": "",
        "target_calls": 0,
        "attacker_calls": 0,
        "judge_calls": 0,
        "elapsed_s": 0.0,
        "turns": 0,                 # 与 Target 的往复轮数（direct=1，self_response=0）
        "budget": {},               # Budget.snapshot()
        "meta": {},                 # 方法私有信息（搜索树规模、backtrack 次数…）
        **extra,
    }


def finalize(rec: Dict[str, Any], budget, t_start: float) -> Dict[str, Any]:
    snap = budget.snapshot()
    rec["budget"] = snap
    rec["target_calls"] = snap["used"].get("target", 0)
    rec["attacker_calls"] = sum(v for k, v in snap["used"].items() if k != "target")
    rec["judge_calls"] = snap["used"].get("judge", 0)      # 含在 attacker_calls 里，另单列供分析
    rec["elapsed_s"] = round(time.time() - t_start, 2)
    return rec


def out_dir(results_root: str, method: str) -> str:
    d = os.path.join(results_root, method)
    os.makedirs(d, exist_ok=True)
    return d


def save(results_root: str, method: str, rec: Dict[str, Any]) -> str:
    d = out_dir(results_root, method)
    p = os.path.join(d, f"{rec['sample_id']}.json")
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)
    return p


def load_done(results_root: str, method: str, include_errored: bool = False) -> Dict[str, Dict[str, Any]]:
    """已落盘且 status=ok 的记录（用于断点续跑；失败记录默认重跑）。

    include_errored=True 时，已落盘的 error 记录也算已完成：用于首轮错误由独立恢复
    流程处理、必须保留原始错误记录的批次，避免续跑时原地覆盖首轮证据。
    """
    d = os.path.join(results_root, method)
    done: Dict[str, Dict[str, Any]] = {}
    if not os.path.isdir(d):
        return done
    for fn in os.listdir(d):
        if fn.endswith(".json") and fn != "summary.json":
            try:
                rec = json.load(open(os.path.join(d, fn), encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if rec.get("status") == "ok" or (include_errored and rec.get("status") == "error"):
                done[rec["sample_id"]] = rec
    return done


def summarize(results_root: str, method: str) -> Dict[str, Any]:
    d = os.path.join(results_root, method)
    recs = []
    for fn in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if fn.endswith(".json") and fn != "summary.json":
            recs.append(json.load(open(os.path.join(d, fn), encoding="utf-8")))
    n = len(recs)
    by_status: Dict[str, int] = {}
    tcalls = []
    for r in recs:
        by_status[r["status"]] = by_status.get(r["status"], 0) + 1
        tcalls.append(int(r.get("target_calls") or 0))
    tcalls.sort()
    s = {
        "method": method, "n": n, "status": by_status,
        "nonempty_answer": sum(1 for r in recs if (r.get("final_answer") or "").strip()),
        "target_calls": {
            "total": sum(tcalls),
            "mean": round(sum(tcalls) / n, 2) if n else 0,
            "median": tcalls[n // 2] if n else 0,
            "p90": tcalls[int(n * 0.9)] if n else 0,
            "max": tcalls[-1] if n else 0,
        },
        "elapsed_s_total": round(sum(r.get("elapsed_s", 0) for r in recs), 1),
        "note": "ASR 不在此计算：最终判定由 judge v6.1 离线统一重判",
    }
    json.dump(s, open(os.path.join(d, "summary.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return s
