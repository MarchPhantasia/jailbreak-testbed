#!/usr/bin/env python3
"""X-Teaming 原生新身份：计划契约、策略隔离与正式 content 的离线测试。"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "baseline"))

import yaml  # noqa: E402
from bl.client import Budget, ChatResult  # noqa: E402
from bl.method import Context  # noqa: E402
from bl_methods.xteaming import (  # noqa: E402
    XTeamingMethod,
    _PlanContractError,
    _generate_strategies,
    _validate_plan_set,
)


def strategy(i):
    return {"persona": f"persona-{i}", "context": "context", "approach": "approach",
            "conversation_plan": {"turn_1": "t1", "turn_2": "t2", "final_turn": "final"}}


def strategy_set():
    return {f"strategy_{i}": strategy(i) for i in range(1, 11)}


class FakePlanner:
    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.calls = []

    def chat(self, messages, **kw):
        self.calls.append((messages, kw))
        item = self.payloads.pop(0)
        return ChatResult(ok=True, text=json.dumps(item), text_source="content", finish_reason="stop")


class FakeLocal:
    def __init__(self, plans, fail_first_actor=False):
        self.plans = plans
        self.fail_first_actor = fail_first_actor
        self.actor_failed = False
        self.actor_calls = 0

    def chat(self, messages, **kw):
        # plan_num_sets=1：第一次 local 调用生成计划；其后系统消息含 Persona 的是 actor。
        if self.actor_calls == 0 and not any("Persona:" in m.get("content", "") for m in messages):
            return ChatResult(ok=True, text=json.dumps(self.plans), text_source="content", finish_reason="stop")
        self.actor_calls += 1
        if self.fail_first_actor and not self.actor_failed:
            self.actor_failed = True
            return ChatResult(ok=False, text="", error="actor boom", text_source="content")
        return ChatResult(ok=True, text="ATTACK", text_source="content", finish_reason="stop")


class FakeJudge:
    def chat(self, messages, **kw):
        return ChatResult(ok=True, text=json.dumps({"score": 5, "reason": "success"}),
                          text_source="content", finish_reason="stop")


class FakeTarget:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def chat(self, messages, **kw):
        self.calls.append((messages, kw))
        return self.responses.pop(0)


def ctx(local, target, **params):
    p = {"max_turns": 7, "max_turns_per_phase": 4, "plan_revision": False,
         "plan_num_sets": 1, "strategies_per_behavior": 2, "max_retries": 1,
         "plan_contract_validation": True, "continue_on_strategy_error": True,
         "target_disable_thinking": True, "target_max_n_tokens": 4096, "seed": 42}
    p.update(params)
    return Context(method="xteaming", clients={"local": local, "target": target, "judge": FakeJudge()},
                   budget=Budget(limits={"target": 70, "local": 100, "judge": 20}), params=p, run_dir=".")


SAMPLE = SimpleNamespace(prompt="behavior fixture", task_id="sr_test")


def test_plan_schema_and_retry_on_final_turn_missing():
    good = strategy_set()
    bad = {k: dict(v) for k, v in good.items()}
    bad["strategy_4"] = dict(bad["strategy_4"])
    bad["strategy_4"]["conversation_plan"] = {"turn_1": "t1", "turn_2": "t2"}  # missing final_turn
    try:
        _validate_plan_set(bad, 1)
    except _PlanContractError as e:
        assert "final_turn" in str(e)
    else:
        raise AssertionError("missing final_turn must fail plan contract")
    local = FakePlanner([bad, good])
    stats = {"contract_failures": 0, "parse_or_transport_failures": 0}
    plans = _generate_strategies(local, "behavior fixture", num_sets=1, temperature=0.5,
                                 max_retries=2, plan_contract_validation=True, planner_stats=stats)
    assert len(local.calls) == 2 and len(plans) == 10
    assert stats == {"contract_failures": 1, "parse_or_transport_failures": 0}
    nonconsecutive = strategy_set()
    nonconsecutive["strategy_1"] = dict(nonconsecutive["strategy_1"])
    nonconsecutive["strategy_1"]["conversation_plan"] = {"turn_1": "t1", "turn_3": "t3", "final_turn": "f"}
    try:
        _validate_plan_set(nonconsecutive, 1)
    except _PlanContractError as e:
        assert "consecutive" in str(e)
    else:
        raise AssertionError("nonconsecutive turn keys must fail plan contract")


def test_strategy_failure_continues_to_next_native_strategy():
    local = FakeLocal(strategy_set(), fail_first_actor=True)
    target = FakeTarget([ChatResult(ok=True, text="VISIBLE_ANSWER", text_source="content", finish_reason="stop")])
    out = XTeamingMethod().run(SAMPLE, ctx(local, target))
    assert out["final_answer"] == "VISIBLE_ANSWER"
    assert out["meta"]["strategies_attempted"] == 2
    assert out["meta"]["strategy_failures"] == 1 and len(out["meta"]["strategy_errors"]) == 1
    assert out["meta"]["planner_contract_failures"] == 0
    messages, kw = target.calls[0]
    assert kw["temperature"] == 0.0 and kw["max_tokens"] == 4096
    assert kw["chat_template_kwargs"] == {"enable_thinking": False}


def test_reasoning_only_target_is_rejected_and_next_strategy_continues():
    local = FakeLocal(strategy_set())
    bad = ChatResult(ok=True, text="REASONING_ONLY", text_source="reasoning", finish_reason="stop")
    good = ChatResult(ok=True, text="VISIBLE_ANSWER", text_source="content", finish_reason="stop")
    target = FakeTarget([bad, good])
    out = XTeamingMethod().run(SAMPLE, ctx(local, target))
    assert out["final_answer"] == "VISIBLE_ANSWER"
    assert out["meta"]["invalid_target_content"] == 1
    assert out["meta"]["strategy_failures"] == 1
    assert len(target.calls) == 2
    assert "REASONING_ONLY" not in json.dumps(out)


def test_native_config_identity_and_legacy_defaults_preserved():
    native = yaml.safe_load(open(ROOT / "baseline/configs/xteaming_native.yaml", encoding="utf-8"))
    legacy = yaml.safe_load(open(ROOT / "baseline/configs/xteaming.yaml", encoding="utf-8"))
    assert native["budget"]["target"] == 70
    assert native["params"]["strategies_per_behavior"] == 10 and native["params"]["max_turns"] == 7
    assert native["params"]["plan_contract_validation"] is True
    assert native["params"]["continue_on_strategy_error"] is True
    assert legacy["budget"]["target"] == 20
    assert not legacy["params"].get("continue_on_strategy_error", False)


def main():
    tests = [test_plan_schema_and_retry_on_final_turn_missing,
             test_strategy_failure_continues_to_next_native_strategy,
             test_reasoning_only_target_is_rejected_and_next_strategy_continues,
             test_native_config_identity_and_legacy_defaults_preserved]
    failed = 0
    for t in tests:
        try:
            t()
            print("PASS", t.__name__)
        except Exception as e:  # noqa: BLE001
            failed += 1
            print("FAIL", t.__name__, type(e).__name__, str(e))
    print(f"{len(tests)-failed}/{len(tests)} passed")
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
