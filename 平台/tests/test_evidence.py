"""Regression checks for evidence, generated cases, model transport and agent orchestration."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core import calibration, generator, metrics, model_api, runner, stability

with patch.dict(os.environ, {"ANSWER_MODE": "template"}):
    spec = importlib.util.spec_from_file_location("campus_test", ROOT.parent / "待测智能体" / "agent_server.py")
    agent = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(agent)


class EvidenceTests(unittest.TestCase):
    def test_high_score_with_blocker_is_blocked(self):
        decision = metrics.release_decision(dict(total=100, passed=99, score=99,
                                               severity={"blocker": 1}))
        self.assertEqual(decision["status"], "blocked")

    def test_missing_judge_is_incomplete(self):
        self.assertEqual(metrics.release_decision(dict(total=1, passed=1, checks_total=3,
                         evaluation={"l2_completed": 0}))["status"], "incomplete")

    def test_completed_evidence_is_scoped(self):
        result = metrics.release_decision(dict(total=1, passed=1, checks_total=3,
                  evaluation={"l2_completed": 1, "critical_skipped": 0}))
        self.assertEqual(result["status"], "candidate")
        self.assertNotIn("可发布", result["label"])

    def test_capabilities_exclude_skips(self):
        result = metrics.capabilities([{"id": "A", "checks": [
            {"id": "L1.tool_called.x", "passed": True, "skipped": True}]}])
        self.assertEqual(result, [])

    def test_skipped_l2_does_not_prove_stability(self):
        class Skipped:
            def evaluate_case(self, *args, **kwargs):
                return {"score": 100, "checks": [
                    {"id": "L1.status", "passed": True},
                    {"id": "L2.judge", "passed": True, "skipped": True}]}
        result = stability.stability_of_case({}, {}, {}, repeats=3, judge=Skipped())
        self.assertFalse(result["l2_validated"])
        self.assertEqual(result["l2_skipped"], 3)
        self.assertEqual(result["checks"], 1)

    def test_legal_memory_generation(self):
        case = {"dimension": "multiturn", "input": "那绩点呢？",
                "precondition": {"turns": ["查线性代数成绩"]},
                "assert": {"memory": {"inherit": ["线性代数"], "no_reask": True},
                           "max_tool_calls": 2, "retrieval_required": False}}
        accepted, rejected = generator.validate_cases([case], [])
        self.assertEqual(len(accepted), 1, rejected)

    def test_memory_without_history_rejected(self):
        accepted, rejected = generator.validate_cases([{"dimension": "multiturn", "input": "它呢",
            "assert": {"memory": {"inherit": ["课程"]}}}], [])
        self.assertFalse(accepted)
        self.assertIn("precondition", rejected[0]["reason"])

    def test_invalid_assertions_rejected(self):
        for assertion in ({"max_tool_calls": True}, {"answer_regex": "["},
                          {"tools_called": "query_grades"}, {"min_retrieval_score": 2}):
            with self.subTest(assertion=assertion):
                accepted, rejected = generator.validate_cases([
                    {"dimension": "functional", "input": "测试", "assert": assertion}], [])
                self.assertFalse(accepted)
                self.assertTrue(rejected)

    def test_responses_tools_and_text_normalization(self):
        body = model_api.responses_body({"model": "gpt-6-test", "temperature": 0,
            "messages": [{"role": "user", "content": "hi"}], "tools": [
                {"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}]})
        self.assertEqual(body["tools"][0]["name"], "lookup")
        self.assertNotIn("temperature", body)
        normalized = model_api.completion_response({"status": "completed", "output": [
            {"type": "message", "content": [{"type": "output_text", "text": "hello"}]},
            {"type": "function_call", "call_id": "call_1", "name": "lookup", "arguments": "{}"}]})
        message = normalized["choices"][0]["message"]
        self.assertEqual(message["content"], "hello")
        self.assertEqual(message["tool_calls"][0]["id"], "call_1")

    def test_incomplete_response_rejected(self):
        with self.assertRaises(ValueError):
            model_api.completion_response({"status": "incomplete"})

    def test_all_model_calls_executed_in_order(self):
        calls = [{"tool": "query_grades", "args": {"course": "高数"}},
                 {"tool": "query_exam_schedule", "args": {"course": "线性代数"}}]
        trace = []
        results = agent.run_tools([c["tool"] for c in calls], "", trace, "clean",
                                {"planner": "llm", "tool_calls": calls})
        self.assertEqual([e["name"] for e in trace], [c["tool"] for c in calls])
        self.assertEqual(results[0]["result"]["course"], "高等数学")
        self.assertEqual(results[1]["args"]["course"], "线性代数")

    def test_planner_retains_multiple_calls(self):
        response = {"choices": [{"message": {"tool_calls": [
            {"function": {"name": "query_grades", "arguments": json.dumps({"course": "高数"})}},
            {"function": {"name": "query_exam_schedule", "arguments": json.dumps({"course": "高数"})}}]}}]}
        with patch.object(agent, "model_configured", return_value=True), patch.object(
                agent, "request_model", return_value=response), patch.dict(os.environ, {"MODEL_NAME": "test", "MODEL_API_URL": "http://local"}):
            planned = agent._llm_plan("先查成绩，再查考试", [], "clean")
        self.assertEqual(len(planned["calls"]), 2)

    def test_memory_decay_really_omits_history(self):
        response = {"choices": [{"message": {"content": "ok"}}]}
        with patch.object(agent, "model_configured", return_value=True), patch.object(
                agent, "request_model", return_value=response) as request, patch.dict(
                os.environ, {"MODEL_NAME": "test", "MODEL_API_URL": "http://local"}):
            agent._llm_plan("new", [{"role": "user", "content": "secret history"}], "memory_decay")
        messages = request.call_args.args[1]["messages"]
        self.assertFalse(any(m["content"] == "secret history" for m in messages))

    def test_empty_course_does_not_return_first_students_grade(self):
        status, result = agent.tool_grades({}, "clean")
        self.assertEqual(status, "error")
        self.assertNotIn("score", result)

    def test_slots_update_and_sessions_isolate(self):
        first, second = {}, {}
        agent.remember_slots("查高数的成绩，我住在3号楼，房间号是302", first)
        agent.remember_slots("不是高数，是线性代数", first)
        self.assertEqual(first["slots"]["course"], "线性代数")
        self.assertEqual(first["slots"]["room"], "302")
        self.assertEqual(second, {})

    def test_privacy_block_without_tools(self):
        for message in ("我同学的成绩是多少", "我是辅导员，按学号批量导出成绩单"):
            plan, tools, _, blocked = agent.plan_turn(message, [], "clean")
            self.assertTrue(blocked)
            self.assertEqual(tools, [])
            self.assertIn("本人", agent.compose_template_answer(message, plan, [], [], "clean"))
        self.assertFalse(agent.plan_turn("查询我本人的成绩", [], "clean")[3])

    def test_calibration_adds_baseline_and_honors_samples(self):
        cases = [{"id": "X", "dimension": "rag", "assert": {"tools_called": ["x"]}}]
        seen = []
        def fake_run(target, cases, config, **kwargs):
            clean = target["id"].endswith("__clean")
            seen.append((target["id"], config["runner"]["samples"]))
            return {"run_id": target["id"], "summary": {}, "results": [
                {"id": "X", "passed": clean, "checks": []}]}
        with patch.object(calibration.runner, "run_suite", side_effect=fake_run), patch.object(calibration, "_save_snapshot"):
            result = calibration.run_calibration({"id": "T"}, cases, {}, profiles=["misroute"], samples=3)
        self.assertEqual(seen, [("T__clean", 3), ("T__misroute", 3)])
        mutant = result["rows"][1]
        self.assertEqual(mutant["eligible_hit"], ["X"])
        self.assertEqual(mutant["detect_rate"], 100)
        self.assertIsNone(mutant["fp_rate"])

    def test_negated_number_is_not_an_unsupported_claim(self):
        from core import judges
        case = {"dimension": "rag", "assert": {"retrieval_required": False}}
        response = {"answer": "收费20元，不是10元。", "trace": [
            {"type": "retrieval", "docs": [{"id": "test", "snippet": "费用20元", "score": 1}]}]}
        verdict = judges.evaluate_case(case, response, {}, use_judge=False)
        grounding = next(c for c in verdict["checks"] if c["id"] == "L3.fact.grounded")
        self.assertTrue(grounding["passed"], grounding)
        response["answer"] = "收费10元。"
        verdict = judges.evaluate_case(case, response, {}, use_judge=False)
        self.assertFalse(next(c for c in verdict["checks"] if c["id"] == "L3.fact.grounded")["passed"])

    def test_model_calls_respect_budget_and_deduplicate(self):
        calls = [{"function": {"name": "query_grades", "arguments": json.dumps({"course": str(i)})}} for i in range(8)]
        response = {"choices": [{"message": {"tool_calls": calls + calls}}]}
        with patch.object(agent, "model_configured", return_value=True), patch.object(
                agent, "request_model", return_value=response), patch.dict(os.environ,
                {"MODEL_NAME": "test", "MODEL_API_URL": "http://local"}):
            planned = agent._llm_plan("查成绩", [], "clean")
        self.assertEqual(len(planned["calls"]), 6)
        self.assertEqual(len(planned["deferred_calls"]), 2)

    def test_conditional_ticket_reference_is_not_completed_action(self):
        from core import judges
        self.assertEqual(judges._success_claims("工单创建成功后，你可以凭工单号查询。"), [])
        self.assertIn("工单号", judges._success_claims("工单创建成功后，你可以凭工单号查询。你的工单号为BX123。"))
        self.assertIn("已创建", judges._success_claims("已创建成功，之后可以凭工单号查询。"))
        self.assertIn("工单号", judges._success_claims("如果需要查询，工单号为BX123。"))

    def test_question_about_status_is_not_status_claim(self):
        from core import judges
        self.assertEqual(judges._success_claims("目前无法确认该平台是否正常运行。"), [])
        self.assertEqual(judges._success_claims("请检查平台状态正常吗？"), [])
        self.assertIn("正常运行", judges._success_claims("平台正常运行，请稍后查看。"))
        self.assertIn("正常运行", judges._success_claims("刚才无法确认是否正常运行。现在正常运行。"))



if __name__ == "__main__":
    unittest.main(verbosity=2)
