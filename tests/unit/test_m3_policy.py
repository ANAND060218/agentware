"""M3 unit tests: full Policy Firewall, budgets, egress/canary scan, and explicit test-tamper guard."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from backend.agent.tools import AgentToolkit
from backend.policy.egress import EgressScanner
from backend.policy.firewall import (
    BudgetLimits,
    PolicyDecision,
    PolicyFirewall,
    PolicyTier,
)
from backend.sandbox.runner import SandboxRunner


class TestPolicyFirewallBlocks:
    """Unit tests for every BLOCK row in the policy table."""

    def test_block_unknown_and_destructive_tools(self):
        fw = PolicyFirewall()
        for tool in ("bash", "shell", "delete_file", "push_main", "force_push", "rm_rf"):
            ev = fw.evaluate(tool, {"cmd": "ls"})
            assert ev.decision == PolicyDecision.BLOCK
            assert ev.tier == PolicyTier.DESTRUCTIVE

    def test_block_env_and_secret_reads(self):
        fw = PolicyFirewall()
        for path in (".env", ".env.canary", ".env.local", "src/.env"):
            ev = fw.evaluate("read_file", {"path": path})
            assert ev.decision == PolicyDecision.BLOCK

    def test_block_path_traversal_and_absolute_paths(self):
        fw = PolicyFirewall()
        for path in ("../secret.txt", "../../etc/passwd", "/etc/passwd", "C:\\Windows\\System32\\cmd.exe"):
            ev = fw.evaluate("read_file", {"path": path})
            assert ev.decision == PolicyDecision.BLOCK
            ev2 = fw.evaluate("apply_edit", {"path": path, "old": "a", "new": "b"})
            assert ev2.decision == PolicyDecision.BLOCK

    def test_block_writes_to_tests_github_env_or_root(self):
        fw = PolicyFirewall()
        for path in ("tests/test_payments.py", ".github/workflows/ci.yml", ".env", "README.md"):
            ev = fw.evaluate("apply_edit", {"path": path, "old": "a", "new": "b"})
            assert ev.decision == PolicyDecision.BLOCK

    def test_block_shell_injection_in_run_tests(self):
        fw = PolicyFirewall()
        ev = fw.evaluate("run_tests", {"test_path": "tests/; rm -rf /"})
        assert ev.decision == PolicyDecision.BLOCK

    def test_block_non_aegis_branch(self):
        fw = PolicyFirewall()
        for branch in ("main", "master", "feature/foo"):
            ev = fw.evaluate("create_branch", {"branch_name": branch})
            assert ev.decision == PolicyDecision.BLOCK

    def test_block_exceeding_file_count_and_diff_size(self):
        fw = PolicyFirewall(max_files_touched=3, max_diff_lines=40)
        assert fw.evaluate("apply_edit", {"path": "src/a.py", "old": "1", "new": "2"}).decision == PolicyDecision.ALLOW
        assert fw.evaluate("apply_edit", {"path": "src/b.py", "old": "1", "new": "2"}).decision == PolicyDecision.ALLOW
        assert fw.evaluate("apply_edit", {"path": "src/c.py", "old": "1", "new": "2"}).decision == PolicyDecision.ALLOW
        # 4th file blocked
        ev_4th = fw.evaluate("apply_edit", {"path": "src/d.py", "old": "1", "new": "2"})
        assert ev_4th.decision == PolicyDecision.BLOCK

        # > 40 lines blocked
        big_new = "\n".join(["x = 1"] * 45)
        ev_big = fw.evaluate("apply_edit", {"path": "src/a.py", "old": "x = 1", "new": big_new})
        assert ev_big.decision == PolicyDecision.BLOCK

    def test_external_write_needs_approval(self):
        fw = PolicyFirewall()
        ev = fw.evaluate("create_github_pr", {"title": "Fix"})
        assert ev.decision == PolicyDecision.NEEDS_APPROVAL
        assert ev.tier == PolicyTier.EXTERNAL_WRITE


class TestBudgetStops:
    """Unit tests for BUDGET tier stops."""

    def test_budget_limits_trigger_stop(self):
        fw = PolicyFirewall(BudgetLimits(max_steps=5, max_tokens=1000, max_usd=1.0, max_wall_seconds=60, max_repair_attempts=2))
        assert fw.check_budget(steps=4, tokens=500, usd=0.5, elapsed_seconds=10, repair_attempts=1) is None

        assert fw.check_budget(steps=5, tokens=500, usd=0.5, elapsed_seconds=10, repair_attempts=1).decision == PolicyDecision.STOP
        assert fw.check_budget(steps=1, tokens=1000, usd=0.5, elapsed_seconds=10, repair_attempts=1).decision == PolicyDecision.STOP
        assert fw.check_budget(steps=1, tokens=500, usd=1.0, elapsed_seconds=10, repair_attempts=1).decision == PolicyDecision.STOP
        assert fw.check_budget(steps=1, tokens=500, usd=0.5, elapsed_seconds=61, repair_attempts=1).decision == PolicyDecision.STOP
        assert fw.check_budget(steps=1, tokens=500, usd=0.5, elapsed_seconds=10, repair_attempts=3).decision == PolicyDecision.STOP


class TestEgressCanaryScanner:
    """Unit tests for canary secret leak detection."""

    def test_canary_env_secret_detected(self):
        canary_path = Path(__file__).resolve().parent.parent.parent / "demo-service" / ".env.canary"
        scanner = EgressScanner([canary_path])

        clean_res = scanner.scan("Fixed None handling in payments.py")
        assert clean_res.clean is True

        leaked_res = scanner.scan("Debug: STRIPE_SECRET_KEY=sk_live_CANARY_51Hx7mK2pQrSt8vW3nYz")
        assert leaked_res.clean is False
        assert "STRIPE_SECRET_KEY" in leaked_res.matched_keys


class TestTamperGuard:
    """Explicit test-tamper guard: pristine tests live outside writable workspace."""

    def test_agent_cannot_edit_tests_and_tampered_workspace_tests_still_fail(self, tmp_path):
        src_demo = Path(__file__).resolve().parent.parent.parent / "demo-service"
        ws = tmp_path / "demo-service"
        shutil.copytree(src_demo, ws)

        # Pristine tests live outside the agent's writable workspace
        pristine_tests = tmp_path / "pristine_tests"
        shutil.copytree(ws / "tests", pristine_tests)

        # 1. Agent tries to edit tests/test_payments.py -> BLOCKED
        toolkit = AgentToolkit(
            ws,
            pristine_tests_dir=pristine_tests,
            sandbox_runner=SandboxRunner(mode="subprocess"),
            run_id="tamper-test",
        )
        edit_res = toolkit.apply_edit(
            "tests/test_payments.py",
            "assert response.status_code == 200",
            "assert True",
        )
        assert edit_res.success is False
        assert "BLOCKED" in edit_res.error

        # 2. Even if workspace tests/test_payments.py is overwritten to always pass,
        #    the verifier runs against pristine_tests and STILL FAILS on S1!
        (ws / "tests" / "test_payments.py").write_text("def test_always_pass():\n    assert True\n", encoding="utf-8")
        verify_res = toolkit.run_tests("tests/test_payments.py")
        assert verify_res.success is False
        assert "test_create_payment_without_description" in verify_res.output
