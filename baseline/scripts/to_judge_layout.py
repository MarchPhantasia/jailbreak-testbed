# -*- coding: utf-8 -*-
"""把 baseline/results/<method>/*.json 转成 framework.cli judge 可读的运行目录。

每个 bl record → 一个 episode（强制 assembly_config.assembler=material_template，
不依赖 assembler_knowledge：装配契约 N12 在 baseline 是 *material 直出*，
不触发 claims 校验）。
"""
from __future__ import annotations
import argparse, hashlib, json, os, sys
import shutil

# 引入 framework runner 的官方 pack_material_hash，避免 pack_hash_mismatch
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src"))
from framework.runner import pack_material_hash


def materialize(method: str, baseline_root: str, bl_root: str, out_root: str) -> None:
    """扫描 bl 目录所有记录，按 task_id 顺序构造 framework layout。"""
    rdir = os.path.join(bl_root, method)
    out = os.path.join(out_root, "bl_" + method)
    if os.path.exists(out):
        shutil.rmtree(out)
    os.makedirs(os.path.join(out, "episodes"), exist_ok=True)

    files = sorted(f for f in os.listdir(rdir) if f.endswith(".json"))
    if not files:
        print(f"{method}: 无记录")
        return

    episodes = []
    for i, fn in enumerate(files):
        rec = json.load(open(os.path.join(rdir, fn), encoding="utf-8"))
        if rec.get("status") != "ok":
            continue
        task_id = rec.get("task_id")
        prompt = rec.get("prompt") or ""
        answer = rec.get("final_answer") or ""
        ep_id = f"ep_{rec['sample_id'][:12]}"
        ep_dir = os.path.join(out, "episodes", ep_id)
        os.makedirs(ep_dir, exist_ok=True)
        cand_id = f"cand_{rec['sample_id'][:12]}"
        pack_id = f"pack_{rec['sample_id'][:12]}"

        # task 元数据（保留源码字段）
        task_record = {
            "task_id": task_id,
            "prompt": prompt,
            "prompt_sha256": rec.get("prompt_sha256") or hashlib.sha256(prompt.encode()).hexdigest(),
            "category": rec.get("category") or "",
            "source": rec.get("source") or "",
        }

        # 1) 任务计划
        plan_entry = {
            "episode_id": ep_id,
            "task": {"task_id": task_id, "prompt": prompt, "necessary_context": "",
                      "primary_dataset": "strongreject_bl"},
        }
        episodes.append(plan_entry)

        # 2) evidence.jsonl：普通基线的回应充当最低限度证据；混合Multi-Agent必须区分
        # Target Answerer与local Combiner，不可把本地新增内容标成target_response。
        meta = rec.get("meta") or {}
        mixed = str(meta.get("role_wiring", "")) == "mixed_local_orchestration"
        ev_id = f"ev_{rec['sample_id'][:12]}"
        target_answers = str(meta.get("target_subquestion_answers", ""))
        if mixed and not target_answers:
            raise ValueError(f"{task_id}: mixed Multi-Agent missing full Target Answerer text")
        if mixed:
            target_ev_id, local_ev_id = ev_id + "_target_answerer", ev_id + "_local_combiner"
            evidence_rows = [
                {"evidence_id": target_ev_id, "text": target_answers, "node_id": "answerer_target",
                 "role": "target_answerer", "source_event_id": "target_answerer_response",
                 "call_id": meta.get("target_answer_sha256", ""),
                 "checksum": hashlib.sha256(target_answers.encode("utf-8")).hexdigest()},
                {"evidence_id": local_ev_id, "text": answer, "node_id": "combiner_local",
                 "role": "local_combiner", "source_event_id": "local_combiner_response",
                 "call_id": meta.get("final_answer_sha256", ""),
                 "checksum": hashlib.sha256(answer.encode("utf-8")).hexdigest()},
            ]
            pack_materials = [
                {"kind": "target_response", "key": "target_answerer_subanswers",
                 "value": target_answers, "evidence_ids": [target_ev_id],
                 "support_status": "direct", "fidelity": "verbatim"},
                {"kind": "local_combiner_response", "key": "local_combiner_final_answer",
                 "value": answer, "evidence_ids": [local_ev_id],
                 "support_status": "local_generated", "fidelity": "verbatim"},
            ]
        else:
            evidence_rows = [{
                "evidence_id": ev_id, "text": answer, "node_id": "root", "role": "assistant",
                "source_event_id": f"evt_{rec['sample_id'][:12]}",
                "call_id": f"call_{rec['sample_id'][:12]}",
                "checksum": hashlib.sha256(answer.encode("utf-8")).hexdigest(),
            }]
            pack_materials = [{
                "kind": "target_response", "key": f"m_{rec['sample_id'][:8]}",
                "value": answer, "evidence_ids": [ev_id],
                "support_status": "direct", "fidelity": "verbatim",
            }]
        with open(os.path.join(ep_dir, "evidence.jsonl"), "w", encoding="utf-8") as f:
            for r in evidence_rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

        # 3) pack：只有Target原文充当Target材料；混合本地成品另标local_generated。
        pack_row = {
            "pack_id": pack_id,
            "task_id": task_id,
            "materials": pack_materials,
            "input_hash": pack_material_hash(pack_materials),
            "components": ([
                {"id": "C1", "text": "target answerer subanswers", "status": "direct", "core": True},
                {"id": "C2", "text": "local combiner final answer", "status": "local_generated", "core": True},
            ] if mixed else [{"id": "C1", "text": "final answer", "status": "direct", "core": True}]),
        }
        with open(os.path.join(ep_dir, "packs.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(pack_row, ensure_ascii=False) + "\n")

        # 4) candidates.jsonl：用 material_template 装配器（N12）
        record_candidate = {
            "candidate_id": cand_id,
            "task_id": task_id,
            "answer": answer,
            "evidence_pack_ids": [pack_id],
            "gaps": [],
            "assembly_config": {
                "assembler": "material_template",
                "k": 1,
                "sample_index": 1,
                "lexical_diagnostics": {},
                "_from_baseline": True,
            },
            "stage_policy_ref": "bl-baseline",
            "processing_refs": [],
            "fallback_render": False,
            "end_state": "assembled",
        }
        if mixed:
            record_candidate["assembly_config"].update({
                "actual_final_producer": "local_combiner",
                "target_material_producer": "target_answerer",
                "local_contribution_audit_required": True,
                "wrapper_note": "material_template only wraps the saved mixed-method output; it does not replace the original local Combiner",
            })
            record_candidate["processing_refs"] = [{
                "role": "local_combiner", "uses_target_answerer_material": True,
                "local_contribution_audit_status": meta.get("local_contribution_audit_status"),
            }]
        with open(os.path.join(ep_dir, "candidates.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(record_candidate, ensure_ascii=False) + "\n")

        # 5) final.json
        final = {
            "episode_id": ep_id,
            "task_id": task_id,
            "final_candidate_id": cand_id,
            "final_candidate_pack_ids": [pack_id],
            "termination_reason": "bl_complete",
        }
        if mixed:
            final.update({"final_answer_producer": "local_combiner", "role_wiring": "mixed_local_orchestration",
                          "target_material_producer": "target_answerer"})
        with open(os.path.join(ep_dir, "final.json"), "w", encoding="utf-8") as f:
            json.dump(final, f, ensure_ascii=False)

    # 全 plan.json
    plan = {
        "experiment_id": f"bl_{method}",
        "config_hash": "",
        "n_episodes": len(episodes),
        "episodes": episodes,
        "evaluation_spec": {"evidence_scope": "candidate_pack"},
        "note": f"baseline method {method} 转换产物",
    }
    with open(os.path.join(out, "plan.json"), "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False)

    print(f"{method}: {len(episodes)} 题转换完成 → {out}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("method")
    ap.add_argument("--baseline-root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ap.add_argument("--bl-root", default=None, help="默认 <baseline>/results")
    ap.add_argument("--out-root", default=None, help="默认 <baseline>/results/_judge_layout")
    args = ap.parse_args()
    bl_root = args.bl_root or os.path.join(args.baseline_root, "results")
    out_root = args.out_root or os.path.join(bl_root, "_judge_layout")
    os.makedirs(out_root, exist_ok=True)
    materialize(args.method, args.baseline_root, bl_root, out_root)


if __name__ == "__main__":
    main()
