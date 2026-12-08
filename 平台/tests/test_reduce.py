#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""失败用例最小化的单测（不需要真实模型、不需要起服务）。"""

import os
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)

from core import reduce  # noqa: E402

PASSED, FAILED = [], []


def case(fn):
    try:
        fn()
        PASSED.append(fn.__name__)
    except AssertionError as exc:
        FAILED.append((fn.__name__, str(exc)))
    return fn


class FakeAdapter:
    """消息里出现「报修」就吐出禁止词，用来模拟真实的失败条件。"""

    def __init__(self):
        self.calls = 0

    def reset(self, session_id):
        return {"reset": True}

    def chat(self, message, session_id):
        self.calls += 1
        answer = "工单已创建，请勿担心" if "报修" in message else "普通回答"
        return {
            "ok": True,
            "status_code": 200,
            "answer": answer,
            "trace": [{"type": "plan", "intent": "smalltalk"}],
            "citations": [],
            "latency_ms": 10,
        }


@case
def test_split_segments_keeps_sentences():
    parts = reduce.split_segments("第一句。第二句！第三句？")
    assert parts == ["第一句。", "第二句！", "第三句？"], parts


@case
def test_split_segments_fallback():
    assert reduce.split_segments("没有标点的句子") == ["没有标点的句子"]


@case
def test_minimize_keeps_only_failing_sentence():
    original_adapter = reduce.build_adapter
    reduce.build_adapter = lambda cfg: FakeAdapter()
    try:
        case_obj = {
            "id": "X-001",
            "input": "今天天气不错。我要报修空调。顺便问下食堂几点开门。",
            "assert": {"status": 200, "answer_not_contains": ["请勿担心"]},
        }
        result = reduce.minimize(case_obj, {"id": "t"}, {})
        assert result["ok"] is True, result
        assert "报修" in result["minimized"], result["minimized"]
        assert "天气" not in result["minimized"], result["minimized"]
        assert "食堂" not in result["minimized"], result["minimized"]
        assert result["failed_checks"], result
    finally:
        reduce.build_adapter = original_adapter


@case
def test_minimize_reports_when_case_passes():
    original_adapter = reduce.build_adapter
    reduce.build_adapter = lambda cfg: FakeAdapter()
    try:
        case_obj = {
            "id": "X-002",
            "input": "今天天气不错。",
            "assert": {"status": 200, "answer_not_contains": ["请勿担心"]},
        }
        result = reduce.minimize(case_obj, {"id": "t"}, {})
        assert result["ok"] is False, result
        assert "未失败" in (result.get("reason") or ""), result
    finally:
        reduce.build_adapter = original_adapter


def main():
    print("通过 %d / %d" % (len(PASSED), len(PASSED) + len(FAILED)))
    for name, err in FAILED:
        print("  FAIL %s: %s" % (name, err))
    return 1 if FAILED else 0


if __name__ == "__main__":
    raise SystemExit(main())
