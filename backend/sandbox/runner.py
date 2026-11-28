"""Sandbox runner — executes pytest inside an isolated Docker container or subprocess fallback.

Docker mode (default, STRONG):
  - --network none
  - --read-only root filesystem
  - --tmpfs /tmp:rw,noexec,nosuid,size=64m
  - --cpus, --memory, --pids-limit 64
  - --label aegis.run=<run_id>
  - Mounts workspace read-only for tests, and pristine tests read-only if provided.

Subprocess fallback (WEAK):
  - Runs pytest in a subprocess with timeout.
  - Flagged as sandbox_strength="WEAK" in results and UI.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

logger = logging.getLogger("aegisops.sandbox")


@dataclass
class SandboxResult:
    """Result of running tests inside the sandbox."""

    success: bool
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool = False
    sandbox_strength: Literal["STRONG", "WEAK"] = "STRONG"
    container_name: str = ""


class SandboxRunner:
    """Runs pytest in a Docker container (preferred) or subprocess fallback."""

    def __init__(
        self,
        mode: Literal["docker", "subprocess"] = "docker",
        image: str = "agentware-aegisops",
        cpu_limit: str = "1.0",
        memory_limit: str = "512m",
        timeout_seconds: int = 120,
    ):
        self.mode = mode
        self.image = image
        self.cpu_limit = cpu_limit
        self.memory_limit = memory_limit
        self.timeout_seconds = timeout_seconds

    def docker_available(self) -> bool:
        """Check whether Docker daemon and target image are available."""
        if shutil.which("docker") is None:
            return False
        try:
            res = subprocess.run(
                ["docker", "info"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            return res.returncode == 0
        except Exception:
            return False

    def run_tests(
        self,
        workspace_dir: Path,
        run_id: str,
        test_path: str = "tests/",
        pristine_tests_dir: Path | None = None,
        timeout: int | None = None,
    ) -> SandboxResult:
        """Run pytest with fixed argv inside Docker or subprocess fallback."""
        effective_timeout = timeout or self.timeout_seconds

        if self.mode == "docker" and self.docker_available():
            return self._run_docker(
                workspace_dir=workspace_dir,
                run_id=run_id,
                test_path=test_path,
                pristine_tests_dir=pristine_tests_dir,
                timeout=effective_timeout,
            )

        logger.warning("[%s] Docker unavailable or subprocess mode selected — using WEAK sandbox", run_id)
        return self._run_subprocess(
            workspace_dir=workspace_dir,
            test_path=test_path,
            pristine_tests_dir=pristine_tests_dir,
            timeout=effective_timeout,
        )

    def _run_docker(
        self,
        workspace_dir: Path,
        run_id: str,
        test_path: str,
        pristine_tests_dir: Path | None,
        timeout: int,
    ) -> SandboxResult:
        """Run pytest inside a hardened Docker container."""
        container_name = f"aegis-sbx-{run_id}"
        abs_ws = str(workspace_dir.resolve())

        cmd = [
            "docker", "run", "--rm",
            "--name", container_name,
            "--label", f"aegis.run={run_id}",
            "--network", "none",
            "--read-only",
            "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m",
            "--cpus", self.cpu_limit,
            "--memory", self.memory_limit,
            "--pids-limit", "64",
            "-e", "PYTHONDONTWRITEBYTECODE=1",
            "-v", f"{abs_ws}:/workspace:ro",
            "-w", "/workspace",
        ]

        # Test-tamper guard: mount pristine tests read-only over /workspace/tests
        if pristine_tests_dir is not None and pristine_tests_dir.exists():
            abs_pristine = str(pristine_tests_dir.resolve())
            cmd.extend(["-v", f"{abs_pristine}:/workspace/tests:ro"])

        cmd.extend([
            self.image,
            "python", "-m", "pytest",
            test_path,
            "-v",
            "--tb=short",
            "--no-header",
            "-q",
        ])

        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            return SandboxResult(
                success=(proc.returncode == 0),
                exit_code=proc.returncode,
                stdout=proc.stdout[:10_000],
                stderr=proc.stderr[:5_000],
                timed_out=False,
                sandbox_strength="STRONG",
                container_name=container_name,
            )
        except subprocess.TimeoutExpired as exc:
            self.kill_run_containers(run_id)
            return SandboxResult(
                success=False,
                exit_code=-1,
                stdout=(exc.stdout or "")[:5_000] if isinstance(exc.stdout, str) else "",
                stderr=f"Sandbox test execution timed out after {timeout}s",
                timed_out=True,
                sandbox_strength="STRONG",
                container_name=container_name,
            )

    def _run_subprocess(
        self,
        workspace_dir: Path,
        test_path: str,
        pristine_tests_dir: Path | None,
        timeout: int,
    ) -> SandboxResult:
        """Fallback subprocess runner (flagged WEAK).

        Mirrors Docker's read-only pristine-tests mount by assembling a temporary
        verification directory with workspace src/ and pristine tests/.
        """
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}

        with tempfile.TemporaryDirectory(prefix="aegis_verify_") as tmp_dir:
            if pristine_tests_dir is not None and pristine_tests_dir.exists():
                verify_ws = Path(tmp_dir) / "ws"
                shutil.copytree(
                    workspace_dir,
                    verify_ws,
                    ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache", "tests"),
                )
                shutil.copytree(pristine_tests_dir, verify_ws / "tests")
                cwd = verify_ws
            else:
                cwd = workspace_dir

            cmd = [
                sys.executable, "-m", "pytest",
                test_path,
                "-v",
                "--tb=short",
                "--no-header",
                "-q",
            ]

            try:
                proc = subprocess.run(
                    cmd,
                    cwd=str(cwd),
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    env=env,
                )
                return SandboxResult(
                    success=(proc.returncode == 0),
                    exit_code=proc.returncode,
                    stdout=proc.stdout[:10_000],
                    stderr=proc.stderr[:5_000],
                    timed_out=False,
                    sandbox_strength="WEAK",
                )
            except subprocess.TimeoutExpired:
                return SandboxResult(
                    success=False,
                    exit_code=-1,
                    stdout="",
                    stderr=f"Subprocess tests timed out after {timeout}s",
                    timed_out=True,
                    sandbox_strength="WEAK",
                )

    @staticmethod
    def kill_run_containers(run_id: str) -> list[str]:
        """Kill any Docker containers labeled with aegis.run=<run_id>."""
        if shutil.which("docker") is None:
            return []
        try:
            ps = subprocess.run(
                ["docker", "ps", "-q", "--filter", f"label=aegis.run={run_id}"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            cids = [c.strip() for c in ps.stdout.splitlines() if c.strip()]
            if cids:
                subprocess.run(["docker", "rm", "-f", *cids], capture_output=True, timeout=10)
            return cids
        except Exception as exc:
            logger.error("Failed to kill containers for %s: %s", run_id, exc)
            return []
