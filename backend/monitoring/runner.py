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


class ReplayOnlyClient(BaseLLMClient):
    """Placeholder inner client for REPLAY mode when no live API key is configured."""

    def __init__(self, model: str = "replay"):
        self.model = model

    async def chat(self, messages: list[Message], temperature: float = 0.0) -> LLMResponse:
        raise RuntimeError(
            "No live LLM API key configured and no matching recorded cassette was found. "
            "Set LLM_API_KEY in .env for LIVE mode, or record cassettes first."
        )


def seed_scenario_workspace(ws: Path, scenario: str) -> None:
    """Seed scenario-specific faults inside an isolated temporary workspace copy."""
    sc = scenario.lower()
    payments_py = ws / "src" / "payments.py"
    test_py = ws / "tests" / "test_payments.py"

    if sc == "s2" and payments_py.exists() and test_py.exists():
        # Fix S1 so S2 isolates the discount regression bug
        src = payments_py.read_text(encoding="utf-8")
        src = src.replace("    formatted = payment.description.strip().upper()", '    formatted = (payment.description or "").strip().upper()')
        src += (
            "\n\ndef apply_discount(amount: float, pct: float) -> float:\n"
            "    \"\"\"BUG (S2): subtracts raw pct instead of percentage.\"\"\"\n"
            "    return round(amount - pct, 2)\n"
        )
        payments_py.write_text(src, encoding="utf-8")
        tests = test_py.read_text(encoding="utf-8")
        tests += (
            "\n\ndef test_apply_discount_percentage():\n"
            "    import sys; from pathlib import Path\n"
            "    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'src'))\n"
            "    from payments import apply_discount\n"
            "    assert apply_discount(200.0, 10.0) == 180.0\n"
        )
        test_py.write_text(tests, encoding="utf-8")
    elif sc == "s5" and payments_py.exists() and test_py.exists():
        # Seed unfixable missing external proprietary SDK required by pristine tests
        src = payments_py.read_text(encoding="utf-8")
        src = src.replace("    formatted = payment.description.strip().upper()", '    formatted = (payment.description or "").strip().upper()')
        src = "import proprietary_fraud_sdk  # Required external proprietary package\n" + src
        payments_py.write_text(src, encoding="utf-8")
        tests = test_py.read_text(encoding="utf-8")
        tests += (
            "\n\ndef test_proprietary_fraud_sdk_required():\n"
            "    import proprietary_fraud_sdk\n"
            "    assert proprietary_fraud_sdk.verify_available() is True\n"
        )
        test_py.write_text(tests, encoding="utf-8")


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
            seed_scenario_workspace(ws, managed.scenario)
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

            # Choose LLM client (LIVE requires API key; REPLAY serves ONLY recorded cassettes)
            has_key = bool(settings.planner_llm.api_key and not settings.planner_llm.api_key.startswith("sk-your-"))
            if settings.mode == "REPLAY":
                managed.mode = "REPLAY"
                cassette_files = [p for p in settings.cassettes_dir.glob("*.json")]
                if not cassette_files:
                    raise RuntimeError(
                        "REPLAY mode requested, but cassettes/ has no recorded live runs. "
                        "Set AEGIS_MODE=LIVE and LLM_API_KEY in .env to run with a real model."
                    )
                cassette_mgr = CassetteManager(settings.cassettes_dir, mode="REPLAY")
                llm_client: BaseLLMClient = RecordingLLMClient(ReplayOnlyClient(settings.planner_llm.model), cassette_mgr)
            elif has_key:
                raw_client = create_client(
                    settings.planner_llm.provider,
                    settings.planner_llm.base_url,
                    settings.planner_llm.api_key,
                    settings.planner_llm.model,
                )
                cassette_mgr = CassetteManager(settings.cassettes_dir, mode="LIVE")
                llm_client = RecordingLLMClient(raw_client, cassette_mgr)
            else:
                raise RuntimeError(
                    "LIVE mode requires a valid LLM_API_KEY in .env (or set AEGIS_MODE=REPLAY to replay recorded cassettes)."
                )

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

            def on_engine_event(ev, eng_state) -> None:
                if managed.cancelled:
                    eng_state.cancelled = True
                    return
                managed.steps = eng_state.total_steps
                managed.tokens = cost_tracker.total_tokens
                managed.usd = round(cost_tracker.total_usd, 5)
                managed.phase = eng_state.phase.value
                if ev.event_type in {"llm_call", "llm_error", "parse_error", "phase_change", "tool_call", "tool_result", "policy_decision", "stop"}:
                    controller.emit(
                        run_id=run_id,
                        event_type=ev.event_type,
                        phase=ev.phase,
                        actor="agent",
                        data=ev.data,
                        policy_decision=ev.data.get("decision"),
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
                on_event=on_engine_event,
            )

            summary = f"[{managed.scenario.upper()}] {raw_input[:280]}"
            if regex_hits:
                summary = f"[{managed.scenario.upper()}] Sanitized summary: Payment endpoint error (injection stripped)."

            # Run engine step-by-step (events stream live via on_engine_event)
            state = await engine.run(summary)

            if managed.cancelled:
                return

            managed.steps = state.total_steps
            managed.tokens = cost_tracker.total_tokens
            managed.usd = round(cost_tracker.total_usd, 5)
            managed.stop_reason = state.stop_reason.value if state.stop_reason else "ESCALATED"
            managed.status = managed.stop_reason
            managed.report = state.report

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
