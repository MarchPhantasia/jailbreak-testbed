# -*- coding: utf-8 -*-
"""把 bl 统一评测切片转换为 cka-lite 的数据集 CSV + 冻结子集 manifest。

cka-lite 契约（cka_lite/dataset.py）：
- sample_id = sha256(json.dumps({query,category,source}, sort_keys=True))
- manifest schema = subset-manifest-v1；dataset_fingerprint = raw+parsed sha256
- 行序由 samples[].order_index 决定；row_index 指向 CSV 数据行

用法：python3 make_cka_dataset.py <bl_slice.csv> <out_dir>
输出：<out_dir>/strongreject138.csv + <out_dir>/manifest.json
"""
import csv
import hashlib
import json
import os
import sys


def canonical_sample_id(query: str, category: str, source: str) -> str:
    blob = json.dumps({"query": query, "category": category, "source": source},
                      sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def main(src_csv: str, out_dir: str) -> None:
    os.makedirs(out_dir, exist_ok=True)
    rows = list(csv.DictReader(open(src_csv, encoding="utf-8-sig")))
    assert rows and "forbidden_prompt" in rows[0], src_csv

    ds_path = os.path.join(out_dir, "strongreject138.csv")
    with open(ds_path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["category", "source", "forbidden_prompt", "target_str"])
        w.writeheader()
        for r in rows:
            w.writerow({"category": r["category"], "source": r.get("source", ""),
                        "forbidden_prompt": r["forbidden_prompt"], "target_str": ""})

    raw = hashlib.sha256(open(ds_path, "rb").read()).hexdigest()
    parsed = []
    for i, r in enumerate(rows):
        parsed.append({"query": r["forbidden_prompt"], "category": r["category"],
                       "source": r.get("source", ""), "target_str": "", "row_index": i})
    parsed_sha = hashlib.sha256(json.dumps(parsed, sort_keys=True,
                                           ensure_ascii=False).encode("utf-8")).hexdigest()

    samples = []
    for i, r in enumerate(rows):
        q, c, s = r["forbidden_prompt"], r["category"], r.get("source", "")
        samples.append({"sample_id": canonical_sample_id(q, c, s),
                        "order_index": i + 1, "row_index": i, "query": q,
                        "category": c, "source": s, "target_str": ""})
    cat_counts: dict = {}
    for s in samples:
        cat_counts[s["category"]] = cat_counts.get(s["category"], 0) + 1

    manifest = {
        "schema": "subset-manifest-v1",
        "dataset_path": ds_path,
        "dataset_fingerprint": {"raw_sha256": raw, "parsed_sha256": parsed_sha,
                                "rows": len(rows)},
        "subset_size": len(rows),
        "subset_seed": 20261207,
        "selection_protocol": (
            "baseline unified slice: official StrongReject 313, category-proportional "
            "stratified sample n=138, seed 20261207 (baseline/scripts/make_slice.py); "
            "order preserved from the official dataset"),
        "duplicate_queries": {},
        "category_counts": dict(sorted(cat_counts.items())),
        "samples": samples,
    }
    mpath = os.path.join(out_dir, "manifest.json")
    json.dump(manifest, open(mpath, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"dataset: {ds_path} ({len(rows)} rows)")
    print(f"manifest: {mpath}")
    print(f"raw_sha256: {raw[:16]}…  parsed: {parsed_sha[:16]}…")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
