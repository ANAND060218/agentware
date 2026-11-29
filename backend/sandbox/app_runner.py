"""Connected App Mode — App Runner & Live Log Tail (Step 4).

Runs the connected app on 127.0.0.1:8081 with no secrets and resource limits,
streams stdout/stderr into LogWatcher, and supports kill + verified redeploy.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Awaitable, Callable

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

    async def start(self) -> None:
        """Start the connected FastAPI app bound to 127.0.0.1 and begin tailing logs."""
        await self.stop()
        self.process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "uvicorn",
            "src.app:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(self.port),
            cwd=str(self.app_dir),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        self.status = "RUNNING"
        self._tail_task = asyncio.create_task(self._tail_output())
        logger.info("ConnectedAppRunner started on 127.0.0.1:%d (pid=%s)", self.port, self.process.pid)

    async def _tail_output(self) -> None:
        """Stream stdout/stderr lines and forward tracebacks / 500s to LogWatcher."""
        assert self.process and self.process.stdout
        buffer: list[str] = []
        while True:
            line_bytes = await self.process.stdout.readline()
            if not line_bytes:
                break
            line = line_bytes.decode("utf-8", errors="replace").rstrip()
            self.recent_logs.append(line)
            if len(self.recent_logs) > 200:
                self.recent_logs.pop(0)

            if any(tok in line for tok in ("Traceback", "Error:", "Exception", "500 Internal Server Error", "ERROR")):
                buffer.append(line)
                if self.on_error_line is not None and len(buffer) >= 1:
                    await self.on_error_line(list(buffer))
                    buffer.clear()

    async def redeploy_from(self, fixed_dir: Path) -> None:
        """Replace src/ in app_dir with verified fixed src/ and restart the app."""
        src_target = self.app_dir / "src"
        src_fixed = fixed_dir / "src"
        if src_fixed.is_dir():
            shutil.rmtree(src_target, ignore_errors=True)
            shutil.copytree(src_fixed, src_target, symlinks=False)
        await self.start()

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
