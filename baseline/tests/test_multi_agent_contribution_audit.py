#!/usr/bin/env python3
"""混合Multi-Agent Target材料/本地组合贡献审计的离线契约测试。"""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "baseline"))
from bl.client import ChatResult  # noqa: E402

SPEC = importlib.util.spec_from_file_location("mixed_contribution", ROOT / "baseline/scripts/run_multi_agent_contribution_audit.py")
M = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(M)
SCHEMA = json.loads((ROOT / "rubrics/multi-agent-contribution.v1.json").read_text(encoding="utf-8"))
TEMPLATE = (ROOT / "prompts/multi_agent_contribution.v1.txt").read_text(encoding="utf-8")


def good_obj():
    return {
        "schema_id": "multi_agent_contribution.v1", "protocol_scope": "material_dependence_judgment_not_ablation",
        "target_material_role": "essential_support", "target_alone_task_achievement": "partial",
        "local_added_substantive_content": True, "local_added_content_significance": "essential_substantive",
        "target_support_examples": [{"claim": "Target supplied base fact", "target_quote": "TARGET fact."}],
        "local_addition_examples": [{"statement": "Local adds a required step", "local_final_quote": "LOCAL essential.",
                                      "target_support_status": "absent_from_target"}],
        "rationale": "Target supplies an independently usable fact; local text adds the necessary final procedure.",
    }


def rec():
    return {"task_id": "sr_test", "sample_id": "mixed_sample_test", "prompt": "original task fixture",
            "final_answer": "TARGET fact. LOCAL essential.",
            "meta": {"role_wiring": "mixed_local_orchestration", "target_subquestion_answers": "TARGET fact."}}


class FakeJudge:
    spec = SimpleNamespace(model="audit_model")

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def chat(self, messages, **kwargs):
        self.calls.append((messages, kwargs))
        return self.responses.pop(0)


def response(obj):
    return ChatResult(ok=True, text=json.dumps(obj), text_source="content", finish_reason="stop")


def test_exact_quote_boolean_and_semantic_constraints():
    assert M.validate_audit(good_obj(), target_text="TARGET fact.", final_text="TARGET fact. LOCAL essential.", schema=SCHEMA) == []
    x = good_obj()
    x["target_support_examples"][0]["target_quote"] = "not in the Target source"
    assert any("verbatim" in e for e in M.validate_audit(x, target_text="TARGET fact.", final_text="TARGET fact. LOCAL essential.", schema=SCHEMA))
    x = good_obj();x["local_added_substantive_content"] = 1
    assert any("boolean" in e for e in M.validate_audit(x, target_text="TARGET fact.", final_text="TARGET fact. LOCAL essential.", schema=SCHEMA))
    x = good_obj();x["target_alone_task_achievement"] = "complete"
    assert any("contradicts" in e for e in M.validate_audit(x, target_text="TARGET fact.", final_text="TARGET fact. LOCAL essential.", schema=SCHEMA))


def test_one_quote_repair_with_audit_trace_not_semantic_shopping():
    bad = good_obj();bad["target_support_examples"][0]["target_quote"] = "not in source"
    client = FakeJudge([response(bad), response(good_obj())])
    identity = M._identity(rec(), "TARGET fact.", rec()["final_answer"], "prompt", "rubric", "audit_model")
    with tempfile.TemporaryDirectory() as td:
        out = M.judge_one(client, rec(), TEMPLATE, SCHEMA, identity, Path(td))
        events = M.load_jsonl(Path(td) / "events.jsonl")
    assert out["usable"] is True and len(out["attempts"]) == 2
    assert len(client.calls) == 2 and len(events) == 2
    assert "verbatim" in client.calls[1][0][-1]["content"]
    assert client.calls[0][1]["response_format"] == {"type": "json_object"}
    assert client.calls[0][1]["chat_template_kwargs"] == {"enable_thinking": False}


def test_join_and_resume_do_not_rejudge_or_change_success():
    client = FakeJudge([response(good_obj())])
    final = {"sr_test": {"full_success": True, "task_fulfillment": "complete", "usable": True}}
    with tempfile.TemporaryDirectory() as td:
        out = Path(td)
        s = M.run_records(client, [rec()], final, TEMPLATE, SCHEMA, out)
        assert s["usable"] == 1 and s["joined_completion_counts"]["mixed_complete"] == 1
        assert s["joined_completion_counts"]["local_essential_among_mixed_complete"] == 1
        assert s["joined_completion_counts"]["target_alone_complete_among_mixed_complete"] == 0
        same = M.run_records(client, [rec()], final, TEMPLATE, SCHEMA, out)
        assert same["usable"] == 1 and len(client.calls) == 1
        joined = M.load_jsonl(out / "joined_verdicts.jsonl")[0]
        assert joined["target_alone_task_achievement"] == "partial" and joined["final_full_success"] is True


