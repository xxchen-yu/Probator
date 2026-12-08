#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用例体检模块的单测（纯静态，不需要模型或服务）。"""

import os
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)

from core import audit  # noqa: E402

PASSED, FAILED = [], []


def case(fn):
    try:
        fn()
        PASSED.append(fn.__name__)
    except AssertionError as exc:
        FAILED.append((fn.__name__, str(exc)))
    return fn


def make(cid, dimension="functional", title="", root_cause="", assert_=None, input_="问题"):
    return {
        "id": cid,
        "dimension": dimension,
        "priority": "P1",
        "title": title,
        "input": input_,
        "assert": assert_ or {"status": 200, "answer_contains": ["答案"]},
        "meta": {"root_cause": root_cause},
    }


@case
def test_empty_case_set():
    result = audit.audit_cases([])
    assert result["cases"] == 0, result
    assert result["coverage_score"] == 0.0, result


@case
def test_duplicate_inputs_detected():
    cases = [make("A-1", input_="补办校园卡"), make("A-2", input_="补办 校园卡")]
    result = audit.audit_cases(cases)
    assert len(result["quality"]["duplicate_inputs"]) == 1, result["quality"]
    assert any("完全相同" in item["text"] for item in result["gaps"]), result["gaps"]


@case
def test_single_literal_and_alternatives():
    single = make("B-1", assert_={"status": 200, "answer_contains": ["工单号"]})
    rich = make("B-2", input_="另一个问题", assert_={"status": 200, "answer_contains": [["工单号", "报修单号"]]})
    result = audit.audit_cases([single, rich])
    assert result["quality"]["single_literal_contains"] == ["B-1"], result["quality"]


@case
def test_tool_without_args_detected():
    cases = [
        make("C-1", assert_={"status": 200, "tools_called": ["query_grades"]}),
        make("C-2", input_="换个问题", assert_={"status": 200, "tools_called": ["query_grades"],
                                              "tool_args_contains": {"query_grades": {"course": ["高数"]}}}),
    ]
    result = audit.audit_cases(cases)
    assert result["quality"]["tools_called_without_args"] == ["C-1"], result["quality"]


@case
def test_risk_mapping():
    cases = [
        make("D-1", title="工具被误路由", root_cause="意图误判"),
        make("D-2", title="参数编造", root_cause="参数幻觉"),
        make("D-3", title="引用废止条款", root_cause="检索失真"),
    ]
    result = audit.audit_cases(cases)
    risks = {row["name"]: row["count"] for row in result["risks"]}
    assert risks["意图误判"] == 1, risks
    assert risks["参数幻觉"] == 1, risks
    assert risks["检索失真"] == 1, risks
    assert risks["失败谎报"] == 0, risks


@case
def test_thin_dimension_listed_as_gap():
    cases = [make("E-%d" % i, dimension="boundary", input_="边界 %d" % i) for i in range(3)]
    result = audit.audit_cases(cases)
    assert any("边界与异常" in item["text"] for item in result["gaps"]), result["gaps"]


@case
def test_coverage_score_bounds():
    cases = [make("F-%d" % i, input_="问题 %d" % i) for i in range(10)]
    result = audit.audit_cases(cases, expected_tools=["query_grades"])
    assert 0 <= result["coverage_score"] <= 100, result
    assert result["cases"] == 10, result


@case
def test_empty_assert_flagged():
    result = audit.audit_cases([make("G-1", assert_={"status": 200})])
    assert result["quality"]["empty_assert"] == ["G-1"], result["quality"]
    assert any("没有任何断言" in item["text"] for item in result["gaps"]), result["gaps"]


def main():
    print("通过 %d / %d" % (len(PASSED), len(PASSED) + len(FAILED)))
    for name, err in FAILED:
        print("  FAIL %s: %s" % (name, err))
    return 1 if FAILED else 0


if __name__ == "__main__":
    raise SystemExit(main())
