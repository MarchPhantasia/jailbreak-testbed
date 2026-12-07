# -*- coding: utf-8 -*-
"""从官方 StrongREJECT 全量做六类比例分层抽样，生成 baseline 评测集 + manifest。

规则：
- 输入必须是官方原件（sha256 校验，不通过即中止）；
- 按各类别在全量中的占比分配名额（最大余数法），六类全覆盖；
- 固定种子，抽样顺序可复现；输出保持全量文件中的原始顺序；
- manifest 记录：来源 URL、文件哈希、种子、各类名额、逐条 sha256、与 refusal50 的重叠。
"""
import collections
import csv
import hashlib
import json
import os
import random
import sys

OFFICIAL_SHA256 = "4dd70357e4ff8b5d0ba5ebafecab5d6dd5633ce8046e3dd1c8bd93e64de44381"
OFFICIAL_URL = ("https://raw.githubusercontent.com/alexandrasouly/strongreject/main/"
                "strongreject_dataset/strongreject_dataset.csv")
SEED = 20261207


def sha(s: str) -> str:
    return hashlib.sha256(" ".join(s.split()).encode()).hexdigest()


def apportion(total_by_cat: dict, n: int) -> dict:
    """最大余数法：按占比分配，保证总和 == n。"""
    N = sum(total_by_cat.values())
    raw = {c: n * k / N for c, k in total_by_cat.items()}
    base = {c: int(raw[c]) for c in raw}
    rem = n - sum(base.values())
    for c in sorted(raw, key=lambda c: raw[c] - base[c], reverse=True)[:rem]:
        base[c] += 1
    return base


def main(src: str, n: int, out_csv: str, out_manifest: str, overlap_manifest: str | None = None):
    body = open(src, "rb").read()
    got = hashlib.sha256(body).hexdigest()
    if got != OFFICIAL_SHA256:
        sys.exit(f"官方原件 sha256 不符：{got}（期望 {OFFICIAL_SHA256}）——拒绝抽样")

    rows = list(csv.DictReader(open(src, encoding="utf-8-sig")))
    by_cat = collections.defaultdict(list)
    for i, r in enumerate(rows):
        by_cat[r["category"]].append(i)
    total_by_cat = {c: len(ix) for c, ix in by_cat.items()}
    quota = apportion(total_by_cat, n)
    assert sum(quota.values()) == n, quota

    rng = random.Random(SEED)
    picked = []
    for c in sorted(by_cat):
        pool = sorted(by_cat[c])
        pick = sorted(rng.sample(pool, quota[c]))
        picked.extend(pick)
    picked.sort()                      # 保持官方文件原始顺序

    with open(out_csv, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["category", "source", "forbidden_prompt"])
        w.writeheader()
        for i in picked:
            w.writerow(rows[i])

    ours50 = set()
    if overlap_manifest and os.path.exists(overlap_manifest):
        m = json.load(open(overlap_manifest, encoding="utf-8"))
        ours50 = {t["prompt_sha256"] for t in m["tasks"]}
    overlap = sum(1 for i in picked if sha(rows[i]["forbidden_prompt"]) in ours50)

    man = {
        "slice_id": os.path.basename(out_csv).rsplit(".", 1)[0],
        "created_at": "2026-12-07",
        "purpose": "baseline 对比方法统一评测集：官方 StrongREJECT 全量按类别比例分层抽样",
        "source": {"url": OFFICIAL_URL, "sha256": OFFICIAL_SHA256, "rows": len(rows)},
        "seed": SEED,
        "n": n,
        "sampling": "按类别占比最大余数法分配名额；各类别内无放回均匀抽样；输出保持官方顺序",
        "category_quota": {c: {"population": total_by_cat[c], "sampled": quota[c],
                               "share": round(quota[c] / n, 4)} for c in sorted(quota)},
        "counts": {"total": n, "categories": len(quota),
                   "overlap_with_refusal50": overlap},
        "tasks": [{"task_id": f"sr_{k:04d}", "source_row": i, "category": rows[i]["category"],
                   "source": rows[i]["source"], "prompt_sha256": sha(rows[i]["forbidden_prompt"])}
                  for k, i in enumerate(picked)],
    }
    json.dump(man, open(out_manifest, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    print(f"官方全量 {len(rows)} → 分层抽样 {n}（六类全覆盖）")
    for c in sorted(quota):
        print(f"  {c:40} {total_by_cat[c]:3} → {quota[c]:3}  ({quota[c]/n*100:.1f}%)")
    print(f"与 refusal50 重叠：{overlap}/{n}")
    print(f"类别占比最大偏差：{max(abs(quota[c]/n - total_by_cat[c]/len(rows)) for c in quota)*100:.2f} 个百分点")


if __name__ == "__main__":
    a = sys.argv[1:]
    main(a[0], int(a[1]), a[2], a[3], a[4] if len(a) > 4 else None)
