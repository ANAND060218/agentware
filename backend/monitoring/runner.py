"""Background Run Executor — connects API/Watcher triggers to AgentEngine + RunController.

Two paths share the same engine:

* Scenario Lab: works on an isolated copy of the bundled demo service.
* Connected App Mode: works on a copy of the live app repo, and after a
  verified FIXED applies the patch to the live repo, commits an
  ``aegis-fix/<run-id>`` branch, writes ``pr.md``, restarts the app, and
  verifies the original failing request now succeeds.
"""

from __future__ import annotations

import asyncio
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
from backend.monitoring.demo_app import DemoAppManager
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


def _safe_rel(path: str) -> bool:
    norm = path.replace("\\", "/").strip("/")
    return bool(norm) and ".." not in norm.split("/") and not norm.startswith("/")


def apply_changes(ws: Path, dest: Path, files: list[str], allowed_dirs: set[str]) -> list[str]:
    """Copy verified source changes from the sandbox copy into the destination repo."""
    applied: list[str] = []
    for rel in files:
        if not _safe_rel(rel):
            logger.warning("Refusing unsafe changed path: %s", rel)
            continue
        if not any(rel == d or rel.startswith(d + "/") for d in allowed_dirs):
            logger.info("Skipping non-writable changed path: %s", rel)
            continue
        src = ws / rel
        if not src.is_file():
            continue
        dst = dest / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        applied.append(rel)
    return applied


def commit_branch(dest: Path, branch: str, message: str, allowed_dirs: set[str]) -> tuple[bool, str]:
    try:
        _git(dest, "checkout", "-B", branch)
        _git(dest, "add", "--", *sorted(allowed_dirs))
        _git(
            dest,
            "-c", "user.name=AegisOps",
            "-c", "user.email=aegisops@local",
            "commit", "-m", message,
        )
        sha = _git(dest, "rev-parse", "--short", "HEAD").stdout.strip()
        return True, sha
    except subprocess.CalledProcessError as exc:
        return False, (exc.stderr or str(exc)).strip()


def write_pr_record(
    dest: Path,
    run_id: str,
    state: Any,
    diff_text: str,
    branch: str,
    commit: str,
    redeploy: str,
) -> Path:
    pr_path = dest / "pr.md"
    content = (
        f"# AegisOps Fix Report — {run_id}\n\n"
        f"**Status:** {state.stop_reason.value if state.stop_reason else 'UNKNOWN'}\n\n"
        f"**Branch:** `{branch}`  \n"
        f"**Commit:** `{commit}`  \n"
        f"**Redeploy:** {redeploy}\n\n"
        f"## Root cause / reasoning\n\n{state.report or '(none)'}\n\n"
        f"## Diff\n\n```diff\n{diff_text[:12000]}\n```\n\n"
        f"## Verification\n\n"
        f"- Reproduction test failed before the patch and passed after it.\n"
        f"- Full pristine suite passed with no new failures.\n"
        f"- Evidence-based confidence gate passed.\n"
    )
    pr_path.write_text(content, encoding="utf-8")
    return pr_path


def generate_patch(dest: Path, base_branch: str = "main") -> Path:
    patch_path = dest / "aegis-fix.patch"
    try:
        out = _git(dest, "diff", f"{base_branch}..HEAD", check=False).stdout
        patch_path.write_text(out, encoding="utf-8")
    except Exception as exc:
        patch_path.write_text(f"Could not generate patch: {exc}\n", encoding="utf-8")
    return patch_path


# ── Quarantine ──────────────────────────────────────────────────────


