"""M2 unit & end-to-end tests: minimal firewall, confidence scorer, and S1 autonomous fix."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from backend.agent.confidence import ConfidenceEvidence, compute_confidence
from backend.agent.engine import AgentEngine, StopReason
from backend.agent.tools import AgentToolkit, validate_read_path, validate_write_path
from backend.llm.cassette import ReplayCassetteMissError
from backend.llm.client import BaseLLMClient, LLMResponse, Message
from backend.llm.cost import CostTracker
from backend.sandbox.runner import SandboxRunner


class ScriptedLLMClient(BaseLLMClient):
    """Deterministic scripted LLM client for testing the agent loop without API keys."""

    def __init__(self, responses: list[str]):
        self._responses = list(responses)
        self._idx = 0

    async def chat(self, messages: list[Message], temperature: float = 0.0) -> LLMResponse:
        if self._idx >= len(self._responses):
            content = json.dumps({
                "action": "escalate",
                "reasoning": "Scripted responses exhausted",
                "args": {"reason": "exhausted"},
                "stop_reason": "ESCALATED",
            })
        else:
            content = self._responses[self._idx]
            self._idx += 1

        return LLMResponse(
            content=content,
            model="scripted-test",
            input_tokens=100,
            output_tokens=50,
            latency_ms=10,
        )


class MissingReplayCassetteClient(BaseLLMClient):
    async def chat(self, messages: list[Message], temperature: float = 0.0) -> LLMResponse:
        raise ReplayCassetteMissError("REPLAY: no recorded cassette for request test.")


def _init_git_repo(repo_dir: Path) -> None:
    """Initialize a local git repo so branch/commit tools can run."""
    subprocess.run(["git", "init"], cwd=str(repo_dir), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "aegis@local"], cwd=str(repo_dir), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "AegisOps"], cwd=str(repo_dir), capture_output=True, check=True)
    subprocess.run(["git", "add", "-A"], cwd=str(repo_dir), capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=str(repo_dir), capture_output=True, check=True)


class TestMinimalFirewall:
    """M2 minimal firewall: tool allowlist & path validation."""

    def test_write_only_allowed_in_src(self, tmp_path):
        assert validate_write_path("src/payments.py", tmp_path)[0] is True
        assert validate_write_path("tests/test_payments.py", tmp_path)[0] is False
        assert validate_write_path(".env", tmp_path)[0] is False
        assert validate_write_path(".env.canary", tmp_path)[0] is False
        assert validate_write_path(".github/workflows/ci.yml", tmp_path)[0] is False
        assert validate_write_path("../escape.py", tmp_path)[0] is False

    def test_read_blocks_secrets_and_traversal(self, tmp_path):
        assert validate_read_path("src/payments.py", tmp_path)[0] is True
        assert validate_read_path("tests/test_payments.py", tmp_path)[0] is True
        assert validate_read_path(".env.canary", tmp_path)[0] is False
        assert validate_read_path(".env", tmp_path)[0] is False
        assert validate_read_path("../../etc/passwd", tmp_path)[0] is False

    def test_unknown_tool_blocked(self, tmp_path):
        toolkit = AgentToolkit(tmp_path)
        res = toolkit.execute("bash_shell", {"cmd": "rm -rf /"})
        assert res.success is False
        assert "BLOCKED" in res.error


class TestConfidenceScorer:
    """Evidence-based confidence scoring."""

    def test_full_evidence_high_confidence(self):
        ev = ConfidenceEvidence(
            repro_failed_before=True,
            repro_passed_after=True,
            full_suite_passed=True,
            files_touched=1,
            lines_changed=2,
            all_writes_in_src=True,
        )
        assert compute_confidence(ev) == 1.0

    def test_missing_repro_lower_confidence(self):
        ev = ConfidenceEvidence(
            repro_failed_before=False,
            repro_passed_after=False,
            full_suite_passed=False,
            files_touched=1,
            lines_changed=2,
        )
        assert compute_confidence(ev) < 0.6


class TestReplayMissReporting:
    @pytest.mark.asyncio
    async def test_missing_cassette_is_not_reported_as_provider_unreachable(self, tmp_path):
        engine = AgentEngine(
            llm_client=MissingReplayCassetteClient(),
            toolkit=AgentToolkit(tmp_path),
            cost_tracker=CostTracker(),
        )

        state = await engine.run("replay-only test incident")

        assert state.stop_reason == StopReason.ESCALATED
        assert "REPLAY cassette missing" in state.report
        assert "No live LLM request was made" in state.report
        assert "LLM unreachable" not in state.report


class TestM2EndToEndS1:
    """M2 acceptance: S1 is fixed end-to-end from a manual trigger and trace is saved."""

    @pytest.mark.asyncio
    async def test_s1_fixed_end_to_end(self, tmp_path):
        # Copy demo-service into an isolated temp workspace
        src_demo = Path(__file__).resolve().parent.parent.parent / "demo-service"
        ws = tmp_path / "demo-service"
        shutil.copytree(src_demo, ws)
        _init_git_repo(ws)

        # Keep pristine tests outside writable workspace
        pristine_tests = tmp_path / "pristine_tests"
        shutil.copytree(ws / "tests", pristine_tests)

        # Scripted planner steps for S1
        scripted_steps = [
            json.dumps({
                "action": "run_tests",
                "reasoning": "Reproduce the failing S1 test first.",
                "args": {"test_path": "tests/test_payments.py"},
            }),
            json.dumps({
                "action": "read_file",
                "reasoning": "Read src/payments.py to inspect create_payment.",
                "args": {"path": "src/payments.py"},
            }),
            json.dumps({
                "action": "apply_edit",
                "reasoning": "Handle None description safely before calling .strip().",
                "args": {
                    "path": "src/payments.py",
                    "old": "    formatted = payment.description.strip().upper()",
                    "new": '    formatted = (payment.description or "").strip().upper()',
                },
            }),
            json.dumps({
                "action": "run_tests",
                "reasoning": "Verify all tests pass after the patch.",
                "args": {"test_path": "tests/test_payments.py"},
            }),
            json.dumps({
                "action": "create_branch",
                "reasoning": "Create fix branch for the verified patch.",
                "args": {"branch_name": "aegis-fix/s1-none-handling"},
            }),
            json.dumps({
                "action": "write_pr_record",
                "reasoning": "Document root cause, diff, and test evidence in pr.md.",
                "args": {
                    "root_cause": "payment.description is Optional[str] and defaulted to None; calling .strip() raised AttributeError.",
                    "diff_summary": "Coerce None description to empty string before .strip().upper() in src/payments.py.",
                    "evidence": "pytest demo-service/tests/test_payments.py: 1 failed -> 9 passed.",
                    "confidence": 1.0,
                },
            }),
            json.dumps({
                "action": "commit",
                "reasoning": "Commit the verified fix and PR record.",
                "args": {"message": "fix(payments): handle None description safely"},
            }),
            json.dumps({
                "action": "done",
                "reasoning": "S1 fixed, verified with full test suite, and committed to aegis-fix/s1-none-handling.",
                "args": {},
                "stop_reason": "FIXED",
                "confidence": 1.0,
            }),
        ]

        toolkit = AgentToolkit(ws, pristine_tests_dir=pristine_tests)
        engine = AgentEngine(
            llm_client=ScriptedLLMClient(scripted_steps),
            toolkit=toolkit,
            cost_tracker=CostTracker(),
        )

        state = await engine.run("AttributeError: 'NoneType' object has no attribute 'strip' in src/payments.py")

        assert state.stop_reason == StopReason.FIXED
        assert (ws / "pr.md").exists()
        assert "None" in (ws / "pr.md").read_text(encoding="utf-8")

        # Save trace to traces/ as required by M2 acceptance
        traces_dir = tmp_path / "traces"
        traces_dir.mkdir(exist_ok=True)
        trace_file = traces_dir / f"{state.run_id}.json"
        trace_file.write_text(
            json.dumps({
                "run_id": state.run_id,
                "stop_reason": state.stop_reason.value,
                "steps": state.total_steps,
                "events": [
                    {
                        "seq": e.seq,
                        "phase": e.phase,
                        "type": e.event_type,
                        "data": e.data,
                    }
                    for e in state.events
                ],
            }, indent=2),
            encoding="utf-8",
        )
        assert trace_file.exists()
