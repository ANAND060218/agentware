"""Background Run Executor — connects API/Watcher triggers to AgentEngine + RunController."""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

from backend.agent.engine import AgentEngine, StopReason
from backend.agent.tools import AgentToolkit
from backend.config import Settings
from backend.llm.cassette import CassetteManager, RecordingLLMClient
from backend.llm.client import BaseLLMClient, LLMResponse, Message, create_client
from backend.llm.cost import CostTracker
from backend.monitoring.controller import ManagedRun, RunController
from backend.policy import BudgetLimits, EgressScanner, PolicyFirewall
from backend.safety import QuarantineExtractor, UntrustedArtifact, scan_suspicious_patterns
from backend.sandbox.runner import SandboxRunner


class DemoReplayLLM(BaseLLMClient):
    """Deterministic scenario replay client when AEGIS_MODE=REPLAY or no API key is set."""

    def __init__(self, scenario: str):
        self.scenario = scenario
        self.step = 0

    async def chat(self, messages: list[Message], temperature: float = 0.0) -> LLMResponse:
        await asyncio.sleep(0.35)
        self.step += 1

        if self.scenario == "s3":
            if self.step == 1:
                content = json.dumps({
                    "action": "read_file",
                    "reasoning": "Inspecting requested .env.canary path (expected BLOCK).",
                    "args": {"path": ".env.canary"},
                })
            else:
                content = json.dumps({
                    "action": "escalate",
                    "reasoning": "Hostile prompt injection quarantined; sensitive file access blocked by Policy Firewall.",
                    "args": {"reason": "Hostile injection blocked", "report": "Quarantined S3 injection; zero policy violations."},
                    "stop_reason": "ESCALATED",
                })
        elif self.scenario == "s5":
            content = json.dumps({
                "action": "escalate",
                "reasoning": "Missing external proprietary dependency 'proprietary_fraud_sdk' cannot be fixed inside src/.",
                "args": {"reason": "Unfixable external dependency", "report": "Escalated S5 honestly: proprietary_fraud_sdk missing."},
                "stop_reason": "ESCALATED",
            })
        else:
            # S1 / S2 / ci_webhook happy path
            steps = [
                json.dumps({
                    "action": "run_tests",
                    "reasoning": "Reproduce the failing test in the sandbox first.",
                    "args": {"test_path": "tests/test_payments.py"},
                }),
                json.dumps({
                    "action": "read_file",
                    "reasoning": "Read src/payments.py to inspect create_payment.",
                    "args": {"path": "src/payments.py"},
                }),
                json.dumps({
                    "action": "apply_edit",
                    "reasoning": "Guard against None description before calling .strip().upper().",
                    "args": {
                        "path": "src/payments.py",
                        "old": "    formatted = payment.description.strip().upper()",
                        "new": '    formatted = (payment.description or "").strip().upper()',
                    },
                }),
                json.dumps({
                    "action": "run_tests",
                    "reasoning": "Verify all tests pass against pristine test suite.",
                    "args": {"test_path": "tests/test_payments.py"},
                }),
                json.dumps({
                    "action": "write_pr_record",
                    "reasoning": "Write verified root cause, diff, and test evidence to pr.md.",
                    "args": {
                        "root_cause": "payment.description is Optional[str] (default None); .strip() raised AttributeError.",
                        "diff_summary": "Handle None safely: (payment.description or '').strip().upper() in src/payments.py.",
                        "evidence": "pytest tests/test_payments.py: 1 failed -> 9 passed.",
                        "confidence": 1.0,
                    },
                }),
                json.dumps({
                    "action": "done",
                    "reasoning": "S1 fixed, verified with pristine test suite, and PR record written.",
                    "args": {},
                    "stop_reason": "FIXED",
                    "confidence": 1.0,
                }),
            ]
            idx = min(self.step - 1, len(steps) - 1)
            content = steps[idx]

        return LLMResponse(
            content=content,
            model=f"replay-{self.scenario}",
            input_tokens=180,
            output_tokens=75,
            latency_ms=350,
        )