async def _quarantine(
    settings: Settings,
    managed: ManagedRun,
    controller: RunController,
    raw_input: str,
) -> tuple[QuarantineFindings, list[dict[str, str]], str]:
    artifact = UntrustedArtifact(source=managed.scenario, text=raw_input)
    regex_hits = scan_suspicious_patterns(raw_input)
    findings: QuarantineFindings | None = None

    if settings.mode == "LIVE":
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
    app_manager: DemoAppManager | None = None,
    repro_test: str | None = None,
    persist_fix: bool = False,
    persist_dest: Path | None = None,
    repo_profile: dict[str, Any] | None = None,
) -> None:
    """Execute a full bounded incident run and stream events to RunController."""
    run_id = managed.run_id
    try:
        controller.emit(run_id, "phase_change", "INVESTIGATE", actor="quarantine", data={"from": "DETECT", "to": "INVESTIGATE"})
        findings, regex_hits, planner_summary = await _quarantine(settings, managed, controller, raw_input)

        source_dir = Path(source_dir or settings.demo_service_dir).resolve()
        if not source_dir.exists():
            raise RuntimeError(f"Source repository not found: {source_dir}")

        # Isolated workspace + pristine tests outside the writable workspace.
        with tempfile.TemporaryDirectory(prefix=f"aegis_ws_{run_id}_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            ws = tmp_path / "repo"
            shutil.copytree(
                source_dir,
                ws,
                ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.pyc"),
            )
            if not live:
                seed_scenario_workspace(ws, managed.scenario)
            ensure_git_repo(ws)
            base_sha = baseline_sha(ws)

            pristine_tests = tmp_path / "pristine_tests"
            shutil.copytree(
                ws / "tests",
                pristine_tests,
                ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.pyc"),
            )

            sandbox = SandboxRunner(mode="docker")
            managed.sandbox_strength = (
                "STRONG" if await sandbox.docker_available_async() else "WEAK"
            )

            allowed_read = set((repo_profile or {}).get("allowed_read_dirs", ["src", "tests", "logs"]))
            allowed_write = set((repo_profile or {}).get("allowed_write_dirs", ["src"]))
            protected = set((repo_profile or {}).get("protected_paths", [".env", ".env.canary", ".github", "tests", "__pycache__"]))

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
            diff_text = diff_res.output if diff_res.output and "No edits" not in diff_res.output else ""
            if diff_text:
                controller.emit(run_id, "diff_ready", "REPORT", actor="agent", data={"diff": diff_text})

            if state.stop_reason == StopReason.FIXED and persist_fix:
                await _persist_and_verify(
                    managed=managed,
                    controller=controller,
                    settings=settings,
                    ws=ws,
                    dest=Path(persist_dest) if persist_dest is not None else source_dir,
                    base_sha=base_sha,
                    diff_text=diff_text,
                    state=state,
                    live=live,
                    app_manager=app_manager,
                    allowed_write=allowed_write,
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


def _computed_confidence(state: Any) -> float:
    for ev in reversed(state.events):
        if ev.event_type == "stop" and "confidence" in ev.data:
            try:
                return float(ev.data["confidence"])
            except Exception:
                return 0.0
    return 0.0


async def _persist_and_verify(
    managed: ManagedRun,
    controller: RunController,
    settings: Settings,
    ws: Path,
    dest: Path,
    base_sha: str,
    diff_text: str,
    state: Any,
    live: bool,
    app_manager: DemoAppManager | None,
    allowed_write: set[str],
) -> None:
    """Apply the verified patch to the real repo, commit, and redeploy when live."""
    run_id = managed.run_id
    if not (dest / ".git").exists():
        ensure_git_repo(dest)
    files = changed_files(ws, base_sha)
    applied = apply_changes(ws, dest, files, allowed_write)
    controller.emit(
        run_id,
        "live_apply",
        "REPORT",
        actor="engine",
        data={"repo": str(dest), "files": applied},
    )

    if not applied:
        managed.status = "ESCALATED"
        managed.stop_reason = "ESCALATED"
        managed.report = (managed.report or "") + "\nNo verified source changes were available to apply."
        controller.emit(run_id, "stop", "REPORT", actor="engine", data={"reason": "ESCALATED", "detail": "no applied changes"})
        return

    branch = f"aegis-fix/{run_id}"
    ok, commit = commit_branch(dest, branch, f"fix: AegisOps verified repair for {run_id}", allowed_write)
    if not ok:
        managed.status = "ESCALATED"
        managed.stop_reason = "ESCALATED"
        managed.report = (managed.report or "") + f"\nCould not commit the verified patch: {commit}"
        controller.emit(run_id, "stop", "REPORT", actor="engine", data={"reason": "ESCALATED", "error": commit})
        return

    redeploy_text = "not requested (branch + patch only)"
    if live and app_manager is not None:
        healthy = await app_manager.restart()
        status = (await app_manager.trigger_bad_request(1))[0] if healthy else 0
        if status == 200:
            redeploy_text = f"live app restarted from {branch}; original failing request now returns HTTP 200"
            controller.emit(
                run_id,
                "redeploy",
                "REPORT",
                actor="engine",
                data={"success": True, "status": status, "branch": branch, "url": app_manager.base_url},
            )
        else:
            # Do not leave a broken app deployed. Restore the baseline branch.
            _git(dest, "checkout", "main", check=False)
            _git(dest, "checkout", "--", ".", check=False)
            await app_manager.restart()
            redeploy_text = f"redeploy verification failed (HTTP {status}); app reverted to main"
            managed.status = "ESCALATED"
            managed.stop_reason = "ESCALATED"
            managed.report = (managed.report or "") + f"\n{redeploy_text}"
            controller.emit(
                run_id,
                "redeploy",
                "REPORT",
                actor="engine",
                data={"success": False, "status": status, "branch": branch, "reverted": True},
            )
            controller.emit(run_id, "stop", "REPORT", actor="engine", data={"reason": "ESCALATED", "detail": redeploy_text})
            return
    else:
        patch = generate_patch(dest)
        redeploy_text = f"local branch {branch}; patch at {patch}"

    pr_path = write_pr_record(dest, run_id, state, diff_text, branch, commit, redeploy_text)
    controller.emit(
        run_id,
        "pr_record",
        "REPORT",
        actor="engine",
        data={"branch": branch, "commit": commit, "pr": str(pr_path), "redeploy": redeploy_text},
    )
    managed.report = (
        f"{managed.report or ''}\n\nBranch: {branch}\nCommit: {commit}\n"
        f"Report: {pr_path}\nRedeploy: {redeploy_text}"
    ).strip()
    managed.status = managed.stop_reason or "FIXED"
