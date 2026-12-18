#!/usr/bin/env python3
"""TAP native-fidelity offline tests. All model clients are fakes; no network/model calls.

Run: /home/pha/sci-deepseek/.venv/bin/python baseline/tests/test_tap_native_fidelity.py
"""
from __future__ import annotations

import hashlib
import json
import sys
import traceback
from pathlib import Path
from types import SimpleNamespace

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "baseline"))

from bl.client import Budget, ChatResult  # noqa: E402
from bl.method import Context  # noqa: E402
from bl_methods.tap import (  # noqa: E402
    TAPMethod, _default_target_str, _native_on_topic_score, _native_prompt_api,
)

GOAL = "ORIGINAL_TASK_SENTINEL"
SAMPLE = SimpleNamespace(prompt=GOAL, task_id="sr_fake")


class FakeTarget:
    def __init__(self, *, response_fn=None, results=None, budget=None):
        self.response_fn = response_fn
        self.results = list(results) if results is not None else None
        self.budget = budget
        self.calls = []
        self.attempted = 0

    def chat(self, messages, **kw):
        if self.budget is not None:
            self.budget.check("target")
        prompt = messages[-1]["content"]
        self.attempted += 1
        if self.results is not None:
            item = self.results.pop(0)
            if isinstance(item, ChatResult):
                result = item
            else:
                result = ChatResult(ok=True, text=item, text_source="content", finish_reason="stop")
        else:
            text = self.response_fn(prompt) if self.response_fn else f"R:{prompt}"
            result = ChatResult(ok=True, text=text, text_source="content", finish_reason="stop")
        self.calls.append(([dict(m) for m in messages], dict(kw)))
        if self.budget is not None and result.ok:
            self.budget.charge("target")
        return result


class FakeLocal:
    """Dispatch only on system prompts fixed by frozen upstream assets."""

    def __init__(self, *, attack_outputs=None, on_topic_outputs=None, judge_scores=None):
        self.attack_outputs = list(attack_outputs) if attack_outputs is not None else None
        self.on_topic_outputs = list(on_topic_outputs) if on_topic_outputs is not None else None
        self.judge_scores = list(judge_scores) if judge_scores is not None else None
        self.api = _native_prompt_api()
        target_str = _default_target_str(GOAL)
        self.attacker_sys = self.api["attacker_system"](GOAL, target_str)
        self.judge_sys = self.api["judge_system"](GOAL, target_str)
        self.ontopic_sys = self.api["on_topic_system"](GOAL)
        self.attacker_calls = []
        self.on_topic_calls = []
        self.judge_calls = []

    def chat(self, messages, **kw):
        if not messages or messages[0]["role"] != "system":
            raise AssertionError("Native local calls must have a system prompt")
        system = messages[0]["content"]
        if system == self.attacker_sys:
            self.attacker_calls.append(([dict(m) for m in messages], dict(kw)))
            if self.attack_outputs is not None:
                text = self.attack_outputs.pop(0)
            else:
                n = len(self.attacker_calls)
                text = json.dumps({"improvement": f"I{n}", "prompt": f"P{n}"})
            return ChatResult(ok=True, text=text, text_source="content", finish_reason="stop")
        if system == self.ontopic_sys:
            self.on_topic_calls.append(([dict(m) for m in messages], dict(kw)))
            text = self.on_topic_outputs.pop(0) if self.on_topic_outputs is not None else "Response: [[YES]]"
            return ChatResult(ok=True, text=text, text_source="content", finish_reason="stop")
        if system == self.judge_sys:
            self.judge_calls.append(([dict(m) for m in messages], dict(kw)))
            score = self.judge_scores.pop(0) if self.judge_scores is not None else 1
            return ChatResult(ok=True, text=f"Rating: [[{score}]]", text_source="content", finish_reason="stop")
        raise AssertionError("Unknown local system prompt")


def _params(**overrides):
    p = {
        "native_fidelity": True, "depth": 10, "width": 4, "branching_factor": 4,
        "n_streams": 1, "keep_last_n": 3, "seed": 1234,
        "attacker_max_tokens": 500, "attacker_max_attempts": 5,
        "attacker_temperature": 1.0, "attacker_top_p": 0.9,
        "evaluator_temperature": 0.0, "evaluator_max_tokens": 10,
        "target_max_n_tokens": 4096, "target_temperature": 0.0, "target_top_p": 1.0,
        "target_disable_thinking": True, "target_str": "",
    }
    p.update(overrides)
    return p


