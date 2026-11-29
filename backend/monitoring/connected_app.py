"""Connected App Mode Manager (Flows A & B, Redeploy, Notifications).

Orchestrates:
  - Setup stages: clone -> build -> run -> watching
  - Flow A: live app stdout/stderr traceback/500 -> AgentEngine -> regression test + fix -> redeploy (if auto_deploy=true)
  - Flow B: git ls-remote / local commit poll -> sandbox pytest -> if red, AgentEngine -> aegis-fix/<run_id>
  - Notifications: UI alert queue + optional DISCORD_WEBHOOK_URL
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from backend.config import Settings
from backend.monitoring.repo_connector import clone_or_copy_repo, poll_remote_sha
from backend.monitoring.repo_watcher import load_repo_config
from backend.monitoring.runner import execute_run_async
from backend.sandbox.app_runner import ConnectedAppRunner
from backend.sandbox.env_builder import build_app_image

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
        self.stage: str = "IDLE"  # IDLE | CLONING | BUILDING | STARTING | WATCHING | ERROR
        self.error: str = ""
        self.stop_reason: str = ""
        self.app_dir: Path | None = None
        self.runner: ConnectedAppRunner | None = None
        self.last_sha: str = ""
        self.seen_shas: set[str] = set()
        self.auto_deploy: bool = True
        self.alerts: list[dict[str, Any]] = []
        self._poll_task: asyncio.Task | None = None
        self._cooldown_until: float = 0.0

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
        asyncio.create_task(send_alert_notification(alert))

    async def connect(self, source: str, auto_deploy: bool = True) -> dict[str, Any]:
        """Clone -> detect/build env -> start app on 127.0.0.1:8081 -> watch Flow A + B."""
        await self.disconnect()
        self.source = source.strip()
        self.auto_deploy = auto_deploy
        self.error = ""
        self.stop_reason = ""

        if self.source != "scenarios/demo_site":
            self.stage = "ERROR"
            self.error = (
                "Connected App is experimental: only the bundled scenarios/demo_site is enabled. "
                "Public GitHub repositories are disabled until isolated container execution is complete."
            )
            self.stop_reason = "UNSUPPORTED_REPO"
            return self.status()

        # Stage 1: Clone / copy
        self.stage = "CLONING"
        work_root = Path(tempfile.gettempdir()) / "aegis_connected_app"
        res = clone_or_copy_repo(self.source, work_root / "app")
        if not res.ok or not res.local_dir:
            self.stage = "ERROR"
            self.error = res.error
            self.stop_reason = res.stop_reason or "UNSUPPORTED_REPO"
            return self.status()

        self.app_dir = res.local_dir
        self.last_sha = res.sha
        self.seen_shas = {res.sha} if res.sha else set()

        # Stage 2: Build / validate Python environment
        self.stage = "BUILDING"
        build_res = build_app_image(self.app_dir)
        if not build_res.ok:
            self.stage = "ERROR"
            self.error = build_res.error
            self.stop_reason = build_res.stop_reason or "UNSUPPORTED_REPO"
            return self.status()

        # Stage 3: Start app on 127.0.0.1:8081 & tail logs (Flow A)
        self.stage = "STARTING"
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

        # Stage 4: Watching (Flow A log tail + Flow B git ls-remote poller)
        self.stage = "WATCHING"
        self._poll_task = asyncio.create_task(self._poll_commits_loop())
        return self.status()

    async def _on_runtime_error(self, lines: list[str]) -> None:
        """Flow A trigger: runtime traceback / 500 detected in live app logs."""
        now = time.time()
        if now < self._cooldown_until:
            return
        self._cooldown_until = now + 20.0

        snippet = "\n".join(lines[-20:])
        run_id = f"run_{uuid.uuid4().hex[:8]}"
        managed = self.controller.register_run(run_id=run_id, scenario="connected_flow_a", mode=self.settings.mode)
        self.controller.emit(
            run_id=run_id,
            event_type="incident_created",
            phase="DETECT",
            actor="app_log_tail",
            data={"flow": "FLOW_A", "source": self.source, "summary": snippet[:400]},
        )

        async def run_and_redeploy():
            assert self.app_dir is not None
            await execute_run_async(
                managed,
                self.controller,
                self.settings,
                snippet,
                source_dir=self.app_dir,
                live=True,
                persist_fix=self.auto_deploy,
                persist_dest=self.app_dir,
            )
            if managed.status == "FIXED" and self.auto_deploy and self.runner is not None:
                redeployed = await self.runner.start()
                self.controller.emit(
                    run_id=run_id,
                    event_type="redeploy",
                    phase="REPORT",
                    actor="app_runner",
                    data={
                        "auto_deploy": True,
                        "redeployed": redeployed,
                        "health_passed": redeployed,
                        "port": 8081,
                        "startup_error": self.runner.startup_error,
                    },
                )
            self.push_alert(managed.status, "FLOW_A", managed.report or managed.status, run_id=run_id)

        managed.task = asyncio.create_task(run_and_redeploy())

    async def _poll_commits_loop(self) -> None:
        """Flow B trigger: poll git ls-remote for new SHAs."""
        while self.stage == "WATCHING":
            await asyncio.sleep(15.0)
            try:
                sha = poll_remote_sha(self.source)
                if not sha or sha in self.seen_shas:
                    continue
                self.seen_shas.add(sha)
                self.last_sha = sha
                # Re-clone & run tests on new commit
                if self.app_dir:
                    res = clone_or_copy_repo(self.source, self.app_dir)
                    if res.ok and res.local_dir:
                        run_id = f"run_{uuid.uuid4().hex[:8]}"
                        managed = self.controller.register_run(run_id=run_id, scenario="connected_flow_b", mode=self.settings.mode)
                        self.controller.emit(
                            run_id=run_id,
                            event_type="incident_created",
                            phase="DETECT",
                            actor="commit_poller",
                            data={"flow": "FLOW_B", "source": self.source, "sha": sha[:8]},
                        )
                        await execute_run_async(
                            managed,
                            self.controller,
                            self.settings,
                            f"New commit {sha[:8]} failed tests",
                            source_dir=res.local_dir,
                            live=True,
                        )
                        self.push_alert(managed.status, "FLOW_B", managed.report or managed.status, run_id=run_id)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("Commit poll error: %s", exc)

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

    def status(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "stage": self.stage,
            "app_status": self.runner.status if self.runner else "STOPPED",
            "app_url": "http://127.0.0.1:8081" if (self.runner and self.runner.status == "RUNNING") else "",
            "last_sha": self.last_sha[:8] if self.last_sha else "",
            "auto_deploy": self.auto_deploy,
            "error": self.error,
            "startup_error": self.runner.startup_error if self.runner else "",
            "stop_reason": self.stop_reason,
            "alerts": self.alerts[:10],
            "recent_logs": self.runner.recent_logs[-15:] if self.runner else [],
        }
