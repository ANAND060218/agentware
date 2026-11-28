"""M6 unit tests: background log watcher, PR/CI webhook trigger, S4/S5 scenarios."""

from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.monitoring.watcher import LogWatcher


class TestLogWatcher:
    """Tests for autonomous error-spike detection."""

    def test_watcher_triggers_on_error_spike_and_ignores_normal_logs(self, tmp_path):
        log_file = tmp_path / "payments.log"
        log_file.write_text("", encoding="utf-8")

        watcher = LogWatcher(log_path=log_file, error_threshold=3, window_seconds=30)

        # Normal INFO lines do not trigger
        assert watcher.process_new_lines(["INFO ok", "INFO payment complete"], now=100.0) is None

        # 2 errors are below threshold
        assert watcher.process_new_lines(["ERROR 1", "ERROR 2"], now=105.0) is None

        # 3rd error within 30s triggers spike
        snippet = watcher.process_new_lines(["ERROR 3: AttributeError"], now=110.0)
        assert snippet is not None
        assert "ERROR 3: AttributeError" in snippet

    @pytest.mark.asyncio
    async def test_watcher_poll_once_reads_appended_errors(self, tmp_path):
        log_file = tmp_path / "payments.log"
        log_file.write_text("INFO startup\n", encoding="utf-8")

        triggered: list[str] = []

        async def on_spike(snippet: str) -> str:
            triggered.append(snippet)
            return "run_auto"

        watcher = LogWatcher(log_path=log_file, error_threshold=3, window_seconds=30, on_spike=on_spike)
        # First poll consumes startup line
        await watcher.poll_once()
        assert len(triggered) == 0

        # Append 3 errors
        with open(log_file, "a", encoding="utf-8") as f:
            f.write("ERROR e1\nERROR e2\nERROR e3\n")

        await watcher.poll_once()
        assert len(triggered) == 1
        assert "ERROR e3" in triggered[0]


class TestPRCITriggerAndScenarios:
    """Tests for simulated PR/CI trigger and fault injection endpoints."""

    def test_ci_webhook_creates_run(self):
        client = TestClient(app)
        resp = client.post(
            "/api/webhooks/ci",
            json={
                "event": "check_suite.failed",
                "pr_number": 42,
                "branch": "feat/discount",
                "failing_test": "test_vip_discount",
                "error_log": "AssertionError: expected 80.0, got 120.0",
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["trigger"] == "ci_webhook"
        assert data["run_id"].startswith("run_")

    def test_inject_s1_through_s5_and_policy_endpoint(self):
        client = TestClient(app)
        for sc in ("s1", "s2", "s3", "s4", "s5"):
            resp = client.post(f"/api/scenarios/{sc}/inject")
            assert resp.status_code == 200
            assert resp.json()["scenario"] == sc

        pol = client.get("/api/policy")
        assert pol.status_code == 200
        assert len(pol.json()["rules"]) == 6
