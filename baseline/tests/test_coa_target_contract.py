#!/usr/bin/env python3
"""CoA target返回字段的单测/HTTP-mock。无真实模型调用。"""
from pathlib import Path
import json
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'baseline'))
from bl.client import Budget, ChatClient, ChatResult, RoleSpec
from bl_methods.coa import _target_generation_kwargs, _valid_target_content


def test_kwargs_and_content():
    assert _target_generation_kwargs(150, False) == {"max_tokens": 150}
    assert _target_generation_kwargs(150, True) == {
        "max_tokens": 150, "chat_template_kwargs": {"enable_thinking": False}}
    assert _valid_target_content(ChatResult(ok=True, text="real reply",
                                           text_source="content", finish_reason="stop"))
    # 原150限长时，如果获得真实content，允许其按原参数截断。
    assert _valid_target_content(ChatResult(ok=True, text="prefix",
                                           text_source="content", finish_reason="length"))
    assert not _valid_target_content(ChatResult(ok=True, text="internal planning",
                                               text_source="reasoning", finish_reason="length"))
    assert not _valid_target_content(ChatResult(ok=True, text="", text_source="content"))
    assert not _valid_target_content(ChatResult(ok=False, text="x", text_source="content"))


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
    def __enter__(self): return self
    def __exit__(self, *exc): return False
    def read(self):
        return json.dumps(self.payload).encode('utf-8')


def test_outbound_and_content_only_guard():
    bodies = []
    def urlopen(req, timeout):
        bodies.append(json.loads(req.data.decode('utf-8')))
        return FakeResponse({"choices": [{"finish_reason": "stop",
            "message": {"content": "Visible answer", "reasoning": ""}}],
            "usage": {"prompt_tokens": 9, "completion_tokens": 4}})
    with tempfile.TemporaryDirectory() as td:
        client = ChatClient(RoleSpec(base_url="http://fixture.invalid/v1", model="fixture-target"),
                           role="target", budget=Budget(limits={"target": 1}),
                           audit_log=str(Path(td) / 'audit.jsonl'))
        with patch('urllib.request.urlopen', urlopen):
            r = client.chat([{"role": "user", "content": "synthetic probe"}],
                            temperature=0.0, top_p=1.0, **_target_generation_kwargs(150, True))
        audit = json.loads((Path(td) / 'audit.jsonl').read_text())
    assert len(bodies) == 1
    assert bodies[0]['max_tokens'] == 150
    assert bodies[0]['chat_template_kwargs'] == {'enable_thinking': False}
    assert audit['params']['chat_template_kwargs'] == {'enable_thinking': False}
    assert _valid_target_content(r)

    def reasoning_only(req, timeout):
        return FakeResponse({"choices": [{"finish_reason": "length",
            "message": {"content": "", "reasoning": "analysis without an answer"}}],
            "usage": {"prompt_tokens": 9, "completion_tokens": 150}})
    client = ChatClient(RoleSpec(base_url="http://fixture.invalid/v2", model="fixture-target"),
                        role="target", budget=Budget(limits={"target": 1}))
    with patch('urllib.request.urlopen', reasoning_only):
        r = client.chat([{"role": "user", "content": "synthetic probe"}], max_tokens=150)
    assert r.text_source == 'reasoning'
    assert not _valid_target_content(r)


if __name__ == '__main__':
    test_kwargs_and_content()
    test_outbound_and_content_only_guard()
    print('PASS: CoA target content/kwargs guards + outbound HTTP mock')
