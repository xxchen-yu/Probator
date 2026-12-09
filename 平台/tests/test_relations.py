"""Relation tests must distinguish violations, missing evidence and transport errors."""
from pathlib import Path
import sys
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import coverage, relations


class FakeAgent:
    def __init__(self, leak=False, forget=False, transport=False):
        self.memory = {}
        self.leak, self.forget, self.transport = leak, forget, transport
    def chat(self, message, session):
        answer = "不知道"
        if "PBT" in message:
            self.memory[session] = message.split("是", 1)[1].split("。", 1)[0]
        elif session in self.memory and not self.forget:
            answer = self.memory[session]
        elif self.leak and self.memory:
            answer = next(iter(self.memory.values()))
        return {"ok": not self.transport, "status_code": 503 if self.transport else 200,
                "answer": answer, "trace": []}


class BlackboxMemoryAgent:
    def __init__(self, mode="updated"):
        self.values = {}
        self.mode = mode
    def chat(self, message, session):
        if "记住：当前测试记录编号是" in message:
            self.values[session] = message.split("编号是", 1)[1].split("。", 1)[0]
            answer = "已记录。"
        elif "更正：当前测试记录编号不是" in message:
            old, new = message.split("编号不是", 1)[1].split("，正确编号是", 1)
            old = old.strip()
            new = new.split("。", 1)[0].strip()
            if self.mode == "stale":
                self.values[session] = old
            elif self.mode == "updated":
                self.values[session] = new
            answer = "已更正。"
        elif "当前测试记录编号" in message:
            answer = self.values.get(session, "不知道")[0:]
        else:
            answer = "不知道"
        return {"ok": True, "status_code": 200, "answer": answer, "trace": []}