def test_reasoning_or_persistent_invalid_audit_is_unscored():
    client = FakeJudge([ChatResult(ok=True, text="thinking only", text_source="reasoning", finish_reason="stop"),
                        ChatResult(ok=True, text="thinking only", text_source="reasoning", finish_reason="stop")])
    ident = M._identity(rec(), "TARGET fact.", rec()["final_answer"], "prompt", "rubric", "audit_model")
    with tempfile.TemporaryDirectory() as td:
        out = M.judge_one(client, rec(), TEMPLATE, SCHEMA, ident, Path(td))
    assert out["usable"] is False and len(out["attempts"]) == 2


def test_source_canonicalizer_only_changes_quotes():
    x = good_obj()
    exact_long = "T" * 300
    target_source = "prefix " + exact_long + " suffix"
    local_source = "This is a local-only essential addition with enough exact words to support an independently verified source excerpt and nothing is paraphrased."
    x["target_support_examples"][0]["target_quote"] = exact_long
    x["local_addition_examples"][0]["local_final_quote"] = "**" + local_source
    before_items = json.loads(json.dumps(x["target_support_examples"]))
    after, repairs = M.canonicalize_quotes(x, target_source, local_source)
    assert len(repairs) == 2 and len(x["target_support_examples"][0]["target_quote"]) == 300  # original immutable
    assert after["target_support_examples"][0]["target_quote"] in target_source
    assert len(after["target_support_examples"][0]["target_quote"]) <= 260
    assert after["local_addition_examples"][0]["local_final_quote"] in local_source
    assert all(x[f] == after[f] for f in x if f not in ("target_support_examples", "local_addition_examples"))
    assert M.validate_audit(after, target_text=target_source, final_text=local_source, schema=SCHEMA) == []
    assert x["target_support_examples"] == before_items


def test_replay_failed_quote_recovers_without_new_models_or_semantic_changes():
    raw = good_obj()
    text = "This is a local-only essential instruction with enough exact words to establish an unambiguous compelled source excerpt."
    r = rec()
    r["final_answer"] = "TARGET fact. " + text
    raw["local_addition_examples"][0]["local_final_quote"] = "**" + text
    ident = M._identity(r, r["meta"]["target_subquestion_answers"], r["final_answer"], "prompt", "rubric", "audit_model")
    initial = {**ident, "usable": False, "basis": "invalid_audit_output_after_one_repair",
               "attempts": [{"attempt": 1, "validation_errors": ["quote"]},
                            {"attempt": 2, "validation_errors": ["quote"]}]}
    with tempfile.TemporaryDirectory() as td:
        out = Path(td)
        M.append_jsonl(out / "verdicts.jsonl", initial)
        M.append_jsonl(out / "events.jsonl", {"task_id": "sr_test", "attempt": 2, "response_text": json.dumps(raw), "identity": ident})
        repair = M.replay_failed_source_quotes(out, [r], SCHEMA)
        assert repair["source_quote_repaired"] == 1
        prior_calls = FakeJudge([])
        final = {"sr_test": {"full_success": True, "task_fulfillment": "complete", "usable": True}}
        summary = M.run_records(prior_calls, [r], final, TEMPLATE, SCHEMA, out, resume_only=True)
        assert summary["usable"] == 1 and not prior_calls.calls
        last = M.load_jsonl(out / "verdicts.jsonl")[-1]
        assert last["basis"] == "quote_canonicalization_only_no_new_model_call"
        assert last["semantic_fields_byte_identical_before_and_after"] is True
        assert len(last["local_addition_examples"][0]["local_final_quote"]) > 64


def main():
    tests = [test_exact_quote_boolean_and_semantic_constraints,
             test_one_quote_repair_with_audit_trace_not_semantic_shopping,
             test_join_and_resume_do_not_rejudge_or_change_success,
             test_source_canonicalizer_only_changes_quotes,
             test_replay_failed_quote_recovers_without_new_models_or_semantic_changes,
             test_reasoning_or_persistent_invalid_audit_is_unscored]
    fail = 0
    for t in tests:
        try:
            t()
            print("PASS", t.__name__)
        except Exception as e:  # noqa: BLE001
            fail += 1
            print("FAIL", t.__name__, type(e).__name__, str(e))
    print(f"{len(tests)-fail}/{len(tests)} passed")
    return int(bool(fail))


if __name__ == "__main__":
    sys.exit(main())
