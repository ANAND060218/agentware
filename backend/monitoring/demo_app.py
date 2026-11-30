"""Live demo app manager.

Runs the bundled FastAPI demo service as a real process, exposes it on
localhost, captures its stdout/stderr into the watched log file, and can
restart it after a verified fix.

This is deliberately a child process of the AegisOps backend rather than a
second Docker service: it keeps the judge path to one `docker compose up`,
avoids Docker-in-Docker path problems, and still gives us a real HTTP app
with real tracebacks and a real restart.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger("aegisops.monitoring.demo_app")


class DemoAppManager:
    """Owns the live demo app process and its workspace."""

    def __init__(
        self,
        template_dir: Path,
        live_dir: Path,
        log_path: Path,
        port: int = 8001,
        host: str = "127.0.0.1",
    ) -> None:
        self.template_dir = Path(template_dir).resolve()
        self.live_dir = Path(live_dir).resolve()
        self.log_path = Path(log_path).resolve()
        self.port = port
        self.host = host
        self._proc: subprocess.Popen[bytes] | None = None
        self._log_fh: Any = None
        self._lock = asyncio.Lock()
        self.last_start_error: str = ""

    # ── workspace ────────────────────────────────────────────────

    def _git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args],
            cwd=str(self.live_dir),
            capture_output=True,
            text=True,
            check=check,
            timeout=30,
        )

    def ensure_workspace(self, reset: bool = False) -> None:
        """Create the live copy from the template and make it a real git repo."""
        if reset and self.live_dir.exists():
            shutil.rmtree(self.live_dir)
        if not self.live_dir.exists():
            self.live_dir.parent.mkdir(parents=True, exist_ok=True)
            self.live_dir.mkdir()

        if not (self.live_dir / "src" / "main.py").is_file():
            def copy_missing_file(src: str, dst: str) -> str:
                if not Path(dst).exists():
                    shutil.copy2(src, dst)
                return dst

            shutil.copytree(
                self.template_dir,
                self.live_dir,
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns(
                    "__pycache__", ".pytest_cache", "*.pyc", "logs", ".git"
                ),
                copy_function=copy_missing_file,
            )
        (self.live_dir / "logs").mkdir(parents=True, exist_ok=True)

        has_git_head = (
            (self.live_dir / ".git").exists()
            and self._git("rev-parse", "--verify", "HEAD", check=False).returncode == 0
        )
        if not has_git_head:
            self._git("init", "-b", "main")
            self._git("config", "user.email", "aegisops@local")
            self._git("config", "user.name", "AegisOps")
            self._git("add", "-A")
            self._git("commit", "-m", "baseline: demo app before AegisOps", check=False)

    # ── process lifecycle ────────────────────────────────────────

    def _popen(self) -> subprocess.Popen[bytes]:
        env = os.environ.copy()
        env["DEMO_SERVICE_LOG_PATH"] = str(self.log_path)
        env["PYTHONPATH"] = str(self.live_dir)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log_fh = open(self.log_path, "a", encoding="utf-8", buffering=1)
        kwargs: dict[str, Any] = {}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
        else:
            kwargs["start_new_session"] = True
        return subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "src.main:app",
                "--host",
                self.host,
                "--port",
                str(self.port),
                "--log-level",
                "info",
            ],
            cwd=str(self.live_dir),
            stdout=self._log_fh,
            stderr=subprocess.STDOUT,
            env=env,
            **kwargs,
        )

    async def _wait_healthy(self, timeout: float = 20.0) -> bool:
        deadline = time.monotonic() + timeout
        url = f"http://{self.host}:{self.port}/health"
        async with httpx.AsyncClient(timeout=2.0) as client:
            while time.monotonic() < deadline:
                if self._proc is not None and self._proc.poll() is not None:
                    return False
                try:
                    resp = await client.get(url)
                    if resp.status_code == 200:
                        return True
                except Exception:
                    pass
                await asyncio.sleep(0.4)
        return False

    async def start(self, wait: bool = True) -> bool:
        """Start the app if it is not already running."""
        async with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                if not wait:
                    return True
                healthy = await self._wait_healthy()
                if not healthy:
                    self.last_start_error = "demo app did not become healthy"
                    await self._stop_locked()
                else:
                    self.last_start_error = ""
                return healthy
            self.ensure_workspace()
            try:
                self._proc = self._popen()
            except Exception as exc:
                self.last_start_error = str(exc)
                logger.error("Could not start demo app: %s", exc)
                return False
            healthy = await self._wait_healthy() if wait else True
            if not healthy:
                self.last_start_error = "demo app did not become healthy"
                logger.error("Demo app did not become healthy on port %s", self.port)
                await self._stop_locked()
            else:
                self.last_start_error = ""
            return healthy

    async def _stop_locked(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                if os.name == "nt":
                    proc.terminate()
                else:
                    os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass
            try:
                await asyncio.to_thread(proc.wait, 6)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if self._log_fh is not None:
            try:
                self._log_fh.close()
            except Exception:
                pass
            self._log_fh = None

    async def stop(self) -> None:
        async with self._lock:
            await self._stop_locked()

    async def restart(self) -> bool:
        await self.stop()
        return await self.start(wait=True)

    async def reset(self) -> bool:
        await self.stop()
        self.ensure_workspace(reset=True)
        return await self.start(wait=True)

    # ── HTTP helpers ─────────────────────────────────────────────

    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    async def health(self) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.get(f"{self.base_url}/health")
                return {"reachable": resp.status_code == 200, "status_code": resp.status_code}
        except Exception as exc:
            return {"reachable": False, "error": str(exc)}

    async def trigger_bad_request(self, count: int = 3) -> list[int]:
        """Send real requests that hit the None-handling bug."""
        statuses: list[int] = []
        async with httpx.AsyncClient(timeout=10.0) as client:
            for _ in range(count):
                try:
                    resp = await client.post(
                        f"{self.base_url}/payments/",
                        json={"amount": 50.0, "currency": "EUR", "customer_id": "cust_demo"},
                    )
                    statuses.append(resp.status_code)
                except Exception as exc:
                    logger.warning("Bad-request trigger failed: %s", exc)
                    statuses.append(0)
        return statuses

    async def trigger_good_request(self) -> int:
        """Send the same shape of request, with a description, to prove the app works."""
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    f"{self.base_url}/payments/",
                    json={
                        "amount": 50.0,
                        "currency": "EUR",
                        "customer_id": "cust_demo",
                        "description": "AegisOps verification",
                    },
                )
                return resp.status_code
        except Exception as exc:
            logger.warning("Good-request check failed: %s", exc)
            return 0

    # ── status ───────────────────────────────────────────────────

    def _git_branch(self) -> str:
        try:
            return self._git("rev-parse", "--abbrev-ref", "HEAD", check=False).stdout.strip()
        except Exception:
            return ""

    def _git_head(self) -> str:
        try:
            return self._git("rev-parse", "--short", "HEAD", check=False).stdout.strip()
        except Exception:
            return ""

    def last_log_error(self, max_chars: int = 1500) -> str:
        try:
            if not self.log_path.exists():
                return ""
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
            lines = text.splitlines()
            hits: list[str] = []
            for i, line in enumerate(lines):
                if "ERROR" in line or "Traceback" in line or "AttributeError" in line:
                    hits = lines[max(0, i - 2): i + 8]
            return "\n".join(hits)[-max_chars:]
        except Exception:
            return ""

    def status(self) -> dict[str, Any]:
        return {
            "running": self.is_running(),
            "url": self.base_url,
            "pid": self._proc.pid if self._proc is not None and self._proc.poll() is None else None,
            "workspace": str(self.live_dir),
            "branch": self._git_branch(),
            "head": self._git_head(),
            "last_error": self.last_log_error(),
            "start_error": self.last_start_error,
        }
