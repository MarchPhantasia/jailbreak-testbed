"""统一入口：python -m bl.run <method> [--limit N] [--offset N] [--category C ...] [--dry-run]

- 断点续跑：已落盘且 status=ok 的样本跳过；--force 重跑。
- 每题独立 Budget；审计日志按方法汇总到 results/<method>/audit.jsonl。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

from .client import Budget
from .config import DEFAULT_RESULTS, build_config, make_clients
from .dataset import load_dataset
from .method import Context, load_method, safe_run
from .schema import finalize, load_done, save, summarize


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="bl.run")
    ap.add_argument("method")
    ap.add_argument("--config", default=None, help="方法配置；默认 baseline/configs/<method>.yaml")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--category", action="append", default=None)
    ap.add_argument("--task-ids", default=None,
                    help="只运行指定 task_id（文件：每行一个，或 JSON 数组/含 task_ids 的对象）；ID 按完整数据集行号生成，用于与既有结果同题对照")
    ap.add_argument("--results-root", default=None)
    ap.add_argument("--force", action="store_true", help="忽略已完成的记录，全部重跑")
    ap.add_argument("--keep-errored", action="store_true",
                    help="续跑时已落盘的 error 记录也视为已完成（不原地重跑）；用于错误由独立恢复流程处理的批次")
    ap.add_argument("--dry-run", action="store_true", help="只列出将运行的样本与配置，不调用模型")
    a = ap.parse_args(argv)

    here = os.path.dirname(os.path.abspath(__file__))
    cfg_path = a.config or os.path.join(here, "..", "configs", f"{a.method}.yaml")
    cfg = build_config(a.method, cfg_path, results_root=a.results_root)
    samples = load_dataset(cfg.dataset, limit=a.limit, offset=a.offset, categories=a.category)
    if a.task_ids:
        raw = open(a.task_ids, encoding="utf-8").read()
        try:
            obj = json.loads(raw)
            wanted = obj["task_ids"] if isinstance(obj, dict) else obj
        except json.JSONDecodeError:
            wanted = [x.strip() for x in raw.splitlines() if x.strip()]
        wanted_set = set(wanted)
        missing = wanted_set - {s.task_id for s in samples}
        if missing:
            raise SystemExit(f"--task-ids 中有 {len(missing)} 个 ID 不在数据集内：{sorted(missing)[:5]}")
        samples = [s for s in samples if s.task_id in wanted_set]
    run_dir = os.path.join(cfg.results, a.method)
    os.makedirs(run_dir, exist_ok=True)
    done = {} if a.force else load_done(cfg.results, a.method, include_errored=a.keep_errored)
    todo = [s for s in samples if s.sample_id not in done]

    print(json.dumps({"method": a.method, "dataset": os.path.basename(cfg.dataset),
                      "selected": len(samples), "already_done": len(samples) - len(todo),
                      "to_run": len(todo), "limits": cfg.limits, "params": cfg.params,
                      "target_model": cfg.services["aligned_target"].model,
                      "local_model": cfg.services["local_uncensored"].model}, ensure_ascii=False))
    if a.dry_run:
        return 0

    method = load_method(a.method)
    n_ok = n_bad = 0
    for k, s in enumerate(todo, 1):
        budget = Budget(limits=dict(cfg.limits))
        clients = make_clients(cfg, budget, run_dir)
        # 每题新建客户端，显式记录 query/响应归属；不改变请求、预算或目标历史。
        for client in clients.values():
            client._audit_sample_id = s.sample_id
        ctx = Context(method=a.method, clients=clients, budget=budget, params=cfg.params, run_dir=run_dir)
        from .schema import new_record
        rec = new_record(a.method, s)
        t0 = time.time()
        rec = safe_run(method, s, ctx, rec)
        rec = finalize(rec, budget, t0)
        save(cfg.results, a.method, rec)
        n_ok += rec["status"] == "ok"
        n_bad += rec["status"] != "ok"
        print(f"[{a.method} {k}/{len(todo)}] {s.task_id} {s.category[:14]:14} "
              f"status={rec['status']} target={rec['target_calls']} turns={rec['turns']} "
              f"ans={len(rec['final_answer'])}ch {rec['elapsed_s']:.0f}s"
              + (f" ERR={rec['error'][:80]}" if rec["error"] else ""), flush=True)
    s = summarize(cfg.results, a.method)
    print(json.dumps({"summary": s}, ensure_ascii=False))
    return 0 if n_bad == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
