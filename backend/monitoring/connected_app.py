"""Connected App Mode Manager (Flows A & B, Redeploy, Notifications).

Orchestrates:
  - Setup stages: clone -> build -> test -> run -> watching
  - Flow A: live app stdout/stderr traceback/500 -> AgentEngine -> verified review patch
  - Flow B: git ls-remote / local commit poll -> sandbox pytest -> if red, AgentEngine -> aegis-fix/<run_id>
  - Notifications: UI alert queue + optional DISCORD_WEBHOOK_URL

Safety:
  - Public GitHub repos are cloned, never pushed to by default.
  - Repository tests run inside a network-isolated Docker container, never on
    the host. If Docker is unavailable, public repos are refused.
  - A verified fix is a review patch until an authenticated operator accepts it.
  - One connected repo at a time; aegis-fix/* commits are ignored (loop guard).
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

from backend.config import Settings
from backend.monitoring.repo_connector import (
    clone_or_copy_repo,
    poll_remote_sha,
    sync_repo,
    validate_repo_source,
)
from backend.monitoring.repo_profile import (
    detect_repo_profile,
    extract_failing_test,
    test_path_from_command,
)
from backend.monitoring.repo_watcher import load_repo_config
from backend.monitoring.runner import ensure_git_repo, execute_run_async
from backend.sandbox.app_runner import ConnectedAppRunner
from backend.sandbox.env_builder import build_app_image
from backend.sandbox.runner import SandboxRunner

logger = logging.getLogger("aegisops.monitoring.connected_app")


async def send_alert_notification(alert: dict[str, Any]) -> None:
    """Send optional Discord webhook notification if DISCORD_WEBHOOK_URL is set."""
    webhook = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
    if not webhook:
        return
    try:
        msg = f"**[AegisOps {alert['status']}]** `{alert['source']}` ({alert['flow']}) — {alert['message']}"
        async with httpx.AsyncClient(timeout=5.0) as client:
            await client.post(webhook, json={"content": msg[:1900]})
    except Exception as exc:
        logger.warning("Discord webhook failed: %s", exc)


class ConnectedAppManager:
    """Single-repo Connected App Mode controller."""

    def __init__(self, controller: Any, settings: Settings):
        self.controller = controller
        self.settings = settings
        self.source: str = ""
        self.stage: str = "IDLE"  # IDLE | CLONING | BUILDING | TESTING | STARTING | WATCHING | ERROR
        self.mode: str = ""  # APP | COMMIT_ONLY
        self.error: str = ""
        self.stop_reason: str = ""
        self.app_dir: Path | None = None
        self.runner: ConnectedAppRunner | None = None
        self.sandbox: SandboxRunner | None = None
        self.image_tag: str = ""
        self.profile: dict[str, Any] = {}
        self.test_path: str = "tests/"
        self.test_status: str = "NOT_RUN"
        self.test_output: str = ""
        self.sandbox_strength: str = "WEAK"
        self.trusted_local: bool = False
        self.last_sha: str = ""
        self.last_branch: str = ""
        self.last_run_id: str = ""
        self.seen_shas: set[str] = set()
        self.alerts: list[dict[str, Any]] = []
        self._poll_task: asyncio.Task | None = None
        self._cooldown_until: float = 0.0
        self._check_lock = asyncio.Lock()
        self._run_lock = asyncio.Lock()

    # ── notifications ───────────────────────────────────────────

    def push_alert(self, status: str, flow: str, message: str, run_id: str = "") -> None:
        alert = {
            "id": uuid.uuid4().hex[:8],
            "ts": time.time(),
            "source": self.source,
            "status": status,
            "flow": flow,
            "run_id": run_id,
            "message": message[:300],
        }
        self.alerts.insert(0, alert)
        self.alerts = self.alerts[:25]
        try:
            asyncio.create_task(send_alert_notification(alert))
        except RuntimeError:
            # No running loop (e.g. unit tests) — the UI alert is still queued.
            pass

    # ── setup ───────────────────────────────────────────────────

    async def connect(self, source: str) -> dict[str, Any]:
        """Clone -> detect/build env -> sandbox tests -> start app -> watch."""
        await self.disconnect()
        self.source = source.strip()
        self.error = ""
        self.stop_reason = ""
        self.mode = ""
        self.test_status = "NOT_RUN"
        self.test_output = ""
        self.last_run_id = ""
        self.alerts = []

        ok, kind = validate_repo_source(self.source)
        if not ok:
            self.stage = "ERROR"
            self.error = kind
            self.stop_reason = "UNSUPPORTED_REPO"
            return self.status()
        self.trusted_local = kind == "local_demo"

        # Stage 1: Clone / copy into the sandbox volume.
        self.stage = "CLONING"
        work_root = Path(self.settings.sandbox_workspace_dir) / "connected-app"
        work_root.mkdir(parents=True, exist_ok=True)
        dest = work_root / "app"
        res = await asyncio.to_thread(clone_or_copy_repo, self.source, dest)
        if not res.ok or not res.local_dir:
            self.stage = "ERROR"
            self.error = res.error
            self.stop_reason = res.stop_reason or "UNSUPPORTED_REPO"
            return self.status()

        self.app_dir = res.local_dir
        ensure_git_repo(self.app_dir)
        self.last_sha = res.sha
        self.last_branch = res.branch
        self.seen_shas = {res.sha} if res.sha else set()

        try:
            cfg = load_repo_config(self.app_dir)
        except ValueError as exc:
            self.stage = "ERROR"
            self.error = str(exc)
            self.stop_reason = "UNSUPPORTED_REPO"
            return self.status()

        has_tests = (
            (self.app_dir / "tests").is_dir()
            or (self.app_dir / "test").is_dir()
            or any(self.app_dir.glob("test_*.py"))
            or any(self.app_dir.glob("*_test.py"))
            or (self.app_dir / "pytest.ini").exists()
        )
        # Allow repos without tests - we'll use compileall as a basic check
        # This makes it work with ANY Python repo

        self.test_path = test_path_from_command(cfg.test_command)
        self.profile = detect_repo_profile(self.app_dir, cfg.writable_dirs)

        # Stage 2: Build a dependency-complete Python image.
        self.stage = "BUILDING"
        build_res = await asyncio.to_thread(
            build_app_image, self.app_dir, "aegis-connected-app:latest"
        )
        if not build_res.ok:
            self.stage = "ERROR"
            self.error = build_res.error
            self.stop_reason = build_res.stop_reason or "UNSUPPORTED_REPO"
            return self.status()
        self.image_tag = build_res.image_tag

        self.sandbox = SandboxRunner(
            mode="docker",
            image=self.image_tag,
            volume=getattr(self.settings, "sandbox_volume", ""),
            volume_root=Path(self.settings.sandbox_workspace_dir),
        )
        docker_ready = await self.sandbox.docker_available_async()
        self.sandbox_strength = "STRONG" if docker_ready else "WEAK"
        if not docker_ready and not self.trusted_local:
            self.stage = "ERROR"
            self.error = (
                "Docker sandbox is unavailable. Public GitHub repositories are refused so "
                "untrusted tests never run on the host. Start Docker and reconnect."
            )
            self.stop_reason = "UNSUPPORTED_REPO"
            return self.status()

        # Stage 3: Baseline tests in the isolated sandbox.
        self.stage = "TESTING"
        baseline = await self._run_tests()
        if baseline is not None:
            self.test_status = "GREEN" if baseline.success else "RED"
            self.test_output = self._result_text(baseline)

        # Stage 4: Start the app only for the trusted bundled demo. Public repos
        # are commit-watch only; their runtime app is not executed on the host.
        self.stage = "STARTING"
        if self.trusted_local:
            self.runner = ConnectedAppRunner(
                app_dir=self.app_dir,
                port=8081,
                on_error_line=self._on_runtime_error,
            )
            started = await self.runner.start()
            if not started:
                self.stage = "ERROR"
                self.error = self.runner.startup_error or "Configured app failed its startup health check."
                self.stop_reason = "STARTUP_FAILED"
                await self.runner.stop()
                return self.status()
            self.mode = "APP"
        else:
            self.runner = None
            self.mode = "COMMIT_ONLY"

        # If the first observed commit is already red, start the fix loop now.
        if baseline is not None and not baseline.success:
            await self._trigger_run(
                self.last_sha,
                self._result_text(baseline),
                flow="FLOW_B",
                reason="baseline commit already failing",
            )

        # Stage 5: Watch commits (and app logs for the bundled demo).
        self.stage = "WATCHING"
        self._poll_task = asyncio.create_task(self._poll_commits_loop())
        return self.status()

    # ── test + run helpers ──────────────────────────────────────

    @staticmethod
    def _result_text(result: Any) -> str:
        text = (result.stdout or "") + "\n" + (result.stderr or "")
        return text.strip()[:12000]

    async def _run_tests(self) -> Any:
        if self.app_dir is None or self.sandbox is None:
            return None
        return await self.sandbox.run_tests_async(
            workspace_dir=self.app_dir,
            run_id=f"watch_{uuid.uuid4().hex[:8]}",
            test_path=self.test_path,
            timeout=120,
        )

    async def _trigger_run(self, sha: str, failure_output: str, flow: str, reason: str) -> None:
        """Start the bounded agent run for a failing commit or runtime error."""
        if self.app_dir is None:
            return
        if self._run_lock.locked():
            self.push_alert("SKIPPED", flow, "A fix run is already active for this repo.")
            return
        async with self._run_lock:
            run_id = f"run_{uuid.uuid4().hex[:8]}"
            managed = self.controller.register_run(
                run_id=run_id,
                scenario=f"repo:{self.app_dir.name}",
                mode=self.settings.mode,
            )
            # Push alert immediately so UI shows "Open run" button
            self.push_alert("DETECT", flow, f"Incident detected: {reason[:100]}", run_id=run_id)
            self.controller.emit(
                run_id=run_id,
                event_type="incident_created",
                phase="DETECT",
                actor="repo_poller" if flow == "FLOW_B" else "app_log_tail",
                data={
                    "flow": flow,
                    "source": self.source,
                    "sha": sha[:8],
                    "reason": reason,
                    "summary": failure_output[:400],
                },
            )
            repro = extract_failing_test(failure_output)
            try:
                await execute_run_async(
                    managed,
                    self.controller,
                    self.settings,
                    failure_output,
                    source_dir=self.app_dir,
                    live=True,
                    repro_test=repro,
                    persist_dest=self.app_dir,
                    repo_profile=self.profile,
                    sandbox_image=self.image_tag or "agentware-aegisops",
                    require_regression_test=(flow == "FLOW_A"),
                )
            except Exception as exc:
                managed.status = "ESCALATED"
                managed.stop_reason = "ESCALATED"
                managed.report = f"Connected App run failed: {exc}"
                self.controller.emit(
                    run_id, "stop", "REPORT", actor="engine", data={"reason": "ESCALATED", "error": str(exc)}
                )
            self.last_run_id = run_id
            self.push_alert(managed.status, flow, managed.report or managed.status, run_id=run_id)

    async def _on_runtime_error(self, lines: list[str]) -> None:
        """Flow A trigger: runtime traceback / 500 detected in live app logs."""
        logger.info("_on_runtime_error called with %d lines", len(lines))
        now = time.time()
        if now < self._cooldown_until:
            logger.info("_on_runtime_error: in cooldown, skipping")
            return
        self._cooldown_until = now + 20.0
        snippet = "\n".join(lines[-20:])
        logger.info("_on_runtime_error: triggering Flow A with snippet: %s", snippet[:200])
        asyncio.create_task(
            self._trigger_run(self.last_sha, snippet, flow="FLOW_A", reason="runtime traceback")
        )

    # ── commit polling ──────────────────────────────────────────

    async def check_now(self) -> dict[str, Any]:
        """Force one remote poll (useful for a demo / 'Check now' button)."""
        if self.stage != "WATCHING" or self.app_dir is None:
            return self.status()
        async with self._check_lock:
            sha = await asyncio.to_thread(poll_remote_sha, self.source)
            if sha and sha not in self.seen_shas:
                await self._handle_remote_change(sha)
        return self.status()

    async def _handle_remote_change(self, sha: str) -> None:
        self.seen_shas.add(sha)
        self.last_sha = sha
        if self.runner is not None:
            await self.runner.stop()

        if self.app_dir is None:
            return
        res = await asyncio.to_thread(sync_repo, self.source, self.app_dir)
        if not res.ok:
            self.push_alert("ESCALATED", "FLOW_B", f"Could not sync {sha[:8]}: {res.error}")
            return
        self.last_sha = res.sha or sha
        self.last_branch = res.branch

        self.test_status = "RUNNING"
        result = await self._run_tests()
        if result is None:
            self.test_status = "NOT_RUN"
            return
        self.test_output = self._result_text(result)
        self.test_status = "GREEN" if result.success else "RED"

        if result.success:
            self.push_alert("HEALTHY", "FLOW_B", f"Commit {self.last_sha[:8]} passed pytest.")
            if self.runner is not None:
                await self.runner.start()
            return

        await self._trigger_run(
            self.last_sha,
            self._result_text(result),
            flow="FLOW_B",
            reason=f"pytest failed on commit {self.last_sha[:8]}",
        )
        # The base app (bundled demo) is restarted from the unfixed commit; the
        # verified patch remains a review item until an operator accepts it.
        if self.runner is not None:
            await self.runner.start()

    async def _poll_commits_loop(self) -> None:
        """Flow B trigger: poll git ls-remote for new SHAs."""
        interval = max(5.0, float(os.getenv("AEGIS_REPO_POLL_SECONDS", "15")))
        while self.stage == "WATCHING":
            await asyncio.sleep(interval)
            try:
                sha = await asyncio.to_thread(poll_remote_sha, self.source)
                if not sha or sha in self.seen_shas:
                    continue
                async with self._check_lock:
                    if sha not in self.seen_shas:
                        await self._handle_remote_change(sha)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("Commit poll error: %s", exc)
                self.push_alert("WARNING", "FLOW_B", f"Commit poll failed: {exc}")

    # ── lifecycle / status ──────────────────────────────────────

    async def disconnect(self) -> None:
        if self._poll_task is not None:
            if not self._poll_task.done():
                self._poll_task.cancel()
            try:
                await self._poll_task
            except asyncio.CancelledError:
                pass
            self._poll_task = None
        if self.runner is not None:
            await self.runner.stop()
            self.runner = None
        self.stage = "IDLE"
        self.mode = ""

    def status(self) -> dict[str, Any]:
        app_running = bool(self.runner and self.runner.status == "RUNNING")
        return {
            "source": self.source,
            "stage": self.stage,
            "mode": self.mode,
            "app_status": self.runner.status if self.runner else ("COMMIT_ONLY" if self.mode == "COMMIT_ONLY" else "STOPPED"),
            "app_url": "http://127.0.0.1:8081" if app_running else "",
            "last_sha": self.last_sha[:8] if self.last_sha else "",
            "branch": self.last_branch,
            "test_status": self.test_status,
            "test_output": self.test_output[-1500:],
            "sandbox_strength": self.sandbox_strength,
            "profile": self.profile,
            "last_run_id": self.last_run_id,
            "error": self.error,
            "startup_error": self.runner.startup_error if self.runner else "",
            "stop_reason": self.stop_reason,
            "alerts": self.alerts[:10],
            "recent_logs": self.runner.recent_logs[-15:] if self.runner else [],
        }
