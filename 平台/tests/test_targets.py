"""Target selection must never send work to an unrelated Agent."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi import HTTPException
from core import generator, store
import gen_cases
import run
import server


class TargetSelectionTests(unittest.TestCase):
    def setUp(self):
        self.target = {"id": "first", "name": "First"}
        self.config = {"targets": [self.target]}

    def test_default_requires_explicit_opt_in(self):
        self.assertIsNone(store.select_target(self.config))
        self.assertIs(store.select_target(self.config, allow_default=True), self.target)
        self.assertIs(store.select_target(self.config, "first"), self.target)
        self.assertIsNone(store.select_target(self.config, "missing", allow_default=True))
        self.assertIsNone(store.select_target({"targets": []}, allow_default=True))

    def test_unknown_ids_are_rejected_before_network_or_background_work(self):
        with patch.object(store, "load_config", return_value=self.config), \
                patch.object(store, "apply_llm_config"), \
                patch.object(store, "load_cases") as cases, \
                patch.object(server, "build_adapter") as adapter, \
                patch.object(generator, "generate_cases") as generate, \
                patch.object(server.threading, "Thread") as thread:
            for action in (server.generate_cases_api, server.start_calibration, server.post_run,
                           server.assess_relations, server.start_relations):
                with self.subTest(action=action.__name__), self.assertRaises(HTTPException):
                    action({"target_id": "missing"})
            cases.assert_not_called()
            adapter.assert_not_called()
            generate.assert_not_called()
            thread.assert_not_called()

    def test_deleted_or_missing_historical_target_cannot_be_minimized(self):
        for target in ({"id": "deleted"}, {}):
            historical = {"target": target, "case_snapshot": [{"id": "C1", "input": "test"}]}
            with self.subTest(target=target), \
                    patch.object(store, "load_config", return_value=self.config), \
                    patch.object(store, "apply_llm_config"), \
                    patch.object(store, "load_run", return_value=historical), \
                    patch.object(server.threading, "Thread") as thread:
                with self.assertRaises(HTTPException) as error:
                    server.start_minimize({"run_id": "old", "case_id": "C1"})
                self.assertEqual(error.exception.status_code, 404)
                thread.assert_not_called()

    def test_run_still_accepts_omitted_target_and_passes_selected_config(self):
        with patch.object(store, "load_config", return_value=self.config), \
                patch.object(store, "apply_llm_config"), \
                patch.object(store, "load_cases", return_value=[{"id": "C1"}]), \
                patch.object(server.runner, "start_background_run", return_value=("run-test", {})) as start:
            self.assertEqual(server.post_run({})["run_id"], "run-test")
            self.assertIs(start.call_args.args[0], self.target)

    def test_cli_uses_same_selection_contract(self):
        for select in (run.pick_target, gen_cases.pick_target):
            with self.subTest(select=select.__module__):
                self.assertIs(select(self.config, None), self.target)
                self.assertIs(select(self.config, "first"), self.target)
                with self.assertRaises(SystemExit):
                    select(self.config, "missing")


if __name__ == "__main__":
    unittest.main()
