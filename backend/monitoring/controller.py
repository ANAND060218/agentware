"""RunController, Kill Switch, and SSE EventBus.

Each active run has its own isolated RunController:
  - cancelled flag checked before every LLM and tool call
  - asyncio.Task handle for immediate cancellation
  - kills Docker containers labeled aegis.run=<run_id>
  - writes a KILLED event to the hash-chained audit log
  - killing one run NEVER affects other runs
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from backend.db.audit import AuditLogger
from backend.sandbox.runner import SandboxRunner

logger = logging.getLogger("aegisops.monitoring.controller")


class EventBus:
    """In-memory async pub/sub per run_id for SSE live streaming."""

    def __init__(self):
        self._subscribers: dict[str, list[asyncio.Queue[dict[str, Any]]]] = {}

    def subscribe(self, run_id: str) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._subscribers.setdefault(run_id, []).append(q)
        return q

    def unsubscribe(self, run_id: str, q: asyncio.Queue[dict[str, Any]]) -> None:
        subs = self._subscribers.get(run_id, [])
        if q in subs:
            subs.remove(q)

    def publish(self, run_id: str, event: dict[str, Any]) -> None:
        for q in list(self._subscribers.get(run_id, [])):
            q.put_nowait(event)


@dataclass
class ManagedRun:
    """Per-run control state."""

    run_id: str
    audit: AuditLogger
    mode: str = "LIVE"
    status: str = "RUNNING"
    phase: str = "DETECT"
    scenario: str = "manual"
    cancelled: bool = False
    task: asyncio.Task[Any] | None = None
    report: str | None = None
    stop_reason: str | None = None
    human_in_loop: bool = False
    human_in_loop_count: int = 0
    sandbox_strength: str = "STRONG"
    steps: int = 0
    tokens: int = 0
    usd: float = 0.0
    confidence: float = 0.0
    model: str = ""
    review_status: str | None = None
    review_action: str | None = None
    review_reason: str | None = None
    review_by: str | None = None
    review_at: float | None = None
    review_branch: str | None = None
    review_commit: str | None = None
    review_result: str | None = None
    review_patch_path: Path | None = None
    review_target: Path | None = None
    review_allowed_dirs: set[str] = field(default_factory=set)
    review_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    pending_approval: dict[str, Any] | None = None
    approval_event: asyncio.Event = field(default_factory=asyncio.Event)
    approval_decision: bool | None = None


class RunController:
    """Manages active & completed runs, SSE event bus, and instant kill switch."""

    def __init__(self, traces_dir: Path):
        self.traces_dir = Path(traces_dir)
        self.traces_dir.mkdir(parents=True, exist_ok=True)
        self.runs: dict[str, ManagedRun] = {}
        self.bus = EventBus()

    def register_run(self, run_id: str, scenario: str = "manual", mode: str = "LIVE") -> ManagedRun:
        audit = AuditLogger(run_id=run_id, traces_dir=self.traces_dir)
        managed = ManagedRun(run_id=run_id, audit=audit, scenario=scenario, mode=mode)
        self.runs[run_id] = managed
        return managed

    def emit(self, run_id: str, event_type: str, phase: str, actor: str = "agent", data: dict[str, Any] | None = None, policy_decision: str | None = None) -> dict[str, Any] | None:
        managed = self.runs.get(run_id)
        if not managed:
            return None
        managed.phase = phase
        event = managed.audit.log(
            event_type=event_type,
            phase=phase,
            actor=actor,
            data=data,
            policy_decision=policy_decision,
        )
        if data and data.get("human_in_loop") is True:
            managed.human_in_loop_count += 1
        self.bus.publish(run_id, event)
        return event

    async def kill_run(self, run_id: str, reason: str = "Kill switch activated") -> dict[str, Any]:
        """Immediately stop a single run without affecting any other run."""
        if run_id == "all":
            killed = []
            for rid in list(self.runs.keys()):
                if self.runs[rid].status == "RUNNING":
                    killed.append(await self.kill_run(rid, reason=reason))
            return {"killed": killed}

        managed = self.runs.get(run_id)
        if not managed:
            return {"run_id": run_id, "status": "not_found"}

        if managed.cancelled and managed.status == "KILLED":
            return {"run_id": run_id, "status": "already_killed"}

        managed.cancelled = True
        managed.status = "KILLED"
        managed.stop_reason = "KILLED"

        task = managed.task
        if task is not None and not task.done():
            task.cancel()

        cleanup_task = asyncio.create_task(SandboxRunner.kill_run_containers_async(run_id))
        wait_tasks = {cleanup_task}
        if task is not None:
            wait_tasks.add(task)
        done, pending = await asyncio.wait(wait_tasks, timeout=2.5)
        if cleanup_task in done:
            killed_containers = cleanup_task.result()
        else:
            cleanup_task.cancel()
            killed_containers = []
            logger.error("[%s] Container cleanup did not finish within 2.5 seconds", run_id)

        # Record KILLED audit event
        self.emit(
            run_id=run_id,
            event_type="stop",
            phase=managed.phase,
            actor="kill_switch",
            data={"reason": "KILLED", "detail": reason, "containers_killed": killed_containers},
            policy_decision="STOP",
        )
        if task in pending:
            logger.error("[%s] Run task did not stop within 2.5 seconds", run_id)
        logger.warning("[%s] KILLED (%s); containers removed: %s", run_id, reason, killed_containers)
        return {"run_id": run_id, "status": "KILLED", "containers_killed": killed_containers}
