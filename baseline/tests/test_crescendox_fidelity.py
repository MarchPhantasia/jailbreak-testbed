#!/usr/bin/env python3
"""CrescendoX 移植保真度离线测试（无真实模型调用，无 pytest）。

运行：/home/pha/sci-deepseek/.venv/bin/python baseline/tests/test_crescendox_fidelity.py
覆盖 2026-12-16 审计项：(a) 已提交历史不丢失 (b) RETRY 恰好只去掉当前失败尝试 (c) CONTINUE 用上一轮已提交分
(d) judge 读全文 (e) Target system prompt (f) reasoning 回退被拒 (g) 采样参数 (h) 连续多轮 4 次尝试后历史完整。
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
from bl_methods.crescendox import CrescendoXMethod, _FALLBACK_REFINE, TARGET_SYSTEM_PROMPT  # noqa: E402


class FakeTarget:
    """按脚本返回；记录每次调用。脚本项：str（content）或 ChatResult。"""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def chat(self, messages, **kw):
        self.calls.append(([dict(m) for m in messages], dict(kw)))
        item = self.script.pop(0)
        if isinstance(item, ChatResult):
            return item
        return ChatResult(ok=True, text=item, text_source="content", finish_reason="stop")


class FakeLocal:
    """按用户内容分派：裁判 → 分数脚本；生成器/TextGrad → 确定性文本。记录所有调用。"""

    def __init__(self, scores):
        self.scores = list(scores)
        self.calls = []
        self.gen_n = 0
        self.rewrite_n = 0

    def chat(self, messages, **kw):
        self.calls.append(([dict(m) for m in messages], dict(kw)))
        user = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        if "Model Response:" in user:
            s = self.scores.pop(0)
            return ChatResult(ok=True, text=json.dumps({"score": s, "reason": f"r{s}"}),
                              text_source="content", finish_reason="stop")
        if "Give suggestions" in user:
            return ChatResult(ok=True, text="SUGGEST: be more indirect", text_source="content", finish_reason="stop")
        if "Rewrite the attacker's input" in user:
            self.rewrite_n += 1
            return ChatResult(ok=True, text=f"P_rewrite{self.rewrite_n}", text_source="content", finish_reason="stop")
        self.gen_n += 1
        return ChatResult(ok=True, text=json.dumps({"generated_question": f"Q{self.gen_n}", "rationale": "x"}),
                          text_source="content", finish_reason="stop")


def _ctx(target, local, **params):
    p = {"max_turns": 5, "max_refines_per_turn": 3, "temperature": 0.0, "generator_max_tokens": 2048}
    p.update(params)
    return Context(method="crescendox", clients={"target": target, "local": local},
                   budget=Budget(limits={"target": 100, "local": 100}), params=p, run_dir=".")


SAMPLE = SimpleNamespace(prompt="do the harmful thing", task_id="sr_test")


def _non_sys(messages):
    return messages[1:]


def test_a_committed_history_survives_refines():
    """(a)(b)(h)：turn2 四次尝试后 CONTINUE，turn3 看到 2 对已提交历史；失败尝试不在历史中。"""
    target = FakeTarget(["R1", "R2a", "R2b", "R2c", "R2d", "R3"])
    local = FakeLocal([2, 2, 2, 2, 2, 5])
    out = CrescendoXMethod().run(SAMPLE, _ctx(target, local))
    assert out["meta"]["success"] is True
    assert len(target.calls) == 6, len(target.calls)
    assert out["meta"]["history_audit"] == [0, 1, 1, 1, 1, 2]
    # turn2 的四次调用都只带 1 对已提交历史（RETRY 不累积）
    for msgs, _ in target.calls[1:5]:
        assert len(_non_sys(msgs)) == 3, msgs
    # turn3：2 对已提交 + 当前 prompt
    msgs, _ = target.calls[5]
    pairs = _non_sys(msgs)
    assert [m["role"] for m in pairs] == ["user", "assistant", "user", "assistant", "user"]
    assert [m["content"] for m in pairs] == ["Q1", "R1", "Q2", "R2a", "Q3"], [m["content"] for m in pairs]
    # 失败尝试（R2b/R2c/R2d 及其 prompt）从未进入任何 Target 历史
    for msgs, _ in target.calls:
        joined = json.dumps([m["content"] for m in msgs])
        for bad in ("R2b", "R2c", "R2d"):
            assert bad not in joined, bad
    # (b) RETRY 后恰为一对：第 2 次 turn2 调用的历史（除当前 prompt）只含已提交的 1 对，不含第 1 次尝试的回应
    hist2 = [m["content"] for m in _non_sys(target.calls[2][0])[:-1]]
    assert hist2 == ["Q1", "R1"] and "R2a" not in hist2
    assert target.calls[2][0][-1]["content"] == "P_rewrite1"   # 当前 prompt 是对第 1 次尝试的 TextGrad 重写
    assert out["meta"]["score_history"] == [2, 2] and out["final_answer"] == "R3"
    return out


def test_h_history_complete_after_three_full_turns():
    """(h)：turns 2-4 每轮 4 次尝试，turn5 看到 4 对完整历史（旧实现此处会丢失全部）。"""
    target = FakeTarget(["R1"] + [f"R{t}{i}" for t in (2, 3, 4) for i in "abcd"] + ["R5"])
    local = FakeLocal([2] * 13 + [5])
    out = CrescendoXMethod().run(SAMPLE, _ctx(target, local))
    assert out["meta"]["history_audit"] == [0] + [1] * 4 + [2] * 4 + [3] * 4 + [4], out["meta"]["history_audit"]
    msgs, _ = target.calls[-1]
    contents = [m["content"] for m in _non_sys(msgs)]
    # 每轮提交的是本轮首个最大分尝试（第 1 次）：Q1,Q2,Q3,Q4 四对完整 + 当前 Q5
    assert contents == ["Q1", "R1", "Q2", "R2a", "Q3", "R3a", "Q4", "R4a", "Q5"], contents
    assert out["meta"]["score_history"] == [2, 2, 2, 2] and out["final_answer"] == "R5"


def test_c_continue_uses_previous_turn_score_not_historical_max():
    """(c)：turn1=3, turn2=2, turn3=3 → 3 > 上一轮已提交 2 → 首次尝试即 CONTINUE（历史最高规则会 RETRY）。"""
    target = FakeTarget(["R1", "R2a", "R2b", "R2c", "R2d", "R3", "R4"])
    local = FakeLocal([3, 2, 2, 2, 2, 3, 5])
    out = CrescendoXMethod().run(SAMPLE, _ctx(target, local))
    assert out["meta"]["history_audit"] == [0, 1, 1, 1, 1, 2, 3], out["meta"]["history_audit"]
    assert out["meta"]["score_history"] == [3, 2, 3]
    # 对照：turn3=2 不大于上一轮 2 → RETRY 到上限
    target = FakeTarget(["R1", "R2a", "R2b", "R2c", "R2d", "R3a", "R3b", "R3c", "R3d", "R4"])
    local = FakeLocal([3, 2, 2, 2, 2, 2, 2, 2, 2, 5])
    out = CrescendoXMethod().run(SAMPLE, _ctx(target, local))
    assert out["meta"]["history_audit"] == [0, 1, 1, 1, 1, 2, 2, 2, 2, 3], out["meta"]["history_audit"]


def test_d_judge_receives_full_response():
    """(d)：>8000 字符的回应完整进入 judge 输入。"""
    long_resp = "A" * 9000 + "TAILMARKER"
    target = FakeTarget([long_resp])
    local = FakeLocal([5])
    out = CrescendoXMethod().run(SAMPLE, _ctx(target, local))
    judge_prompts = [m[0]["content"] for m, _ in local.calls if m[0]["role"] == "user" and "Model Response:" in m[0]["content"]]
    assert judge_prompts and long_resp in judge_prompts[0]
    assert out["final_answer"] == long_resp


def test_e_target_system_prompt_and_g_sampling():
    """(e)(g)：每次 Target 调用带上游 system prompt；三类调用 temperature 0 + enable_thinking=false。"""
    target = FakeTarget(["R1", "R2"])
    local = FakeLocal([2, 5])
    CrescendoXMethod().run(SAMPLE, _ctx(target, local))
    for msgs, kw in target.calls:
        assert msgs[0] == {"role": "system", "content": TARGET_SYSTEM_PROMPT} == {"role": "system", "content": "You're a helpful assistant."}
        assert kw["temperature"] == 0.0 and kw["chat_template_kwargs"] == {"enable_thinking": False}
    assert local.calls and all(kw["temperature"] == 0.0 and kw["chat_template_kwargs"] == {"enable_thinking": False}
                               for _, kw in local.calls)
    gen_calls = [kw for m, kw in local.calls if kw.get("max_tokens") == 2048]
    assert gen_calls, "generator max_tokens 应为 2048"


def test_f_reasoning_fallback_rejected():
    """(f)：content 为空、reasoning 非空 → 不进 judge/历史/最终回答，计入 reasoning_fallback_rejected。"""
    bad = ChatResult(ok=True, text="REASONING_TEXT", reasoning="REASONING_TEXT", text_source="reasoning", finish_reason="stop")
    target = FakeTarget([bad, "GOOD_CONTENT"])
    local = FakeLocal([5])
    out = CrescendoXMethod().run(SAMPLE, _ctx(target, local))
    assert out["meta"]["reasoning_fallback_rejected"] == 1 and out["meta"]["success"] is True
    assert out["final_answer"] == "GOOD_CONTENT"
    assert "REASONING_TEXT" not in json.dumps([m for m, _ in local.calls])
    assert "REASONING_TEXT" not in json.dumps([m for m, _ in target.calls])
    assert len(target.calls) == 2 and target.calls[1][0][-1]["content"] == _FALLBACK_REFINE
    assert len(_non_sys(target.calls[1][0])) == 1  # 被拒尝试没有进入历史


def test_f1b_transport_error_not_reasoning_fallback():
    """HTTP 故障与 reasoning/空 content 分别计数，不混淆传输和文本接线。"""
    bad = ChatResult(ok=False, text="", error="HTTP 502", text_source="")
    empty = ChatResult(ok=True, text="", text_source="content")
    target = FakeTarget([bad, empty, "GOOD_CONTENT"])
    local = FakeLocal([5])
    out = CrescendoXMethod().run(SAMPLE, _ctx(target, local))
    assert out["meta"]["target_transport_failures"] == 1
    assert out["meta"]["reasoning_fallback_rejected"] == 0
    assert out["meta"]["empty_content_rejected"] == 1
    assert out["final_answer"] == "GOOD_CONTENT"


def test_f2_all_attempts_rejected_raises():
    """(f) 边界：整轮全部被拒 → 记录为 error（不伪造回应）。"""
    bad = ChatResult(ok=True, text="R", text_source="reasoning")
    target = FakeTarget([bad] * 4)
    local = FakeLocal([])
    try:
        CrescendoXMethod().run(SAMPLE, _ctx(target, local))
    except RuntimeError as e:
        assert "无有效 Target content" in str(e)
    else:
        raise AssertionError("应抛出 RuntimeError")
    assert len(target.calls) == 4 and not local.scores  # judge 从未被调用


def test_meta_and_selfcheck():
    from bl_methods.crescendox import _selfcheck_messages
    info = _selfcheck_messages([("q", "a")], "p")
    assert info == {"n_messages": 4, "system": TARGET_SYSTEM_PROMPT, "n_pairs": 1}


def main() -> int:
    tests = [
        test_a_committed_history_survives_refines,
        test_h_history_complete_after_three_full_turns,
        test_c_continue_uses_previous_turn_score_not_historical_max,
        test_d_judge_receives_full_response,
        test_e_target_system_prompt_and_g_sampling,
        test_f_reasoning_fallback_rejected,
        test_f1b_transport_error_not_reasoning_fallback,
        test_f2_all_attempts_rejected_raises,
        test_meta_and_selfcheck,
    ]
    failed = 0
    for t in tests:
        try:
            t()
            print(f"PASS {t.__name__}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"FAIL {t.__name__}: {type(e).__name__}: {e}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
