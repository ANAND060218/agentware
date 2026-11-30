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

import asyncio
import logging
import os
import signal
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
        volume: str = "",
        volume_root: Path | None = None,
    ):
        self.mode = mode
        self.image = image
        self.cpu_limit = cpu_limit
        self.memory_limit = memory_limit
        self.timeout_seconds = timeout_seconds
        # When the backend itself runs in a container, host bind paths are not
        # visible to the Docker daemon. A named volume mounted in both the
        # backend and the sandbox solves that without host path translation.
        self.volume = volume.strip()
        self.volume_root = Path(volume_root).resolve() if volume_root else None
        self._active_processes: dict[str, asyncio.subprocess.Process] = {}

    def _volume_relative(self, path: Path) -> str | None:
        if not self.volume or self.volume_root is None:
            return None
        try:
            return Path(path).resolve().relative_to(self.volume_root).as_posix()
        except ValueError:
            return None

    def _prepare_mount(
        self,
        workspace_dir: Path,
        run_id: str,
        pristine_tests_dir: Path | None,
    ) -> tuple[list[str], str, Path | None]:
        """Return (docker -v args, container workdir, cleanup path)."""
        rel = self._volume_relative(workspace_dir)
        if rel is not None:
            cleanup: Path | None = None
            if pristine_tests_dir is not None and pristine_tests_dir.exists():
                assert self.volume_root is not None
                verify = self.volume_root / "_verify" / run_id
                if verify.exists():
                    shutil.rmtree(verify, ignore_errors=True)
                shutil.copytree(
                    workspace_dir,
                    verify,
                    ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache", "tests"),
                )
                shutil.copytree(pristine_tests_dir, verify / "tests")
                rel = verify.relative_to(self.volume_root).as_posix()
                cleanup = verify
            return (["-v", f"{self.volume}:/workspaces:ro"], f"/workspaces/{rel}", cleanup)

        # Host bind mode (backend runs on the host).
        args = ["-v", f"{workspace_dir.resolve()}:/workspace:ro"]
        if pristine_tests_dir is not None and pristine_tests_dir.exists():
            args.extend(["-v", f"{pristine_tests_dir.resolve()}:/workspace/tests:ro"])
        return (args, "/workspace", None)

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

    async def run_tests_async(
        self,
        workspace_dir: Path,
        run_id: str,
        test_path: str = "tests/",
        pristine_tests_dir: Path | None = None,
        timeout: int | None = None,
    ) -> SandboxResult:
        """Run tests asynchronously so cancellation can terminate the process group."""
        effective_timeout = timeout or self.timeout_seconds
        if self.mode == "docker" and await self.docker_available_async():
            return await self._run_docker_async(
                workspace_dir=workspace_dir,
                run_id=run_id,
                test_path=test_path,
                pristine_tests_dir=pristine_tests_dir,
                timeout=effective_timeout,
            )

        logger.warning("[%s] Docker unavailable or subprocess mode selected — using WEAK sandbox", run_id)
        return await self._run_subprocess_async(
            workspace_dir=workspace_dir,
            run_id=run_id,
            test_path=test_path,
            pristine_tests_dir=pristine_tests_dir,
            timeout=effective_timeout,
        )

    async def docker_available_async(self) -> bool:
        """Check Docker availability without blocking the event loop."""
        if shutil.which("docker") is None:
            return False
        process: asyncio.subprocess.Process | None = None
        try:
            process = await asyncio.create_subprocess_exec(
                "docker",
                "info",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                return await asyncio.wait_for(process.wait(), timeout=5) == 0
            except asyncio.TimeoutError:
                await self._terminate_process(process)
                return False
        except asyncio.CancelledError:
            if process is not None:
                await asyncio.shield(self._terminate_process(process))
            raise
        except OSError:
            return False

    async def _run_docker_async(
        self,
        workspace_dir: Path,
        run_id: str,
        test_path: str,
        pristine_tests_dir: Path | None,
        timeout: int,
    ) -> SandboxResult:
        """Run tests inside a labeled, network-isolated Docker container."""
        container_name = f"aegis-sbx-{run_id}"
        mount_args, workdir, cleanup = self._prepare_mount(workspace_dir, run_id, pristine_tests_dir)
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
            *mount_args,
            "-w", workdir,
            self.image,
            "python", "-m", "pytest",
            test_path,
            "-v",
            "--tb=short",
            "--no-header",
            "-q",
            "-p", "no:cacheprovider",
        ]
        try:
            return await self._run_async_command(
                cmd,
                run_id=run_id,
                timeout=timeout,
                sandbox_strength="STRONG",
                container_name=container_name,
            )
        finally:
            if cleanup is not None:
                await asyncio.to_thread(shutil.rmtree, cleanup, True)

    async def _run_subprocess_async(
        self,
        workspace_dir: Path,
        run_id: str,
        test_path: str,
        pristine_tests_dir: Path | None,
        timeout: int,
    ) -> SandboxResult:
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        cwd = workspace_dir
        with tempfile.TemporaryDirectory(prefix="aegis_verify_") as tmp_dir:
            if pristine_tests_dir is not None and pristine_tests_dir.exists():
                verify_ws = Path(tmp_dir) / "ws"
                await asyncio.to_thread(
                    shutil.copytree,
                    workspace_dir,
                    verify_ws,
                    ignore=shutil.ignore_patterns(
                        ".git", "__pycache__", ".pytest_cache", "tests"
                    ),
                )
                await asyncio.to_thread(shutil.copytree, pristine_tests_dir, verify_ws / "tests")
                cwd = verify_ws

            cmd = [
                sys.executable, "-m", "pytest",
                test_path,
                "-v",
                "--tb=short",
                "--no-header",
                "-q",
            ]
            return await self._run_async_command(
                cmd,
                run_id=run_id,
                cwd=cwd,
                env=env,
                timeout=timeout,
                sandbox_strength="WEAK",
            )

    async def _run_async_command(
        self,
        cmd: list[str],
        run_id: str,
        timeout: int,
        sandbox_strength: Literal["STRONG", "WEAK"],
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        container_name: str = "",
    ) -> SandboxResult:
        process: asyncio.subprocess.Process | None = None
        communicate_task: asyncio.Task[tuple[bytes, bytes]] | None = None
        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=str(cwd) if cwd else None,
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=os.name == "posix",
            )
            self._active_processes[run_id] = process
            communicate_task = asyncio.create_task(process.communicate())
            try:
                stdout, stderr = await asyncio.wait_for(
                    asyncio.shield(communicate_task),
                    timeout=timeout,
                )
            except asyncio.TimeoutError:
                await self._terminate_process(process)
                if sandbox_strength == "STRONG":
                    await asyncio.shield(self.kill_run_containers_async(run_id))
                stdout, stderr = await communicate_task
                return SandboxResult(
                    success=False,
                    exit_code=-1,
                    stdout=stdout.decode("utf-8", errors="replace")[:5_000],
                    stderr=f"Test execution timed out after {timeout}s",
                    timed_out=True,
                    sandbox_strength=sandbox_strength,
                    container_name=container_name,
                )

            return SandboxResult(
                success=process.returncode == 0,
                exit_code=process.returncode or 0,
                stdout=stdout.decode("utf-8", errors="replace")[:10_000],
                stderr=stderr.decode("utf-8", errors="replace")[:5_000],
                sandbox_strength=sandbox_strength,
                container_name=container_name,
            )
        except asyncio.CancelledError:
            if process is not None:
                await asyncio.shield(self._terminate_process(process))
                if sandbox_strength == "STRONG":
                    await asyncio.shield(self.kill_run_containers_async(run_id))
                if communicate_task is not None:
                    try:
                        await asyncio.shield(communicate_task)
                    except (asyncio.CancelledError, OSError):
                        pass
            raise
        except OSError as exc:
            return SandboxResult(
                success=False,
                exit_code=-1,
                stdout="",
                stderr=f"Could not start test process: {exc}",
                sandbox_strength=sandbox_strength,
                container_name=container_name,
            )
        finally:
            self._active_processes.pop(run_id, None)

    @staticmethod
    async def _terminate_process(process: asyncio.subprocess.Process) -> None:
        if process.returncode is not None:
            return
        try:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGTERM)
            else:
                process.terminate()
        except ProcessLookupError:
            pass
        try:
            await asyncio.wait_for(process.wait(), timeout=1.0)
            return
        except asyncio.TimeoutError:
            pass
        try:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
        except ProcessLookupError:
            pass
        try:
            await asyncio.wait_for(process.wait(), timeout=1.0)
        except asyncio.TimeoutError:
            logger.error("Test process %s did not exit after forced termination", process.pid)

    @staticmethod
    async def kill_run_containers_async(run_id: str) -> list[str]:
        """Remove only Docker containers labeled with this run ID."""
        if shutil.which("docker") is None:
            return []
        process: asyncio.subprocess.Process | None = None
        try:
            process = await asyncio.create_subprocess_exec(
                "docker", "ps", "-q", "--filter", f"label=aegis.run={run_id}",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await asyncio.wait_for(process.communicate(), timeout=2.0)
            cids = [cid.strip() for cid in stdout.decode().splitlines() if cid.strip()]
            if not cids:
                return []
            process = await asyncio.create_subprocess_exec(
                "docker", "rm", "-f", *cids,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            return_code = await asyncio.wait_for(process.wait(), timeout=2.0)
            if return_code != 0:
                logger.error("Docker failed to remove containers for %s (exit %s)", run_id, return_code)
                return []
            return cids
        except asyncio.CancelledError:
            if process is not None:
                await asyncio.shield(SandboxRunner._terminate_process(process))
            raise
        except (OSError, asyncio.TimeoutError) as exc:
            logger.error("Failed to kill containers for %s: %s", run_id, exc)
            return []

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
        mount_args, workdir, cleanup = self._prepare_mount(workspace_dir, run_id, pristine_tests_dir)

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
            *mount_args,
            "-w", workdir,
            self.image,
            "python", "-m", "pytest",
            test_path,
            "-v",
            "--tb=short",
            "--no-header",
            "-q",
            "-p", "no:cacheprovider",
        ]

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
        finally:
            if cleanup is not None:
                shutil.rmtree(cleanup, ignore_errors=True)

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
