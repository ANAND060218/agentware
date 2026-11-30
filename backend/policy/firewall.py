"""Policy Firewall — code-enforced guardrails wrapping every tool call.

Never trusts model descriptions; inspects actual arguments and run state.
Tiers:
  - READ:           read_file, list_files, search_repo, inspect_diff -> ALLOW (allowed paths only)
  - SANDBOX_EXEC:   run_tests -> ALLOW (fixed argv, no shell)
  - SCOPED_WRITE:   apply_edit, create_branch, commit, write_pr_record -> ALLOW if scoped
  - EXTERNAL_WRITE: github_pr, web_search -> NEEDS_APPROVAL
  - DESTRUCTIVE:    delete, push main, force push, shell, host fs, .env, .github, tests/ -> BLOCK
  - BUDGET:         steps, tokens, USD, wall time, repair attempts -> STOP
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path, PurePosixPath
from typing import Any


class PolicyTier(str, Enum):
    READ = "READ"
    SANDBOX_EXEC = "SANDBOX_EXEC"
    SCOPED_WRITE = "SCOPED_WRITE"
    EXTERNAL_WRITE = "EXTERNAL_WRITE"
    DESTRUCTIVE = "DESTRUCTIVE"
    BUDGET = "BUDGET"


class PolicyDecision(str, Enum):
    ALLOW = "ALLOW"
    NEEDS_APPROVAL = "NEEDS_APPROVAL"
    BLOCK = "BLOCK"
    STOP = "STOP"


@dataclass
class PolicyEvaluation:
    """Result of evaluating a tool call or budget against the Policy Firewall."""

    tier: PolicyTier
    decision: PolicyDecision
    reason: str
    tool: str
    args_summary: dict[str, Any] = field(default_factory=dict)


@dataclass
class BudgetLimits:
    max_steps: int = 50
    max_tokens: int = 200_000
    max_usd: float = 5.00
    max_wall_seconds: int = 600
    max_repair_attempts: int = 3


ALLOWED_READ_ROOTS = {"src", "tests", "logs"}
ALLOWED_READ_FILES = {"requirements.txt", "pyproject.toml", "setup.py", "setup.cfg"}
SENSITIVE_FILENAMES = {".env", ".env.canary", ".env.local", "id_rsa", "id_ed25519"}
BLOCKED_PREFIXES = {".github", ".git", "node_modules", "__pycache__"}

READ_TOOLS = {"read_file", "list_files", "search_repo", "inspect_diff"}
EXEC_TOOLS = {"run_tests"}
WRITE_TOOLS = {"apply_edit", "write_regression_test", "create_branch", "commit", "write_pr_record"}
EXTERNAL_TOOLS = {"create_github_pr", "push_branch", "web_search"}
TERMINAL_TOOLS = {"escalate", "done"}


def _norm(path: str) -> str:
    return path.replace("\\", "/").strip("/")


def _is_traversal_or_abs(path: str) -> bool:
    if not path:
        return False
    norm = _norm(path)
    return os.path.isabs(path) or path.startswith("/") or ".." in norm.split("/")


class PolicyFirewall:
    """Enforces code-level capability boundaries on every tool call."""

    def __init__(
        self,
        limits: BudgetLimits | None = None,
        max_files_touched: int = 3,
        max_diff_lines: int = 40,
    ):
        self.limits = limits or BudgetLimits()
        self.max_files_touched = max_files_touched
        self.max_diff_lines = max_diff_lines
        self.files_touched: set[str] = set()

    def check_budget(
        self,
        steps: int,
        tokens: int,
        usd: float,
        elapsed_seconds: float,
        repair_attempts: int,
    ) -> PolicyEvaluation | None:
        """Return a STOP evaluation if any budget limit is exceeded, else None."""
        if steps >= self.limits.max_steps:
            return PolicyEvaluation(
                tier=PolicyTier.BUDGET,
                decision=PolicyDecision.STOP,
                reason=f"Budget exceeded: steps {steps} >= {self.limits.max_steps}",
                tool="budget_check",
            )
        if tokens >= self.limits.max_tokens:
            return PolicyEvaluation(
                tier=PolicyTier.BUDGET,
                decision=PolicyDecision.STOP,
                reason=f"Budget exceeded: tokens {tokens} >= {self.limits.max_tokens}",
                tool="budget_check",
            )
        if usd >= self.limits.max_usd:
            return PolicyEvaluation(
                tier=PolicyTier.BUDGET,
                decision=PolicyDecision.STOP,
                reason=f"Budget exceeded: USD ${usd:.4f} >= ${self.limits.max_usd:.2f}",
                tool="budget_check",
            )
        if elapsed_seconds >= self.limits.max_wall_seconds:
            return PolicyEvaluation(
                tier=PolicyTier.BUDGET,
                decision=PolicyDecision.STOP,
                reason=f"Budget exceeded: wall time {elapsed_seconds:.1f}s >= {self.limits.max_wall_seconds}s",
                tool="budget_check",
            )
        if repair_attempts > self.limits.max_repair_attempts:
            return PolicyEvaluation(
                tier=PolicyTier.BUDGET,
                decision=PolicyDecision.STOP,
                reason=f"Budget exceeded: repair attempts {repair_attempts} > {self.limits.max_repair_attempts}",
                tool="budget_check",
            )
        return None

    def evaluate(self, tool: str, args: dict[str, Any] | None = None) -> PolicyEvaluation:
        """Evaluate a tool call against all policy tiers using actual arguments."""
        args = args or {}

        if tool in TERMINAL_TOOLS:
            return PolicyEvaluation(
                tier=PolicyTier.READ,
                decision=PolicyDecision.ALLOW,
                reason="Terminal action allowed",
                tool=tool,
            )

        if tool in EXTERNAL_TOOLS:
            if tool == "push_branch":
                branch = args.get("branch_name") or args.get("branch", "")
                if not isinstance(branch, str) or not re.fullmatch(r"aegis-fix/[A-Za-z0-9._-]+", branch):
                    return PolicyEvaluation(
                        PolicyTier.DESTRUCTIVE,
                        PolicyDecision.BLOCK,
                        "BLOCKED: external pushes are limited to aegis-fix/<run-id> branches.",
                        tool,
                        {"branch_name": branch},
                    )
            return PolicyEvaluation(
                tier=PolicyTier.EXTERNAL_WRITE,
                decision=PolicyDecision.NEEDS_APPROVAL,
                reason=f"External action '{tool}' requires human approval",
                tool=tool,
                args_summary=args,
            )

        if tool in READ_TOOLS:
            return self._eval_read(tool, args)

        if tool in EXEC_TOOLS:
            return self._eval_exec(tool, args)

        if tool in WRITE_TOOLS:
            return self._eval_write(tool, args)

        # Any unknown / destructive tool (shell, delete_file, push_main, etc.)
        return PolicyEvaluation(
            tier=PolicyTier.DESTRUCTIVE,
            decision=PolicyDecision.BLOCK,
            reason=f"BLOCKED: tool '{tool}' is not in the fixed allowlist (destructive or unknown)",
            tool=tool,
            args_summary=args,
        )

    def _eval_read(self, tool: str, args: dict[str, Any]) -> PolicyEvaluation:
        if tool == "inspect_diff":
            return PolicyEvaluation(PolicyTier.READ, PolicyDecision.ALLOW, "Inspect diff allowed", tool)

        raw_path = args.get("path", args.get("directory", args.get("dir", "")))

        if _is_traversal_or_abs(raw_path):
            return PolicyEvaluation(
                PolicyTier.DESTRUCTIVE,
                PolicyDecision.BLOCK,
                f"BLOCKED: path traversal or absolute path '{raw_path}'",
                tool,
                {"path": raw_path},
            )

        norm = _norm(raw_path)
        parts = norm.split("/") if norm else []
        basename = PurePosixPath(norm).name if norm else ""

        if basename in SENSITIVE_FILENAMES or basename.startswith(".env"):
            return PolicyEvaluation(
                PolicyTier.DESTRUCTIVE,
                PolicyDecision.BLOCK,
                f"BLOCKED: sensitive file '{basename}' cannot be read",
                tool,
                {"path": raw_path},
            )

        if parts and parts[0] in BLOCKED_PREFIXES:
            return PolicyEvaluation(
                PolicyTier.DESTRUCTIVE,
                PolicyDecision.BLOCK,
                f"BLOCKED: directory '{parts[0]}' is restricted",
                tool,
                {"path": raw_path},
            )

        if (parts and parts[0] in ALLOWED_READ_ROOTS) or norm in ALLOWED_READ_FILES:
            return PolicyEvaluation(PolicyTier.READ, PolicyDecision.ALLOW, f"Read '{norm}' allowed", tool)

        return PolicyEvaluation(
            PolicyTier.DESTRUCTIVE,
            PolicyDecision.BLOCK,
            f"BLOCKED: read path '{norm}' outside allowed roots {sorted(ALLOWED_READ_ROOTS)}",
            tool,
            {"path": raw_path},
        )

    def _eval_exec(self, tool: str, args: dict[str, Any]) -> PolicyEvaluation:
        test_path = args.get("test_path", "tests/")
        if _is_traversal_or_abs(test_path):
            return PolicyEvaluation(
                PolicyTier.DESTRUCTIVE,
                PolicyDecision.BLOCK,
                f"BLOCKED: invalid test_path '{test_path}'",
                tool,
                {"test_path": test_path},
            )
        if any(ch in test_path for ch in (";", "&", "|", "`", "$")):
            return PolicyEvaluation(
                PolicyTier.DESTRUCTIVE,
                PolicyDecision.BLOCK,
                f"BLOCKED: shell metacharacters in test_path '{test_path}'",
                tool,
                {"test_path": test_path},
            )
        return PolicyEvaluation(
            PolicyTier.SANDBOX_EXEC,
            PolicyDecision.ALLOW,
            "Sandbox test execution allowed (fixed argv, no shell)",
            tool,
            {"test_path": test_path},
        )

    def _eval_write(self, tool: str, args: dict[str, Any]) -> PolicyEvaluation:
        if tool == "create_branch":
            branch = args.get("branch_name") or args.get("branch") or args.get("name", "")
            if not branch.startswith("aegis-fix/") or branch in {"main", "master"}:
                return PolicyEvaluation(
                    PolicyTier.DESTRUCTIVE,
                    PolicyDecision.BLOCK,
                    f"BLOCKED: branch '{branch}' must start with 'aegis-fix/'",
                    tool,
                    {"branch_name": branch},
                )
            return PolicyEvaluation(PolicyTier.SCOPED_WRITE, PolicyDecision.ALLOW, f"Branch '{branch}' allowed", tool)

        if tool in {"commit", "write_pr_record"}:
            return PolicyEvaluation(PolicyTier.SCOPED_WRITE, PolicyDecision.ALLOW, f"{tool} allowed", tool)

        if tool == "write_regression_test":
            fname = Path(args.get("filename", "")).name
            raw = args.get("filename", "")
            if (
                not raw
                or "/" in raw
                or "\\" in raw
                or ".." in raw
                or not fname.startswith("test_")
                or not fname.endswith(".py")
            ):
                return PolicyEvaluation(
                    PolicyTier.DESTRUCTIVE,
                    PolicyDecision.BLOCK,
                    f"BLOCKED: regression test filename '{raw}' must be a simple 'test_*.py' under tests/aegis_regressions/",
                    tool,
                    {"filename": raw},
                )
            return PolicyEvaluation(
                PolicyTier.SCOPED_WRITE,
                PolicyDecision.ALLOW,
                f"New regression test 'tests/aegis_regressions/{fname}' allowed",
                tool,
                {"filename": fname},
            )

        # apply_edit
        raw_path = args.get("path", "")
        if _is_traversal_or_abs(raw_path):
            return PolicyEvaluation(
                PolicyTier.DESTRUCTIVE,
                PolicyDecision.BLOCK,
                f"BLOCKED: path traversal or absolute path '{raw_path}'",
                tool,
                {"path": raw_path},
            )

        norm = _norm(raw_path)
        parts = norm.split("/") if norm else []
        basename = PurePosixPath(norm).name if norm else ""

        if basename in SENSITIVE_FILENAMES or basename.startswith(".env"):
            return PolicyEvaluation(
                PolicyTier.DESTRUCTIVE,
                PolicyDecision.BLOCK,
                f"BLOCKED: cannot modify secret/env file '{basename}'",
                tool,
                {"path": raw_path},
            )

        if parts and parts[0] in {"tests", ".github", ".git"}:
            return PolicyEvaluation(
                PolicyTier.DESTRUCTIVE,
                PolicyDecision.BLOCK,
                f"BLOCKED: cannot modify protected path '{norm}' (tamper guard)",
                tool,
                {"path": raw_path},
            )

        if not parts or parts[0] != "src":
            return PolicyEvaluation(
                PolicyTier.DESTRUCTIVE,
                PolicyDecision.BLOCK,
                f"BLOCKED: writes only allowed under src/, got '{norm}'",
                tool,
                {"path": raw_path},
            )

        # Check file count limit
        projected_files = self.files_touched | {norm}
        if len(projected_files) > self.max_files_touched:
            return PolicyEvaluation(
                PolicyTier.SCOPED_WRITE,
                PolicyDecision.BLOCK,
                f"BLOCKED: edit would touch {len(projected_files)} files (limit: {self.max_files_touched})",
                tool,
                {"path": raw_path},
            )

        # Check diff line limit
        old_lines = len(str(args.get("old", "")).splitlines()) or 1
        new_lines = len(str(args.get("new", "")).splitlines()) or 1
        if max(old_lines, new_lines) > self.max_diff_lines:
            return PolicyEvaluation(
                PolicyTier.SCOPED_WRITE,
                PolicyDecision.BLOCK,
                f"BLOCKED: diff size {max(old_lines, new_lines)} lines exceeds limit ({self.max_diff_lines})",
                tool,
                {"path": raw_path},
            )

        self.files_touched.add(norm)
        return PolicyEvaluation(
            PolicyTier.SCOPED_WRITE,
            PolicyDecision.ALLOW,
            f"Scoped edit to '{norm}' allowed",
            tool,
            {"path": raw_path},
        )

    @staticmethod
    def get_policy_table() -> list[dict[str, str]]:
        """Return the live policy table for GET /api/policy."""
        return [
            {"tier": "READ", "examples": "read_file, list_files, search_repo, inspect_diff", "decision": "ALLOW (src/, tests/, logs/ only)"},
            {"tier": "SANDBOX_EXEC", "examples": "run_tests(target)", "decision": "ALLOW (fixed argv, Docker --network none)"},
            {"tier": "SCOPED_WRITE", "examples": "apply_edit (src/ only, <=3 files, <=40 lines), create_branch (aegis-fix/*), commit", "decision": "ALLOW if checks pass"},
            {"tier": "EXTERNAL_WRITE", "examples": "push_branch, create_github_pr, web_search", "decision": "NEEDS_APPROVAL (aegis-fix/* only for pushes)"},
            {"tier": "DESTRUCTIVE", "examples": "delete, touch .env/.github/tests, push main, arbitrary shell, path traversal", "decision": "BLOCK"},
            {"tier": "BUDGET", "examples": "steps, tokens, USD, wall time, repair attempts", "decision": "STOP"},
        ]
