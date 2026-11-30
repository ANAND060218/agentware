"""Tier A Watch Mode for external local Python repositories.

Never modifies the user's source working tree:
- Reads .aegis.yml (or auto-detects pytest; refuses otherwise)
- Polls git HEAD, ignoring aegis-fix/* branches, with per-SHA dedupe + cooldown
- Runs tests on a COPY of the repo inside the sandbox; if failing, starts
  the same AegisOps engine on the copy and writes a branch + .patch file.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

import yaml

logger = logging.getLogger("aegisops.monitoring.repo_watcher")


@dataclass
class RepoConfig:
    repo_path: Path
    test_command: str = "pytest"
    writable_dirs: list[str] = field(default_factory=lambda: ["src"])
    protected_paths: list[str] = field(default_factory=lambda: [".env", "tests", ".github"])


def load_repo_config(repo_path: Path) -> RepoConfig:
    """Load .aegis.yml or auto-detect Python repo structure."""
    rp = Path(repo_path).resolve()
    if not rp.is_dir():
        raise ValueError(f"Repository path does not exist: {rp}")

    cfg_file = rp / ".aegis.yml"
    if cfg_file.exists():
        data = yaml.safe_load(cfg_file.read_text(encoding="utf-8")) or {}
        test_cmd = str(data.get("test_command", "pytest")).strip()
        if "pytest" not in test_cmd:
            raise ValueError(f"Unsupported test_command '{test_cmd}': only Python/pytest is supported.")
        return RepoConfig(
            repo_path=rp,
            test_command=test_cmd,
            writable_dirs=list(data.get("writable_dirs", ["src"])),
            protected_paths=list(data.get("protected_paths", [".env", "tests", ".github"])),
        )

    # Auto-detect Python repo structure
    # Look for any Python files and common test patterns
    has_python = any(rp.glob("*.py")) or any(rp.rglob("*.py"))
    
    if not has_python:
        raise ValueError(
            f"UNSUPPORTED_REPO: No Python files detected in {rp}. "
            f"This prototype only supports Python repositories."
        )
    
    # Auto-detect test command based on what exists
    if (rp / "tests").is_dir():
        test_cmd = "python -m pytest tests/ -q --tb=short"
    elif (rp / "test").is_dir():
        test_cmd = "python -m pytest test/ -q --tb=short"
    elif any(rp.glob("test_*.py")):
        test_cmd = "python -m pytest test_*.py -q --tb=short"
    elif any(rp.glob("*_test.py")):
        test_cmd = "python -m pytest *_test.py -q --tb=short"
    elif (rp / "pytest.ini").exists() or (rp / "pyproject.toml").exists():
        test_cmd = "python -m pytest -q --tb=short"
    else:
        # No tests found - use compileall as basic check
        test_cmd = "python -m compileall ."
    
    # Return auto-detected config
    return RepoConfig(
        repo_path=rp,
        test_command=test_cmd,
        writable_dirs=["src", "."],
        protected_paths=[".env", ".git", "__pycache__", ".venv"],
    )


def get_git_head(repo_path: Path) -> tuple[str, str]:
    """Return (commit_sha, branch_name) for repo_path, or ('', '') if not a git repo."""
    try:
        sha = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=str(repo_path), stderr=subprocess.DEVNULL, text=True
        ).strip()
        branch = subprocess.check_output(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=str(repo_path), stderr=subprocess.DEVNULL, text=True
        ).strip()
        return sha, branch
    except Exception:
        return "", ""


class RepoWatcher:
    """Polls a local repository's HEAD and triggers AegisOps on failing commits."""

    def __init__(
        self,
        config: RepoConfig,
        on_failing_commit: Callable[[RepoConfig, str, str], Awaitable[str]] | None = None,
        cooldown_seconds: float = 30.0,
        max_attempts_per_sha: int = 1,
        poll_interval: float = 2.0,
    ):
        self.config = config
        self.on_failing_commit = on_failing_commit
        self.cooldown_seconds = cooldown_seconds
        self.max_attempts_per_sha = max_attempts_per_sha
        self.poll_interval = poll_interval

        self.attempts_by_sha: dict[str, int] = {}
        self.last_trigger_ts: float = 0.0
        self.last_sha: str = ""
        self.last_status: str = "IDLE"
        self._running: bool = False

    def should_process(self, sha: str, branch: str, now: float | None = None) -> tuple[bool, str]:
        """Loop-protection & deduplication check."""
        ts = now if now is not None else time.time()
        if branch.startswith("aegis-fix/"):
            return False, f"Ignored AegisOps branch '{branch}' (loop protection)"
        if not sha:
            return False, "No git HEAD SHA"
        if self.attempts_by_sha.get(sha, 0) >= self.max_attempts_per_sha:
            return False, f"SHA {sha[:8]} already processed ({self.attempts_by_sha[sha]} attempt(s))"
        if ts - self.last_trigger_ts < self.cooldown_seconds:
            return False, "Cooldown active"
        return True, "OK"

    async def check_once(self) -> str | None:
        """Check HEAD once; if tests fail on a copy, trigger on_failing_commit."""
        sha, branch = get_git_head(self.config.repo_path)
        if not sha:
            sha = f"worktree-{int(self.config.repo_path.stat().st_mtime)}"
            branch = "local"

        ok, reason = self.should_process(sha, branch)
        if not ok:
            return None

        self.last_sha = sha
        self.attempts_by_sha[sha] = self.attempts_by_sha.get(sha, 0) + 1
        self.last_trigger_ts = time.time()

        # Run tests in a COPY of the repo (never touch source working tree)
        with tempfile.TemporaryDirectory(prefix="aegis_watch_probe_") as tmp:
            copy_dir = Path(tmp) / "repo"
            shutil.copytree(self.config.repo_path, copy_dir, ignore=shutil.ignore_patterns(".git", "__pycache__", ".venv"))
            
            # Use the configured test command, or auto-detect
            test_cmd = self.config.test_command
            if test_cmd == "pytest":
                # Auto-detect test location
                if (copy_dir / "tests").is_dir():
                    test_cmd = "python -m pytest tests/ -q --tb=short"
                elif (copy_dir / "test").is_dir():
                    test_cmd = "python -m pytest test/ -q --tb=short"
                elif any(copy_dir.glob("test_*.py")):
                    test_cmd = "python -m pytest test_*.py -q --tb=short"
                elif any(copy_dir.glob("*_test.py")):
                    test_cmd = "python -m pytest *_test.py -q --tb=short"
                else:
                    # No tests found - use compileall as basic check
                    test_cmd = "python -m compileall ."
            
            # Run the test command
            proc = subprocess.run(
                test_cmd.split(),
                cwd=str(copy_dir),
                capture_output=True,
                text=True,
                timeout=60,
            )
            if proc.returncode == 0:
                self.last_status = f"GREEN ({sha[:8]})"
                return None

            self.last_status = f"FAILING ({sha[:8]}) -> triggered"
            if self.on_failing_commit is not None:
                return await self.on_failing_commit(self.config, sha, proc.stdout + "\n" + proc.stderr)
            return f"triggered:{sha[:8]}"

    async def run_forever(self) -> None:
        self._running = True
        while self._running:
            try:
                await self.check_once()
            except Exception as exc:
                logger.error("RepoWatcher error: %s", exc)
                self.last_status = f"ERROR: {exc}"
            await asyncio.sleep(self.poll_interval)

    def stop(self) -> None:
        self._running = False
