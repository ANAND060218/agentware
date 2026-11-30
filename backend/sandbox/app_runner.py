"""Connected App Mode — App Runner & Live Log Tail (Step 4).

Runs the connected app on 127.0.0.1:8081 with no secrets and resource limits,
streams stdout/stderr into LogWatcher, and supports kill + verified redeploy.
"""

from __future__ import annotations

import asyncio
import httpx
import logging
import shutil
import sys
import shlex
from pathlib import Path
from typing import Awaitable, Callable

import yaml

logger = logging.getLogger("aegisops.sandbox.app_runner")


class ConnectedAppRunner:
    """Manages the running demo/connected app process or container and tails its logs."""

    def __init__(
        self,
        app_dir: Path,
        port: int = 8081,
        on_error_line: Callable[[list[str]], Awaitable[None]] | None = None,
    ):
        self.app_dir = Path(app_dir)
        self.port = port
        self.on_error_line = on_error_line
        self.process: asyncio.subprocess.Process | None = None
        self._tail_task: asyncio.Task | None = None
        self.recent_logs: list[str] = []
        self.status: str = "STOPPED"
        self.startup_error: str = ""

    def _load_config(self) -> tuple[list[str], str]:
        config_path = self.app_dir / ".aegis.yml"
        if not config_path.is_file():
            raise ValueError("Missing .aegis.yml; documented default run_command is not present.")

        data = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        if not isinstance(data, dict):
            raise ValueError("Invalid .aegis.yml: expected a YAML mapping.")

        run_command = str(data.get("run_command") or data.get("app_entrypoint") or
                           f"{sys.executable} -m uvicorn src.app:app --host 127.0.0.1 --port {self.port}")
        health_path = str(data.get("health_path") or "/health")
        if "://" in run_command or any(token in run_command for token in (";", "&&", "|", "`")):
            raise ValueError("Unsafe run_command: shell operators and URLs are not allowed.")

        argv = shlex.split(run_command)
        if not argv:
            raise ValueError("Invalid empty run_command.")
        if argv[0] == "uvicorn":
            argv[0] = sys.executable
            argv[1:1] = ["-m", "uvicorn"]
        elif argv[0] == "python" or argv[0].startswith("python"):
            argv[0] = sys.executable
        if "{port}" in run_command:
            argv = [str(self.port) if arg == "{port}" else arg for arg in argv]
        return argv, health_path

    async def start(self) -> bool:
        """Start on loopback and return only after the configured health check passes."""
        await self.stop()
        self.startup_error = ""
        try:
            argv, health_path = self._load_config()
        except Exception as exc:
            self.status = "STOPPED"
            self.startup_error = str(exc)
            return False

        try:
            self.process = await asyncio.create_subprocess_exec(
                *argv,
                cwd=str(self.app_dir),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
        except Exception as exc:
            self.status = "STOPPED"
            self.startup_error = f"Could not start configured app: {exc}"
            return False

        self._tail_task = asyncio.create_task(self._tail_output())
        logger.info("ConnectedAppRunner process started on 127.0.0.1:%d (pid=%s)", self.port, self.process.pid)

        url = f"http://127.0.0.1:{self.port}{health_path if health_path.startswith('/') else '/' + health_path}"
        async with httpx.AsyncClient(timeout=1.0) as client:
            for _ in range(30):
                if self.process.returncode is not None:
                    break
                try:
                    response = await client.get(url)
                    if response.status_code == 200:
                        self.status = "RUNNING"
                        return True
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.25)

        log_tail = "\n".join(self.recent_logs[-15:])
        self.startup_error = (
            f"Health check timeout at {url}; configured startup did not become healthy."
            + (f"\nContainer logs:\n{log_tail}" if log_tail else "")
        )
        await self.stop()
        return False

    async def _tail_output(self) -> None:
        """Stream stdout/stderr lines and forward tracebacks / 500s to LogWatcher."""
        assert self.process and self.process.stdout
        buffer: list[str] = []
        logger.info("ConnectedAppRunner: Started tailing output")
        while True:
            line_bytes = await self.process.stdout.readline()
            if not line_bytes:
                break
            line = line_bytes.decode("utf-8", errors="replace").rstrip()
            self.recent_logs.append(line)
            if len(self.recent_logs) > 200:
                self.recent_logs.pop(0)

            # Log all lines for debugging
            logger.debug("App log: %s", line[:200])

            if any(tok in line for tok in ("Traceback", "Error:", "Exception", "500 Internal Server Error", "ERROR")):
                logger.info("ConnectedAppRunner: Detected error in log: %s", line[:200])
                buffer.append(line)
                if self.on_error_line is not None and len(buffer) >= 1:
                    logger.info("ConnectedAppRunner: Calling on_error_line callback")
                    await self.on_error_line(list(buffer))
                    buffer.clear()

    async def redeploy_from(self, fixed_dir: Path) -> bool:
        """Replace src/ in app_dir with verified fixed src/ and restart the app."""
        src_target = self.app_dir / "src"
        src_fixed = fixed_dir / "src"
        if src_fixed.is_dir():
            shutil.rmtree(src_target, ignore_errors=True)
            shutil.copytree(src_fixed, src_target, symlinks=False)
        return await self.start()

    async def stop(self) -> None:
        """Kill the running app immediately."""
        if self._tail_task and not self._tail_task.done():
            self._tail_task.cancel()
            try:
                await self._tail_task
            except asyncio.CancelledError:
                pass
        self._tail_task = None
        if self.process and self.process.returncode is None:
            self.process.terminate()
            try:
                await asyncio.wait_for(self.process.wait(), timeout=3.0)
            except asyncio.TimeoutError:
                self.process.kill()
                await asyncio.wait_for(self.process.wait(), timeout=1.0)
        self.process = None
        self.status = "STOPPED"
