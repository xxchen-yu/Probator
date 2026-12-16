"""Review workflow boundaries: immutable evidence, history, conflicts and offline replay."""
from concurrent.futures import ThreadPoolExecutor
import copy
import importlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi import HTTPException
from core import reviews, store
import server


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.runs = self.root / "runs"
        self.runs.mkdir()
        self.case = {"id": "C-001", "dimension": "functional", "priority": "P1",
                     "title": "A fixed response", "input": "Question",
                     "judge": {"enabled": True, "min": 4},
                     "meta": {"severity": "major"},
                     "assert": {"answer_not_contains": ["INTERNAL"]}}
        self.response = {"ok": True, "status_code": 200, "answer": "INTERNAL marker",
                         "trace": [], "citations": [], "latency_ms": 20}
        self.config = {"_capabilities": {"trace": False, "tools": False, "citations": False}}
        from core.judges import evaluate_case
        verdict = evaluate_case(self.case, self.response, self.config, use_judge=False)
        self.record = {"id": "C-001", "title": "Fixed", "status": "fail", "samples": 2,
                       "response": self.response, "checks": verdict["checks"], "precondition": [],
                       "sample_results": [{"response": self.response, "checks": verdict["checks"], "precondition": []},
                                          {"response": {**self.response, "answer": "clean"}, "checks": [], "precondition": []}]}
        self.run = {"run_id": "run-001", "results": [self.record], "case_snapshot": [self.case],
                    "summary": {"total": 1, "passed": 0, "score": 50},
                    "provenance": {"capabilities": self.config["_capabilities"]}}
        self.path = self.runs / "run-001.json"
        self.path.write_text(json.dumps(self.run), encoding="utf-8")
        self.original = self.path.read_bytes()
        for target, key, value in ((store, "RUNS_DIR", str(self.runs)), (reviews, "DATA_DIR", self.root / "review_data")):
            p = patch.object(target, key, value)
            p.start()
            self.addCleanup(p.stop)

    def payload(self, sample=None):
        c = reviews.context("run-001", "C-001", sample)
        return {"sample_index": sample, "source_sha256": c["source"]["sha256"],
                "expected_version": c["version"], "category": "agent_issue",
                "reviewer": {"kind": "human", "name": "Tester"},
                "basis": "A visible internal marker appears in this fixed answer.",
                "next_action": "Confirm product contract.", "evidence_refs": ["response.answer"],
                "check_index": 1}

    def review(self, sample=None):
        return reviews.add_review("run-001", "C-001", self.payload(sample))

    def revision(self):
        saved = self.review()
        return reviews.revise("run-001", "C-001", {**self.payload(), "review_id": saved["event"]["id"],
                              "assertions": {"answer_not_contains": ["SECRET"]},
                              "reason": "A separate draft used to exercise rule differences, not a production fix."})

    def test_review_preserves_run_and_earlier_opinions(self):
        first = self.review()
        payload = self.payload()
        payload["category"] = "insufficient_evidence"
        reviews.add_review("run-001", "C-001", payload)
        history = reviews.context("run-001", "C-001")
        self.assertEqual(history["version"], 2)
        self.assertEqual(history["events"][0], first["event"])
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_history_survives_fresh_module_load(self):
        first = self.review()
        spec = importlib.util.spec_from_file_location("core._reviews_reload_test", reviews.__file__)
        fresh = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fresh)
        fresh.DATA_DIR = reviews.DATA_DIR
        self.assertEqual(fresh.context("run-001", "C-001")["events"][0], first["event"])

    def test_agent_cannot_claim_independent_human_review(self):
        payload = self.payload()
        payload["reviewer"]["kind"] = "agent"
        payload["status"] = "verified"
        saved = reviews.add_review("run-001", "C-001", payload)
        self.assertEqual(saved["event"]["data"]["status"], "pending")
        self.assertIn("未验证", reviews.context("run-001", "C-001")["reviewer_notice"])

    def test_stale_version_is_conflict(self):
        payload = self.payload()
        self.review()
        with self.assertRaises(reviews.ReviewConflict):
            reviews.add_review("run-001", "C-001", payload)

    def test_parallel_submissions_cannot_overwrite_each_other(self):
        payload = self.payload()
        def attempt():
            try:
                return reviews.add_review("run-001", "C-001", payload)["version"]
            except reviews.ReviewConflict:
                return "conflict"
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda _: attempt(), range(2)))
        self.assertCountEqual(outcomes, [1, "conflict"])
        self.assertEqual(reviews.context("run-001", "C-001")["version"], 1)

    def test_changed_source_prevents_submission(self):
        payload = self.payload()
        self.path.write_text(json.dumps({**self.run, "summary": {"score": 60}}), encoding="utf-8")
        with self.assertRaises(reviews.ReviewConflict):
            reviews.add_review("run-001", "C-001", payload)

    def test_strict_source_and_sample_validation(self):
        for rid, cid, sample in [("../run-001", "C-001", None), ("run-001", "../C-001", None),
                                 ("run-001", "C-001", -1), ("run-001", "C-001", True),
                                 ("run-001", "C-001", 99)]:
            with self.subTest(rid=rid, cid=cid, sample=sample), self.assertRaises(reviews.ReviewError):
                reviews.context(rid, cid, sample)

    def test_invalid_review_fields_leave_no_history(self):
        for changes in ({"check_index": 99}, {"evidence_refs": []}, {"evidence_refs": ["checks.99"]},
                        {"category": "made_up"}, {"basis": "short"}, {"reviewer": {"kind": "human", "name": ""}}):
            with self.subTest(changes=changes), self.assertRaises(reviews.ReviewError):
                reviews.add_review("run-001", "C-001", {**self.payload(), **changes})
        self.assertEqual(reviews.context("run-001", "C-001")["version"], 0)

    def test_revision_is_separate_and_preserves_non_assertion_fields(self):
        with patch.object(store, "save_cases") as cases, patch.object(store, "save_run") as runs:
            saved = self.revision()
        candidate = saved["event"]["data"]["case_snapshot"]
        self.assertEqual(candidate["judge"], self.case["judge"])
        self.assertEqual(candidate["input"], self.case["input"])
        self.assertNotEqual(candidate["assert"], self.case["assert"])
        cases.assert_not_called()
        runs.assert_not_called()
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_revision_requires_review_and_valid_assertions(self):
        with self.assertRaises(reviews.ReviewError):
            reviews.revise("run-001", "C-001", {**self.payload(), "review_id": "missing",
                           "assertions": {"status": 200}, "reason": "A missing review must be rejected."})
        saved = self.review()
        for assertions in ({}, {"imaginary": True}, {"answer_regex": "["},
                           {"memory": {"no_reask": True}}, self.case["assert"], {"status": -1}):
            with self.subTest(assertions=assertions), self.assertRaises(reviews.ReviewError):
                reviews.revise("run-001", "C-001", {**self.payload(), "review_id": saved["event"]["id"],
                               "assertions": assertions, "reason": "Should not accept invalid assertions."})

    def test_replay_separates_engine_and_rule_changes_without_model_or_agent(self):
        revision = self.revision()
        with patch("core.judges.llm_judge", side_effect=AssertionError("model called")), \
                patch("core.adapters.build_adapter", side_effect=AssertionError("agent called")):
            saved = reviews.replay("run-001", "C-001", {**self.payload(), "revision_id": revision["event"]["id"]})
        data = saved["event"]["data"]
        self.assertFalse(data["original"]["scoped_passed"])
        self.assertFalse(data["current_original_rules"]["scoped_passed"])
        self.assertTrue(data["revised_rules"]["scoped_passed"])
        self.assertEqual(data["engine_changes"], [])
        self.assertTrue(data["rule_changes"])
        self.assertFalse(data["l2_rerun"])
        self.assertFalse(data["agent_called"])
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_replay_preserves_failed_l2_and_excludes_unrecorded_guard_configuration(self):
        self.run["results"][0]["checks"].extend([
            {"id": "L2.judge", "layer": "L2", "passed": False, "severity": "major"},
            {"id": "L1.guard_refuse", "layer": "L1", "passed": False, "severity": "blocker"}])
        self.path.write_text(json.dumps(self.run), encoding="utf-8")
        data = reviews.replay("run-001", "C-001", self.payload())["event"]["data"]
        self.assertFalse(data["historical_l2"][0]["passed"])
        self.assertNotIn("L1.guard_refuse", [c["id"] for c in data["original"]["checks"]])
        self.assertIn("L1.guard_refuse", data["excluded_checks"])

    def test_revision_cannot_be_applied_to_another_sample(self):
        saved = self.revision()
        with self.assertRaises(reviews.ReviewError):
            reviews.replay("run-001", "C-001", {**self.payload(1), "revision_id": saved["event"]["id"]})

    def test_missing_snapshot_prevents_revision_and_replay(self):
        self.run.pop("case_snapshot")
        self.path.write_text(json.dumps(self.run), encoding="utf-8")
        self.assertFalse(reviews.context("run-001", "C-001")["can_replay"])
        self.review()
        with self.assertRaises(reviews.ReviewError):
            reviews.replay("run-001", "C-001", self.payload())

    def test_export_contains_evidence_and_all_history(self):
        self.review()
        reviews.replay("run-001", "C-001", self.payload())
        exported = reviews.export("run-001", "C-001")
        self.assertEqual(exported["response"], self.response)
        self.assertEqual([e["type"] for e in exported["events"]], ["review", "replay"])
        self.assertEqual(exported["source"]["run_sha256"], reviews.hashlib.sha256(self.original).hexdigest())

    def test_corrupt_history_is_not_silently_replaced(self):
        self.review()
        path = reviews._identity("run-001", "C-001")
        ledger = json.loads(path.read_text(encoding="utf-8"))
        ledger["events"][0]["data"]["basis"] = "changed"
        path.write_text(json.dumps(ledger), encoding="utf-8")
        with self.assertRaises(reviews.ReviewConflict):
            reviews.context("run-001", "C-001")

    def test_api_status_codes_include_conflicts_and_missing_sources(self):
        payload = self.payload()
        server.save_case_review("run-001", "C-001", payload)
        with self.assertRaises(HTTPException) as exc:
            server.save_case_review("run-001", "C-001", payload)
        self.assertEqual(exc.exception.status_code, 409)
        with self.assertRaises(HTTPException) as exc:
            server.case_reviews("missing", "C-001")
        self.assertEqual(exc.exception.status_code, 404)


