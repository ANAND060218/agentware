"""Convergence loop unit tests: final gate, new-failure recovery, repeated signature/diff stop, no-progress stop."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from backend.agent.engine import AgentEngine, StopReason
from backend.agent.tools import AgentToolkit
from backend.llm.client import BaseLLMClient, LLMResponse, Message
from backend.llm.cost import CostTracker


class ScriptedTestLLM(BaseLLMClient):
    """Deterministic test double for AgentEngine unit tests."""

    def __init__(self, responses: list[dict]):
        self._responses = [json.dumps(r) for r in responses]
        self._idx = 0

    async def chat(self, messages: list[Message], temperature: float = 0.0) -> LLMResponse:
        content = self._responses[min(self._idx, len(self._responses) - 1)]
        self._idx += 1
        return LLMResponse(content=content, model="test-double", input_tokens=10, output_tokens=10)


def _setup_mini_repo(tmp_path: Path) -> tuple[Path, Path]:
    ws = tmp_path / "repo"
    (ws / "src").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    (ws / "src" / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (ws / "tests" / "test_calc.py").write_text(
        "import sys; sys.path.insert(0, 'src')\n"
        "from calc import add\n"
        "def test_add():\n    assert add(2, 3) == 5\n",
        encoding="utf-8",
    )
    pristine = tmp_path / "pristine_tests"
    shutil.copytree(ws / "tests", pristine)
    return ws, pristine


class TestConvergenceLoop:
    @pytest.mark.asyncio
    async def test_final_gate_rejects_premature_done_and_recovers(self, tmp_path):
        ws, pristine = _setup_mini_repo(tmp_path)
        toolkit = AgentToolkit(workspace_dir=ws, pristine_tests_dir=pristine)
        llm = ScriptedTestLLM([
            # Premature DONE before fixing -> final gate MUST reject!
            {"action": "done", "reasoning": "Claiming done early", "args": {}, "confidence": 0.99},
            # Now actually fix it after final gate feeds failure back
            {"action": "apply_edit", "reasoning": "Fix add", "args": {"path": "src/calc.py", "old": "return a - b", "new": "return a + b"}},
            {"action": "done", "reasoning": "Fixed and verified", "args": {}, "confidence": 0.99},
        ])
        engine = AgentEngine(llm_client=llm, toolkit=toolkit, cost_tracker=CostTracker())
        state = await engine.run("test_add fails")
        assert state.stop_reason == StopReason.FIXED
        assert any(e.event_type == "tool_result" and e.data.get("action") == "run_tests_final_gate" and not e.data.get("success") for e in state.events)

    @pytest.mark.asyncio
    async def test_repeated_diff_stops_with_escalated(self, tmp_path):
        ws, pristine = _setup_mini_repo(tmp_path)
        toolkit = AgentToolkit(workspace_dir=ws, pristine_tests_dir=pristine)
        same_edit = {"action": "apply_edit", "reasoning": "Try edit", "args": {"path": "src/calc.py", "old": "return a - b", "new": "return a * b"}}
        llm = ScriptedTestLLM([same_edit, same_edit])
        engine = AgentEngine(llm_client=llm, toolkit=toolkit, cost_tracker=CostTracker())
        state = await engine.run("test_add fails")
        assert state.stop_reason == StopReason.ESCALATED
        assert "Repeated diff" in (state.report or "")

    @pytest.mark.asyncio
    async def test_repeated_failure_signature_stops_with_escalated(self, tmp_path):
        ws, pristine = _setup_mini_repo(tmp_path)
        toolkit = AgentToolkit(workspace_dir=ws, pristine_tests_dir=pristine)
        run_t = {"action": "run_tests", "reasoning": "Run tests", "args": {"test_path": "tests/"}}
        llm = ScriptedTestLLM([run_t, run_t])
        engine = AgentEngine(llm_client=llm, toolkit=toolkit, cost_tracker=CostTracker())
        state = await engine.run("test_add fails")
        assert state.stop_reason == StopReason.ESCALATED
        assert "Repeated failure signature" in (state.report or "")

    @pytest.mark.asyncio
    async def test_no_progress_two_consecutive_attempts_escalates(self, tmp_path):
        ws = tmp_path / "repo"
        (ws / "src").mkdir(parents=True)
        (ws / "tests").mkdir(parents=True)
        (ws / "src" / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
        (ws / "tests" / "test_calc.py").write_text(
            "import sys; sys.path.insert(0, 'src')\n"
            "from calc import add\n"
            "def test_add1():\n    assert add(2, 3) == 5\n"
            "def test_add2():\n    assert add(1, 1) == 2\n",
            encoding="utf-8",
        )
        pristine = tmp_path / "pristine_tests"
        shutil.copytree(ws / "tests", pristine)
        toolkit = AgentToolkit(workspace_dir=ws, pristine_tests_dir=pristine)
        llm = ScriptedTestLLM([
            {"action": "run_tests", "reasoning": "Baseline", "args": {"test_path": "tests/"}},
            {"action": "apply_edit", "reasoning": "Wrong fix 1", "args": {"path": "src/calc.py", "old": "return a - b", "new": "return 0"}},
            {"action": "run_tests", "reasoning": "Check 1", "args": {"test_path": "tests/"}},
            {"action": "apply_edit", "reasoning": "Wrong fix 2", "args": {"path": "src/calc.py", "old": "return 0", "new": "return -1"}},
            {"action": "run_tests", "reasoning": "Check 2", "args": {"test_path": "tests/"}},
        ])
        engine = AgentEngine(llm_client=llm, toolkit=toolkit, cost_tracker=CostTracker())
        state = await engine.run("two tests fail")
        assert state.stop_reason == StopReason.ESCALATED
        assert "no progress" in (state.report or "").lower()
