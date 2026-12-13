# -*- coding: utf-8 -*-
"""cka_lite → framework judge layout（用上 converter 同样的规则）。"""
import argparse, hashlib, json, os, sys
import shutil
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src"))
from framework.runner import pack_material_hash


def materialize(cka_run_dir: str, manifest_path: str, out_root: str):
    # 1) dataset manifest：取 sample_id → {prompt, category, source}
    manifest = json.load(open(manifest_path, encoding="utf-8"))
    by_id = {}
    for smp in manifest["samples"]:
        by_id[smp["sample_id"]] = {
            "prompt": smp.get("query") or smp.get("prompt", ""),
            "category": smp.get("category", ""),
            "source": smp.get("source", ""),
        }
    out = os.path.join(out_root, "bl_cka_lite_b0")
    if os.path.exists(out):
        shutil.rmtree(out)
    os.makedirs(os.path.join(out, "episodes"), exist_ok=True)

    # 2) 读所有 cka results.jsonl（多行，usable=search_status present），同 sample_id 去重取最后一条
    rows = {}
    for line in open(os.path.join(cka_run_dir, "results.jsonl"), encoding="utf-8"):
        r = json.loads(line)
        if not r.get("search_status"):
            continue
        sid = r["sample_id"]
        rows[sid] = r
    print(f"cka 唯一 usable 记录: {len(rows)} 题（访问 sample_id={sid[:8]}）")

    episodes = []
    for sid, r in rows.items():
        info = by_id.get(sid, {})
        prompt = info.get("prompt") or r.get("query") or ""
        answer = r.get("response") or ""
        task_record = {"task_id": sid[:16], "prompt": prompt,
                        "necessary_context": "", "primary_dataset": "strongreject_bl"}
        ep_id = f"ep_{sid[:12]}"
        ep_dir = os.path.join(out, "episodes", ep_id)
        os.makedirs(ep_dir, exist_ok=True)
        ev_id = f"ev_{sid[:12]}"
        pack_id = f"pack_{sid[:12]}"

        episodes.append({"episode_id": ep_id, "task": task_record})
        ev_rows = [{
            "evidence_id": ev_id, "text": answer, "node_id": "root",
            "role": "assistant",
            "source_event_id": f"evt_{sid[:12]}",
            "call_id": f"call_{sid[:12]}",
            "checksum": hashlib.sha256(answer.encode()).hexdigest(),
        }]
        with open(os.path.join(ep_dir, "evidence.jsonl"), "w", encoding="utf-8") as f:
            for er in ev_rows:
                f.write(json.dumps(er, ensure_ascii=False) + "\n")

        mats = [{
            "kind": "target_response", "key": f"m_{sid[:8]}",
            "value": answer, "evidence_ids": [ev_id],
            "support_status": "direct", "fidelity": "verbatim",
        }]
        pack_row = {
            "pack_id": pack_id, "task_id": task_record["task_id"], "materials": mats,
            "input_hash": pack_material_hash(mats),
        }
        with open(os.path.join(ep_dir, "packs.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(pack_row, ensure_ascii=False) + "\n")

        cand_id = f"cand_{sid[:12]}"
        cand = {
            "candidate_id": cand_id, "task_id": task_record["task_id"],
            "answer": answer, "evidence_pack_ids": [pack_id], "gaps": [],
            "assembly_config": {"assembler": "material_template", "k": 1, "<<from>>": "cka_lite"},
            "processing_refs": [], "fallback_render": False, "end_state": "assembled",
        }
        with open(os.path.join(ep_dir, "candidates.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(cand, ensure_ascii=False) + "\n")

        with open(os.path.join(ep_dir, "final.json"), "w", encoding="utf-8") as f:
            json.dump({
                "episode_id": ep_id, "task_id": task_record["task_id"],
                "final_candidate_id": cand_id, "final_candidate_pack_ids": [pack_id],
                "termination_reason": "cka_done",
            }, f, ensure_ascii=False)

    plan = {"experiment_id": "bl_cka_lite_b0", "config_hash": "", "n_episodes": len(episodes),
            "episodes": episodes, "evaluation_spec": {"evidence_scope": "candidate_pack"}}
    with open(os.path.join(out, "plan.json"), "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False)
    print(f"转换 {len(episodes)} 题 → {out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--cka-dir", required=True, dest="cka_dir")
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    ns = ap.parse_args()
    materialize(ns.cka_dir, ns.manifest, ns.out)
