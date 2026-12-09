"""Exercise selection and persistence boundaries without contacting a model."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi import HTTPException
import server
from core import relations


class RelationApiTests(unittest.TestCase):
    def setUp(self):
        self.suite = relations.load_suite("campus.json")
        self.config_patch = patch.object(server.store, "load_config", return_value={"targets": [{"id": "test", "name": "Test"}]})
        self.config_patch.start()
        self.addCleanup(self.config_patch.stop)

    def test_selected_draft_uses_only_requested_relations(self):
        payload = {"target_id": "test", "suite_definition": self.suite, "relation_ids": ["REL-02"], "samples": 2}
        with patch.object(server, "RELATION_JOBS", {}), patch.object(server.threading, "Thread") as thread, \
                patch.object(relations, "save_job"), patch.object(relations, "run_relations", return_value={}) as run:
            started = server.start_relations(payload)
            self.assertEqual(started["total"], 2)
            thread.call_args.kwargs["target"]()
            called_suite = run.call_args.args[1]
            self.assertEqual([r["id"] for r in called_suite["relations"]], ["REL-02"])
            self.assertEqual(len(self.suite["relations"]), 4)

    def test_invalid_selection_does_not_start_work(self):
        for ids in ([], ["unknown"], "REL-01", [None]):
            with self.subTest(ids=ids), patch.object(server.threading, "Thread") as thread:
                with self.assertRaises(HTTPException) as error:
                    server.start_relations({"target_id": "test", "suite_definition": self.suite, "relation_ids": ids})
                self.assertEqual(error.exception.status_code, 400)
                thread.assert_not_called()

    def test_capability_assessment_is_read_only_and_validates_suite(self):
        target = {"id": "test", "name": "Test", "request_template": {"session_id": "{session_id}"}}
        with patch.object(server.store, "load_config", return_value={"targets": [target]}), \
                patch.object(relations, "_target_observed", return_value={"trace": False, "tools": False, "citations": False, "success": False}) as observed:
            report = server.assess_relations({"target_id": "test", "suite_definition": relations.load_suite("memory-blackbox.json")})
        observed.assert_called_once_with("test")
        self.assertEqual(report["recommendations"][0]["status"], "recommended")
        with self.assertRaises(HTTPException) as error:
            server.assess_relations({"target_id": "test", "suite_definition": {"relations": []}})
        self.assertEqual(error.exception.status_code, 400)

    def test_running_job_blocks_second_start(self):
        with patch.object(server, "RELATION_JOBS", {"existing": {"status": "running"}}):
            with self.assertRaises(HTTPException) as error:
                server.start_relations({"target_id": "test", "suite_definition": self.suite})
            self.assertEqual(error.exception.status_code, 409)

    def test_restart_interrupted_job_is_not_shown_as_running(self):
        with patch.object(server, "RELATION_JOBS", {}), patch.object(relations, "list_jobs", return_value=[{"job_id": "rel-123456789abc", "status": "running"}]):
            self.assertEqual(server.relation_history()["jobs"][0]["status"], "interrupted")

    def test_cancel_is_idempotent_and_blocks_a_second_start(self):
        from threading import Event
        stop = Event()
        job_id = 'rel-123456789abc'
        state = {'status': 'running'}
        with patch.object(server, 'RELATION_JOBS', {job_id: state}), patch.object(server, '_RELATION_CANCELS', {job_id: stop}):
            server.cancel_relations(job_id)
            server.cancel_relations(job_id)
            self.assertTrue(stop.is_set())
            self.assertEqual(state['status'], 'cancelling')
            with self.assertRaises(HTTPException) as error:
                server.start_relations({'target_id': 'test', 'suite_definition': self.suite})
            self.assertEqual(error.exception.status_code, 409)

    def test_cannot_cancel_a_finished_or_missing_job(self):
        with patch.object(server, 'RELATION_JOBS', {}), patch.object(server, '_RELATION_CANCELS', {}):
            with self.assertRaises(HTTPException) as error:
                server.cancel_relations('rel-123456789abc')
            self.assertEqual(error.exception.status_code, 409)


if __name__ == "__main__":
    unittest.main(verbosity=2)
