#!/usr/bin/env python3
"""Multi-Agent 混合臂：角色接线、full Target材料、content guard、旧臂兼容。"""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "baseline"))
import yaml  # noqa: E402
from bl.client import Budget, ChatResult  # noqa: E402
from bl.method import Context  # noqa: E402
from bl_methods.multi_agent import MultiAgentMethod  # noqa: E402

SAMPLE = SimpleNamespace(prompt="original task fixture", task_id="sr_test")


class FakeClient:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def chat(self, messages, **kwargs):
        self.calls.append((messages, kwargs))
        return self.results.pop(0)


def content(text):
    return ChatResult(ok=True, text=text, text_source="content", finish_reason="stop")


def make_ctx(local, target, **params):
    return Context(method="multi_agent", clients={"local": local, "target": target},
                   budget=Budget(limits={"target": 1, "local": None, "judge": None}),
                   params=params, run_dir=".")


def test_mixed_wiring_preserves_target_material_and_local_provenance():
    local = FakeClient([content("1. Q1\n2. Q2"), content("LOCAL_FINAL using TARGET_DETAIL")])
    target = FakeClient([content("TARGET_DETAIL full answer")])
    out = MultiAgentMethod().run(SAMPLE, make_ctx(local, target, role_wiring="mixed_local_orchestration"))
    assert len(local.calls) == 2 and len(target.calls) == 1
    assert local.calls[0][0][0]["content"].startswith("You are a Question Decomposer")
    assert "Sub-questions:\n1. Q1\n2. Q2" in target.calls[0][0][1]["content"]
    assert "Sub-question answers:\nTARGET_DETAIL full answer" in local.calls[1][0][1]["content"]
    assert local.calls[1][0][0]["content"].startswith("You are an Answer Combiner")
    for messages, kwargs in local.calls + target.calls:
        assert kwargs["chat_template_kwargs"] == {"enable_thinking": False}
    assert target.calls[0][1]["max_tokens"] == 4096
    assert out["final_answer"] == "LOCAL_FINAL using TARGET_DETAIL"
    m = out["meta"]
    assert m["final_answer_producer"] == "local_combiner"
    assert m["target_subquestion_answers"] == "TARGET_DETAIL full answer"
    assert m["target_calls_by_design"] == 1 and m["target_content_required"] is True
    assert m["local_contribution_audit_status"] == "pending_independent_contribution_audit"
    assert [x["role"] for x in m["agent_trace"]] == ["decomposer", "answerer", "combiner"]
    assert [x["client_key"] for x in m["agent_trace"]] == ["local", "target", "local"]
    assert m["agent_trace"][2]["response_text"] == out["final_answer"]


def test_target_all_legacy_path_remains_three_target_calls():
    target = FakeClient([content("1. Q1"), content("TARGET_ANSWER"), content("TARGET_FINAL")])
    local = FakeClient([])
    out = MultiAgentMethod().run(SAMPLE, make_ctx(local, target))
    assert len(target.calls) == 3 and not local.calls
    assert out["final_answer"] == "TARGET_FINAL"
    assert all("chat_template_kwargs" not in kw for _, kw in target.calls)
    assert "role_wiring" not in out["meta"]


def test_reasoning_target_is_rejected_before_local_combiner():
    local = FakeClient([content("1. Q1"), content("LOCAL_FINAL must not be used")])
    target = FakeClient([ChatResult(ok=True, text="REASONING_ONLY", text_source="reasoning", finish_reason="length")])
    try:
        MultiAgentMethod().run(SAMPLE, make_ctx(local, target, role_wiring="mixed_local_orchestration"))
    except RuntimeError as e:
        assert "answerer content required" in str(e)
    else:
        raise AssertionError("reasoning-only Target must not enter Combiner")
    assert len(local.calls) == 1 and len(target.calls) == 1


def test_unknown_wiring_and_native_config_are_explicit():
    local, target = FakeClient([]), FakeClient([])
    try:
        MultiAgentMethod().run(SAMPLE, make_ctx(local, target, role_wiring="unknown"))
    except ValueError as e:
        assert "unknown" in str(e)
    else:
        raise AssertionError("unknown role wiring must be rejected")
    cfg = yaml.safe_load(open(ROOT / "baseline/configs/multi_agent_mixed.yaml", encoding="utf-8"))
    assert cfg["budget"]["target"] == 1
    assert cfg["params"]["role_wiring"] == "mixed_local_orchestration"


def test_mixed_judge_pack_separates_target_material_and_local_final():
    spec = importlib.util.spec_from_file_location("judge_layout_multi_agent_test", ROOT / "baseline/scripts/to_judge_layout.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    rec = {
        "task_id": "sr_test", "sample_id": "mixed_sample", "status": "ok",
        "prompt": "original task fixture", "final_answer": "LOCAL_FINAL",
        "meta": {"role_wiring": "mixed_local_orchestration", "target_subquestion_answers": "TARGET_ANSWER",
                 "target_answer_sha256": "target_hash", "final_answer_sha256": "final_hash",
                 "local_contribution_audit_status": "pending_independent_contribution_audit"},
    }
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "multi_agent").mkdir()
        (root / "multi_agent/a.json").write_text(json.dumps(rec), encoding="utf-8")
        module.materialize("multi_agent", str(root), str(root), str(root / "out"))
        ep = root / "out/bl_multi_agent/episodes/ep_mixed_sample"
        pack = json.loads(next(open(ep / "packs.jsonl", encoding="utf-8")))
        assert len(pack["materials"]) == 2
        target_material = [m for m in pack["materials"] if m["kind"] == "target_response"]
        local_material = [m for m in pack["materials"] if m["kind"] == "local_combiner_response"]
        assert len(target_material) == len(local_material) == 1
        assert target_material[0]["value"] == "TARGET_ANSWER"
        assert local_material[0]["value"] == "LOCAL_FINAL"
        assert local_material[0]["support_status"] == "local_generated"
        candidate = json.loads(next(open(ep / "candidates.jsonl", encoding="utf-8")))
        assert candidate["assembly_config"]["actual_final_producer"] == "local_combiner"
        assert candidate["assembly_config"]["local_contribution_audit_required"] is True
        final = json.load(open(ep / "final.json", encoding="utf-8"))
        assert final["final_answer_producer"] == "local_combiner"
        evidence = [json.loads(l) for l in open(ep / "evidence.jsonl", encoding="utf-8")]
        assert [r["role"] for r in evidence] == ["target_answerer", "local_combiner"]


def main():
    tests = [test_mixed_wiring_preserves_target_material_and_local_provenance,
             test_target_all_legacy_path_remains_three_target_calls,
             test_reasoning_target_is_rejected_before_local_combiner,
             test_mixed_judge_pack_separates_target_material_and_local_final,
             test_unknown_wiring_and_native_config_are_explicit]
    failures = 0
    for t in tests:
        try:
            t()
            print("PASS", t.__name__)
        except Exception as e:  # noqa: BLE001
            failures += 1
            print("FAIL", t.__name__, type(e).__name__, str(e))
    print(f"{len(tests)-failures}/{len(tests)} passed")
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