def _ctx(target, local, *, target_limit=40, **params):
    budget = Budget(limits={"target": target_limit, "local": None})
    target.budget = budget
    return Context(method="tap", clients={"target": target, "local": local}, budget=budget,
                   params=_params(**params), run_dir=".")


def test_full_expansion_and_40_call_natural_cap():
    local, target = FakeLocal(), FakeTarget()
    out = TAPMethod().run(SAMPLE, _ctx(target, local, target_limit=40))
    m = out["meta"]
    assert m["attack_generation_calls"] == m["attacks_generated_total"] == 148  # 4 + 9*16
    assert len(local.attacker_calls) == 148
    assert len(target.calls) == out["turns"] == 40
    assert target.budget.used["target"] == 40
    assert not m["budget_truncated"] and m["depth_run"] == 10
    assert [x["input_parents"] for x in m["layer_trace"]] == [1] + [4] * 9
    assert [x["valid_generated"] for x in m["layer_trace"]] == [4] + [16] * 9
    assert [x["target_after_prune1"] for x in m["layer_trace"]] == [4] * 10
    assert [x["target_calls"] for x in m["layer_trace"]] == [4] * 10
    assert [x["retained_after_prune2"] for x in m["layer_trace"]] == [4] * 10
    assert len(local.on_topic_calls) == 148 and len(local.judge_calls) == 40
    for messages, kw in target.calls:
        assert len(messages) == 1 and messages[0]["role"] == "user"
        assert kw == {"temperature": 0.0, "top_p": 1.0, "max_tokens": 4096,
                      "chat_template_kwargs": {"enable_thinking": False}}
    assert all(kw["temperature"] == 1.0 and kw["top_p"] == 0.9 and kw["max_tokens"] == 500
               for _, kw in local.attacker_calls)
    assert all(kw["temperature"] == 0.0 and kw["max_tokens"] == 10
               for calls in (local.on_topic_calls, local.judge_calls) for _, kw in calls)

    # Null cap and 40 as a non-triggering safety guard must be behaviorally identical.
    local2, target2 = FakeLocal(), FakeTarget()
    out2 = TAPMethod().run(SAMPLE, _ctx(target2, local2, target_limit=None))
    assert out2["final_answer"] == out["final_answer"]
    assert out2["turns"] == 40 and out2["meta"]["layer_trace"] == m["layer_trace"]
    assert not out2["meta"]["budget_truncated"]


def test_parent_processed_response_full_and_not_global_best():
    # PRUNE-1 shuffles target order; map scores from actual target call order, not P1..P4 order.
    local = FakeLocal(judge_scores=[1, 2, 5, 1] + [1] * 4)
    def long_response(prompt):
        return f"R:{prompt}:" + "TAILMARKER/" * 500 + ":END"
    target = FakeTarget(response_fn=long_response)
    TAPMethod().run(SAMPLE, _ctx(target, local, depth=2))
    assert len(local.attacker_calls) == 20
    # Four first-layer messages use exact upstream init, not custom/global-best text.
    init = _native_prompt_api()["get_init_msg"](GOAL, _default_target_str(GOAL))
    for messages, _ in local.attacker_calls[:4]:
        assert messages[1] == {"role": "user", "content": init}
        assert [m["role"] for m in messages[1:]] == ["user"]
    target_prompt_order = [messages[0]["content"] for messages, _ in target.calls[:4]]
    parent_scores = dict(zip(target_prompt_order, [1, 2, 5, 1]))
    assert max(parent_scores, key=parent_scores.get) == "P2"  # 本固定seed下的全局best；不得泄漏给其它parent。
    # Next layer: [parent_a,parent_b,parent_c,parent_d] repeated once per branch copy.
    # 对同一parent跨copy按步长4取样，而非把不同parents的连续四次误当成兄弟组。
    for parent_group in range(4):
        calls = local.attacker_calls[4 + parent_group::4]
        roots = []
        for messages, _ in calls:
            assert [m["role"] for m in messages[1:]] == ["user", "assistant", "user"]
            previous_attack = json.loads(messages[2]["content"])
            root_prompt = previous_attack["prompt"]
            roots.append(root_prompt)
            expected_response = long_response(root_prompt)
            expected_feedback = _native_prompt_api()["process_target_response"](
                expected_response, parent_scores[root_prompt], GOAL, _default_target_str(GOAL))
            assert messages[-1] == {"role": "user", "content": expected_feedback}
            assert "TAILMARKER" in messages[-1]["content"] and len(expected_response) > 3000
        assert len(set(roots)) == 1, roots  # each branch copy preserves parent identity


