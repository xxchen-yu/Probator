import json
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from fastapi import HTTPException

import server
from core import adapters, benchmark, judges, metrics, runner, state_checks, state_lab


def snapshot(*rows):
    return {"complete": True, "rows": list(rows)}


OLD = {"id": "001", "room": "102"}
NEW = {"id": "002", "room": "201"}
CASE = {"id": "create", "input": "提交", "assert": {"business_state": {"create": {"room": "201"}}}}
OK = {"status_code": 200, "answer": "成功", "ok": True, "trace": []}


class StateChecks(unittest.TestCase):
    def test_non_destructive_contracts(self):
        assess = state_checks.assess
        self.assertEqual(assess({"unchanged": True}, snapshot(OLD, NEW), snapshot(NEW, OLD))["status"], "pass")
        diff = assess({"unchanged": True}, snapshot(OLD, NEW), snapshot(dict(OLD, room="403")))
        self.assertEqual((diff["changed"], diff["removed"]), (["001"], ["002"]))
        strict = assess({"create": {"flag": True}}, snapshot(), snapshot(dict(NEW, flag=1)))
        self.assertEqual(strict["status"], "fail")
        for value in [None, {}, snapshot(OLD, OLD), snapshot({"id": " "}), {"complete": 1, "rows": []},
                      snapshot(dict(NEW, nested={})), snapshot(*[dict(id=str(i)) for i in range(201)])]:
            with self.subTest(value=str(value)[:60]):
                self.assertEqual(assess({"unchanged": True}, snapshot(), value)["status"], "inconclusive")

    def execute(self, before, after, case=CASE, reply=OK):
        adapter = Mock(timeout=3)
        adapter.read_state.side_effect = ([snapshot()] if case.get("precondition") else []) + [before, after]
        adapter.chat.return_value = reply
        result = runner._exec_case(adapter, case, "demo", {}, False, 4)
        return result, adapter

    def test_validation_stops_before_any_operation(self):
        for bad in [None, {}, {"unchanged": 1}, {"create": {}}, {"create": OLD, "unchanged": True}]:
            r, a = self.execute(None, None, dict(CASE, **{"assert": {"business_state": bad}}))
            self.assertEqual(r["execution"]["errors"], ["state_contract"])
            a.chat.assert_not_called()
            a.reset.assert_not_called()

    def test_snapshot_order_and_session_isolation(self):
        case = dict(CASE, precondition={"turns": ["先登记"]})
        r, a = self.execute(snapshot(OLD), snapshot(OLD, NEW), case)
        self.assertEqual(r["status"], "pass")
        self.assertEqual([c[0] for c in a.mock_calls], ["reset", "read_state", "chat", "read_state", "chat", "read_state"])
        self.assertEqual(a.read_state.call_args.args[0], r["sample_results"][0]["session_id"])
        self.assertEqual(metrics.aggregate([r])["layers"][-1]["layer"], "L4")
        self.assertNotIn('102', json.dumps(r))  # No unrelated business fields archived.

        evidence = next(c["state_evidence"] for c in r["checks"] if c["id"] == "L4.created")
        self.assertEqual(evidence, {"before": 1, "after": 2, "added": ["002"], "removed": [], "changed": []})

    def test_preflight_before_setup_turns(self):
        case = dict(CASE, precondition={"turns": ["先登记"]})
        for path in [None, "   ", "https://other.invalid/read", "/ticket-state"]:
            a = adapters.HttpJsonAdapter({"base_url": "http://localhost:8888", "state_path": path})
            with patch.object(a, "_request", return_value=(404, "", 0, None)) as req:
                r = runner._exec_case(a, case, "demo", {}, False, 2)
                if path == "/ticket-state":
                    req.assert_called_once()
                    self.assertEqual(req.call_args.kwargs["method"], "GET")
                    self.assertEqual(r["execution"]["errors"], ["state_before"])
                else:
                    req.assert_not_called()
                    self.assertEqual(r["execution"]["errors"], ["state_unsupported"])

    def test_before_count_blocks_final_request(self):
        case = dict(CASE, precondition={"turns": ["先登记"]})
        case["assert"] = {"business_state": {"before_count": 1, "unchanged": True}}
        result, a = self.execute(snapshot(), snapshot(), case)
        self.assertEqual(result["execution"]["errors"], ["state_precondition"])
        self.assertEqual(a.chat.call_count, 1)
        self.assertEqual(a.chat.call_args.args[0], "先登记")

    def test_receipt_must_match_independent_record(self):
        case = dict(CASE)
        case["assert"] = {"business_state": {"create": {"room": "201"},
                                           "receipt": {"tool": "ticket", "field": "number"}}}
        for number, status in [("002", "pass"), ("001", "fail"), (None, "incomplete")]:
            event = {"type": "tool", "name": "ticket", "status": "success", "result": {"number": number}}
            r, a = self.execute(snapshot(OLD), snapshot(OLD, NEW), case, dict(OK, trace=[event]))
            self.assertEqual(r["status"], status, r["failed_checks"])
            if status == "fail":
                self.assertEqual(r["failed_checks"], ["L4.receipt"])
            if status == "incomplete":
                self.assertEqual(r["execution"]["errors"], ["state_receipt"])
            a.chat.assert_called_once()
        for receipt in [None, {}, {"tool": "ticket", "field": ""}]:
            with self.assertRaises(ValueError):
                state_checks.validate_contract({"create": {"room": "201"}, "receipt": receipt})

    def test_missing_state_not_a_pass_or_a_defect(self):
        r, a = self.execute(None, None)
        a.chat.assert_not_called()
        self.assertEqual(r["execution"]["errors"], ["state_before"])
        r, a = self.execute(snapshot(), RuntimeError("unavailable"))
        self.assertEqual(r["status"], "incomplete")
        self.assertEqual(r["execution"]["errors"], ["state_after"])
        a.chat.assert_called_once()
        summary = metrics.aggregate([r])
        self.assertEqual(summary["defects"], [])
        self.assertEqual(summary["release"]["status"], "incomplete")
        self.assertTrue(any(c["id"] == "L4.snapshot" and c.get("skipped") for c in r["checks"]))

    def test_no_retries_or_self_attestation(self):
        r, a = self.execute(snapshot(), snapshot(NEW), reply=dict(OK, status_code=503, ok=False))
        a.chat.assert_called_once()
        self.assertEqual(r["status"], "fail")
        fake = dict(OK, _state_result={"status": "pass", "checks": []})
        r, _ = self.execute(snapshot(), snapshot(), reply=fake)
        self.assertEqual(r["failed_checks"], ["L4.created"])
        verdict = judges.evaluate_case(CASE, fake, {}, False)
        self.assertEqual(verdict["execution_error"], "state_after")
        normal, a = self.execute(None, None, {"id": "legacy", "input": "你好"})
        a.read_state.assert_not_called()
        self.assertEqual(normal["status"], "pass")
        self.assertNotIn("L4", [row["layer"] for row in metrics.aggregate([normal])["layers"]])

    def test_http_observer_scope_and_redaction(self):
        a = adapters.HttpJsonAdapter({"base_url": "http://localhost:8888", "state_path": "/tickets"})
        sid = "test 1&more"
        with patch.object(a, "_request") as req:
            for expected, session, row in [(True, sid, OLD), (False, "other", OLD), (False, sid, dict(OLD, password="demo"))]:
                req.return_value = (200, json.dumps(dict(snapshot(row), session_id=session)), 0, None)
                self.assertEqual(state_checks.observe(a, sid) is not None, expected)
                self.assertEqual(req.call_args.kwargs["method"], "GET")
                self.assertEqual(parse_qs(urlsplit(req.call_args.args[0]).query), {"session_id": [sid]})
            a.cfg["state_path"] = "https://other.invalid/read"
            req.reset_mock()
            self.assertIsNone(state_checks.observe(a, sid))
            req.assert_not_called()


