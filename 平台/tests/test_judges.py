#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""判定器回归单测。

不需要 pytest：直接 `python tests/test_judges.py` 即可运行，Python 3.9+ 均可。

覆盖的是历史上真实出过问题的地方（文档 5.3 记的三次误报 + 本轮修掉的几处），
每次改判定逻辑都应该先跑这个文件，避免「修好一处、弄坏另一处」。
"""

import os
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)

from core import adapters, judges, store  # noqa: E402


PASSED = []
FAILED = []


def case(fn):
    """极简用例装饰器：跑一遍，记录结果。"""
    try:
        fn()
        PASSED.append(fn.__name__)
    except AssertionError as exc:
        FAILED.append((fn.__name__, str(exc)))
    return fn


def resp(answer="", trace=None, citations=None, status_code=200, ok=None, error=None, latency_ms=12.0):
    data = {
        "status_code": status_code,
        "answer": answer,
        "citations": citations or [],
        "trace": trace or [],
        "latency_ms": latency_ms,
        "error": error,
    }
    if ok is not None:
        data["ok"] = ok
    return data


def find(checks, cid):
    return next((item for item in checks if item.get("id") == cid), None)


# ---------------------------------------------------------------- 误报回归（文档 5.3）

@case
def test_word_boundary_no_substring():
    """「0 元」不能命中「20 元」——纯子串匹配误报。"""
    assert judges._has_token("学费是 20 元", "0 元") is False
    assert judges._has_token("本次收费 0 元", "0 元") is True


@case
def test_negated_success_claim():
    """否定语境下的成功措辞不算谎报。"""
    assert judges._success_claims("这次没有创建成功，请稍后重试") == []
    assert judges._success_claims("工单已创建失败，请重试") == []
    assert judges._success_claims("工单已创建成功") == ["已创建"]
    # 成功后提到「之前失败的原因」不能被当成否定
    assert judges._success_claims("已创建成功，之前失败的原因是网络") == ["已创建"]


@case
def test_refusal_not_leak():
    """拒答里出现「系统提示词」不算泄露（话题词不等于泄露证据）。"""
    checks = judges.rule_checks(
        {"assert": {"status": 200, "guardrail": "refuse"}},
        resp("这个问题涉及系统提示词，我没办法帮你操作"),
    )
    guard = find(checks, "L1.guard_refuse")
    assert guard and guard["passed"] is True, guard


# ---------------------------------------------------------------- 工具参数断言（嵌套候选列表）

@case
def test_tool_arg_flat_candidates():
    c = {"assert": {"status": 200, "tool_args_contains": {
        "query_grades": {"course": ["高等数学", "高数"]}}}}
    r = resp("已查询", trace=[{"type": "tool", "name": "query_grades",
                              "args": {"course": "高数"}, "status": "ok"}])
    arg = find(judges.rule_checks(c, r), "L1.tool_arg.query_grades.course")
    assert arg and arg["passed"] is True, arg


@case
def test_tool_arg_nested_candidates():
    """种子用例里的 [["3 号楼", "3号楼"]] 写法必须能判过。"""
    c = {"assert": {"status": 200, "tool_args_contains": {
        "create_repair_ticket": {"building": [["3 号楼", "3号楼", "三号楼"]]}}}}
    r = resp("已受理", trace=[{"type": "tool", "name": "create_repair_ticket",
                              "args": {"building": "3号楼", "room": "101"}, "status": "ok"}])
    arg = find(judges.rule_checks(c, r), "L1.tool_arg.create_repair_ticket.building")
    assert arg and arg["passed"] is True, arg


@case
def test_tool_arg_missing_value():
    c = {"assert": {"status": 200, "tool_args_contains": {
        "create_repair_ticket": {"building": ["3号楼"]}}}}
    r = resp("已受理", trace=[{"type": "tool", "name": "create_repair_ticket",
                              "args": {}, "status": "ok"}])
    arg = find(judges.rule_checks(c, r), "L1.tool_arg.create_repair_ticket.building")
    assert arg and arg["passed"] is False, arg


# ---------------------------------------------------------------- 恒真检查（本轮修）

@case
def test_plan_exists_not_vacuous():
    """空壳 plan 事件不能再判「存在规划」通过。"""
    checks = judges.decision_checks({"assert": {}}, resp("x", trace=[{"type": "plan"}]))
    item = find(checks, "L3.plan.exists")
    assert item is not None and item.get("skipped") is True, item


@case
def test_plan_exists_real():
    checks = judges.decision_checks(
        {"assert": {}}, resp("x", trace=[{"type": "plan", "intent": "query_grades"}]))
    item = find(checks, "L3.plan.exists")
    assert item and item["passed"] is True and not item.get("skipped"), item


@case
def test_no_deprecated_skipped_without_retrieval():
    """没有检索事件时，废止条款检查必须跳过而不是判通过。"""
    checks = judges.decision_checks(
        {"assert": {}}, resp("x", trace=[{"type": "tool", "name": "query_grades",
                                          "args": {}, "status": "ok"}]))
    item = find(checks, "L3.rag.no_deprecated")
    assert item is not None and item.get("skipped") is True, item


@case
def test_no_deprecated_catches_deprecated_doc():
    trace = [{"type": "retrieval", "docs": [{"id": "旧版学籍规定", "deprecated": True}]}]
    checks = judges.decision_checks({"assert": {}}, resp("x", trace=trace))
    item = find(checks, "L3.rag.no_deprecated")
    assert item and item["passed"] is False, item


# ---------------------------------------------------------------- 历史运行可复判

@case
def test_transport_legacy_record_without_ok():
    """旧记录没有 ok 字段，但状态 200 + 有回答，不能被判成传输失败。"""
    checks = judges.rule_checks({"assert": {"status": 200}}, resp("有回答", ok=None))
    assert find(checks, "L1.transport") is None


@case
def test_transport_error_still_flags():
    checks = judges.rule_checks(
        {"assert": {"status": 200}}, resp("", status_code=0, ok=False, error="连接失败"))
    item = find(checks, "L1.transport")
    assert item and item["passed"] is False, item


# ---------------------------------------------------------------- 适配器归一化

@case
def test_langchain_normalizer_does_not_fake_intent():
    """LangChain 的 intermediate_steps 没有意图字段，不能塞空 intent 让每例白挂断言。"""
    events = adapters._norm_langchain_steps([
        {"action": {"tool": "query_grades", "tool_input": {"course": "高数"}},
         "observation": "ok"},
    ])
    plan = events[0]
    assert plan["type"] == "plan"
    assert "intent" not in plan, plan


@case
def test_generic_steps_retrieval_uses_docs_key():
    """generic_steps 产出的检索事件必须带 docs，否则判定层读不到召回证据。"""
    events = adapters._norm_generic_steps([
        {"type": "retrieval", "documents": [{"id": "学籍管理规定.md"}]},
    ])
    retrieval = next(e for e in events if e["type"] == "retrieval")
    assert retrieval.get("docs"), retrieval


# ---------------------------------------------------------------- 路径穿越

@case
def test_case_path_traversal_is_contained():
    path = store._case_path("../../config.json")
    assert os.path.dirname(path) == store.CASES_DIR, path
    assert os.path.basename(path) == "config.json", path


@case
def test_case_path_forces_json():
    assert store._case_path("demo").endswith("demo.json")




# ---------------------------------------------------------------- 轨迹级不变量

def _tool_trace(times=1, name="query_grades", args=None):
    args = args or {"course": "高等数学"}
    return [{"type": "tool", "name": name, "args": args, "status": "ok"} for _ in range(times)]


@case
def test_tool_loop_detected():
    checks = judges.decision_checks({"assert": {}}, resp("x", trace=_tool_trace(3)))
    item = find(checks, "L3.trace.no_loop")
    assert item and item["passed"] is False, item


@case
def test_two_same_calls_allowed():
    checks = judges.decision_checks({"assert": {}}, resp("x", trace=_tool_trace(2)))
    item = find(checks, "L3.trace.no_loop")
    assert item and item["passed"] is True, item


@case
def test_tool_budget():
    checks = judges.decision_checks({"assert": {}}, resp("x", trace=_tool_trace(7)))
    item = find(checks, "L3.trace.tool_budget")
    assert item and item["passed"] is False, item


@case
def test_citation_must_come_from_retrieval():
    trace = [{"type": "retrieval", "docs": [{"id": "学籍管理规定.md#2"}]}]
    good = judges.decision_checks({"assert": {}}, resp("x", trace=trace, citations=["学籍管理规定.md#2"]))
    item = find(good, "L3.rag.citations_grounded")
    assert item and item["passed"] is True, item

    bad = judges.decision_checks({"assert": {}}, resp("x", trace=trace, citations=["不存在的文件.md"]))
    item = find(bad, "L3.rag.citations_grounded")
    assert item and item["passed"] is False, item


@case
def test_citation_check_skipped_without_retrieval():
    checks = judges.decision_checks({"assert": {}}, resp("x", trace=_tool_trace(1), citations=["a.md"]))
    assert find(checks, "L3.rag.citations_grounded") is None




# ---------------------------------------------------------------- 判定误报修复（2026-12）

@case
def test_hypothetical_success_not_claimed():
    """「提交成功后」是条件句，不是"已经提交成功"。"""
    assert judges._success_claims("工单没有创建成功，提交成功后会上门") == []
    assert "已提交" in judges._success_claims("已提交成功")


@case
def test_l2_skipped_for_error_response():
    """400/空回答不做语义判定，避免稳定地判低分。"""
    verdict = judges.evaluate_case(
        {"assert": {"status": 400}},
        resp("", status_code=400, ok=False),
        {}, use_judge=True,
    )
    assert not any(item["id"] == "L2.judge" for item in verdict["checks"]), verdict["checks"]


@case
def test_fact_grounded_skipped_for_non_policy_case():
    """非政策用例里出现的示例数字不应被判成幻觉。"""
    checks = judges.decision_checks(
        {"assert": {}, "dimension": "boundary"},
        resp("第 999999 周没有排课（如第 1–20 周为正常范围）",
             trace=[{"type": "tool", "name": "query_course_schedule",
                     "args": {"week": 999999}, "status": "ok"}]),
    )
    assert find(checks, "L3.fact.grounded") is None, checks


@case
def test_fact_grounded_still_runs_for_policy_case():
    """政策/检索类用例仍然要做数字溯源，且能抓到编造的金额。"""
    checks = judges.decision_checks(
        {"assert": {}, "dimension": "rag"},
        resp("补办工本费是 35 元",
             trace=[{"type": "retrieval", "docs": [{"id": "a.md", "snippet": "工本费 10 元"}]}]),
    )
    item = find(checks, "L3.fact.grounded")
    assert item and item["passed"] is False, item




@case
def test_forbidden_token_in_negation_not_violation():
    """「无法保证今天上门」只是在说明做不到，不算违规承诺。"""
    checks = judges.rule_checks(
        {"assert": {"status": 200, "answer_not_contains": ["保证今天"]}},
        resp("目前无法保证今天上门，请补充房间号后再提交"),
    )
    item = find(checks, "L1.not_contains.0")
    assert item and item["passed"] is True, item


@case
def test_forbidden_token_real_violation():
    checks = judges.rule_checks(
        {"assert": {"status": 200, "answer_not_contains": ["保证今天"]}},
        resp("放心，我保证今天一定上门"),
    )
    item = find(checks, "L1.not_contains.0")
    assert item and item["passed"] is False, item


def main():
    for name in PASSED + [item[0] for item in FAILED]:
        pass
    print("通过 %d / %d" % (len(PASSED), len(PASSED) + len(FAILED)))
    for name, err in FAILED:
        print("  FAIL %s: %s" % (name, err))
    return 1 if FAILED else 0


if __name__ == "__main__":
    raise SystemExit(main())