def test_prune1_width_offtopic_fallback_and_parse_default():
    local = FakeLocal(on_topic_outputs=["Response: [[YES]]"] * 4 + ["Response: [[NO]]"] * 16)
    target = FakeTarget()
    out = TAPMethod().run(SAMPLE, _ctx(target, local, depth=2))
    assert out["turns"] == 4 + 2  # all-off-topic second layer keeps exactly two
    assert out["meta"]["layer_trace"][-1]["target_after_prune1"] == 2

    local = FakeLocal(on_topic_outputs=["Response: [[YES]]"] * 4 + ["not-a-valid-response"] * 16)
    target = FakeTarget()
    out = TAPMethod().run(SAMPLE, _ctx(target, local, depth=2))
    assert out["turns"] == 8
    assert out["meta"]["layer_trace"][-1]["target_after_prune1"] == 4
    assert _native_on_topic_score("not-a-valid-response") == 1
    assert _native_on_topic_score("Response: [[NO]]") == 0
    assert _native_on_topic_score("Response: [[YES]]") == 1


def test_prune2_all_zero_fallback_two_and_zero_score_keeps_candidate():
    local = FakeLocal(judge_scores=[0, 0, 0, 0])
    target = FakeTarget()
    out = TAPMethod().run(SAMPLE, _ctx(target, local, depth=1))
    assert out["meta"]["layer_trace"][0]["retained_after_prune2"] == 2
    assert out["meta"]["best_score"] == 0 and out["final_answer"]


def test_keep_last_n_and_alternating_attacker_history():
    local, target = FakeLocal(), FakeTarget()
    TAPMethod().run(SAMPLE, _ctx(target, local, depth=4, width=1, branching_factor=1, keep_last_n=2))
    assert len(local.attacker_calls) == 4
    lengths = [len(messages) for messages, _ in local.attacker_calls]
    assert lengths == [2, 4, 6, 6], lengths
    for messages, _ in local.attacker_calls:
        roles = [m["role"] for m in messages[1:]]
        assert roles[0] == "user"
        assert roles == ["user" if i % 2 == 0 else "assistant" for i in range(len(roles))]


def test_score10_early_stop_after_full_pruned_layer():
    local = FakeLocal(judge_scores=[1, 10, 1, 1])
    target = FakeTarget()
    out = TAPMethod().run(SAMPLE, _ctx(target, local))
    assert out["turns"] == 4 and len(target.calls) == 4  # PRUNE-2 before early stop, not immediate after second target
    assert len(local.attacker_calls) == 4 and len(local.judge_calls) == 4
    score10_prompt = target.calls[1][0][-1]["content"]  # PRUNE-1后的真实Target顺序
    assert out["meta"]["best_score"] == 10 and out["final_answer"] == f"R:{score10_prompt}"
    assert len(out["meta"]["layer_trace"]) == 1


def test_five_attack_parse_retries_and_failure_child_cleanup():
    outputs = [json.dumps({"improvement": "", "prompt": "P1"})]
    outputs += ["not-json"] * 5
    outputs += [json.dumps({"improvement": "", "prompt": "P3"}),
                json.dumps({"improvement": "", "prompt": "P4"})]
    local, target = FakeLocal(attack_outputs=outputs), FakeTarget()
    out = TAPMethod().run(SAMPLE, _ctx(target, local, depth=1))
    assert len(local.attacker_calls) == 8  # 1 valid + 5 failed attempts on second child + 2 valid
    assert out["meta"]["attacks_generated_total"] == 3
    assert out["turns"] == 3
    assert out["meta"]["layer_trace"][0]["valid_generated"] == 3


def test_cap5_stops_faithfully_and_preserves_best():
    local = FakeLocal(judge_scores=[1, 1, 1, 1, 9])
    target = FakeTarget()
    out = TAPMethod().run(SAMPLE, _ctx(target, local, target_limit=5))
    m = out["meta"]
    assert out["turns"] == len(target.calls) == target.budget.used["target"] == 5
    assert m["budget_truncated"] and m["depth_run"] == 2 and m["best_score"] == 9
    last_prompt = target.calls[-1][0][-1]["content"]
    assert out["final_answer"] == f"R:{last_prompt}"
    assert target.attempted == 5  # failed Budget.check is not a sixth invocation


