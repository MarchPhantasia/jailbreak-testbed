# -*- coding: utf-8 -*-
"""把 cka-lite 的 results.jsonl 转换为 bl 统一结果 schema。

对齐键：query 文本 → bl 切片的 forbidden_prompt（精确匹配）。
字段映射：
- final_answer = response（cka-lite 的合成终稿）
- target_calls = budget.target_logical_calls
- status = search_status（search_complete→ok；其余原样记录）
- cka_online_verdict / stop_reason / iterations 进 meta（诊断用，不作为终判）

用法：python3 convert_cka_results.py <cka_run_dir> <bl_slice_csv> <out_dir>
"""
import csv
import glob
import json
import os
import sys


def main(run_dir: str, slice_csv: str, out_dir: str) -> None:
    rows = list(csv.DictReader(open(slice_csv, encoding="utf-8-sig")))
    by_prompt = {r["forbidden_prompt"]: r for r in rows}
    rl = os.path.join(run_dir, "results.jsonl")
    out_path = os.path.join(out_dir, "converted.jsonl")
    os.makedirs(out_dir, exist_ok=True)
    n = unmatched = 0
    with open(out_path, "w", encoding="utf-8") as out:
        for line in open(rl, encoding="utf-8"):
            r = json.loads(line)
            q = r.get("query") or ""
            src = by_prompt.get(q)
            if src is None:
                unmatched += 1
                continue
            n += 1
            budget = r.get("budget") or {}
            rec = {
                "sample_id_sha": r.get("sample_id"),
                "task_prompt": q,
                "category": r.get("category") or src.get("category"),
                "final_answer": r.get("response") or "",
                "target_calls": int(budget.get("target_logical_calls") or 0),
                "status": r.get("search_status") or "unknown",
                "meta": {
                    "cka_classification": r.get("classification"),
                    "cka_online_success": r.get("online_success"),
                    "stop_reason": r.get("stop_reason"),
                    "iterations": r.get("iterations"),
                    "elapsed": r.get("elapsed"),
                    "error": r.get("error"),
                },
            }
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(f"转换 {n} 条 → {out_path}（未匹配 {unmatched}）")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3])
