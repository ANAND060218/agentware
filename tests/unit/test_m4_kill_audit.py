"""M4 unit tests: hash-chained audit log, chain tamper detection, and isolated kill switch."""

from __future__ import annotations

import asyncio
import json
import time
from unittest.mock import patch

import pytest

from backend.db.audit import AuditLogger, verify_audit_chain
from backend.monitoring.controller import RunController
from backend.sandbox.runner import SandboxRunner


class TestHashChainedAudit:
    """Tests for JSONL + SQLite hash-chained audit log."""

    def test_audit_chain_intact_and_tamper_detected(self, tmp_path):
        audit = AuditLogger(run_id="run_audit_01", traces_dir=tmp_path)
        audit.log("incident_created", "DETECT", actor="watcher", data={"errors": 3})
        audit.log("tool_call", "INVESTIGATE", actor="agent", data={"tool": "read_file"}, policy_decision="ALLOW")
        audit.log("stop", "REPORT", actor="agent", data={"reason": "FIXED"})

        # Intact chain verifies cleanly
        res = verify_audit_chain(audit.jsonl_path)
        assert res.valid is True
        assert res.event_count == 3

        # Tamper with event 1's data -> chain verification MUST fail
        lines = audit.jsonl_path.read_text(encoding="utf-8").splitlines()
        ev1 = json.loads(lines[1])
        ev1["policy_decision"] = "TAMPERED"
        lines[1] = json.dumps(ev1)
        audit.jsonl_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        res_tampered = verify_audit_chain(audit.jsonl_path)
        assert res_tampered.valid is False
        assert res_tampered.failed_seq == 1


class TestKillSwitchIsolation:
    """M4 acceptance: killing one run mid-execution kills its container & leaves other runs intact."""

    @pytest.mark.asyncio
    async def test_kill_mid_run_cancels_task_calls_container_cleanup_and_isolates_other_runs(self, tmp_path):
        ctrl = RunController(traces_dir=tmp_path)
        run_a = ctrl.register_run("run_a", scenario="s1")
        run_b = ctrl.register_run("run_b", scenario="s2")

        ctrl.emit("run_a", "phase_change", "VERIFY", data={"step": "running_tests"})
        ctrl.emit("run_b", "phase_change", "INVESTIGATE", data={"step": "reading"})

        async def slow_task(rid: str):
            while True:
                await asyncio.sleep(0.05)

        run_a.task = asyncio.create_task(slow_task("run_a"))
        run_b.task = asyncio.create_task(slow_task("run_b"))

        await asyncio.sleep(0.05)

        container_cleanup_calls: list[str] = []

        async def kill_containers(run_id: str) -> list[str]:
            container_cleanup_calls.append(run_id)
            return ["aegis-sbx-run_a"]

        with patch(
            "backend.monitoring.controller.SandboxRunner.kill_run_containers_async",
            new=kill_containers,
        ):
            res = await ctrl.kill_run("run_a", reason="Operator pressed KILL")

        assert res["status"] == "KILLED"
        assert res["containers_killed"] == ["aegis-sbx-run_a"]
        assert container_cleanup_calls == ["run_a"]

        # Yield to let cancellation propagate
        await asyncio.sleep(0.05)
        assert run_a.task.cancelled() is True
        assert run_a.cancelled is True

        # run_b must be completely unaffected
        assert run_b.cancelled is False
        assert run_b.status == "RUNNING"
        assert run_b.task.done() is False
        run_b.task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run_b.task

        # Verify run_a audit chain is intact and ends with KILLED
        verify_res = verify_audit_chain(run_a.audit.jsonl_path)
        assert verify_res.valid is True
        events = run_a.audit.read_events()
        assert events[-1]["type"] == "stop"
        assert events[-1]["data"]["reason"] == "KILLED"

    @pytest.mark.asyncio
    async def test_killing_active_pytest_process_terminates_only_that_run(self, tmp_path):
        ctrl = RunController(traces_dir=tmp_path / "traces")
        run_a = ctrl.register_run("run_process_a", scenario="s1")
        run_b = ctrl.register_run("run_process_b", scenario="s2")
        workspace = tmp_path / "repo"
        tests_dir = workspace / "tests"
        tests_dir.mkdir(parents=True)
        (tests_dir / "test_slow.py").write_text(
            "import time\n\ndef test_waits():\n    time.sleep(20)\n",
            encoding="utf-8",
        )
        sandbox = SandboxRunner(mode="subprocess", timeout_seconds=30)

        run_a.task = asyncio.create_task(
            sandbox.run_tests_async(workspace, "run_process_a", "tests/test_slow.py")
        )
        concurrent_run = asyncio.create_task(asyncio.sleep(30))
        deadline = asyncio.get_running_loop().time() + 5
        while "run_process_a" not in sandbox._active_processes:
            if asyncio.get_running_loop().time() >= deadline:
                pytest.fail("pytest subprocess did not start")
            await asyncio.sleep(0.01)

        process = sandbox._active_processes["run_process_a"]
        started = time.monotonic()
        await ctrl.kill_run("run_process_a", reason="test process kill")
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(run_a.task, timeout=3)
        elapsed = time.monotonic() - started

        assert elapsed < 3
        assert process.returncode is not None
        assert run_a.status == "KILLED"
        assert run_b.status == "RUNNING"
        assert not concurrent_run.done()
        assert verify_audit_chain(run_a.audit.jsonl_path).valid is True

        concurrent_run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await concurrent_run
