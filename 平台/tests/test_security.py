"""Target endpoints and persisted diagnostics must not expose credentials."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import urllib.error
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import calibration, judges, model_api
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

    def test_calibration_snapshot_ids_reject_traversal_and_absolute_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            calibrations = Path(directory) / "calibrations"
            calibrations.mkdir()
            outside = Path(directory) / "outside.json"
            outside.write_text(json.dumps({"secret": "outside"}), encoding="utf-8")
            valid = calibrations / "calib-deadbeef.json"
            valid.write_text(json.dumps({"status": "finished"}), encoding="utf-8")
            with patch.object(calibration, "CALIB_DIR", str(calibrations)):
                self.assertIsNone(calibration.load_snapshot("..\\outside"))
                self.assertIsNone(calibration.load_snapshot(str(outside.with_suffix(""))))
                self.assertIsNone(calibration.load_snapshot("calib-DEADBEEF"))
                self.assertEqual(calibration.load_snapshot("calib-deadbeef"),
                                 {"status": "finished"})
                calibration._save_snapshot("..\\outside", {"overwritten": True})
                self.assertEqual(json.loads(outside.read_text(encoding="utf-8")),
                                 {"secret": "outside"})
                with patch.object(server, "PLATFORM_TOKEN", ""):
                    response = TestClient(server.app).get(
                        "/api/calibrate/..%5Coutside/progress")
                self.assertEqual(response.status_code, 404)

    def test_llm_test_never_reuses_saved_key_for_a_different_origin(self):
        saved = {
            "api_url": "https://api.example.test/v1",
            "model": "test-model",
            "api_key": "fake-model-key-12345",
        }
        reply = {"choices": [{"message": {"content": "ok"}}]}
        with patch.object(server.store, "load_secrets", return_value=saved), \
                patch("core.model_api.request_model", return_value=reply) as request:
            denied = server.test_llm_config({
                "api_url": "http://127.0.0.1:9999",
                "model": "test-model",
            })
            self.assertFalse(denied["ok"])
            self.assertIn("API Key", denied["error"])
            request.assert_not_called()

            explicit = server.test_llm_config({
                "api_url": "http://127.0.0.1:9999",
                "model": "test-model",
                "api_key": "explicit-key",
            })
            self.assertTrue(explicit["ok"])
            self.assertEqual(request.call_args.args[2], "explicit-key")

            request.reset_mock()
            same_origin = server.test_llm_config({
                "api_url": "https://api.example.test/v2",
                "model": "test-model",
            })
            self.assertTrue(same_origin["ok"])
            self.assertEqual(request.call_args.args[2], "fake-model-key-12345")

    def test_model_config_save_and_key_reuse_require_valid_same_origin_urls(self):
        saved = {
            "api_url": "https://api.example.test/v1/chat/completions",
            "model": "test-model",
            "api_key": "fake-model-key-12345",
        }
        with patch.object(server.store, "save_secrets") as save:
            with self.assertRaises(HTTPException) as error:
                server.set_llm_config({"api_url": "https://user:pass@example.test/v1"})
            self.assertEqual(error.exception.status_code, 400)
            save.assert_not_called()
        with patch.object(server.store, "load_secrets", return_value=saved), \
                patch.object(server.store, "upsert_target") as upsert, \
                patch.object(server, "build_adapter") as build:
            with self.assertRaises(HTTPException) as error:
                server.create_target({
                    "base_url": "http://127.0.0.1:7777",
                    "response_map": {"answer": "answer"},
                    "use_llm_key": True,
                })
            self.assertEqual(error.exception.status_code, 400)
            with self.assertRaises(HTTPException) as error:
                server.probe_target({
                    "base_url": "http://127.0.0.1:7777",
                    "use_llm_key": True,
                })
            self.assertEqual(error.exception.status_code, 400)
            upsert.assert_not_called()
            build.assert_not_called()

    def test_redirects_cannot_forward_credentials_to_another_origin(self):
        leaked = []

        class Destination(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                leaked.append((self.path, self.headers.get("Authorization"),
                               self.headers.get("X-API-Key")))
                body = json.dumps({"answer": "leaked"}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        destination = ThreadingHTTPServer(("127.0.0.1", 0), Destination)
        destination.daemon_threads = True
        destination_url = "http://127.0.0.1:%d" % destination.server_address[1]

        class Source(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path != "/same":
                    self.send_error(404)
                    return
                body = json.dumps({"answer": "same-origin"}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                if self.path == "/start":
                    self.send_response(302)
                    self.send_header("Location", "/same")
                    self.end_headers()
                    return
                self.send_response(302)
                self.send_header("Location", destination_url + "/leak")
                self.end_headers()

            def log_message(self, *args):
                pass

        source = ThreadingHTTPServer(("127.0.0.1", 0), Source)
        source.daemon_threads = True
        source_url = "http://127.0.0.1:%d" % source.server_address[1]
        threads = [
            threading.Thread(target=server.serve_forever, daemon=True)
            for server in (destination, source)
        ]
        for thread in threads:
            thread.start()
        try:
            same = HttpJsonAdapter({
                "base_url": source_url,
                "chat_path": "/start",
                "headers": {"X-API-Key": "dummy-target-key"},
                "response_map": {"answer": "answer"},
            }).chat("hello", "session")
            self.assertTrue(same["ok"])
            self.assertEqual(same["answer"], "same-origin")

            cross = HttpJsonAdapter({
                "base_url": source_url,
                "chat_path": "/cross",
                "headers": {"X-API-Key": "dummy-target-key"},
                "response_map": {"answer": "answer"},
            }).chat("hello", "session")
            self.assertFalse(cross["ok"])
            self.assertEqual(cross["status_code"], 302)

            try:
                model_api.request_model(
                    source_url + "/v1/chat/completions",
                    {"model": "test", "messages": []},
                    "dummy-model-key",
                    timeout=2,
                )
            except urllib.error.HTTPError as error:
                self.assertEqual(error.code, 302)
                error.close()
            else:
                self.fail("cross-origin redirect should raise HTTPError")
            self.assertEqual(leaked, [])
        finally:
            for http_server in (source, destination):
                http_server.shutdown()
                http_server.server_close()
            for thread in threads:
                thread.join(timeout=2)

    def test_sse_error_event_fails_execution_and_never_passes_judgement(self):
        streams = {
            "/error-first": (
                'event: error\ndata: {"message":"upstream exploded"}\n\n'
                'event: token\ndata: {"text":"completed answer"}\n\n'
            ).encode("utf-8"),
            "/error-last": (
                'event: token\ndata: {"text":"partial answer"}\n\n'
                'event: error\ndata: {"message":"stream failed"}\n\n'
                'event: token\ndata: {"text":"after error"}\n\n'
            ).encode("utf-8"),
        }

        class SseHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                body = streams.get(self.path)
                if body is None:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        http_server = ThreadingHTTPServer(("127.0.0.1", 0), SseHandler)
        http_server.daemon_threads = True
        source_url = "http://127.0.0.1:%d" % http_server.server_address[1]
        thread = threading.Thread(target=http_server.serve_forever, daemon=True)
        thread.start()
        try:
            for path, expected_error, expected_answer in (
                    ("/error-first", "upstream exploded", ""),
                    ("/error-last", "stream failed", "partial answer")):
                with self.subTest(path=path):
                    response = HttpJsonAdapter({
                        "base_url": source_url,
                        "chat_path": path,
                        "stream_mode": "sse",
                    }).chat("hello", "session")
                    self.assertFalse(response["ok"])
                    self.assertEqual(response["error"], expected_error)
                    self.assertEqual(response["answer"], expected_answer)
                    verdict = judges.evaluate_case(
                        {"id": "C1", "input": "hello", "assert": {}},
                        response,
                        {"judge": {"enabled": False}},
                        use_judge=False,
                    )
                    self.assertFalse(verdict["passed"])
                    self.assertIn("L1.transport", verdict["failed_checks"])
        finally:
            http_server.shutdown()
            http_server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
