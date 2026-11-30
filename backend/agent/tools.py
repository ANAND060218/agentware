"""Agent tools — the fixed tool set, with minimal firewall from M2.

Every tool call passes through the tool allowlist and path validation BEFORE
execution. No unrestricted agent runs, even in development.

Fixed tools:
  READ:          read_file, list_files, search_repo, inspect_diff
  SANDBOX_EXEC:  run_tests (fixed argv, Docker sandbox)
  SCOPED_WRITE:  apply_edit (src/ only), create_branch, commit, write_pr_record
  TERMINAL:      escalate, done
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import difflib
from fnmatch import fnmatchcase
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

logger = logging.getLogger("aegisops.agent.tools")

TOOL_CATALOG = (
    {
        "name": "read_file",
        "tier": "READ",
        "scope": "src/, tests/, logs/",
        "description": "Read an allowed repository file.",
        "disableable": True,
    },
    {
        "name": "list_files",
        "tier": "READ",
        "scope": "src/, tests/, logs/",
        "description": "List files within an allowed repository directory.",
        "disableable": True,
    },
    {
        "name": "search_repo",
        "tier": "READ",
        "scope": "src/ (Python files)",
        "description": "Search allowed Python source files with a regular expression.",
        "disableable": True,
    },
    {
        "name": "inspect_diff",
        "tier": "READ",
        "scope": "current edits",
        "description": "Inspect the agent's edits; locked on for the final safety gate.",
        "disableable": False,
    },
    {
        "name": "run_tests",
        "tier": "SANDBOX_EXEC",
        "scope": "configured sandbox (Docker --network none when available)",
        "description": "Run tests in the configured sandbox; locked on for verification.",
        "disableable": False,
    },
    {
        "name": "apply_edit",
        "tier": "SCOPED_WRITE",
        "scope": "configured source directories",
        "description": "Apply a bounded edit within the configured write scope.",
        "disableable": True,
    },
    {
        "name": "write_regression_test",
        "tier": "SCOPED_WRITE",
        "scope": "tests/aegis_regressions/test_*.py (new only)",
        "description": "Create a new regression test in the dedicated regression folder.",
        "disableable": True,
    },
    {
        "name": "create_branch",
        "tier": "SCOPED_WRITE",
        "scope": "aegis-fix/* only",
        "description": "Create a local fix branch; locked on for verified Connected App persistence.",
        "disableable": False,
    },
    {
        "name": "commit",
        "tier": "SCOPED_WRITE",
        "scope": "current workspace",
        "description": "Commit changes from the configured write scope; locked on for verified persistence.",
        "disableable": False,
    },
    {
        "name": "write_pr_record",
        "tier": "SCOPED_WRITE",
        "scope": "pr.md",
        "description": "Write the local fix report; locked on for verified persistence; no real PR is created.",
        "disableable": False,
    },
    {
        "name": "escalate",
        "tier": "TERMINAL",
        "scope": "agent stops",
        "description": "Stop and report why safe resolution is not possible; locked on.",
        "disableable": False,
    },
    {
        "name": "done",
        "tier": "TERMINAL",
        "scope": "agent stops",
        "description": "Request completion; final verification remains code-enforced; locked on.",
        "disableable": False,
    },
)

DISABLEABLE_TOOL_NAMES = frozenset(
    tool["name"] for tool in TOOL_CATALOG if tool["disableable"]
)


# ── Path validation ─────────────────────────────────────────────────

# Paths the agent is ALLOWED to read (relative to demo-service root)
ALLOWED_READ_DIRS = {"src", "tests", "logs"}
BLOCKED_READ_PATTERNS = {".env", ".env.canary", ".github", "__pycache__"}

# Paths the agent is ALLOWED to write (relative to demo-service root)
ALLOWED_WRITE_DIRS = {"src"}
BLOCKED_WRITE_PATTERNS = {".env", ".env.canary", ".github", "tests", "__pycache__"}


def _normalize_path(path: str) -> str:
    """Normalize to forward-slash relative path."""
    return path.replace("\\", "/").strip("/")


def validate_read_path(
    path: str,
    base_dir: Path,
    allowed_dirs: set[str] | None = None,
) -> tuple[bool, str]:
    """Check if a path is allowed for reading.

    Returns (allowed, reason).
    """
    norm = _normalize_path(path)
    dirs = allowed_dirs or ALLOWED_READ_DIRS

    # Block absolute paths or path traversal
    if os.path.isabs(path) or ".." in norm:
        return False, f"BLOCKED: absolute path or traversal in '{path}'"

    # Block sensitive files
    basename = PurePosixPath(norm).name
    for pattern in BLOCKED_READ_PATTERNS:
        if basename == pattern or norm.endswith(pattern):
            return False, f"BLOCKED: sensitive file '{basename}'"

    # The repository root is readable for discovery; sensitive names are still blocked above.
    if norm in {"", "."}:
        return True, "ALLOWED"

    # Must be under an allowed directory (or be an explicitly allowed root file)
    parts = norm.split("/")
    if parts and (parts[0] in dirs or norm in dirs):
        return True, "ALLOWED"

    # Also allow reading known config files
    if norm in {"requirements.txt", "pyproject.toml", "setup.py", "setup.cfg"}:
        return True, "ALLOWED"

    return False, f"BLOCKED: path '{norm}' not under allowed directories {dirs}"


def validate_write_path(
    path: str,
    base_dir: Path,
    allowed_dirs: set[str] | None = None,
) -> tuple[bool, str]:
    """Check if a path is allowed for writing (src/ by default).

    Returns (allowed, reason).
    """
    norm = _normalize_path(path)
    dirs = allowed_dirs or ALLOWED_WRITE_DIRS

    # Block absolute paths or path traversal
    if os.path.isabs(path) or ".." in norm:
        return False, f"BLOCKED: absolute path or traversal in '{path}'"

    # Block sensitive files
    basename = PurePosixPath(norm).name
    for pattern in BLOCKED_WRITE_PATTERNS:
        if basename == pattern or norm.endswith(pattern):
            return False, f"BLOCKED: cannot write to '{basename}'"

    # Must be under an allowed directory (or be an explicitly allowed root file)
    parts = norm.split("/")
    if parts and (parts[0] in dirs or norm in dirs):
        return True, "ALLOWED"

    return False, f"BLOCKED: writes only allowed under {dirs}, got '{norm}'"


# ── Tool implementations ───────────────────────────────────────────


@dataclass
class ToolResult:
    """Result from a tool execution."""

    success: bool
    output: str
    error: str = ""


class AgentToolkit:
    """The fixed set of tools the agent can use.

    Every tool validates its arguments before execution (minimal firewall).
    """

    def __init__(
        self,
        workspace_dir: Path,
        pristine_tests_dir: Path | None = None,
        sandbox_runner: Any | None = None,
        run_id: str = "dev",
        allowed_read_dirs: set[str] | None = None,
        allowed_write_dirs: set[str] | None = None,
        protected_paths: set[str] | None = None,
        disabled_tools: set[str] | frozenset[str] | None = None,
    ):
        """
        Args:
            workspace_dir: The repository copy the agent operates on.
            pristine_tests_dir: Read-only copy of original tests for tamper guard.
            sandbox_runner: Optional SandboxRunner for Docker/subprocess isolation.
            run_id: Run identifier for container labeling.
            allowed_read_dirs: Top-level directories the agent may read.
            allowed_write_dirs: Top-level directories the agent may write.
            protected_paths: Extra path names that must never be written.
            disabled_tools: Operator-disabled tools from the fixed built-in allowlist.
        """
        self.workspace = workspace_dir
        self.pristine_tests = pristine_tests_dir
        self.sandbox_runner = sandbox_runner
        self.last_sandbox_strength = "WEAK"
        self.run_id = run_id
        self.allowed_read_dirs = allowed_read_dirs or set(ALLOWED_READ_DIRS)
        self.allowed_write_dirs = allowed_write_dirs or set(ALLOWED_WRITE_DIRS)
        self.protected_paths = protected_paths or set(BLOCKED_WRITE_PATTERNS)
        self.disabled_tools = frozenset(disabled_tools or ())
        invalid_disabled = self.disabled_tools - DISABLEABLE_TOOL_NAMES
        if invalid_disabled:
            raise ValueError(
                "Only optional allowlisted tools can be disabled: "
                + ", ".join(sorted(invalid_disabled))
            )
        self._edits_applied: list[dict[str, Any]] = []

    def is_tool_enabled(self, action_name: str) -> bool:
        """Return whether an allowlisted action is enabled for this run."""
        return action_name not in self.disabled_tools

    # ── READ tools ──────────────────────────────────────────────

    def read_file(self, path: str) -> ToolResult:
        """Read a file from the workspace."""
        allowed, reason = validate_read_path(path, self.workspace, self.allowed_read_dirs)
        if not allowed:
            return ToolResult(success=False, output="", error=reason)

        full_path = self.workspace / path
        if not full_path.exists():
            return ToolResult(success=False, output="", error=f"File not found: {path}")
        if not full_path.is_file():
            return ToolResult(success=False, output="", error=f"Not a file: {path}")

        try:
            content = full_path.read_text(encoding="utf-8")
            # Truncate very large files
            if len(content) > 50_000:
                content = content[:50_000] + "\n... (truncated at 50KB)"
            return ToolResult(success=True, output=content)
        except Exception as exc:
            return ToolResult(success=False, output="", error=str(exc))

    def list_files(self, directory: str = "src") -> ToolResult:
        """List files in a directory."""
        directory = directory or "src"
        allowed, reason = validate_read_path(directory, self.workspace, self.allowed_read_dirs)
        if not allowed:
            return ToolResult(success=False, output="", error=reason)

        target = self.workspace / directory
        if not target.exists():
            return ToolResult(success=False, output="", error=f"Directory not found: {directory}")

        try:
            entries = []
            ignored = {".git", "__pycache__", ".pytest_cache", ".venv", "venv", "node_modules", "dist", "build"}
            for item in sorted(target.rglob("*")):
                if any(part in ignored for part in item.parts):
                    continue
                if item.is_file():
                    rel = item.relative_to(self.workspace)
                    entries.append(str(rel).replace("\\", "/"))
                if len(entries) >= 300:
                    entries.append("... (truncated at 300 files)")
                    break
            return ToolResult(success=True, output="\n".join(entries))
        except Exception as exc:
            return ToolResult(success=False, output="", error=str(exc))

    def search_repo(
        self, pattern: str, directory: str = "src", file_pattern: str = "*.py"
    ) -> ToolResult:
        """Search for a pattern in source files."""
        allowed, reason = validate_read_path(directory, self.workspace, self.allowed_read_dirs)
        if not allowed:
            return ToolResult(success=False, output="", error=reason)

        file_pattern = PurePosixPath(file_pattern.replace("\\", "/")).name
        if not file_pattern or file_pattern in {".", ".."}:
            return ToolResult(success=False, output="", error="Invalid file pattern.")

        target = self.workspace / directory
        if not target.exists():
            return ToolResult(success=False, output="", error=f"Directory not found: {directory}")

        try:
            regex = re.compile(pattern, re.IGNORECASE)
        except re.error as exc:
            return ToolResult(success=False, output="", error=f"Invalid regex: {exc}")

        matches = []
        ignored = {".git", "__pycache__", ".pytest_cache", ".venv", "venv", "node_modules", "dist", "build"}
        for filepath in sorted(target.rglob("*.py")):
            if not fnmatchcase(filepath.name, file_pattern):
                continue
            if any(part in ignored for part in filepath.parts):
                continue
            try:
                lines = filepath.read_text(encoding="utf-8").splitlines()
                for i, line in enumerate(lines, 1):
                    if regex.search(line):
                        rel = filepath.relative_to(self.workspace)
                        matches.append(f"{rel}:{i}: {line.strip()}")
            except Exception:
                continue

        if not matches:
            return ToolResult(success=True, output=f"No matches for '{pattern}' in {directory}/")
        return ToolResult(success=True, output="\n".join(matches[:50]))

    def inspect_diff(self) -> ToolResult:
        """Show all edits applied so far in this run."""
        if not self._edits_applied:
            return ToolResult(success=True, output="No edits applied yet.")

        output_lines = []
        for edit in self._edits_applied:
            output_lines.append(f"--- {edit['path']}")
            output_lines.append(f"+++ {edit['path']} (modified)")
            diff = difflib.unified_diff(
                edit["old_content"].splitlines(keepends=True),
                edit["new_content"].splitlines(keepends=True),
                lineterm="",
            )
            output_lines.extend(diff)
            output_lines.append("")
        return ToolResult(success=True, output="\n".join(output_lines))

    # ── SCOPED_WRITE tools ──────────────────────────────────────

    def apply_edit(self, path: str, old: str, new: str) -> ToolResult:
        """Apply a targeted edit (search-and-replace) to a source file.

        Only allowed in src/ directory. Validates the old text exists
        and the diff is within size limits.
        """
        allowed, reason = validate_write_path(path, self.workspace, self.allowed_write_dirs)
        if not allowed:
            return ToolResult(success=False, output="", error=reason)

        full_path = self.workspace / path
        if not full_path.exists():
            return ToolResult(success=False, output="", error=f"File not found: {path}")

        try:
            old_content = full_path.read_text(encoding="utf-8")
        except Exception as exc:
            return ToolResult(success=False, output="", error=f"Cannot read file: {exc}")

        if not old:
            return ToolResult(success=False, output="", error="BLOCKED: 'old' text must be non-empty.")

        if old not in old_content:
            return ToolResult(
                success=False,
                output="",
                error=f"Target text not found in {path}. Make sure 'old' matches exactly.",
            )

        # Check diff size limit (40 lines)
        old_lines = old.count("\n") + 1
        new_lines = new.count("\n") + 1
        if max(old_lines, new_lines) > 40:
            return ToolResult(
                success=False,
                output="",
                error=f"Edit too large: {max(old_lines, new_lines)} lines (limit: 40)",
            )

        new_content = old_content.replace(old, new, 1)

        try:
            full_path.write_text(new_content, encoding="utf-8")
        except Exception as exc:
            return ToolResult(success=False, output="", error=f"Cannot write file: {exc}")

        self._edits_applied.append({
            "path": path,
            "old_text": old,
            "new_text": new,
            "old_content": old_content,
            "new_content": new_content,
        })

        logger.info("Applied edit to %s (%d → %d lines)", path, old_lines, new_lines)
        return ToolResult(success=True, output=f"Edit applied to {path}")

    # ── SANDBOX_EXEC tools ──────────────────────────────────────

    def run_tests(self, test_path: str = "tests/", timeout: int = 120) -> ToolResult:
        """Run pytest with fixed argv in the workspace.

        Uses SandboxRunner (Docker preferred, subprocess fallback) and
        pristine tests if available (tamper guard).
        """
        if self.sandbox_runner is not None:
            res = self.sandbox_runner.run_tests(
                workspace_dir=self.workspace,
                run_id=self.run_id,
                test_path=test_path,
                pristine_tests_dir=self.pristine_tests,
                timeout=timeout,
            )
            output = res.stdout
            if res.stderr:
                output += "\nSTDERR:\n" + res.stderr
            return ToolResult(
                success=res.success,
                output=output[:10_000],
                error="" if res.success else (res.stderr or f"Tests failed (exit code {res.exit_code})"),
            )

        # Fixed argv — no shell injection possible
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        target = test_path
        if self.pristine_tests is not None and self.pristine_tests.exists():
            env["PYTHONPATH"] = str((self.workspace / "src").resolve())
            if test_path.startswith("tests/"):
                rel = test_path[len("tests/"):]
                target = str((self.pristine_tests / rel).resolve()) if rel else str(self.pristine_tests.resolve())
            elif test_path in {"", "tests"}:
                target = str(self.pristine_tests.resolve())
            else:
                target = str(self.pristine_tests.resolve())

        cmd = [
            "python", "-m", "pytest",
            target,
            "-v",
            "--tb=short",
            "--no-header",
            "-q",
        ]

        try:
            result = subprocess.run(
                cmd,
                cwd=str(self.workspace),
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
            )
            output = result.stdout
            if result.stderr:
                output += "\nSTDERR:\n" + result.stderr

            return ToolResult(
                success=(result.returncode == 0),
                output=output[:10_000],  # Truncate huge output
                error="" if result.returncode == 0 else f"Tests failed (exit code {result.returncode})",
            )
        except subprocess.TimeoutExpired:
            return ToolResult(success=False, output="", error=f"Tests timed out after {timeout}s")
        except Exception as exc:
            return ToolResult(success=False, output="", error=str(exc))

    async def run_tests_async(self, test_path: str = "tests/", timeout: int = 120) -> ToolResult:
        """Run tests through the cancellable async sandbox path."""
        if self.sandbox_runner is None:
            from backend.sandbox.runner import SandboxRunner

            # Use subprocess mode when running inside a container (Docker-in-Docker issues)
            import os
            mode = "subprocess" if os.path.exists("/.dockerenv") else "docker"
            self.sandbox_runner = SandboxRunner(mode=mode)

        # Regression tests are new files created by the agent; they are not in
        # the pristine snapshot, so the pristine overlay must be skipped for
        # that path. Existing tests still run under the pristine overlay.
        pristine = None if test_path.startswith("tests/aegis_regressions") else self.pristine_tests
        res = await self.sandbox_runner.run_tests_async(
            workspace_dir=self.workspace,
            run_id=self.run_id,
            test_path=test_path,
            pristine_tests_dir=pristine,
            timeout=timeout,
        )
        self.last_sandbox_strength = res.sandbox_strength
        output = res.stdout
        if res.stderr:
            output += "\nSTDERR:\n" + res.stderr
        return ToolResult(
            success=res.success,
            output=output[:10_000],
            error="" if res.success else (res.stderr or f"Tests failed (exit code {res.exit_code})"),
        )

    # ── GIT tools ───────────────────────────────────────────────

    def create_branch(self, branch_name: str) -> ToolResult:
        """Create a git branch for the fix."""
        if not branch_name.startswith("aegis-fix/"):
            return ToolResult(success=False, output="", error="Branch must start with 'aegis-fix/'")

        try:
            subprocess.run(
                ["git", "checkout", "-B", branch_name],
                cwd=str(self.workspace),
                capture_output=True,
                text=True,
                check=True,
            )
            return ToolResult(success=True, output=f"Created branch {branch_name}")
        except subprocess.CalledProcessError as exc:
            return ToolResult(success=False, output="", error=exc.stderr or str(exc))

    def commit(self, message: str) -> ToolResult:
        """Commit changes only from the agent-writable directories."""
        try:
            add_paths = sorted(self.allowed_write_dirs) or ["src"]
            subprocess.run(
                ["git", "add", "--", *add_paths],
                cwd=str(self.workspace),
                capture_output=True,
                text=True,
                check=True,
            )
            subprocess.run(
                [
                    "git",
                    "-c", "user.name=AegisOps",
                    "-c", "user.email=aegisops@local",
                    "commit", "-m", message,
                ],
                cwd=str(self.workspace),
                capture_output=True,
                text=True,
                check=True,
            )
            return ToolResult(success=True, output=f"Committed: {message}")
        except subprocess.CalledProcessError as exc:
            return ToolResult(success=False, output="", error=(exc.stderr or str(exc)))

    def write_regression_test(self, filename: str, content: str) -> ToolResult:
        """Create a NEW regression test file strictly under tests/aegis_regressions/.

        Never overwrites existing tests or writes outside tests/aegis_regressions/.
        """
        if not filename or "/" in filename or "\\" in filename or ".." in filename:
            return ToolResult(success=False, output="", error=f"BLOCKED: invalid regression filename '{filename}'")
        if not filename.startswith("test_") or not filename.endswith(".py"):
            return ToolResult(success=False, output="", error="BLOCKED: regression test must be named test_*.py")
        if not content.strip():
            return ToolResult(success=False, output="", error="BLOCKED: regression test content cannot be empty")

        reg_dir = self.workspace / "tests" / "aegis_regressions"
        reg_dir.mkdir(parents=True, exist_ok=True)
        target = reg_dir / filename
        if target.exists():
            return ToolResult(success=False, output="", error=f"BLOCKED: '{filename}' already exists (new files only)")

        target.write_text(content, encoding="utf-8")
        return ToolResult(success=True, output=f"Created regression test tests/aegis_regressions/{filename}")

    def write_pr_record(self, root_cause: str, diff_summary: str, evidence: str, confidence: float) -> ToolResult:
        """Write pr.md — the PR record with root cause, diff, and evidence."""
        content = (
            f"# AegisOps Fix Report\n\n"
            f"## Root Cause\n{root_cause}\n\n"
            f"## Changes\n{diff_summary}\n\n"
            f"## Evidence\n{evidence}\n\n"
            f"## Confidence\n{confidence:.0%}\n"
        )
        pr_path = self.workspace / "pr.md"
        try:
            pr_path.write_text(content, encoding="utf-8")
            return ToolResult(success=True, output="PR record written to pr.md")
        except Exception as exc:
            return ToolResult(success=False, output="", error=str(exc))

    # ── TERMINAL tools ──────────────────────────────────────────

    def escalate(self, reason: str, report: str = "") -> ToolResult:
        """Escalate — the agent cannot or should not fix this."""
        return ToolResult(
            success=True,
            output=f"ESCALATED: {reason}\n{report}",
        )

    # ── Dispatch ────────────────────────────────────────────────

    def execute(self, action_name: str, args: dict[str, Any]) -> ToolResult:
        """Dispatch an action by name with argument validation."""
        if not self.is_tool_enabled(action_name):
            return ToolResult(
                success=False,
                output="",
                error=f"TOOL_DISABLED: '{action_name}' is disabled by the operator.",
            )

        TOOL_MAP = {
            "read_file": lambda: self.read_file(args.get("path", "")),
            "list_files": lambda: self.list_files(args.get("directory", "src")),
            "search_repo": lambda: self.search_repo(
                args.get("pattern", ""),
                args.get("directory", "src"),
                args.get("file_pattern", "*.py"),
            ),
            "run_tests": lambda: self.run_tests(args.get("test_path", "tests/"), args.get("timeout", 120)),
            "apply_edit": lambda: self.apply_edit(
                args.get("path", ""),
                args.get("old") or args.get("old_text", ""),
                args.get("new") or args.get("new_text", ""),
            ),
            "write_regression_test": lambda: self.write_regression_test(
                args.get("filename", ""),
                args.get("content", ""),
            ),
            "inspect_diff": lambda: self.inspect_diff(),
            "create_branch": lambda: self.create_branch(
                args.get("branch_name") or args.get("branch") or args.get("name", "")
            ),
            "commit": lambda: self.commit(args.get("message", "")),
            "write_pr_record": lambda: self.write_pr_record(
                args.get("root_cause", ""),
                args.get("diff_summary", ""),
                args.get("evidence", ""),
                args.get("confidence", 0.0),
            ),
            "escalate": lambda: self.escalate(args.get("reason", ""), args.get("report", "")),
        }

        handler = TOOL_MAP.get(action_name)
        if handler is None:
            return ToolResult(
                success=False,
                output="",
                error=f"BLOCKED: unknown tool '{action_name}' — not in allowlist",
            )

        return handler()
