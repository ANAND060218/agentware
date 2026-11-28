"""M4 unit tests: hash-chained audit log, chain tamper detection, and isolated kill switch."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import patch

import pytest

from backend.db.audit import AuditLogger, verify_audit_chain
from backend.monitoring.controller import RunController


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

        with patch("backend.monitoring.controller.SandboxRunner.kill_run_containers", return_value=["aegis-sbx-run_a"]) as mock_kill:
            res = ctrl.kill_run("run_a", reason="Operator pressed KILL")

        assert res["status"] == "KILLED"
        assert res["containers_killed"] == ["aegis-sbx-run_a"]
        mock_kill.assert_called_once_with("run_a")

        # Yield to let cancellation propagate
        await asyncio.sleep(0.05)
        assert run_a.task.cancelled() is True
        assert run_a.cancelled is True

        # run_b must be completely unaffected
        assert run_b.cancelled is False
        assert run_b.status == "RUNNING"
        assert run_b.task.done() is False
        run_b.task.cancel()

        # Verify run_a audit chain is intact and ends with KILLED
        verify_res = verify_audit_chain(run_a.audit.jsonl_path)
        assert verify_res.valid is True
        events = run_a.audit.read_events()
        assert events[-1]["type"] == "stop"
        assert events[-1]["data"]["reason"] == "KILLED"
