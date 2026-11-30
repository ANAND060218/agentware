"""Background Log Watcher & PR/CI-Failed Trigger.

Two unattended entry points into the same AegisOps incident engine:
  1. LogWatcher: tails payments.log; when >= N ERROR lines occur within M
     seconds, automatically opens an incident without any human click.
  2. PRCITrigger: accepts simulated pull-request / CI-failed webhook payloads
     and starts the same incident pipeline.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from pathlib import Path
from typing import Awaitable, Callable

logger = logging.getLogger("aegisops.monitoring.watcher")


class LogWatcher:
    """Watches a log file for error spikes and triggers an incident callback."""

    def __init__(
        self,
        log_path: Path,
        error_threshold: int = 3,
        window_seconds: int = 30,
        poll_interval: float = 0.5,
        on_spike: Callable[[str], Awaitable[str]] | None = None,
    ):
        self.log_path = Path(log_path)
        self.error_threshold = error_threshold
        self.window_seconds = window_seconds
        self.poll_interval = poll_interval
        self.on_spike = on_spike

        self._error_times: deque[float] = deque()
        self._error_lines: deque[str] = deque(maxlen=20)
        self._offset: int = 0
        self._running: bool = False
        self._cooldown_until: float = 0.0
        self._suppress_errors: bool = False

    def suppress_errors(self) -> None:
        self._suppress_errors = True
        self._error_times.clear()
        self._error_lines.clear()

    def resume_errors(self) -> None:
        self._suppress_errors = False
        self._error_times.clear()
        self._error_lines.clear()

    def process_new_lines(self, lines: list[str], now: float | None = None) -> str | None:
        """Process new log lines and return an incident log snippet if spike threshold is hit."""
        if self._suppress_errors:
            return None

        ts = now if now is not None else time.time()

        # Prune timestamps outside the sliding window
        cutoff = ts - self.window_seconds
        while self._error_times and self._error_times[0] < cutoff:
            self._error_times.popleft()

        for line in lines:
            if "ERROR" in line or "AttributeError" in line or "500 Internal Server Error" in line:
                self._error_times.append(ts)
                self._error_lines.append(line.strip())

        if len(self._error_times) >= self.error_threshold and ts >= self._cooldown_until:
            snippet = "\n".join(self._error_lines)
            self._error_times.clear()
            self._cooldown_until = ts + self.window_seconds
            return snippet

        return None

    async def poll_once(self) -> str | None:
        """Read any newly appended lines from log_path and check for a spike."""
        if not self.log_path.exists():
            return None

        size = self.log_path.stat().st_size
        if size < self._offset:
            self._offset = 0  # Log rotated/truncated

        if size == self._offset:
            return None

        with open(self.log_path, "r", encoding="utf-8", errors="replace") as f:
            f.seek(self._offset)
            new_text = f.read()
            self._offset = f.tell()

        lines = new_text.splitlines()
        snippet = self.process_new_lines(lines)
        if snippet and self.on_spike is not None:
            await self.on_spike(snippet)
        return snippet

    async def run_forever(self) -> None:
        """Background loop tailing the log file."""
        self._running = True
        # Start from end of existing file so boot doesn't replay old logs
        if self.log_path.exists():
            self._offset = self.log_path.stat().st_size

        while self._running:
            try:
                await self.poll_once()
            except Exception as exc:
                logger.error("Watcher poll error: %s", exc)
            await asyncio.sleep(self.poll_interval)

    def stop(self) -> None:
        self._running = False
