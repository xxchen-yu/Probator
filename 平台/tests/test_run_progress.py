"""Run progress survives a service restart without being misreported as complete."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import runner, store


class RunProgressTests(unittest.TestCase):
    def test_checkpoint_write_failure_does_not_create_ghost_job(self):
        with patch.dict(runner.PROGRESS, {}, clear=True), \
                patch.object(store, 'new_run_id', return_value='run-disk-error'), \
                patch.object(store, 'save_run_progress', side_effect=OSError('disk full')), \
                patch.object(runner.threading, 'Thread') as thread:
            with self.assertRaises(OSError):
                runner.start_background_run({}, [], {}, use_judge=False)
            self.assertNotIn('run-disk-error', runner.PROGRESS)
            thread.assert_not_called()

    def test_running_checkpoint_restores_as_interrupted(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(store, "RUN_PROGRESS_DIR", directory), \
                patch.object(store, "_ensure_dirs"):
            state = {"run_id": "run-123", "status": "running", "done": 2, "total": 5,
                     "results": [{"id": "C1", "status": "pass"}]}
            store.save_run_progress(state)
            restored = store.load_run_progress("run-123")
            self.assertEqual(restored["status"], "interrupted")
            self.assertEqual((restored["done"], restored["total"]), (2, 5))
            self.assertEqual(len(restored["results"]), 1)
            self.assertTrue(restored["restored"])
            self.assertFalse(store.delete_run_progress("../run-123"))
            self.assertTrue(store.delete_run_progress("run-123"))
            self.assertIsNone(store.load_run_progress("run-123"))

    def test_failed_checkpoint_keeps_failure_state(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(store, "RUN_PROGRESS_DIR", directory), \
                patch.object(store, "_ensure_dirs"):
            store.save_run_progress({"run_id": "run-456", "status": "failed", "done": 1, "total": 3})
            restored = store.load_run_progress("run-456")
            self.assertEqual(restored["status"], "failed")
            self.assertEqual(restored["done"], 1)

    def test_runner_reads_restart_checkpoint_when_no_live_job_exists(self):
        expected = {"run_id": "run-789", "status": "interrupted", "done": 1, "total": 2}
        with patch.dict(runner.PROGRESS, {}, clear=True), \
                patch.object(store, "load_run", return_value=None), \
                patch.object(store, "load_run_progress", return_value=expected):
            self.assertIs(runner.get_progress("run-789"), expected)


if __name__ == "__main__":
    unittest.main()