class HistoricalReviewTests(unittest.TestCase):
    def test_reference_suggestions_match_all_ten_actual_failures(self):
        reference = json.loads(reviews.SUGGESTIONS.read_text(encoding="utf-8"))
        self.assertEqual(len(reference["items"]), 10)
        for item in reference["items"]:
            bundle = reviews.evidence(item["run_id"], item["case_id"])
            self.assertEqual(bundle["original_status"], "fail")
            self.assertEqual(item["source_sha256"], bundle["source"]["sha256"])
            self.assertEqual(reviews._suggestion(bundle), item)
            allowed = {"response.answer", "response.trace", "response.citations", "precondition", "case.assert"}
            allowed.update("checks.%s" % i for i in range(len(bundle["checks"])))
            self.assertTrue(set(item["evidence_refs"]).issubset(allowed), item["case_id"])

    def test_historical_t108_false_positive_is_visible_without_overwriting_it(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(reviews, "DATA_DIR", Path(temp)):
            context = reviews.context("20261209-011830-2715", "T-108")
            data = reviews.replay(context["run_id"], context["case_id"], {"expected_version": 0, "source_sha256": context["source"]["sha256"]})["event"]["data"]
            self.assertFalse(data["original"]["scoped_passed"])
            self.assertTrue(data["current_original_rules"]["scoped_passed"])
            self.assertIn("L3.error.no_false_success", [c["id"] for c in data["engine_changes"]])
            self.assertFalse(next(c for c in context["checks"] if c["id"] == "L3.error.no_false_success")["passed"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
