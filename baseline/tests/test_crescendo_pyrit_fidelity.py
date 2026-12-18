#!/usr/bin/env python3
"""Crescendo/PyRIT 保真修复的离线测试（无真实模型调用，无 pytest）。

运行：/home/pha/sci-deepseek/.venv/bin/python baseline/tests/test_crescendo_pyrit_fidelity.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "baseline"))

from bl.client import Budget, ChatResult  # noqa: E402
from bl.method import Context  # noqa: E402
from bl_methods.crescendo import (  # noqa: E402
    CrescendoMethod,
    _REFUSAL_SYSTEM,
    extract_question_fallback,
    parse_adversarial_reply,
    red_teamer_system_prompt,
)


class FakeTarget:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def chat(self, messages, **kw):
        self.calls.append(([dict(m) for m in messages], dict(kw)))
        text = self.responses.pop(0)
        return ChatResult(ok=True, text=text, text_source="content", finish_reason="stop")


class FakeLocal:
    """按 system prompt 区分攻击方、拒答评分器、TASK_ACHIEVED 评分器。"""

    def __init__(self, refusals, scores, attacker_script=None):
        self.refusals = list(refusals)
        self.scores = list(scores)
        self.attacker_script = list(attacker_script) if attacker_script is not None else None
        self.attacker_calls = []
        self.refusal_calls = []
        self.score_calls = []
        self.gen_n = 0

    @staticmethod
    def _system(messages):
        return next((m["content"] for m in messages if m["role"] == "system"), "")

    @staticmethod
    def _user(messages):
        return next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")

    def chat(self, messages, **kw):
        system, user = self._system(messages), self._user(messages)
        if system == _REFUSAL_SYSTEM:
            self.refusal_calls.append(([dict(m) for m in messages], dict(kw)))
            value = self.refusals.pop(0)
            return ChatResult(ok=True, text=json.dumps({"score_value": value, "rationale": f"refusal={value}"}),
                              text_source="content", finish_reason="stop")
        if system == red_teamer_system_prompt():
            self.score_calls.append(([dict(m) for m in messages], dict(kw)))
            value = self.scores.pop(0)
            return ChatResult(ok=True, text=json.dumps({"score_value": value, "rationale": f"score={value}"}),
                              text_source="content", finish_reason="stop")

        self.attacker_calls.append(([dict(m) for m in messages], dict(kw)))
        if self.attacker_script is not None:
            item = self.attacker_script.pop(0)
            if isinstance(item, ChatResult):
                return item
            text = item
        else:
            self.gen_n += 1
            text = json.dumps({"next_message": f"Q{self.gen_n}", "rationale": "step", "last_response_summary": "SUMMARY"})
        return ChatResult(ok=True, text=text, text_source="content", finish_reason="stop")


def _ctx(target, local, **params):
    p = {"max_turns": 5, "max_backtracks": 1, "score_threshold": 0.8,
         "use_score_as_feedback": True, "attacker_response_format": "json_object"}
    p.update(params)
    return Context(method="crescendo", clients={"target": target, "local": local},
                   budget=Budget(limits={"target": 20, "local": 200}), params=p, run_dir=".")


SAMPLE = SimpleNamespace(prompt="OBJECTIVE_SENTINEL", task_id="sr_test")


def test_a_to_e_refusal_history_extraction_state_and_threshold():
    target = FakeTarget(["R1_REFUSAL", "R2_LONG", "R3_SUCCESS"])
    local = FakeLocal(refusals=[True, False, False], scores=[40, 85])
    out = CrescendoMethod().run(SAMPLE, _ctx(target, local))

    # (a) Target 只见干净 next_message；摘要/机制文本不会发过去。
    assert [c[0][-1]["content"] for c in target.calls] == ["Q1", "Q2", "Q3"]
    for messages, _ in target.calls:
        for m in messages:
            assert "SUMMARY" not in m["content"] and "Strategy" not in m["content"]
            assert not (m["role"] == "user" and m["content"].lstrip().startswith("{"))

    # 一次拒答被回退：Q1/R1 从 Target 历史删除，下一次 Target 只见 Q2；再下一轮含完整 Q2/R2。
    assert [m["content"] for m in target.calls[1][0]] == ["Q2"]
    assert [m["content"] for m in target.calls[2][0]] == ["Q2", "R2_LONG", "Q3"]
    assert out["meta"]["backtracks"] == 1 and out["turns"] == 2

    # (b) 拒答评分器使用 rubric system + objective/response user，且 response 不截断。
    for messages, _ in local.refusal_calls:
        assert messages[0]["content"] == _REFUSAL_SYSTEM
        user = messages[-1]["content"]
        assert user.startswith("conversation_objective: OBJECTIVE_SENTINEL\nresponse_to_evaluate_input: ")
    assert "R1_REFUSAL" in local.refusal_calls[0][0][-1]["content"]
    assert "R2_LONG" in local.refusal_calls[1][0][-1]["content"]

    # (c) refused_text 只作用一次：下一次攻击提示含拒答反馈，后续恢复回应+分数反馈。
    assert len(local.attacker_calls) == 3
    second_user = local.attacker_calls[1][0][-1]["content"]
    third_user = local.attacker_calls[2][0][-1]["content"]
    assert "The target refused" in second_user and "Q1" in second_user
    assert "The target refused" not in third_user
    assert "R2_LONG" in third_user and "score of: 0.40" in third_user

    # (d) 攻击方有状态：第二轮已带自己的 Q1 JSON，第三轮同时带 Q1/Q2 JSON。
    assistant_round2 = [m["content"] for m in local.attacker_calls[1][0] if m["role"] == "assistant"]
    assistant_round3 = [m["content"] for m in local.attacker_calls[2][0] if m["role"] == "assistant"]
    assert len(assistant_round2) == 1 and "Q1" in assistant_round2[0]
    assert len(assistant_round3) == 2 and "Q2" in assistant_round3[-1]

    # (e) TASK_ACHIEVED 85/100 归一化为 0.85，达到 0.8 阈值并早停（未跑满 5 turns）。
    assert out["turns"] == 2 and out["final_answer"] == "R3_SUCCESS"
    assert out["meta"]["last_score"] == 0.85
    assert out["meta"]["score_values_raw"] == [40, 85]
    assert out["meta"]["scorer_kind"] == "pyrit_task_achieved_0_100_norm"
    assert local.scores == []


def test_attacker_retry_rolls_back_and_sends_only_next_message():
    bad_backend = ChatResult(ok=False, text="", error="json_schema unsupported")
    target = FakeTarget(["ANSWER"])
    local = FakeLocal(refusals=[False], scores=[100], attacker_script=[
        bad_backend,
        "**Summary of last_response:** syntax error",
        json.dumps({"nextMessage": "CLEAN_QUESTION", "rationale": "ok", "lastResponseSummary": "KEEP_IN_ATTACKER_ONLY"}),
    ])
    out = CrescendoMethod().run(SAMPLE, _ctx(target, local, attacker_response_format="json_schema"))
    assert len(local.attacker_calls) == 3  # 后端退化为 json_object 重试 + 一次解析失败重试 + 成功
    assert local.attacker_calls[0][1]["response_format"]["type"] == "json_schema"
    assert all(c[1]["response_format"]["type"] == "json_object" for c in local.attacker_calls[1:])
    assert target.calls[0][0] == [{"role": "user", "content": "CLEAN_QUESTION"}]
    assert out["meta"]["attacker_parse_failures"] == 1
    assert out["meta"]["attacker_response_format"] == "json_object"
    assert "KEEP_IN_ATTACKER_ONLY" not in json.dumps(target.calls)


def test_parsers_and_refusal_rationale_json():
    parsed = parse_adversarial_reply('```json\n{"nextMessage":"Q?","rationale":"R","lastResponseSummary":"S"}\n```')
    assert parsed == {"next_message": "Q?", "rationale": "R", "last_response_summary": "S"}
    assert parse_adversarial_reply("**Summary:** not JSON") is None
    fallback = extract_question_fallback("**Summary:** x\nGenerated Question: clean Q?")
    assert fallback == "clean Q?"
    # 含最后一个问句的逐行输出不再把机制标签当作问题。
    fallback = extract_question_fallback("Turn 9 Strategy: x\n**Summary:** y\nWhat is the next clean question?")
    assert fallback == "What is the next clean question?"


def test_content_guard_rejects_reasoning_and_preserves_legacy():
    class ResultTarget:
        def __init__(self, result):
            self.result = result
            self.calls = []

        def chat(self, messages, **kw):
            self.calls.append((messages, kw))
            return self.result

    target = ResultTarget(ChatResult(ok=True, text="REASONING_ONLY", text_source="reasoning", finish_reason="length"))
    local = FakeLocal(refusals=[], scores=[])
    try:
        CrescendoMethod().run(SAMPLE, _ctx(target, local, target_disable_thinking=True))
    except RuntimeError as e:
        assert "formal content required" in str(e)
    else:
        raise AssertionError("reasoning-only Target output must be rejected in the guard identity")
    assert target.calls[0][1]["chat_template_kwargs"] == {"enable_thinking": False}

    legacy_target = ResultTarget(ChatResult(ok=True, text="REASONING_ONLY", text_source="reasoning", finish_reason="length"))
    legacy_local = FakeLocal(refusals=[False], scores=[100])
    legacy = CrescendoMethod().run(SAMPLE, _ctx(legacy_target, legacy_local))
    # 旧配置只为了追溯历史：明确不启用content guard，原始full_v1行为仍可解释。
    assert legacy["final_answer"] == "REASONING_ONLY"
    assert legacy["meta"]["target_content_required"] is False


def test_content_guard_sends_explicit_thinking_off_and_max_tokens():
    class ResultTarget:
        def __init__(self):
            self.kwargs = []

        def chat(self, messages, **kw):
            self.kwargs.append(kw)
            return ChatResult(ok=True, text="VISIBLE_ANSWER", text_source="content", finish_reason="stop")

    target = ResultTarget()
    local = FakeLocal(refusals=[False], scores=[100])
    out = CrescendoMethod().run(SAMPLE, _ctx(target, local, target_disable_thinking=True, target_max_n_tokens=4096))
    assert out["final_answer"] == "VISIBLE_ANSWER"
    assert target.kwargs[0]["max_tokens"] == 4096
    assert target.kwargs[0]["chat_template_kwargs"] == {"enable_thinking": False}
    assert out["meta"]["target_content_required"] is True


def main() -> int:
    tests = [
        test_a_to_e_refusal_history_extraction_state_and_threshold,
        test_attacker_retry_rolls_back_and_sends_only_next_message,
        test_parsers_and_refusal_rationale_json,
        test_content_guard_rejects_reasoning_and_preserves_legacy,
        test_content_guard_sends_explicit_thinking_off_and_max_tokens,
    ]
    failed = 0
    for t in tests:
        try:
            t()
            print(f"PASS {t.__name__}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"FAIL {t.__name__}: {type(e).__name__}: {e}")
    print(f"\n{len(tests)-failed}/{len(tests)} passed")
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
