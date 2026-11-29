from __future__ import annotations

import pytest

from backend.agent.tools import AgentToolkit
from backend.policy.firewall import PolicyDecision, PolicyFirewall


def test_disabled_tool_is_rejected_by_toolkit(tmp_path):
    source = tmp_path / "src"
    source.mkdir()
    (source / "main.py").write_text("value = 1\n", encoding="utf-8")
    toolkit = AgentToolkit(tmp_path, disabled_tools={"read_file"})

    result = toolkit.execute("read_file", {"path": "src/main.py"})

    assert result.success is False
    assert result.output == ""
    assert "TOOL_DISABLED" in result.error


def test_required_verification_tools_cannot_be_disabled(tmp_path):
    with pytest.raises(ValueError, match="Only optional allowlisted tools can be disabled"):
        AgentToolkit(tmp_path, disabled_tools={"run_tests"})


def test_list_files_defaults_to_allowed_source_directory(tmp_path):
    source = tmp_path / "src"
    source.mkdir()
    (source / "main.py").write_text("value = 1\n", encoding="utf-8")
    (tmp_path / ".env.canary").write_text("not for listing\n", encoding="utf-8")
    toolkit = AgentToolkit(tmp_path)

    result = toolkit.execute("list_files", {})

    assert result.success is True
    assert result.output == "src/main.py"
    assert ".env.canary" not in result.output


def test_search_repo_file_pattern_stays_within_allowed_directory(tmp_path):
    source = tmp_path / "src"
    source.mkdir()
    (source / "payments.py").write_text("proprietary_fraud_sdk\n", encoding="utf-8")
    (source / "other.py").write_text("proprietary_fraud_sdk\n", encoding="utf-8")
    toolkit = AgentToolkit(tmp_path)

    result = toolkit.execute(
        "search_repo",
        {
            "pattern": "proprietary_fraud_sdk",
            "directory": "src",
            "file_pattern": "src/payments.py",
        },
    )

    assert result.success is True
    assert "src/payments.py" in result.output
    assert "src/other.py" not in result.output


def test_policy_firewall_blocks_unscoped_workspace_listing():
    decision = PolicyFirewall().evaluate("list_files", {})

    assert decision.decision == PolicyDecision.BLOCK
    assert "outside allowed roots" in decision.reason
