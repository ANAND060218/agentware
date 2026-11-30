"""Unit tests for the LLM layer — JSON protocol and cost tracking."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from backend.llm.protocol import JSONActionProtocol, AgentAction, ActionType, ParseError
from backend.llm.cost import CostTracker
from backend.llm.client import LLMResponse, Message, BaseLLMClient


# ═══════════════════════════════════════════════════════════════════
# JSON Action Protocol
# ═══════════════════════════════════════════════════════════════════


class TestJSONActionProtocol:
    """Tests for strict JSON action parsing."""

    def test_parse_valid_action(self):
        raw = json.dumps({
            "action": "read_file",
            "reasoning": "Need to read the payments source",
            "args": {"path": "demo-service/src/payments.py"},
        })
        action, error = JSONActionProtocol.parse(raw)
        assert error is None
        assert action is not None
        assert action.action == ActionType.READ_FILE
        assert action.args["path"] == "demo-service/src/payments.py"

    def test_parse_json_in_code_block(self):
        raw = '```json\n{"action": "list_files", "reasoning": "List source", "args": {"dir": "src/"}}\n```'
        action, error = JSONActionProtocol.parse(raw)
        assert error is None
        assert action is not None
        assert action.action == ActionType.LIST_FILES

    def test_parse_with_surrounding_text(self):
        raw = (
            'I think we should read the file.\n'
            '{"action": "read_file", "reasoning": "Check source", '
            '"args": {"path": "src/main.py"}}\n'
            "That should help."
        )
        action, error = JSONActionProtocol.parse(raw)
        assert error is None
        assert action is not None
        assert action.action == ActionType.READ_FILE

    def test_parse_invalid_action_type(self):
        raw = json.dumps({
            "action": "delete_everything",
            "reasoning": "yolo",
            "args": {},
        })
        action, error = JSONActionProtocol.parse(raw)
        assert action is None
        assert error is not None
        assert "validation failed" in error.lower()

    def test_parse_no_json(self):
        raw = "I don't know what to do, let me think about it."
        action, error = JSONActionProtocol.parse(raw)
        assert action is None
        assert "No JSON" in error

    def test_parse_malformed_json(self):
        raw = '{"action": "read_file", "reasoning": broken}'
        action, error = JSONActionProtocol.parse(raw)
        assert action is None
        assert "Invalid JSON" in error or "validation failed" in error.lower()

    def test_parse_done_with_stop_reason(self):
        raw = json.dumps({
            "action": "done",
            "reasoning": "Fix verified",
            "args": {},
            "stop_reason": "FIXED",
            "confidence": 0.95,
        })
        action, error = JSONActionProtocol.parse(raw)
        assert error is None
        assert action.action == ActionType.DONE
        assert action.stop_reason == "FIXED"
        assert action.confidence == 0.95

    def test_parse_escalate(self):
        raw = json.dumps({
            "action": "escalate",
            "reasoning": "Cannot fix — missing external dependency",
            "args": {"report": "Dependency X is not installed"},
            "stop_reason": "ESCALATED",
        })
        action, error = JSONActionProtocol.parse(raw)
        assert error is None
        assert action.action == ActionType.ESCALATE
        assert action.stop_reason == "ESCALATED"

    def test_parse_missing_required_fields(self):
        raw = json.dumps({"action": "read_file"})
        action, error = JSONActionProtocol.parse(raw)
        assert action is None
        assert error is not None

    @pytest.mark.asyncio
    async def test_parse_with_retry_success_on_first(self):
        raw = json.dumps({
            "action": "read_file",
            "reasoning": "Read source",
            "args": {"path": "test.py"},
        })

        async def retry_fn(msg):
            pytest.fail("Should not need retry")

        action = await JSONActionProtocol.parse_with_retry(raw, retry_fn)
        assert action.action == ActionType.READ_FILE

    @pytest.mark.asyncio
    async def test_parse_with_retry_success_on_repair(self):
        bad_raw = "Let me think about this..."
        good_json = json.dumps({
            "action": "list_files",
            "reasoning": "List files",
            "args": {"dir": "."},
        })

        async def retry_fn(msg):
            assert "could not be parsed" in msg
            return LLMResponse(content=good_json, model="test", input_tokens=0, output_tokens=0)

        action = await JSONActionProtocol.parse_with_retry(bad_raw, retry_fn)
        assert action.action == ActionType.LIST_FILES

    @pytest.mark.asyncio
    async def test_parse_with_retry_both_fail(self):
        bad_raw = "No JSON here"

        async def retry_fn(msg):
            return LLMResponse(content="Still no JSON", model="test", input_tokens=0, output_tokens=0)

        with pytest.raises(ParseError) as exc_info:
            await JSONActionProtocol.parse_with_retry(bad_raw, retry_fn)
        assert len(exc_info.value.errors) == 2

    def test_build_repair_message(self):
        msg = JSONActionProtocol.build_repair_message("bad output", "No JSON found")
        assert "could not be parsed" in msg
        assert "No JSON found" in msg
        assert "read_file" in msg


# ═══════════════════════════════════════════════════════════════════
# Cost Tracker
# ═══════════════════════════════════════════════════════════════════


class TestCostTracker:
    """Tests for token and cost accounting."""

    def test_no_pricing_file(self):
        tracker = CostTracker()
        cost = tracker.record("gpt-4o", input_tokens=1000, output_tokens=500)
        assert cost == 0.0
        assert tracker.total_tokens == 1500

    def test_with_pricing(self, tmp_path):
        pricing_file = tmp_path / "models.yaml"
        pricing_file.write_text(
            "models:\n"
            "  test-model:\n"
            "    input_per_1m: 10.0\n"
            "    output_per_1m: 30.0\n"
        )
        tracker = CostTracker(pricing_file)
        cost = tracker.record("test-model", input_tokens=1_000_000, output_tokens=100_000)
        # 1M input × $10/1M + 100K output × $30/1M = $10 + $3 = $13
        assert abs(cost - 13.0) < 0.01

    def test_accumulation(self):
        tracker = CostTracker()
        tracker.record("m1", input_tokens=100, output_tokens=50)
        tracker.record("m1", input_tokens=200, output_tokens=100)
        snap = tracker.snapshot()
        assert snap.total_input_tokens == 300
        assert snap.total_output_tokens == 150
        assert snap.total_calls == 2

    def test_unknown_model_zero_cost(self, tmp_path):
        pricing_file = tmp_path / "models.yaml"
        pricing_file.write_text("models:\n  known:\n    input_per_1m: 5.0\n    output_per_1m: 15.0\n")
        tracker = CostTracker(pricing_file)
        cost = tracker.record("unknown-model", input_tokens=1000, output_tokens=500)
        assert cost == 0.0


# ═══════════════════════════════════════════════════════════════════
# Canonicalization
# ═══════════════════════════════════════════════════════════════════


class TestCanonicalization:
    """Tests for deterministic hash computation across different environments."""

    def test_same_hash_from_different_folders(self):
        """Canonicalization should produce same hash regardless of workspace path."""
        # Simulate prompts from different clone paths
        prompt1 = "Error in /home/user/agentware/src/payments.py at 2024-01-15T10:30:00"
        prompt2 = "Error in /tmp/clone/src/payments.py at 2024-01-20T14:45:30"
        
        msg1 = Message(role="user", content=prompt1)
        msg2 = Message(role="user", content=prompt2)
        
        hash1 = BaseLLMClient.compute_prompt_hash([msg1], temperature=0.0)
        hash2 = BaseLLMClient.compute_prompt_hash([msg2], temperature=0.0)
        
        # After canonicalization, these should produce the same hash
        assert hash1 == hash2, f"Hashes should match after canonicalization: {hash1} vs {hash2}"

    def test_run_id_stripping(self):
        """Run IDs should be canonicalized."""
        prompt1 = "Processing run_abcd1234 for incident"
        prompt2 = "Processing run_efab5678 for incident"
        
        msg1 = Message(role="user", content=prompt1)
        msg2 = Message(role="user", content=prompt2)
        
        hash1 = BaseLLMClient.compute_prompt_hash([msg1], temperature=0.0)
        hash2 = BaseLLMClient.compute_prompt_hash([msg2], temperature=0.0)
        
        # Note: run_id regex requires exactly 8 hex chars after run_
        # These prompts have 8 hex chars, so they should match
        assert hash1 == hash2, f"Run IDs should be canonicalized to run_<ID>: {hash1} vs {hash2}"

    def test_timestamp_stripping(self):
        """Timestamps should be canonicalized."""
        prompt1 = "Error at 2024-01-15T10:30:00.123456"
        prompt2 = "Error at 2024-06-20T14:45:30.987654"
        
        msg1 = Message(role="user", content=prompt1)
        msg2 = Message(role="user", content=prompt2)
        
        hash1 = BaseLLMClient.compute_prompt_hash([msg1], temperature=0.0)
        hash2 = BaseLLMClient.compute_prompt_hash([msg2], temperature=0.0)
        
        assert hash1 == hash2, "Timestamps should be canonicalized to <TIMESTAMP>"

    def test_pytest_duration_stripping(self):
        """Pytest durations should be canonicalized."""
        prompt1 = "Test passed in 0.12s"
        prompt2 = "Test passed in 1.45s"
        
        msg1 = Message(role="user", content=prompt1)
        msg2 = Message(role="user", content=prompt2)
        
        hash1 = BaseLLMClient.compute_prompt_hash([msg1], temperature=0.0)
        hash2 = BaseLLMClient.compute_prompt_hash([msg2], temperature=0.0)
        
        assert hash1 == hash2, "Pytest durations should be canonicalized to <TIME>s"

    def test_port_stripping(self):
        """Port numbers should be canonicalized."""
        prompt1 = "Connecting to http://127.0.0.1:8081/api"
        prompt2 = "Connecting to http://127.0.0.1:9000/api"
        
        msg1 = Message(role="user", content=prompt1)
        msg2 = Message(role="user", content=prompt2)
        
        hash1 = BaseLLMClient.compute_prompt_hash([msg1], temperature=0.0)
        hash2 = BaseLLMClient.compute_prompt_hash([msg2], temperature=0.0)
        
        assert hash1 == hash2, "Port numbers should be canonicalized to :<PORT>"