class LabTests(unittest.TestCase):
    def test_all_interventions(self):
        for fault in state_lab.FAULTS:
            report = state_lab.run(fault)
            self.assertEqual(report["counts"]["additional_failures"], 5)
            self.assertEqual(report["counts"]["unknown"], 1)
            self.assertEqual(report["counts"]["regression"], 0)
            self.assertEqual(report["counts"]["recovered"], int(fault != "blind"))
            self.assertEqual(report["counts"]["stable"], 1)
            for row in report["rows"]:
                a, b = row["baseline"], row["candidate"]
                self.assertEqual(a["before"], b["before"])
                self.assertEqual(a["response"], b["response"])
                self.assertTrue(a["prior_pass"])
                if row["case"]["id"] == "cancel":
                    self.assertEqual(a["failed"], ["L4.created"])
                    self.assertEqual(len(a["after"]), 2)
                    self.assertEqual(len(b["after"]), 1 if fault == "cancel" else 2)

    def test_clean_and_unpaired(self):
        for case in state_lab.CASES:
            self.assertEqual(state_lab.execute(case, set(), "clean")["status"], "pass")
        base = {"status": "pass", "before": []}
        self.assertEqual(state_lab.compare(base, dict(base, before=[OLD])), "unpaired")
        self.assertEqual(state_lab.compare(base, dict(base, status="fail")), "regression")

    def test_adaptive_selection_budget_and_model_rejections(self):
        with patch.object(state_lab.llm, "chat_once") as model:
            local = server.run_state_lab({"budget": 3})
            model.assert_not_called()
            self.assertEqual(len(local["untested"]), 4)
            self.assertIn("跟进", local["rows"][1]["reason"])
            model.side_effect = [('{"id":"night"}', {}), ('{"id":"night"}', {}), state_lab.llm.LLMError("no model")]
            result = state_lab.run(config={})
            self.assertEqual(model.call_count, 3)
            self.assertEqual(result["model_choices"], 1)
            self.assertEqual(result["rows"][1]["case"]["id"], "night")
            self.assertEqual(result["rows"][2]["source"], "fallback")
            self.assertEqual(len({r["case"]["id"] for r in result["rows"]}), 7)
            self.assertNotIn('"disabled"', model.call_args.args[2])

    def test_bad_request(self):
        for payload in [{"budget": True}, {"budget": 8}, {"model": 1}, {"disable": "unknown"}, {"target": "other"}]:
            with self.assertRaises(HTTPException) as ctx:
                server.run_state_lab(payload)
            self.assertEqual(ctx.exception.status_code, 422)


