"""Read-only credential reuse and response mapping regressions."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import store
import server


class StoreTests(unittest.TestCase):
    def test_launch_port_is_temporary_and_preserves_custom_targets(self):
        default = "http://127.0.0.1:8000"
        custom = "http://127.0.0.1:8246"
        targets = [{"id": name, "base_url": default} for name in ("campus-clean", "campus-blackbox", "other")]
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(store, "CONFIG_PATH", str(Path(directory) / "config.json")), \
                patch.object(store, "TARGET_SECRETS_PATH", str(Path(directory) / "private.json")), \
                patch.dict(os.environ, {"PROBATOR_CAMPUS_PORT": "8246"}):
            Path(store.CONFIG_PATH).write_text(json.dumps({"targets": targets}), encoding="utf8")
            runtime = store.load_config()
            self.assertEqual([t["base_url"] for t in runtime["targets"]], [custom, custom, default])
            store.update_public_config(store.public_config(runtime))
            saved = json.loads(Path(store.CONFIG_PATH).read_text(encoding="utf8"))
            self.assertEqual([t["base_url"] for t in saved["targets"]], [default] * 3)
            runtime["targets"][0]["base_url"] = "http://localhost:9444"
            store.save_config(runtime)
            self.assertEqual(store.load_config()["targets"][0]["base_url"], "http://localhost:9444")
            for invalid in ("-1", "65536", "0", "localhost", ""):
                os.environ["PROBATOR_CAMPUS_PORT"] = invalid
                self.assertEqual(store.load_config()["targets"][1]["base_url"], default)

    def test_template_launch_judge_is_opt_in_and_config_stays_intact(self):
        config = {"targets": [{"id": "example"}], "judge": {"enabled": True}}
        with patch.object(store, "load_config", return_value=config), \
                patch.object(store, "load_cases", return_value=[{"id": "C1"}]), \
                patch.object(store, "list_case_files", return_value=[]), \
                patch.object(store, "apply_llm_config"), patch.object(store, "public_llm_config"), \
                patch.object(server.runner, "start_background_run", return_value=("test", None)), \
                patch.dict(os.environ, {"ANSWER_MODE": "template"}):
            self.assertFalse(server.get_meta()["judge_enabled"])
            self.assertFalse(server.post_run({})["use_judge"])
            self.assertTrue(server.post_run({"use_judge": True})["use_judge"])
            os.environ["ANSWER_MODE"] = "auto"
            self.assertTrue(server.get_meta()["judge_enabled"])
            self.assertTrue(server.post_run({})["use_judge"])

    def test_platform_token_is_bootstrapped_as_http_only_page_cookie(self):
        with patch.object(server, "PLATFORM_TOKEN", "local-only-token"):
            response = server.index()
        cookie = response.headers.get("set-cookie", "")
        self.assertIn("platform_token=local-only-token", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=strict", cookie)

    def test_atomic_json_writes_are_safe_for_concurrent_callers(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "shared.json"

            def write(index):
                store._write_json(str(path), {"writer": index, "payload": "x" * 2000})

            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(write, range(40)))
            value = json.loads(path.read_text(encoding="utf-8"))
            self.assertIn(value["writer"], range(40))
            self.assertFalse(list(Path(directory).glob("*.tmp")))

    def test_public_urls_remove_auth_and_query_material(self):
        original = "https://user:secret@example.com:8443/api?token=secret#fragment"
        target = {"id": "x", "base_url": original, "headers": {"Authorization": "secret"}}
        safe = store.public_target(target)
        self.assertEqual(safe["base_url"], "https://example.com:8443/api")
        self.assertNotIn("secret", json.dumps(safe))
        self.assertEqual(target["base_url"], original)
        with patch.object(store, "load_secrets", return_value={"api_key": ""}):
            public = store.public_config({"targets": [], "judge": {"api_url": original}})
            self.assertEqual(public["judge"]["api_url"], "https://example.com:8443/api")

    def test_public_api_responses_hide_credentials_without_mutating_runtime_config(self):
        config = {"targets": [{"id": "test", "headers": {"Authorization": "target-secret"}}],
                  "judge": {"api_key": "judge-secret", "enabled": True}}
        with patch.object(store, "load_config", return_value=config), \
                patch.object(store, "apply_llm_config"), \
                patch.object(store, "list_case_files", return_value=[]), \
                patch.object(store, "load_secrets", return_value={"api_key": "shared-secret"}):
            for response in (server.get_meta(), server.get_config()):
                rendered = json.dumps(response)
                self.assertNotIn("target-secret", rendered)
                self.assertNotIn("judge-secret", rendered)
                self.assertNotIn("shared-secret", rendered)
            safe = store.public_config(config)
            self.assertTrue(safe["judge"]["has_key"])
            self.assertTrue(safe["targets"][0]["has_headers"])
            self.assertEqual(config["judge"]["api_key"], "judge-secret")
            self.assertEqual(config["targets"][0]["headers"]["Authorization"], "target-secret")

    def test_public_config_round_trip_preserves_omitted_credentials_and_explicit_clear(self):
        config = {"targets": [{"id": "test", "headers": {"X-API-Key": "target-secret"}}],
                  "judge": {"api_key": "judge-secret"}}
        with patch.object(store, "load_config", return_value=config), \
                patch.object(store, "save_config", side_effect=lambda value: value) as save:
            safe = store.public_config(config)
            response = server.post_config(safe)
            self.assertEqual(save.call_args.args[0], config)
            self.assertNotIn("judge-secret", json.dumps(response))
            self.assertNotIn("target-secret", json.dumps(response))
            safe["targets"][0]["headers"] = {}
            safe["judge"]["api_key"] = ""
            server.post_config(safe)
            self.assertEqual(save.call_args.args[0]["targets"][0]["headers"], {})
            self.assertEqual(save.call_args.args[0]["judge"]["api_key"], "")

    def test_shared_model_config_is_read_only_and_local_clear_takes_precedence(self):
        with tempfile.TemporaryDirectory() as directory:
            shared = Path(directory) / "shared.json"
            local = Path(directory) / "local.json"
            original = json.dumps({"api_key": "test-secret", "model": "shared-model"})
            shared.write_text(original, encoding="utf-8")
            with patch.dict(os.environ, {"PROBATOR_MODEL_CONFIG": str(shared)}), \
                    patch.object(store, "SECRETS_PATH", str(local)):
                self.assertEqual(store.load_secrets()["api_key"], "test-secret")
                self.assertFalse(local.exists())
                safe = store.public_llm_config()
                self.assertTrue(safe["has_key"])
                self.assertNotIn("test-secret", json.dumps(safe))
                store.save_secrets({"api_key": ""})
                self.assertEqual(store.load_secrets()["api_key"], "")
                self.assertEqual(store.load_secrets()["model"], "shared-model")
                self.assertEqual(shared.read_text(encoding="utf-8"), original)

    def test_malformed_optional_model_config_preserves_defaults(self):
        with patch.dict(os.environ, {"PROBATOR_MODEL_CONFIG": "missing.json"}), \
                patch.object(store, "_read_json", return_value=["invalid"]):
            self.assertEqual(store.load_secrets(), store.DEFAULT_LLM)

    def test_response_mapping_keeps_nested_candidates_and_common_protocols(self):
        for raw, answer, trace in (
            ({"response": "answer", "intermediate_steps": [{"tool": "search"}], "sources": []},
             "response", "intermediate_steps"),
            ({"choices": [{"message": {"content": "answer", "tool_calls": [{"id": "call"}]}}]},
             "choices.0.message.content", "choices.0.message.tool_calls"),
        ):
            with self.subTest(answer=answer):
                mapping = store.guess_response_map(raw)
                self.assertEqual(mapping["answer"], answer)
                self.assertEqual(mapping["trace"], trace)
                self.assertIn(answer, mapping["paths"])
                for kind in ("answer", "trace", "citations"):
                    self.assertEqual(mapping["candidates"][kind], mapping["paths"])


if __name__ == "__main__":
    unittest.main()