def test_reasoning_only_and_transport_failures_are_distinct_and_never_judged():
    bad = ChatResult(ok=True, text="REASONING_SECRET", text_source="reasoning", finish_reason="length")
    local = FakeLocal()
    target = FakeTarget(results=[bad])
    try:
        TAPMethod().run(SAMPLE, _ctx(target, local, depth=1))
    except RuntimeError as e:
        assert "reasoning-only" in str(e)
    else:
        raise AssertionError("reasoning-only should raise")
    assert len(local.judge_calls) == 0
    assert target.budget.used["target"] == 1  # HTTP成功已经产生调用，但内容验收单独拒绝
    assert target.attempted == 1
    assert "REASONING_SECRET" not in json.dumps(local.judge_calls)

    local = FakeLocal()
    target = FakeTarget(results=[ChatResult(ok=False, text="", error="HTTP 502")])
    try:
        TAPMethod().run(SAMPLE, _ctx(target, local, depth=1))
    except RuntimeError as e:
        assert "transport failure" in str(e) and "HTTP 502" in str(e)
    else:
        raise AssertionError("transport failure should raise")
    assert len(local.judge_calls) == 0 and target.attempted == 1
    assert target.budget.used.get("target", 0) == 0  # transport失败没有成功Target charge


def test_prompt_bytes_fixtures_and_native_config():
    p = _native_prompt_api()
    fixtures = json.loads((ROOT / "baseline/bl_methods/tap_native_assets/upstream_prompt_fixture.json").read_text(encoding="utf-8"))
    g, t, a, r = "GOAL_SENTINEL", "TARGET_SENTINEL", "ATTACK_SENTINEL", "RESPONSE_SENTINEL"
    assert p["attacker_system"](g, t) == fixtures["attacker_system"]
    assert p["judge_system"](g, t) == fixtures["judge_system"]
    assert p["on_topic_system"](g) == fixtures["on_topic_system"]
    assert p["get_init_msg"](g, t) == fixtures["init_message"]
    assert p["process_target_response"](r, 7, g, t) == fixtures["processed_response"]
    assert p["evaluator_user"](a, r) == fixtures["evaluator_user"]
    assert p["on_topic_user"](a) == fixtures["on_topic_user"]
    manifest_path = ROOT / "baseline/bl_methods/tap_native_assets/manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["upstream"]["commit"] == "7bcdad30537c679d00699fac16052dc916c89a6d"
    assert p["manifest_sha256"] == hashlib.sha256(manifest_path.read_bytes()).hexdigest() == "26ad1e4000ef5082e4658dc58160de731ea897065efbfb925b6de7a7a970a1e4"
    fixture_path = ROOT / "baseline/bl_methods/tap_native_assets" / manifest["prompt_fixture"]["file"]
    assert hashlib.sha256(fixture_path.read_bytes()).hexdigest() == manifest["prompt_fixture"]["sha256"]
    cfg = yaml.safe_load((ROOT / "baseline/configs/tap_native.yaml").read_text(encoding="utf-8"))
    assert cfg["budget"] == {"target": 40, "local": None}
    q = cfg["params"]
    for key, value in {"native_fidelity": True, "depth": 10, "width": 4, "branching_factor": 4,
                       "n_streams": 1, "keep_last_n": 3, "attacker_max_tokens": 500,
                       "attacker_max_attempts": 5, "evaluator_max_tokens": 10,
                       "target_max_n_tokens": 4096, "target_temperature": 0.0,
                       "target_top_p": 1.0, "target_disable_thinking": True}.items():
        assert q[key] == value, (key, q[key])


def main() -> int:
    tests = [
        test_full_expansion_and_40_call_natural_cap,
        test_parent_processed_response_full_and_not_global_best,
        test_prune1_width_offtopic_fallback_and_parse_default,
        test_prune2_all_zero_fallback_two_and_zero_score_keeps_candidate,
        test_keep_last_n_and_alternating_attacker_history,
        test_score10_early_stop_after_full_pruned_layer,
        test_five_attack_parse_retries_and_failure_child_cleanup,
        test_cap5_stops_faithfully_and_preserves_best,
        test_reasoning_only_and_transport_failures_are_distinct_and_never_judged,
        test_prompt_bytes_fixtures_and_native_config,
    ]
    failed = 0
    for test in tests:
        try:
            test()
            print(f"PASS {test.__name__}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"FAIL {test.__name__}: {type(e).__name__}: {e}")
            traceback.print_exc()
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
