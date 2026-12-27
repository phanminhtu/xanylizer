import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from codex_audit import audit, main, output_category


def event(event_type, payload):
    return json.dumps({"timestamp": "2026-12-27T00:00:00Z", "ordinal": 1,
                       "type": event_type, "payload": payload})


class CodexAuditTests(unittest.TestCase):
    def write_log(self, lines):
        directory = Path(self.tempdir.name)
        path = directory / "rollout-test.jsonl"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tempdir.cleanup()

    def test_usage_is_not_taken_from_cumulative_fields(self):
        path = self.write_log([
            event("token_usage_record", {"usage": {"input_tokens": 10, "cached_input_tokens": 4,
                                                   "output_tokens": 2, "total_tokens": 12},
                                               "turn_token_usage": {"total_tokens": 12}}),
            event("token_usage_record", {"usage": {"input_tokens": 20, "cached_input_tokens": 8,
                                                   "output_tokens": 3, "total_tokens": 23},
                                               "turn_token_usage": {"total_tokens": 35}}),
        ])
        result = audit([path])
        self.assertEqual(result["model_calls"], 2)
        self.assertEqual(result["tokens"]["input"], 30)
        self.assertEqual(result["tokens"]["uncached_input"], 18)
        self.assertEqual(result["tokens"]["total"], 35)

    def test_cumulative_fallback_uses_delta(self):
        path = self.write_log([
            event("token_usage_record", {"turn_token_usage": {"input_tokens": 10, "output_tokens": 2,
                                                                 "total_tokens": 12}}),
            event("token_usage_record", {"turn_token_usage": {"input_tokens": 25, "output_tokens": 5,
                                                                 "total_tokens": 30}}),
        ])
        result = audit([path])
        self.assertEqual(result["tokens"]["input"], 25)
        self.assertEqual(result["tokens"]["output"], 5)
        self.assertEqual(result["tokens"]["total"], 30)

    def test_tool_output_and_malformed_line_are_bounded(self):
        path = self.write_log([
            "not json",
            event("event_msg", {"type": "item_completed", "item": {
                "type": "CommandExecution", "command": ["python", "audit.py"], "status": "failed",
                "aggregated_output": "abc"}}),
            event("token_usage_record", {"usage": {"input_tokens": 1, "output_tokens": 1,
                                                   "total_tokens": 2}}),
        ])
        result = audit([path], detail=True)
        self.assertEqual(result["tool_calls"], 1)
        self.assertEqual(result["tool_output_bytes"], 3)
        self.assertEqual(result["command_status"]["failed"], 1)
        self.assertEqual(result["evidence"][0]["tool_events"][0]["output_bytes"], 3)

    def test_large_session_keeps_bounded_report(self):
        lines = [event("event_msg", {"type": "item_completed", "item": {
            "type": "CommandExecution", "command": ["rg", "--files"],
            "status": "completed", "aggregated_output": "x"}}) for _ in range(512)]
        lines.append(event("token_usage_record", {"usage": {"input_tokens": 4, "cached_input_tokens": 1,
                                                              "output_tokens": 1, "reasoning_output_tokens": 1,
                                                              "total_tokens": 5}}))
        result = audit([self.write_log(lines)])
        self.assertEqual(result["tool_calls"], 512)
        self.assertEqual(result["session_stats"][0]["model_calls"], 1)
        self.assertEqual(len(result["repeated_commands"]), 1)
        self.assertEqual(result["repeated_commands"][0]["possible_retries"], 511)

    def test_output_categories_and_bounded_largest_events(self):
        self.assertEqual(output_category("Get-Content file"), "file_read")
        self.assertEqual(output_category(["rg", "pattern"]), "search_or_inventory")
        self.assertEqual(output_category("git diff"), "git_output")
        self.assertEqual(output_category(None), "unknown")
        path = self.write_log([event("event_msg", {"type": "item_completed", "item": {
            "type": "CommandExecution", "command": "Get-Content private.txt",
            "aggregated_output": "x" * 65536}})])
        result = audit([path], detail=True)
        item = result["largest_events"][0]
        self.assertEqual(item["category"], "file_read")
        self.assertTrue(item["possible_truncation"])
        self.assertEqual(item["line"], 1)
        self.assertNotIn("private.txt", json.dumps(result))

    def test_missing_usage_is_unknown(self):
        path = self.write_log([event("token_usage_record", {"usage": {"output_tokens": "hidden"}})])
        result = audit([path])
        self.assertEqual(result["model_calls"], 0)
        self.assertIn("Token usage fields unavailable", result["unknown"])

    def test_json_cli_output(self):
        path = self.write_log([event("token_usage_record", {"usage": {"total_tokens": 7}})])
        result = audit([path])
        self.assertEqual(result["tokens"]["total"], 7)

    def test_causes_are_grouped_and_ranked_without_raw_command(self):
        path = self.write_log([
            event("event_msg", {"type": "item_completed", "item": {
                "type": "CommandExecution", "command": "Get-Content private-secret.txt",
                "status": "completed", "aggregated_output": "a" * 20}}),
            event("event_msg", {"type": "item_completed", "item": {
                "type": "CommandExecution", "command": ["rg", "pattern"],
                "status": "completed", "aggregated_output": "b" * 40}}),
            event("event_msg", {"type": "item_completed", "item": {
                "type": "CommandExecution", "command": "jq .data log.json",
                "status": "completed", "aggregated_output": "c" * 10}}),
            event("event_msg", {"type": "item_completed", "item": {
                "type": "CommandExecution", "command": "git diff",
                "status": "completed", "aggregated_output": "d" * 30}}),
            event("event_msg", {"type": "item_completed", "item": {
                "type": "CommandExecution", "command": "mystery-tool",
                "status": "completed", "aggregated_output": "e" * 5}}),
        ])
        result = audit([path], detail=True)
        self.assertEqual({item["cause"] for item in result["causes"]},
                         {"file_read", "search_or_inventory", "json_processing", "git_output", "unknown"})
        self.assertEqual(result["causes"][0]["cause"], "search_or_inventory")
        self.assertTrue(result["recommendations"])
        self.assertNotIn("private-secret.txt", json.dumps(result))
        self.assertEqual(result["sessions"], [path.name])

    def test_failed_repeated_command_has_retry_evidence(self):
        lines = [event("event_msg", {"type": "item_completed", "item": {
            "type": "CommandExecution", "command": ["rg", "pattern"],
            "status": status, "aggregated_output": "x"}})
                 for status in ("failed", "completed")]
        result = audit([self.write_log(lines)])
        retry = next(item for item in result["recommendations"] if item["cause"] == "command_failure_retry")
        self.assertIn("nguyên nhân", retry["recommendation"])
        self.assertEqual(len(result["repeated_commands"][0]["evidence"]), 2)

    def test_invalid_json_and_missing_payload_stay_unknown(self):
        path = self.write_log(["{", event("event_msg", {}), "not json"])
        result = audit([path], detail=True)
        self.assertEqual(result["tool_calls"], 0)
        self.assertEqual(result["causes"], [])
        self.assertIn("Token usage fields unavailable", result["unknown"])


if __name__ == "__main__":
    unittest.main()
