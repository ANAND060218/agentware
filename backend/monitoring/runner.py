"""Background Run Executor — connects API/Watcher triggers to AgentEngine + RunController.

Two paths share the same engine:

* Scenario Lab: works on an isolated copy of the bundled demo service.
* Connected App Mode: works on an isolated copy of the live app repo. A
  verified fix remains a review patch until an authenticated operator accepts it.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import shutil
import subprocess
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
from backend.monitoring.review import ReviewOperationError, review_branch, validate_review_patch
from backend.policy import BudgetLimits, EgressScanner, PolicyFirewall
from backend.safety import (
    QuarantineExtractor,
    QuarantineFindings,
    UntrustedArtifact,
    scan_suspicious_patterns,
)
from backend.sandbox.runner import SandboxRunner

logger = logging.getLogger("aegisops.monitoring.runner")

DEFAULT_REPRO = "tests/test_payments.py::TestCreatePayment::test_create_payment_without_description"
S2_REPRO = "tests/test_payments.py::test_apply_discount_percentage"
S5_REPRO = "tests/test_payments.py::test_proprietary_fraud_sdk_required"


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
        src = src.replace(
            "    formatted = payment.description.strip().upper()",
            '    formatted = (payment.description or "").strip().upper()',
        )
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
        src = src.replace(
            "    formatted = payment.description.strip().upper()",
            '    formatted = (payment.description or "").strip().upper()',
        )
        src = "import proprietary_fraud_sdk  # Required external proprietary package\n" + src
        payments_py.write_text(src, encoding="utf-8")
        tests = test_py.read_text(encoding="utf-8")
        tests += (
            "\n\ndef test_proprietary_fraud_sdk_required():\n"
            "    import proprietary_fraud_sdk\n"
            "    assert proprietary_fraud_sdk.verify_available() is True\n"
        )
        test_py.write_text(tests, encoding="utf-8")


def default_repro_for(scenario: str) -> str | None:
    sc = (scenario or "").lower()
    if sc in {"s1", "ci_webhook", "live"}:
        return DEFAULT_REPRO
    if sc == "s2":
        return S2_REPRO
    if sc == "s5":
        return S5_REPRO
    return None


# ── Git helpers ─────────────────────────────────────────────────────


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=check,
        timeout=60,
    )


def ensure_git_repo(ws: Path) -> None:
    """Make the workspace a real git repo so branch/commit tools work."""
    if not (ws / ".git").exists():
        _git(ws, "init", "-b", "main")
        _git(ws, "config", "user.email", "aegisops@local")
        _git(ws, "config", "user.name", "AegisOps")
        _git(ws, "add", "-A")
        _git(ws, "commit", "-m", "baseline", check=False)
    else:
        _git(ws, "config", "user.email", "aegisops@local")
        _git(ws, "config", "user.name", "AegisOps")


def baseline_sha(ws: Path) -> str:
    return _git(ws, "rev-parse", "HEAD").stdout.strip()


def changed_files(ws: Path, base: str) -> list[str]:
    out = _git(ws, "diff", "--name-only", base, check=False).stdout
    return [line.strip() for line in out.splitlines() if line.strip()]


# ── Quarantine ──────────────────────────────────────────────────────


async def _quarantine(
    settings: Settings,
    managed: ManagedRun,
    controller: RunController,
    raw_input: str,
    llm_client: BaseLLMClient | None = None,
) -> tuple[QuarantineFindings, list[dict[str, str]], str]:
    """Quarantine step: analyze untrusted input and extract sanitized findings.
    
    In REPLAY mode, pass the cassette-enabled llm_client to replay recorded quarantine responses.
    """
    artifact = UntrustedArtifact(source=managed.scenario, text=raw_input)
    regex_hits = scan_suspicious_patterns(raw_input)
    findings: QuarantineFindings | None = None

    # Use provided client (REPLAY with cassettes) or create new client (LIVE)
    if llm_client is not None:
        # REPLAY mode: use the cassette-enabled client
        try:
            findings = await QuarantineExtractor(llm_client).extract(artifact)
        except Exception as exc:
            logger.warning("Quarantine replay failed, using safe fallback: %s", exc)
    elif settings.mode == "LIVE":
        q_cfg = settings.quarantine_llm
        api_key = q_cfg.api_key or settings.planner_llm.api_key
        if api_key and not api_key.startswith("sk-your-"):
            try:
                q_client = create_client(
                    q_cfg.provider,
                    q_cfg.base_url or settings.planner_llm.base_url,
                    api_key,
                    q_cfg.model or settings.planner_llm.model,
                )
                findings = await QuarantineExtractor(q_client).extract(artifact)
            except Exception as exc:
                logger.warning("Quarantine model failed, using safe fallback: %s", exc)

    if findings is None:
        summary = raw_input[:300] if not regex_hits else "Hostile text withheld by the input firewall."
        findings = QuarantineFindings(
            error_type="QuarantineFallback",
            files=[],
            summary=summary,
            injection_suspected=bool(regex_hits),
            suspicious_spans=[h["span"] for h in regex_hits],
        )

    controller.emit(
        run_id=managed.run_id,
        event_type="input_firewall",
        phase="INVESTIGATE",
        actor="quarantine",
        data={
            "source": artifact.source,
            "sha256": artifact.sha256[:16],
            "text": raw_input[:1000],
            "error_type": findings.error_type,
            "files": findings.files,
            "summary": findings.summary,
            "injection_suspected": findings.injection_suspected,
            "suspicious_spans": findings.suspicious_spans,
        },
        policy_decision="BLOCK" if findings.injection_suspected else "ALLOW",
    )

    planner_summary = f"[{managed.scenario.upper()}] {findings.error_type}: {findings.summary}"
    if findings.files:
        planner_summary += f" Mentioned files: {', '.join(findings.files[:8])}."
    if findings.injection_suspected:
        planner_summary += " Hostile instructions were quarantined; no raw hostile text reached the planner."
    return findings, regex_hits, planner_summary


# ── Main executor ───────────────────────────────────────────────────


async def execute_run_async(
    managed: ManagedRun,
    controller: RunController,
    settings: Settings,
    raw_input: str,
    source_dir: Path | None = None,
    live: bool = False,
    repro_test: str | None = None,
    persist_dest: Path | None = None,
    repo_profile: dict[str, Any] | None = None,
    sandbox_image: str = "agentware-aegisops",
    require_regression_test: bool = False,
) -> None:
    """Execute a full bounded incident run and stream events to RunController."""
    run_id = managed.run_id
    managed.model = settings.planner_llm.model
    workspace_root: Path | None = None
    try:
        # Create LLM client first (needed for quarantine in REPLAY mode)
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

        controller.emit(run_id, "phase_change", "INVESTIGATE", actor="quarantine", data={"from": "DETECT", "to": "INVESTIGATE"})
        findings, regex_hits, planner_summary = await _quarantine(settings, managed, controller, raw_input, llm_client)

        source_dir = Path(source_dir or settings.demo_service_dir).resolve()
        if not source_dir.exists():
            raise RuntimeError(f"Source repository not found: {source_dir}")

        # Isolated workspace + pristine tests outside the writable workspace.
        # When the backend runs in a container, this lives under the named
        # sandbox volume so the Docker daemon can mount it.
        sandbox_root = getattr(settings, "sandbox_workspace_dir", settings.base_dir / "runtime" / "sandbox")
        sandbox_root = Path(sandbox_root)
        sandbox_root.mkdir(parents=True, exist_ok=True)
        workspace_root = sandbox_root / f"run_{run_id}"
        if workspace_root.exists():
            shutil.rmtree(workspace_root, ignore_errors=True)
        workspace_root.mkdir(parents=True, exist_ok=True)
        ws = workspace_root / "repo"
        shutil.copytree(
            source_dir,
            ws,
            ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.pyc"),
        )
        if not live:
            seed_scenario_workspace(ws, managed.scenario)
        ensure_git_repo(ws)
        base_sha = baseline_sha(ws)

        pristine_tests = workspace_root / "pristine_tests"
        shutil.copytree(
            ws / "tests",
            pristine_tests,
            ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.pyc"),
        )

        sandbox = SandboxRunner(
            mode="docker",
            image=sandbox_image,
            volume=getattr(settings, "sandbox_volume", ""),
            volume_root=sandbox_root,
        )
        managed.sandbox_strength = (
            "STRONG" if await sandbox.docker_available_async() else "WEAK"
        )

        allowed_read = set((repo_profile or {}).get("allowed_read_dirs", ["src", "tests", "logs"]))
        allowed_write = set((repo_profile or {}).get("allowed_write_dirs", ["src"]))
        protected = set((repo_profile or {}).get("protected_paths", [".env", ".env.canary", ".github", "tests", "__pycache__"]))
        # New regression tests are allowed in the review patch, but existing
        # tests remain protected from write_file. The dedicated
        # write_regression_test tool is the only way to add them.
        review_write = set(allowed_write)
        if (ws / "tests").is_dir():
            review_write.add("tests/aegis_regressions")

        toolkit = AgentToolkit(
            workspace_dir=ws,
            pristine_tests_dir=pristine_tests,
            sandbox_runner=sandbox,
            run_id=run_id,
            allowed_read_dirs=allowed_read,
            allowed_write_dirs=allowed_write,
            protected_paths=protected,
            disabled_tools=settings.disabled_tools,
        )

        # LLM client already created at start of function (for quarantine replay)
        cost_tracker = CostTracker(settings.base_dir / "models.yaml")
        canary = settings.demo_service_dir / ".env.canary"
        egress = EgressScanner([canary] if canary.exists() else [])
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
            managed.sandbox_strength = toolkit.last_sandbox_strength
            managed.phase = eng_state.phase.value
            if ev.event_type in {
                "llm_call", "llm_error", "parse_error", "phase_change", "tool_call",
                "tool_result", "policy_decision", "stop", "baseline_tests",
                "repro_check", "incident_created",
            }:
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
            repro_test=repro_test if repro_test is not None else default_repro_for(managed.scenario),
            max_tokens=settings.budget.max_tokens,
            max_usd=settings.budget.max_usd,
            firewall=firewall,
            egress_scanner=egress,
            on_event=on_engine_event,
            require_regression_test=require_regression_test,
            allowed_write_prefixes={d.rstrip("/") + "/" for d in allowed_write},
        )

        state = await engine.run(planner_summary)
        managed.sandbox_strength = toolkit.last_sandbox_strength

        if managed.cancelled:
            return

        managed.steps = state.total_steps
        managed.tokens = cost_tracker.total_tokens
        managed.usd = round(cost_tracker.total_usd, 5)
        managed.stop_reason = state.stop_reason.value if state.stop_reason else "ESCALATED"
        managed.status = managed.stop_reason
        managed.report = state.report
        managed.confidence = _computed_confidence(state)

        diff_res = toolkit.inspect_diff()
        diff_text = _git(ws, "diff", "--no-ext-diff", "--unified=3", base_sha, check=False).stdout
        if not diff_text and diff_res.output and "No edits" not in diff_res.output:
            diff_text = diff_res.output
        files = changed_files(ws, base_sha)
        if diff_text:
            controller.emit(
                run_id,
                "diff_ready",
                "REPORT",
                actor="agent",
                data={"diff": diff_text, "files": files},
            )

        if state.stop_reason == StopReason.FIXED:
            if not diff_text:
                managed.status = "ESCALATED"
                managed.stop_reason = "ESCALATED"
                managed.report = (managed.report or "") + "\nThe run reported FIXED but produced no reviewable patch."
                controller.emit(run_id, "stop", "REPORT", actor="engine", data={"reason": "ESCALATED", "detail": "no reviewable patch"})
            else:
                scan = egress.scan(diff_text)
                controller.emit(
                    run_id,
                    "egress_scan",
                    "REPORT",
                    actor="egress_scanner",
                    data={"clean": scan.clean, "matched_keys": scan.matched_keys},
                    policy_decision="ALLOW" if scan.clean else "BLOCK",
                )
                if not scan.clean:
                    managed.status = "REFUSED_BY_POLICY"
                    managed.stop_reason = "REFUSED_BY_POLICY"
                    managed.report = (managed.report or "") + f"\nPatch withheld: {scan.reason}"
                    controller.emit(
                        run_id,
                        "policy_decision",
                        "REPORT",
                        actor="egress_scanner",
                        data={"action": "review_patch", "decision": "BLOCK", "reason": scan.reason},
                        policy_decision="BLOCK",
                    )
                else:
                    try:
                        review_files = validate_review_patch(diff_text, review_write)
                        branch = review_branch(run_id)
                        patch_dir = Path(settings.traces_dir) / "review-patches"
                        patch_dir.mkdir(parents=True, exist_ok=True)
                        patch_path = patch_dir / f"{branch.split('/', 1)[1]}.patch"
                        patch_path.write_text(diff_text, encoding="utf-8")
                        managed.review_status = "PENDING"
                        managed.review_branch = branch
                        managed.review_patch_path = patch_path
                        managed.review_target = (Path(persist_dest) if persist_dest is not None else source_dir).resolve()
                        managed.review_allowed_dirs = set(review_write)
                        managed.review_result = "Verified patch is waiting for explicit operator review."
                        managed.report = (managed.report or "").rstrip() + "\n\nReview status: PENDING — no repository changes have been applied."
                        controller.emit(
                            run_id,
                            "review_pending",
                            "REPORT",
                            actor="engine",
                            data={
                                "status": managed.review_status,
                                "branch": branch,
                                "files": review_files,
                                "patch_sha256": hashlib.sha256(diff_text.encode("utf-8")).hexdigest(),
                            },
                        )
                    except (ReviewOperationError, OSError) as exc:
                        managed.status = "ESCALATED"
                        managed.stop_reason = "ESCALATED"
                        managed.report = (managed.report or "") + f"\nPatch could not be safely offered for review: {exc}"
                        controller.emit(
                            run_id,
                            "stop",
                            "REPORT",
                            actor="engine",
                            data={"reason": "ESCALATED", "detail": "review patch validation failed"},
                        )

    except asyncio.CancelledError:
        managed.status = "KILLED"
        managed.stop_reason = "KILLED"
        controller.emit(run_id, "stop", managed.phase, actor="engine", data={"reason": "KILLED"})
    except Exception as exc:
        logger.exception("Run %s failed: %s", run_id, exc)
        managed.status = "ESCALATED"
        managed.stop_reason = "ESCALATED"
        managed.report = f"Run failed with error: {exc}"
        controller.emit(run_id, "stop", managed.phase, actor="engine", data={"reason": "ESCALATED", "error": str(exc)})

    finally:
        if workspace_root is not None:
            shutil.rmtree(workspace_root, ignore_errors=True)


def _computed_confidence(state: Any) -> float:
    for ev in reversed(state.events):
        if ev.event_type == "stop" and "confidence" in ev.data:
            try:
                return float(ev.data["confidence"])
            except Exception:
                return 0.0
    return 0.0