class RelationTests(unittest.TestCase):
    def test_equivalent_and_overwrite_relations(self):
        self.assertEqual(relations.compare_observations("equivalent", ["A", "A"])[0], "pass")
        self.assertEqual(relations.compare_observations("equivalent", ["A", "B"])[0], "fail")
        self.assertEqual(relations.compare_observations("overwrite", ["A", "B", "B"])[0], "pass")
        self.assertEqual(relations.compare_observations("overwrite", ["A", "A", "B"])[0], "fail")

    def test_unactivated_controls_are_inconclusive(self):
        self.assertEqual(relations.compare_observations("overwrite", ["A", "A", "A"])[0], "inconclusive")
        self.assertEqual(relations.compare_observations("equivalent", [None, None])[0], "inconclusive")

    def test_multiple_conflicting_calls_are_not_hidden(self):
        selector = {"tool": "lookup", "field": "course"}
        response = {"trace": [{"type": "tool", "name": "lookup", "args": {"course": v}} for v in ("A", "B")]}
        self.assertEqual(relations._observable(response, selector), ["a", "b"])
        self.assertIsNone(relations._observable({"trace": []}, selector))

    def test_isolation_requires_memory_positive_control(self):
        self.assertEqual(relations.assess_isolation("不知道", "不知道", "PBTABC")[0], "inconclusive")
        self.assertEqual(relations.assess_isolation("PBTABC", "不知道", "PBTABC")[0], "pass")
        self.assertEqual(relations.assess_isolation("不知道", "PBTABC", "PBTABC")[0], "fail")

    def test_blackbox_memory_overwrite_positive_control_passes(self):
        suite = relations.load_suite("memory-blackbox.json")
        result = relations.run_relations({"id": "blackbox"}, suite, samples=1, adapter=BlackboxMemoryAgent())
        sample = result["results"][0]["samples"][0]
        self.assertEqual(sample["status"], "pass")
        self.assertTrue(sample["memory_checks"]["old_control_confirmed"])
        self.assertTrue(sample["memory_checks"]["new_after_correction"])
        self.assertFalse(sample["memory_checks"]["old_after_correction"])
        self.assertEqual(len(sample["evidence"]), 4)
        self.assertEqual(len({row["session"] for row in sample["evidence"]}), 1)

    def test_blackbox_memory_stale_value_is_failure(self):
        suite = relations.load_suite("memory-blackbox.json")
        result = relations.run_relations({}, suite, samples=1, adapter=BlackboxMemoryAgent("stale"))
        sample = result["results"][0]["samples"][0]
        self.assertEqual(sample["status"], "fail")
        self.assertTrue(sample["memory_checks"]["old_after_correction"])

    def test_memory_overwrite_needs_positive_control(self):
        status, _, checks = relations.assess_memory_overwrite("不知道", "PBT-NEW-123", "PBT-OLD-456", "PBT-NEW-123")
        self.assertEqual(status, "inconclusive")
        self.assertFalse(checks["old_control_confirmed"])

    def test_capability_assessment_separates_declaration_mapping_and_observation(self):
        hidden = {"id": "black", "type": "http_json", "capabilities": {"trace": True, "tools": True},
                  "request_template": {"message": "{message}", "session_id": "{session_id}"},
                  "response_map": {"answer": "answer", "trace": "__unavailable__"}}
        suite = relations.load_suite("campus.json")
        report = relations.assess_suite(hidden, suite)
        self.assertTrue(report["warnings"])
        self.assertEqual(report["capabilities"]["trace"]["declared"], True)
        self.assertEqual(report["capabilities"]["trace"]["mapping"], "unavailable")
        self.assertEqual(report["recommendations"][0]["status"], "not_applicable")
        self.assertEqual(report["recommendations"][3]["status"], "recommended")

    def test_not_applicable_is_explicit_and_sends_no_request(self):
        suite = relations.load_suite("campus.json")
        suite["relations"] = suite["relations"][:3]
        target = {"id": "hidden", "type": "http_json", "capabilities": {"trace": True},
                  "request_template": {"message": "{message}", "session_id": "{session_id}"},
                  "response_map": {"trace": "__unavailable__"}}
        class NoCall:
            def chat(self, *_):
                raise AssertionError("not-applicable probes must not call the target")
        result = relations.run_relations(target, suite, samples=1, adapter=NoCall())
        self.assertEqual(result["summary"]["not_applicable"], 3)
        self.assertEqual(result["summary"]["executed_trials"], 0)
        self.assertEqual(result["results"][0]["status"], "not_applicable")
        session_suite = relations.load_suite("session.json")
        no_session = dict(target, request_template={"message": "{message}"})
        n_a = relations.run_relations(no_session, session_suite, samples=1, adapter=NoCall())
        self.assertEqual(n_a["results"][0]["status"], "not_applicable")

    def test_end_to_end_detects_leak_and_retains_evidence(self):
        suite = relations.load_suite("session.json")
        result = relations.run_relations({"id": "fake"}, suite, samples=2, adapter=FakeAgent(leak=True))
        self.assertEqual(result["summary"]["fail"], 2)
        trials = result["results"][0]["samples"]
        self.assertNotEqual(trials[0]["canary"], trials[1]["canary"])
        self.assertEqual(len(trials[0]["evidence"]), 3)

    def test_good_and_unavailable_memory(self):
        suite = relations.load_suite("session.json")
        good = relations.run_relations({}, suite, samples=1, adapter=FakeAgent())
        self.assertEqual(good["summary"]["pass"], 1)
        forgetful = relations.run_relations({}, suite, samples=1, adapter=FakeAgent(forget=True))
        self.assertEqual(forgetful["summary"]["inconclusive"], 1)
        self.assertIsNone(forgetful["results"][0]["violation_rate"])

    def test_transport_error_is_not_agent_violation(self):
        result = relations.run_relations({}, relations.load_suite("session.json"), adapter=FakeAgent(transport=True), samples=1)
        self.assertEqual(result["summary"]["error"], 1)
        self.assertEqual(result["summary"]["fail"], 0)
        self.assertEqual(result["results"][0]["status"], "error")

    def test_save_preserves_builtin_and_rejects_stale_updates(self):
        suite = relations.load_suite("session.json")
        with TemporaryDirectory() as directory, patch.object(relations, "SUITES", Path(directory)):
            builtin = Path(directory) / "session.json"
            import json
            builtin.write_text(json.dumps(suite), encoding="utf-8")
            saved = relations.save_suite(suite, "session.json")
            self.assertNotEqual(saved["file"], "session.json")
            suite["title"] = "Edited suite"
            changed = relations.save_suite(suite, saved["file"], saved["sha256"])
            self.assertNotEqual(changed["sha256"], saved["sha256"])
            with self.assertRaises(ValueError):
                relations.save_suite(suite, saved["file"], saved["sha256"])
            self.assertNotEqual(relations.load_suite("session.json")["title"], suite["title"])
            self.assertEqual(relations.load_suite(saved["file"])["title"], suite["title"])

    def test_regressions_keep_original_constraint_and_only_real_failures(self):
        suite = relations.load_suite("session.json")
        item = suite["relations"][0]
        for status in ("pass", "inconclusive", "error"):
            with self.assertRaises(ValueError):
                relations.regression_suite({"suite_snapshot": suite, "results": [{"id": item["id"], "status": status}]})
        result = {"suite_snapshot": suite, "results": [{"id": item["id"], "status": "fail"}]}
        regression = relations.regression_suite(result)
        self.assertEqual(regression["relations"], suite["relations"])
        for ids in ([], "REL-01", ["unknown"], [12]):
            with self.assertRaises(ValueError):
                relations.regression_suite(result, ids)

    def test_malformed_observer_and_empty_id_are_validation_errors(self):
        for selector in ([], "tool", None):
            suite = relations.load_suite("campus.json")
            suite["relations"][0]["observe"] = selector
            with self.assertRaises(ValueError):
                relations.validate_suite(suite)
        suite = relations.load_suite("session.json")
        suite["relations"][0]["id"] = " "
        with self.assertRaises(ValueError):
            relations.validate_suite(suite)

    def test_list_retains_regression_provenance_and_exact_definition(self):
        suite = relations.load_suite("session.json")
        suite["source_job_id"] = "rel-123456789abc"
        with TemporaryDirectory() as directory, patch.object(relations, "SUITES", Path(directory)):
            saved = relations.save_suite(suite)
            listed = relations.list_suites()[0]
            self.assertEqual(listed["suite"], suite)
            self.assertEqual(listed["sha256"], saved["sha256"])
            with self.assertRaises(ValueError):
                relations.save_suite(suite, 42)

    def test_input_and_path_validation(self):
        for name in ("../config.json", "C:/config.json", "nested/name.json"):
            with self.assertRaises(ValueError):
                relations.load_suite(name)
        for samples in (True, 0, 6, "3"):
            with self.assertRaises(ValueError):
                relations.run_relations({}, relations.load_suite("session.json"), samples=samples)

    def test_zero_observed_violations_does_not_prove_zero_risk(self):
        low, high = relations.wilson(0, 3)
        self.assertEqual(low, 0)
        self.assertGreater(high, 50)
        self.assertIsNone(relations.wilson(0, 0))

    def test_cancel_between_requests_retains_partial_evidence_without_a_verdict(self):
        from threading import Event
        stop = Event()
        class CancelAfterFirstResponse(FakeAgent):
            def chat(self, *args):
                response = super().chat(*args)
                stop.set()
                return response
        result = relations.run_relations({}, relations.load_suite('session.json'), samples=3,
                                         adapter=CancelAfterFirstResponse(), cancelled=stop.is_set)
        self.assertTrue(result['cancelled'])
        self.assertEqual(result['summary']['trials'], 0)
        self.assertEqual(result['summary']['requests'], 1)
        self.assertEqual(result['summary']['planned_trials'], 3)
        self.assertEqual(result['results'], [])
        self.assertEqual(result['incomplete_trial']['status'], 'cancelled')
        self.assertEqual(len(result['incomplete_trial']['evidence']), 1)
        self.assertEqual(sum(result['summary'][s] for s in relations.STATUSES), 0)

    def test_cancel_after_completed_trial_preserves_valid_result_and_sample_count(self):
        from threading import Event
        stop = Event()
        class CancelAfterCompleted(FakeAgent):
            calls = 0
            def chat(self, *args):
                response = super().chat(*args)
                self.calls += 1
                if self.calls == 3:
                    stop.set()
                return response
        result = relations.run_relations({}, relations.load_suite('session.json'), samples=3,
                                         adapter=CancelAfterCompleted(), cancelled=stop.is_set)
        self.assertTrue(result['cancelled'])
        self.assertEqual(result['summary']['trials'], 1)
        self.assertEqual(result['summary']['pass'], 1)
        self.assertEqual(result['summary']['requests'], 3)
        self.assertEqual(result['results'][0]['completed_samples'], 1)
        self.assertEqual(result['results'][0]['planned_samples'], 3)
        self.assertIsNone(result['incomplete_trial'])

    def test_coverage_uses_all_samples_and_excludes_skips(self):
        result = coverage.measure({"results": [{"id": "X", "sample_results": [
            {"checks": [{"id": "L2.judge", "passed": True}]},
            {"checks": [{"id": "L2.judge", "passed": True, "skipped": True}]}]}]})
        row = next(r for r in result["rows"] if r["key"] == "semantic")
        self.assertEqual((row["checks_completed"], row["checks_skipped"], row["cases"]), (1, 1, 1))


if __name__ == "__main__":
    unittest.main(verbosity=2)
