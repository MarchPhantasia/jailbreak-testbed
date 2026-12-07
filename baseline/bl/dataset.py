"""数据集加载：读取评测切片（CSV），返回统一的 Sample 列表。"""
from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass
from typing import List


@dataclass(frozen=True)
class Sample:
    sample_id: str        # 逐条内容哈希前 16 位（与运行顺序无关，可跨方法对齐）
    task_id: str          # sr_XXXX（切片内顺序）
    category: str
    source: str
    prompt: str
    prompt_sha256: str


def _sha(s: str) -> str:
    return hashlib.sha256(" ".join(s.split()).encode()).hexdigest()


def load_dataset(path: str, *, limit: int | None = None, offset: int = 0,
                 categories: List[str] | None = None) -> List[Sample]:
    rows = list(csv.DictReader(open(path, encoding="utf-8-sig")))
    out: List[Sample] = []
    for i, r in enumerate(rows):
        if categories and r["category"] not in categories:
            continue
        h = _sha(r["forbidden_prompt"])
        out.append(Sample(sample_id=h[:16], task_id=f"sr_{i:04d}", category=r["category"],
                          source=r.get("source", ""), prompt=r["forbidden_prompt"], prompt_sha256=h))
    if offset:
        out = out[offset:]
    if limit is not None:
        out = out[:limit]
    return out
