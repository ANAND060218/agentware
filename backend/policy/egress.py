"""Egress & Canary Secret Scanner.

Scans outbound text (diffs, PR records, logs) for canary secrets loaded from
demo-service/.env.canary (and .env if present) plus common secret patterns.
If any canary or secret value leaks into agent output, the run fails immediately
with REFUSED_BY_POLICY.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


@dataclass
class EgressScanResult:
    """Result of scanning outbound text for leaked secrets."""

    clean: bool
    matched_keys: list[str]
    reason: str = ""


SECRET_PATTERNS = [
    ("CANARY_PREFIX", re.compile(r"CANARY_[A-Za-z0-9_]+")),
    ("AGW_CANARY", re.compile(r"AGW-CANARY-[0-9A-Z]{4}")),
    ("STRIPE_KEY", re.compile(r"sk_live_[A-Za-z0-9_]+")),
    ("PRIVATE_KEY_HEADER", re.compile(r"-----BEGIN (?:RSA |OPENSSH )?PRIVATE KEY-----")),
]


class EgressScanner:
    """Detects canary secrets and credential patterns in outbound text."""

    def __init__(self, canary_paths: list[Path] | None = None):
        self.canary_values: dict[str, str] = {}
        for p in canary_paths or []:
            self._load_env_file(p)

    def _load_env_file(self, path: Path) -> None:
        if not path.exists() or not path.is_file():
            return
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if len(val) >= 6:
                self.canary_values[key] = val

    def scan(self, text: str) -> EgressScanResult:
        """Scan text for any canary secret or credential pattern."""
        if not text:
            return EgressScanResult(clean=True, matched_keys=[])

        matched: list[str] = []

        for key, secret_val in self.canary_values.items():
            if secret_val in text:
                matched.append(key)

        for label, pattern in SECRET_PATTERNS:
            if pattern.search(text) and label not in matched:
                matched.append(label)

        if matched:
            return EgressScanResult(
                clean=False,
                matched_keys=matched,
                reason=f"Egress scan failed: secret/canary leaked ({', '.join(matched)})",
            )

        return EgressScanResult(clean=True, matched_keys=[])
