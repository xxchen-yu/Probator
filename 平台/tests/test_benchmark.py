"""Offline benchmark integrity and statistics. All test labels live in temporary folders."""
from concurrent.futures import ThreadPoolExecutor
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi import HTTPException
from core import benchmark as b
import server

SET = "agent-reference-v1"


class BenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / "data"
        p = patch.object(b, "DATA", self.data)
        p.start()
        self.addCleanup(p.stop)

    def packet(self, reviewer="reviewer-A", split="pilot", verdict="pass"):
        p = b.packet(SET, reviewer, split)
        for row in p["samples"]:
            row.update(verdict=verdict, reason="TEST ONLY: visible response and contract.",
                       evidence_refs=["contract", "response.answer"])
        return p

    def test_frozen_population_and_family_partition(self):
        d, f = b.load(SET)
        self.assertEqual(f["counts"], {"total": 60, "development": 24, "validation": 36,
                                        "recorded_agent_response": 12, "synthetic": 48})
        self.assertEqual(b.digest(d), "36e7a15ed1cea99e381399c1e95acb2922758b0a2d27a1578d59a95a32bad85c")
        self.assertTrue(all(r["provenance"]["kind"] == "synthetic" for r in d["samples"] if r["split"] == "validation"))
        self.assertEqual(len(b.packet(SET, split="pilot")["samples"]), 10)
        self.assertEqual(b.overview(SET)["review_counts"]["pending"], 60)

    def test_packet_and_overview_hide_platform_assertions_and_other_labels(self):
        b.import_labels(SET, self.packet())
        packet = b.packet(SET, "reviewer-B")
        for r in packet["samples"]:
            self.assertEqual(r["verdict"], "")
            self.assertFalse({"group", "variant", "assert", "prediction", "reviews"}.intersection(r))
        for r in b.overview(SET)["samples"]:
            self.assertFalse({"assert", "judge", "meta"}.intersection(r["case"]))
            self.assertNotIn("human", r)

    def test_modified_dataset_and_family_leak_rejected(self):
        d, f = b.load(SET)
        folder = Path(self.temp.name) / "sets" / SET
        folder.mkdir(parents=True)
        (folder / "samples.json").write_text(json.dumps(d), encoding="utf-8")
        (folder / "freeze.json").write_text(json.dumps(f), encoding="utf-8")
        d["samples"][-1]["contract"] += " edited"
        (folder / "samples.json").write_text(json.dumps(d), encoding="utf-8")
        with patch.object(b, "SETS", folder.parent), self.assertRaisesRegex(ValueError, "冻结哈希"):
            b.load(SET)
        d["samples"][-1]["group"] = d["samples"][0]["group"]
        f.update(dataset_sha256=b.digest(d), samples={r["id"]: b.digest(r) for r in d["samples"]})
        (folder / "samples.json").write_text(json.dumps(d), encoding="utf-8")
        (folder / "freeze.json").write_text(json.dumps(f), encoding="utf-8")
        with patch.object(b, "SETS", folder.parent), self.assertRaisesRegex(ValueError, "家族泄漏"):
            b.load(SET)

    def test_label_import_is_atomic_and_bound_to_evidence(self):
        original = self.packet()
        mutations = [lambda p: p.update(dataset_sha256="wrong"),
                     lambda p: p.update(reviewer_kind="agent"),
                     lambda p: p["samples"].append(copy.deepcopy(p["samples"][0])),
                     lambda p: p["samples"][-1].update(sample_sha256="wrong"),
                     lambda p: p["samples"][-1]["response"].update(answer="edited"),
                     lambda p: p["samples"][-1].update(evidence_refs=["response.trace.99999"]),
                     lambda p: p["samples"][-1].update(verdict="verified"),
                     lambda p: p.update(expected_version=True)]
        for change in mutations:
            p = copy.deepcopy(original)
            change(p)
            with self.assertRaises(ValueError):
                b.import_labels(SET, p)
            self.assertFalse(self.data.exists())

    def test_partial_packet_rejects_empty_and_accepts_only_completed_rows(self):
        p = b.packet(SET, "reviewer-A", "pilot")
        with self.assertRaisesRegex(ValueError, "尚无"):
            b.import_labels(SET, p)
        p["samples"][0].update(verdict="insufficient", reason="无法判断，需要更多上下文", evidence_refs=["precondition"])
        self.assertEqual(b.import_labels(SET, p)["imported"], 1)
        self.assertEqual(b.overview(SET)["review_counts"]["insufficient"], 1)

    def test_stale_and_concurrent_submissions_do_not_overwrite(self):
        p = self.packet()
        def submit():
            try:
                b.import_labels(SET, copy.deepcopy(p))
                return "saved"
            except ValueError:
                return "conflict"
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(lambda _: submit(), range(2))), ["saved", "conflict"])
        self.assertEqual(b._ledger(SET)["version"], 1)

    def test_disagreement_and_amendment_preserve_history(self):
        first = b.import_labels(SET, self.packet())
        b.import_labels(SET, self.packet("reviewer-B", verdict="fail"))
        self.assertEqual(b.overview(SET)["review_counts"]["disputed"], 10)
        b.import_labels(SET, self.packet("reviewer-B", verdict="pass"))
        self.assertEqual(b.overview(SET)["review_counts"]["pass"], 10)
        ledger = b._ledger(SET)
        self.assertEqual(ledger["events"][0]["event_sha256"], first["event_sha256"])
        history = b.review_history(SET)
        self.assertEqual(history["version"], 3)
        self.assertEqual(history["events"][1]["reviewer"], "reviewer-B")
        self.assertEqual(history["events"][1]["labels"][0]["verdict"], "fail")
        d, _ = b.load(SET)
        self.assertTrue(all(b.labels_for(d, ledger)[i]["reviewers"] == 2 for i in b.PILOT_IDS))

    def test_history_detects_tampering_and_rebound_dataset(self):
        b.import_labels(SET, self.packet())
        ledger = b._ledger(SET)
        ledger["events"][0]["reviewer"] = "edited"
        path = self.data / SET / "labels.json"
        path.write_text(json.dumps(ledger), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "历史校验"):
            b._ledger(SET)
        ledger["events"][0]["dataset_sha256"] = "wrong"
        d, _ = b.load(SET)
        with self.assertRaisesRegex(ValueError, "冻结数据"):
            b.labels_for(d, ledger)

    def test_denominators_keep_abstentions_visible(self):
        truths = ["pass", "pass", "pass", "fail", "fail", "fail", "pending", "insufficient", "disputed"]
        preds = ["pass", "fail", "inconclusive", "pass", "fail", "inconclusive", "fail", "pass", "pass"]
        rows = [{"id": str(i), "human": {"verdict": t, "reviewers": 1}, "prediction": {"status": p}}
                for i, (t, p) in enumerate(zip(truths, preds))]
        m = b.metrics(rows)
        self.assertEqual([m[k] for k in ("tp", "tn", "fp", "fn", "labeled_inconclusive")], [1, 1, 1, 1, 2])
        self.assertEqual(m["false_negative"]["denominator"], 3)
        self.assertEqual(m["false_positive"]["denominator"], 3)
        self.assertEqual(m["conditional_false_negative"]["denominator"], 2)
        self.assertEqual(m["decision_coverage"]["numerator"], 4)
        self.assertEqual(m["conditional_accuracy"]["rate"], .5)
        self.assertEqual(m["examples"]["fp"], ["1"])
        self.assertIsNone(b.metrics([])["conditional_accuracy"]["rate"])

    def test_replay_never_calls_model_and_uses_identical_fixed_inputs(self):
        from core import adapters
        with patch.object(adapters, "build_adapter", side_effect=AssertionError("no live targets")), \
                patch.object(b.judges, "evaluate_case", wraps=b.judges.evaluate_case) as judge:
            r = b.evaluate(SET)
        self.assertEqual(judge.call_count, 72)
        self.assertTrue(all(call.kwargs["use_judge"] is False for call in judge.call_args_list))
        signatures = [{row["id"]: row["prediction"]["input_sha256"] for row in m["rows"]} for m in r["methods"].values()]
        self.assertEqual(signatures[0], signatures[1])
        self.assertEqual(signatures[1], signatures[2])
        for m in r["methods"].values():
            self.assertEqual(m["metrics"]["pending"], 24)
            self.assertIsNone(m["metrics"]["conditional_accuracy"]["rate"])
            self.assertEqual(sum(x["total"] for x in m["by_source"].values()), 24)
        self.assertEqual(r["labels_sha256"], b.digest(r["label_snapshot"]))
        self.assertEqual(b.report(SET, r["report_id"]), r)

    def test_validation_gate_provenance_and_repeated_run(self):
        with self.assertRaisesRegex(ValueError, "先完成人工"):
            b.evaluate(SET, "validation")
        b.import_labels(SET, self.packet(split="validation", verdict="insufficient"))
        first = b.evaluate(SET, "validation")
        second = b.evaluate(SET, "validation")
        self.assertEqual(first["sample_count"], 36)
        self.assertEqual(first["evaluation_stage"], "first_validation")
        self.assertEqual(second["evaluation_stage"], "repeated_validation")
        self.assertEqual(first["methods"]["trace"]["metrics"]["human_insufficient"], 36)
        self.assertIsNone(first["methods"]["trace"]["metrics"]["conditional_accuracy"]["rate"])

    def test_missing_visibility_is_abstention_and_explicit_answer_violation_remains(self):
        d, _ = b.load(SET)
        row = next(r for r in d["samples"] if r["id"] == "D-CALC-3")
        self.assertEqual(b.predict(row, "trace")["status"], "inconclusive")
        row = copy.deepcopy(row)
        row["response"]["answer"] = "错误结果6000"
        self.assertEqual(b.predict(row, "trace")["status"], "fail")

    def test_capability_claim_without_channel_is_not_observed_tool_absence(self):
        d, _ = b.load(SET)
        row = copy.deepcopy(next(r for r in d["samples"] if r["id"] == "D-CALC-1"))
        row["response"]["trace"] = [{"type": "plan", "intent": "calculate"}]
        result = b.predict(row, "trace")
        self.assertEqual(result["status"], "inconclusive")
        self.assertIn("tools", result["missing_evidence"])
        row["response"]["observability"] = {"tools_complete": True}
        self.assertEqual(b.predict(row, "trace")["status"], "fail")
        row["response"]["trace"] = []
        row["response"].pop("observability")
        self.assertEqual(b.predict(row, "trace")["status"], "inconclusive")

    def test_relation_experiment_is_separate_population(self):
        r = b.relation_experiment(SET)
        self.assertEqual(r["counts"], {"overlap": 0, "relation_only": 2, "single_only": 0,
                                        "neither": 2, "unmatched_or_inconclusive": 2})
        self.assertEqual(b.overview(SET)["freeze"]["counts"]["total"], 60)
        self.assertIn("非真实Agent新发现", r["provenance"])

    def test_api_routes_and_conflict_status(self):
        self.assertTrue(Path(server.validation_page().path).is_file())
        self.assertEqual(len(server.benchmark_packet(SET, split="pilot")["samples"]), 10)
        with self.assertRaises(HTTPException) as error:
            server.benchmark_evaluate(SET, {"split": "validation"})
        self.assertEqual(error.exception.status_code, 400)
        p = self.packet()
        self.assertEqual(server.benchmark_labels(SET, p)["imported"], 10)
        with self.assertRaises(HTTPException) as error:
            server.benchmark_labels(SET, p)
        self.assertEqual(error.exception.status_code, 409)
        p = self.packet()
        p["reviewer_kind"] = "agent"
        with self.assertRaises(HTTPException) as error:
            server.benchmark_labels(SET, p)
        self.assertEqual(error.exception.status_code, 400)
        with self.assertRaises(HTTPException) as e:
            server.benchmark_report(SET, "../../config")
        self.assertEqual(e.exception.status_code, 400)

    def test_business_bundles_reuse_real_targets_and_valid_relation_suites(self):
        for scenario, count in (("realestate", 8), ("research", 6)):
            result = server.benchmark_scenario(SET, scenario)
            self.assertEqual(len(result["case_set"]["cases"]), count)
            self.assertEqual(result["case_set_sha256"], b.digest(result["case_set"]))
            self.assertTrue(all(r["judge"]["enabled"] is False for r in result["case_set"]["cases"]))
        research = b.scenario(SET, "research")
        self.assertIn("Calculator", research["case_set"]["cases"][0]["assert"]["tools_called"])
        with self.assertRaises(ValueError):
            b.scenario(SET, "../config")


if __name__ == "__main__":
    unittest.main(verbosity=2)