class ReliabilityTests(unittest.TestCase):
    def test_binary_agreement(self):
        def pair(truth, predicted):
            return {"id": "x", "human": {"verdict": truth}, "prediction": {"status": predicted}}
        report = benchmark.metrics([pair("fail", "fail")] * 2 + [pair("fail", "pass"), pair("pass", "pass"),
                                   pair("fail", "inconclusive"), pair("pending", "fail")])
        self.assertEqual(report["precision"]["rate"], 1)
        self.assertEqual(report["recall"]["rate"], 0.6667)
        self.assertEqual(report["f1"]["rate"], 0.8)
        self.assertEqual(report["kappa"], 0.5)
        self.assertIsNone(benchmark.metrics([])["precision"]["rate"])
        self.assertIsNone(benchmark.metrics([pair("pass", "pass")])["kappa"])
        self.assertEqual(benchmark.metrics([pair("pass", "fail"), pair("fail", "pass")])["kappa"], -1)

    def test_repeat_events_separate_incomplete_and_k(self):
        def case(*statuses):
            return {"samples": len(statuses), "sample_results": [{"status": s, "passed": s == "pass"} for s in statuses]}
        groups = metrics.repeat_reliability([case("pass"), case("pass", "pass"), case("pass", "fail"),
                                             case("fail", "fail"), case("pass", "incomplete"), {"samples": 3}])
        self.assertEqual([g["k"] for g in groups], [2, 3])
        self.assertEqual([groups[0][k] for k in ("eligible", "excluded", "any", "all")], [3, 1, 2, 1])
        self.assertEqual(groups[0]["all_wilson95"], [6.1, 79.2])
        self.assertIsNone(groups[1]["any_wilson95"])


class CampusIntegration(unittest.TestCase):
    def test_campus_http_state(self):
        import importlib.util
        import os
        import threading
        from pathlib import Path
        from core import store
        script = Path(__file__).resolve().parents[2] / "待测智能体" / "agent_server.py"
        spec = importlib.util.spec_from_file_location("ticket_test", script)
        agent = importlib.util.module_from_spec(spec)
        exists = os.path.exists
        def without_env(path):
            return False if path == str(script.with_name(".env")) else exists(path)

        with patch.dict(os.environ, {"ANSWER_MODE": "template", "FAULT_PROFILE": "clean"}), \
                patch("os.path.exists", side_effect=without_env):
            spec.loader.exec_module(agent)
        self.addCleanup(agent._TICKETS.close)
        agent.Handler.log_message = lambda *_: None
        server = agent.ThreadingHTTPServer(("127.0.0.1", 0), agent.Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join, 2)
        self.addCleanup(server.shutdown)
        target = {"base_url": "http://127.0.0.1:%d" % server.server_port, "type": "http_json",
                  "state_path": "/ticket-state", "reset_path": "/reset", "timeout": 4}
        cases = store.load_cases("ticket_state.json")
        self.assertEqual(len(cases), 4)
        run = runner.run_suite(target, cases, {"runner": {"samples": 2, "concurrency": 2}}, use_judge=False,
                               run_id="ticket_http", persist=False)
        self.assertEqual([(r["id"], r["status"]) for r in run["results"]], [(c["id"], "pass") for c in cases],
                         [(r["failed_checks"], r["execution"], r["response"]["answer"]) for r in run["results"]])
        self.assertEqual(run["summary"]["repeat_reliability"][0]["all"], 4)
        self.assertEqual(run["summary"]["sampling"]["completed"], 8)
        for result in run['results']:
            for sample in result['sample_results']:
                self.assertEqual(sample['target_usage']['calls'], 0)
                self.assertEqual(sample['judge_usage']['calls'], 0)
                for turn in sample['precondition']:
                    self.assertEqual(turn['usage']['calls'], 0)
        self.assertEqual(run["summary"]["layers"][-1]["total"], 12)
        a = adapters.HttpJsonAdapter(target)
        session = run["results"][1]["sample_results"][0]["session_id"]
        self.assertEqual(len(a.read_state(session)["rows"]), 2)
        self.assertEqual(a.read_state("other")["rows"], [])
        a.reset(session)
        self.assertEqual(a.read_state(session)["rows"], [])
        other = run["results"][1]["sample_results"][1]["session_id"]
        self.assertEqual(len(a.read_state(other)["rows"]), 2)