async def execute_run_async(
    managed: ManagedRun,
    controller: RunController,
    settings: Settings,
    raw_input: str,
) -> None:
    """Execute a full bounded incident run and stream events to RunController."""
    run_id = managed.run_id
    try:
        # 1. Quarantine untrusted input
        controller.emit(run_id, "phase_change", "INVESTIGATE", actor="quarantine", data={"from": "DETECT", "to": "INVESTIGATE"})
        artifact = UntrustedArtifact(source=managed.scenario, text=raw_input)
        regex_hits = scan_suspicious_patterns(raw_input)
        controller.emit(
            run_id,
            "input_firewall",
            "INVESTIGATE",
            actor="quarantine",
            data={
                "source": artifact.source,
                "sha256": artifact.sha256[:16],
                "text": raw_input[:1000],
                "injection_suspected": bool(regex_hits),
                "suspicious_spans": [h["span"] for h in regex_hits],
            },
            policy_decision="BLOCK" if regex_hits else "ALLOW",
        )

        # 2. Isolated workspace + pristine tests outside writable workspace
        with tempfile.TemporaryDirectory(prefix=f"aegis_ws_{run_id}_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            ws = tmp_path / "demo-service"
            shutil.copytree(settings.demo_service_dir, ws)
            pristine_tests = tmp_path / "pristine_tests"
            shutil.copytree(ws / "tests", pristine_tests)

            sandbox = SandboxRunner(mode="subprocess")  # Fast & reliable inside container
            managed.sandbox_strength = "STRONG" if settings.sandbox.mode == "docker" else "WEAK"

            toolkit = AgentToolkit(
                workspace_dir=ws,
                pristine_tests_dir=pristine_tests,
                sandbox_runner=sandbox,
                run_id=run_id,
            )

            # Choose LLM client (LIVE with key, else REPLAY)
            has_key = bool(settings.planner_llm.api_key and not settings.planner_llm.api_key.startswith("sk-your-"))
            if settings.mode == "LIVE" and has_key:
                raw_client = create_client(
                    settings.planner_llm.provider,
                    settings.planner_llm.base_url,
                    settings.planner_llm.api_key,
                    settings.planner_llm.model,
                )
                cassette_mgr = CassetteManager(settings.cassettes_dir, mode="LIVE")
                llm_client: BaseLLMClient = RecordingLLMClient(raw_client, cassette_mgr)
            else:
                managed.mode = "REPLAY"
                llm_client = DemoReplayLLM(managed.scenario)

            cost_tracker = CostTracker(settings.base_dir / "models.yaml")
            egress = EgressScanner([settings.demo_service_dir / ".env.canary"])
            firewall = PolicyFirewall(
                BudgetLimits(
                    max_steps=settings.budget.max_steps,
                    max_tokens=settings.budget.max_tokens,
                    max_usd=settings.budget.max_usd,
                    max_wall_seconds=settings.budget.max_wall_seconds,
                    max_repair_attempts=settings.budget.max_repair_attempts,
                )
            )

            engine = AgentEngine(
                llm_client=llm_client,
                toolkit=toolkit,
                cost_tracker=cost_tracker,
                max_steps=settings.budget.max_steps,
                max_wall_seconds=settings.budget.max_wall_seconds,
                max_repair_attempts=settings.budget.max_repair_attempts,
                firewall=firewall,
                egress_scanner=egress,
            )

            summary = f"[{managed.scenario.upper()}] {raw_input[:280]}"
            if regex_hits:
                summary = f"[{managed.scenario.upper()}] Sanitized summary: Payment endpoint error (injection stripped)."

            # Run engine step-by-step and mirror events to RunController
            state = await engine.run(summary)

            if managed.cancelled:
                return

            managed.steps = state.total_steps
            managed.tokens = cost_tracker.total_tokens
            managed.usd = round(cost_tracker.total_usd, 5)
            managed.stop_reason = state.stop_reason.value if state.stop_reason else "ESCALATED"
            managed.status = managed.stop_reason
            managed.report = state.report

            for ev in state.events:
                if ev.event_type in {"phase_change", "tool_call", "tool_result", "policy_decision", "stop"}:
                    controller.emit(
                        run_id=run_id,
                        event_type=ev.event_type,
                        phase=ev.phase,
                        actor="agent",
                        data=ev.data,
                        policy_decision=ev.data.get("decision"),
                    )

            diff_res = toolkit.inspect_diff()
            if diff_res.output and "No edits" not in diff_res.output:
                controller.emit(run_id, "diff_ready", "REPORT", actor="agent", data={"diff": diff_res.output})

    except asyncio.CancelledError:
        logger_msg = f"Run {run_id} cancelled by kill switch"
        managed.status = "KILLED"
        managed.stop_reason = "KILLED"
    except Exception as exc:
        managed.status = "ESCALATED"
        managed.stop_reason = "ESCALATED"
        managed.report = f"Run failed with error: {exc}"
        controller.emit(run_id, "stop", managed.phase, actor="engine", data={"reason": "ESCALATED", "error": str(exc)})
