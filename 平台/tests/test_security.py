"""Target endpoints and persisted diagnostics must not expose credentials."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.adapters import AdapterError, HttpJsonAdapter
from core.security import redact, validate_target_path, validate_target_url
from fastapi import HTTPException
import server


class SecurityTests(unittest.TestCase):
    def test_target_url_rejects_inline_credentials_and_nonportable_query(self):
        for value in (
            "https://user:secret@example.com/api",
            "https://example.com/api?api_key=secret",
            "https://example.com/api?workspace=alpha",
            "https://example.com/api#fragment",
            "file:///tmp/agent",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_target_url(value)

    def test_target_routes_are_relative_and_cannot_carry_query_secrets(self):
        self.assertEqual(validate_target_path("api/v1/chat"), "/api/v1/chat")
        for value in ("https://example.com/chat", "//example.com/chat",
                      "/chat?token=secret", "/chat#fragment"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_target_path(value)

    def test_adapter_rejects_legacy_credential_bearing_url_before_request(self):
        adapter = HttpJsonAdapter({"base_url": "https://user:secret@example.com/api"})
        with patch.object(adapter, "_request") as request:
            with self.assertRaises(AdapterError):
                adapter.chat("hello", "session")
            request.assert_not_called()

    def test_adapter_redacts_echoed_credentials_and_sensitive_json_fields(self):
        key = "test-secret-token-123"
        payload = {"answer": "Agent echoed " + key,
                   "api_key": key,
                   "details": {"authorization": "Bearer " + key, "safe": "kept"}}
        adapter = HttpJsonAdapter({
            "base_url": "https://example.com",
            "headers": {"Authorization": "Bearer " + key},
            "response_map": {"answer": "answer"},
        })
        with patch.object(adapter, "_request", return_value=(200, json.dumps(payload), 2, None)):
            result = adapter.chat("hello", "session")
        rendered = json.dumps(result)
        self.assertNotIn(key, rendered)
        self.assertIn("[REDACTED]", rendered)
        self.assertIn("kept", rendered)

    def test_redactor_handles_nested_values_and_ignores_empty_secret(self):
        self.assertEqual(redact({"api_key": "abc", "token": "xyz", "text": "safe"}, ("",)),
                         {"api_key": "[REDACTED]", "token": "[REDACTED]", "text": "safe"})

    def test_target_api_rejects_credentials_before_saving_or_probing(self):
        for action in (server.create_target, server.probe_target):
            with self.subTest(action=action.__name__), \
                    patch.object(server.store, "upsert_target") as save, \
                    patch.object(server, "build_adapter") as build, \
                    self.assertRaises(HTTPException) as error:
                action({"base_url": "https://user:secret@example.com/api",
                        "response_map": {"answer": "answer"}})
            self.assertEqual(error.exception.status_code, 400)
            save.assert_not_called()
            build.assert_not_called()


if __name__ == "__main__":
    unittest.main()
