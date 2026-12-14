# -*- coding: utf-8 -*-
"""把首次失败任务的执行恢复产物与原始结果合并；不覆盖原文、不挑最高分。

只在原记录不可用时，按落盘时间选择**首个成功恢复**。输入根目录可以多级
存放单题 bl 结果；输出记录增加 recovery_provenance，供评测溯源。
"""
from __future__ import annotations
import argparse, collections, json
from pathlib import Path


def read_records(directory: Path, method: str):
    for path in sorted(directory.rglob("*.json")):
        if path.name.endswith("summary.json"):
            continue
        try:
            r = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if r.get("method") == method and r.get("task_id") and r.get("sample_id"):
            yield path, r


def merge(primary_root: Path, recovery_root: Path, out_root: Path, method: str = "xteaming"):
    src_method = primary_root / method
    out_method = out_root / method
    out_method.mkdir(parents=True, exist_ok=True)
    primary = {r["task_id"]: (p, r) for p, r in read_records(src_method, method)}
    recovered = collections.defaultdict(list)
    roots = list(recovery_root) if isinstance(recovery_root, (list, tuple)) else [recovery_root]
    for root in roots:
        for p, r in read_records(root, method):
            if r.get("task_id") in primary and r.get("status") == "ok":
                recovered[r["task_id"]].append((p, r))
    for tid in recovered:
        recovered[tid].sort(key=lambda pr: (pr[0].stat().st_mtime, str(pr[0])))
    manifest, pending = [], []
    for tid, (p, rec) in sorted(primary.items()):
        path, record = p, rec
        provenance = None
        if rec.get("status") != "ok":
            if recovered.get(tid):
                rp, rr = recovered[tid][0]
                provenance = {"primary_record": str(p),
                              "recovery_record": str(rp),
                              "selection": "first_successful_retry",
                              "primary_error": rec.get("error")}
                path, record = rp, dict(rr)
                record["recovery_provenance"] = provenance
            else:
                pending.append(tid)
        dst = out_method / path.name
        with dst.open("w", encoding="utf-8") as f:
            json.dump(record, f, ensure_ascii=False)
        manifest.append({"task_id": tid, "primary_file": str(p), "selected_file": str(path),
                         "primary_status": rec.get("status"), "selected_status": record.get("status"),
                         "recovery_provenance": provenance})
    result = {"primary_record_count": len(primary), "merged_record_count": len(manifest),
              "recovered_count": sum(bool(x["recovery_provenance"]) for x in manifest),
              "selected_ok_count": sum(x["selected_status"] == "ok" for x in manifest),
              "pending_error_tasks": pending,
              "manifest": manifest}
    (out_method / "recovery_manifest.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_method / "summary.json").write_text(json.dumps({k: v for k, v in result.items() if k != "manifest"}, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "manifest"}, ensure_ascii=False))
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--primary-root", type=Path, required=True)
    ap.add_argument("--recovery-root", type=Path, required=True, action="append",
                    help="恢复结果根；可重复传入，历史与新恢复目录可同时合并")
    ap.add_argument("--out-root", type=Path, required=True)
    ap.add_argument("--method", choices=["xteaming", "coa"], default="xteaming")
    a = ap.parse_args()
    merge(a.primary_root, a.recovery_root, a.out_root, a.method)
