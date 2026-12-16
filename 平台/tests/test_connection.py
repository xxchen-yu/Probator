"""Connection diagnostics must stay separate from test judgements and secrets."""
from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi import HTTPException
from core import connection, store
from core.adapters import AdapterError, OpenAICompatAdapter
import server


class ConnectionTests(unittest.TestCase):
    def setUp(self):
        self.target = {'id': 'test', 'capabilities': {'trace': True, 'tools': True},
                       'headers': {'Authorization': 'Bearer SECRET_TEST_VALUE'}}
        self.adapter = Mock(timeout=120)
        self.adapter.chat.return_value = {
            'ok': True, 'status_code': 200, 'answer': 'Connected SECRET_TEST_VALUE',
            'trace': [], 'citations': [], 'raw': {'key': 'SECRET_TEST_VALUE'},
        }
        self.factory = patch.object(connection, 'build_adapter', return_value=self.adapter)
        self.factory.start()
        self.addCleanup(self.factory.stop)

    def test_single_isolated_request_never_resets_judges_or_saves(self):
        with patch.object(server.runner, 'start_background_run') as run, \
                patch.object(store, 'save_run') as save:
            first = connection.check(self.target)
            second = connection.check(self.target)
        self.assertTrue(first['ok'])
        self.assertEqual(self.adapter.chat.call_count, 2)
        calls = self.adapter.chat.call_args_list
        self.assertEqual(calls[0].args[0], connection.PROBE_MESSAGE)
        self.assertNotEqual(calls[0].args[1], calls[1].args[1])
        self.assertTrue(calls[0].args[1].startswith('connection-'))
        self.assertEqual(self.adapter.timeout, 30)
        self.adapter.reset.assert_not_called()
        self.adapter.health.assert_not_called()
        run.assert_not_called()
        save.assert_not_called()
        self.assertNotIn('SECRET_TEST_VALUE', json.dumps([first, second]))

    def test_declared_capabilities_do_not_become_observed_events(self):
        result = connection.check(self.target)
        self.assertTrue(result['declared']['tools'])
        self.assertEqual(result['observed'], {'answer': True, 'trace_events': 0,
                                            'tool_events': 0, 'citations': 0})
        self.adapter.chat.return_value.update(trace=[{'type': 'tool'}, {'type': 'plan'}], citations=['source'])
        result = connection.check(self.target)
        self.assertEqual(result['observed']['tool_events'], 1)
        self.assertEqual(result['observed']['trace_events'], 2)
        self.assertEqual(result['observed']['citations'], 1)

    def test_auth_endpoint_quota_and_transport_are_not_ability_failures(self):
        for status, code in [(401, 'authentication'), (403, 'authentication'),
                             (404, 'endpoint'), (405, 'endpoint'), (429, 'rate_limited'),
                             (402, 'quota'), (503, 'upstream'), (0, 'connection_error'),
                             (400, 'response_error')]:
            with self.subTest(status=status):
                self.adapter.chat.return_value.update(ok=False, status_code=status,
                                                      error='SECRET_TEST_VALUE', answer='')
                result = connection.check(self.target)
                self.assertEqual(result['code'], code)
                self.assertFalse(result['ok'])
                self.assertNotIn('SECRET_TEST_VALUE', json.dumps(result))

    def test_empty_and_error_responses_are_not_ready(self):
        self.adapter.chat.return_value.update(answer='   ')
        self.assertEqual(connection.check(self.target)['code'], 'no_answer')
        self.adapter.chat.return_value.update(answer='partial answer', error='stream failed')
        self.assertEqual(connection.check(self.target)['code'], 'response_error')

    def test_exception_text_is_never_exposed(self):
        for exc, code in [(AdapterError('SECRET_TEST_VALUE'), 'configuration'),
                          (TimeoutError('SECRET_TEST_VALUE'), 'connection_error')]:
            self.adapter.chat.side_effect = exc
            result = connection.check(self.target)
            self.assertEqual(result['code'], code)
            self.assertNotIn('SECRET_TEST_VALUE', json.dumps(result))

    def test_unknown_target_never_falls_back_to_first_target(self):
        with patch.object(store, 'load_config', return_value={'targets': [self.target]}), \
                patch.object(connection, 'check') as check, \
                patch.object(server.runner, 'start_background_run') as run:
            for action in (lambda: server.check_target_connection('missing'),
                           lambda: server.target_health('missing'),
                           lambda: server.post_run({'target_id': 'missing'})):
                with self.assertRaises(HTTPException):
                    action()
            check.assert_not_called()
            run.assert_not_called()
            server.check_target_connection('test')
            check.assert_called_once_with(self.target)

    def test_openai_configured_url_is_not_a_network_health_check(self):
        health = OpenAICompatAdapter({'base_url': 'https://example.invalid'}).health()
        self.assertIsNone(health['reachable'])

    def test_case_dimensions_are_calculated_from_actual_cases(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'tiny.json').write_text(json.dumps([{'dimension': 'safety'},
                                                          {'dimension': 'safety'},
                                                          {'dimension': 'multiturn'}]), encoding='utf-8')
            with patch.object(store, 'CASES_DIR', folder), patch.object(store, '_ensure_dirs'):
                entry = store.list_case_files()[0]
            self.assertEqual(entry['dimensions'], ['multiturn', 'safety'])
            self.assertEqual(entry['count'], 3)


if __name__ == '__main__':
    unittest.main()
