from __future__ import annotations

import json

from backend.agent.tools import AgentToolkit
from backend.llm.protocol import JSONActionProtocol
from backend.policy.firewall import PolicyDecision, PolicyFirewall


def parse_action(action: dict):
    parsed, error = JSONActionProtocol.parse(json.dumps(action))
    assert error is None
    assert parsed is not None
    return parsed


def test_read_file_alias_is_normalized_before_tool_dispatch():
    action = parse_action({
        "action": "read_file",
        "reasoning": "Read the source file.",
        "args": {"file_path": "src/payments.py"},
    })

    assert action.args == {"path": "src/payments.py"}


def test_normalized_file_path_is_the_same_path_checked_by_policy_and_tool(tmp_path):
    source = tmp_path / "src"
    source.mkdir()
    (source / "payments.py").write_text("value = 1\n", encoding="utf-8")
    action = parse_action({
        "action": "read_file",
        "reasoning": "Read the source file.",
        "args": {"file_path": "src/payments.py"},
    })

    decision = PolicyFirewall().evaluate(action.action.value, action.args)
    result = AgentToolkit(tmp_path).execute(action.action.value, action.args)

    assert decision.decision == PolicyDecision.ALLOW
    assert result.success is True
    assert result.output == "value = 1\n"


def test_list_files_path_alias_is_scoped_and_defaults_to_source():
    action = parse_action({
        "action": "list_files",
        "reasoning": "List the requested tests directory.",
        "args": {"path": "tests/"},
    })

    assert action.args == {"directory": "tests/"}
    assert parse_action({
        "action": "list_files",
        "reasoning": "List source files.",
        "args": {},
    }).args == {"directory": "src"}


def test_normalized_list_path_is_the_same_path_checked_and_listed(tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_app.py").write_text("def test_app(): pass\n", encoding="utf-8")
    (tmp_path / ".env.canary").write_text("not for listing\n", encoding="utf-8")
    action = parse_action({
        "action": "list_files",
        "reasoning": "List tests.",
        "args": {"path": "tests/"},
    })

    decision = PolicyFirewall().evaluate(action.action.value, action.args)
    result = AgentToolkit(tmp_path).execute(action.action.value, action.args)

    assert decision.decision == PolicyDecision.ALLOW
    assert result.success is True
    assert result.output == "tests/test_app.py"


def test_search_repo_aliases_are_normalized():
    action = parse_action({
        "action": "search_repo",
        "reasoning": "Search the named Python module.",
        "args": {"query": "proprietary_fraud_sdk", "file_pattern": "src/payments.py"},
    })

    assert action.args == {
        "pattern": "proprietary_fraud_sdk",
        "directory": "src",
        "file_pattern": "src/payments.py",
    }


def test_unknown_and_conflicting_arguments_are_rejected_loudly():
    unknown, unknown_error = JSONActionProtocol.parse(json.dumps({
        "action": "read_file",
        "reasoning": "Read a file.",
        "args": {"path": "src/main.py", "workspace": "."},
    }))
    conflict, conflict_error = JSONActionProtocol.parse(json.dumps({
        "action": "read_file",
        "reasoning": "Read a file.",
        "args": {"path": "src/main.py", "file_path": "tests/test_main.py"},
    }))

    assert unknown is None
    assert unknown_error is not None and "Unknown argument" in unknown_error
    assert conflict is None
    assert conflict_error is not None and "Conflicting values" in conflict_error


def test_missing_required_and_invalid_argument_types_are_rejected_loudly():
    missing, missing_error = JSONActionProtocol.parse(json.dumps({
        "action": "read_file",
        "reasoning": "Read a file.",
        "args": {},
    }))
    invalid_type, type_error = JSONActionProtocol.parse(json.dumps({
        "action": "list_files",
        "reasoning": "List a directory.",
        "args": {"path": ["src"]},
    }))

    assert missing is None
    assert missing_error is not None and "Missing required argument" in missing_error
    assert invalid_type is None
    assert type_error is not None and "must be a string" in type_error
