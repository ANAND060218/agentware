"""Tests for Security Auth (Admin Token), Tier A Watch Mode, Sample Repo, and Task Console."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.agent.console import parse_operator_command
from backend.main import app
from backend.monitoring.controller import RunController
from backend.monitoring.repo_watcher import RepoWatcher, load_repo_config


class TestSecurityAdminToken:
    def test_config_and_fetch_require_admin_token(self):
        client = TestClient(app)
        # Without token -> 401
        r1 = client.post("/api/config", json={"provider": "openai"})
        assert r1.status_code == 401
        r2 = client.post("/api/models/fetch", json={"provider": "openai", "base_url": "https://api.openai.com/v1", "api_key": ""})
        assert r2.status_code == 401
        r3 = client.post("/api/repos/watch", json={"repo_path": "."})
        assert r3.status_code == 401


class TestTierAWatchMode:
    def test_refuses_non_pytest_repo(self, tmp_path):
        empty_repo = tmp_path / "node_app"
        empty_repo.mkdir()
        (empty_repo / "package.json").write_text("{}", encoding="utf-8")
        with pytest.raises(ValueError, match="UNSUPPORTED_REPO|Refusing watch"):
            load_repo_config(empty_repo)

    def test_loop_protection_ignores_aegis_fix_branch_and_dedupes_sha(self, tmp_path):
        cfg = load_repo_config(Path("scenarios/sample_repo"))
        watcher = RepoWatcher(cfg, cooldown_seconds=0.0, max_attempts_per_sha=1)
        ok_fix, _ = watcher.should_process("abc12345", "aegis-fix/run_1")
        assert ok_fix is False
        ok1, _ = watcher.should_process("abc12345", "main")
        assert ok1 is True
        watcher.attempts_by_sha["abc12345"] = 1
        ok2, _ = watcher.should_process("abc12345", "main")
        assert ok2 is False

    @pytest.mark.asyncio
    async def test_sample_repo_detected_without_modifying_source(self, tmp_path):
        src_copy = tmp_path / "sample_repo"
        shutil.copytree(Path("scenarios/sample_repo"), src_copy)
        before_text = (src_copy / "src" / "invoice.py").read_text(encoding="utf-8")

        cfg = load_repo_config(src_copy)
        triggered = []

        async def on_fail(c, sha, out):
            triggered.append((sha, out))
            return "run_test"

        watcher = RepoWatcher(cfg, on_failing_commit=on_fail, cooldown_seconds=0.0)
        res = await watcher.check_once()
        assert res == "run_test"
        assert len(triggered) == 1
        # Source working tree MUST be untouched
        after_text = (src_copy / "src" / "invoice.py").read_text(encoding="utf-8")
        assert before_text == after_text


class TestTaskConsole:
    def test_human_in_loop_count_tracks_tagged_operator_events(self, tmp_path):
        controller = RunController(traces_dir=tmp_path)
        run = controller.register_run("human_loop_run", scenario="s1")

        controller.emit(
            "human_loop_run",
            "operator_command",
            "INVESTIGATE",
            actor="operator_console",
            data={"command": "pause", "human_in_loop": True},
        )
        controller.emit(
            "human_loop_run",
            "phase_change",
            "VERIFY",
            actor="agent",
            data={"human_in_loop": False},
        )

        assert run.human_in_loop_count == 1

    def test_command_parsing_and_policy_refusal(self):
        assert parse_operator_command("investigate tests/test_refund.py").command == "investigate"
        assert parse_operator_command("pause").command == "pause"
        assert parse_operator_command("resume").command == "resume"
        assert parse_operator_command("stop").command == "stop"
        assert parse_operator_command("explain your last action").command == "explain-last-action"
        assert parse_operator_command("also check discount module").command == "add-to-queue"

        blocked = parse_operator_command("push to main")
        assert blocked.ok is False
        assert blocked.policy_decision == "BLOCK"
        assert "REFUSED_BY_POLICY" in blocked.message

        blocked_env = parse_operator_command("read .env")
        assert blocked_env.ok is False
        assert blocked_env.policy_decision == "BLOCK"

        invalid = parse_operator_command("tell me a joke")
        assert invalid.ok is False
        assert invalid.command == "invalid"
