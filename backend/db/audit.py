"""Hash-chained JSONL audit log + SQLite mirror + chain verification.

Every event has the shape:
  {seq, run_id, ts, type, phase, actor, data, policy_decision, prev_hash, hash}

`verify_audit_chain()` recomputes every hash from seq=0 and detects any
modification, insertion, deletion, or reordering.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


GENESIS_HASH = "0" * 64


def compute_event_hash(payload: dict[str, Any]) -> str:
    """Compute deterministic SHA-256 hex digest for an audit event (excluding 'hash')."""
    body = {k: v for k, v in payload.items() if k != "hash"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class VerifyResult:
    """Result of verifying a run's hash-chained audit log."""

    valid: bool
    event_count: int
    message: str
    failed_seq: int | None = None


class AuditLogger:
    """Append-only hash-chained JSONL writer + SQLite mirror."""

    def __init__(self, run_id: str, traces_dir: Path, db_path: Path | None = None):
        self.run_id = run_id
        self.traces_dir = Path(traces_dir)
        self.traces_dir.mkdir(parents=True, exist_ok=True)
        self.jsonl_path = self.traces_dir / f"{run_id}.jsonl"
        self.db_path = db_path or (self.traces_dir / "aegisops.db")

        self._lock = threading.Lock()
        self._seq = 0
        self._prev_hash = GENESIS_HASH
        self._init_db()

    def _init_db(self) -> None:
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_events (
                    run_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    ts REAL NOT NULL,
                    type TEXT NOT NULL,
                    phase TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    data_json TEXT NOT NULL,
                    policy_decision TEXT,
                    prev_hash TEXT NOT NULL,
                    hash TEXT NOT NULL,
                    PRIMARY KEY (run_id, seq)
                )
                """
            )
            conn.commit()

    def log(
        self,
        event_type: str,
        phase: str,
        actor: str = "agent",
        data: dict[str, Any] | None = None,
        policy_decision: str | None = None,
    ) -> dict[str, Any]:
        """Append a hash-chained event to JSONL and SQLite."""
        with self._lock:
            event = {
                "seq": self._seq,
                "run_id": self.run_id,
                "ts": time.time(),
                "type": event_type,
                "phase": phase,
                "actor": actor,
                "data": data or {},
                "policy_decision": policy_decision,
                "prev_hash": self._prev_hash,
            }
            event["hash"] = compute_event_hash(event)

            line = json.dumps(event, separators=(",", ":"), ensure_ascii=False)
            with open(self.jsonl_path, "a", encoding="utf-8") as f:
                f.write(line + "\n")

            with sqlite3.connect(str(self.db_path)) as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO audit_events
                    (run_id, seq, ts, type, phase, actor, data_json, policy_decision, prev_hash, hash)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self.run_id,
                        event["seq"],
                        event["ts"],
                        event["type"],
                        event["phase"],
                        event["actor"],
                        json.dumps(event["data"], ensure_ascii=False),
                        event["policy_decision"],
                        event["prev_hash"],
                        event["hash"],
                    ),
                )
                conn.commit()

            self._prev_hash = event["hash"]
            self._seq += 1
            return event

    def read_events(self) -> list[dict[str, Any]]:
        """Read all events from the JSONL file."""
        if not self.jsonl_path.exists():
            return []
        events = []
        with open(self.jsonl_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    events.append(json.loads(line))
        return events


def verify_audit_chain(jsonl_path: Path) -> VerifyResult:
    """Recompute and verify the entire hash chain of a JSONL audit file."""
    if not jsonl_path.exists():
        return VerifyResult(valid=False, event_count=0, message=f"Audit file not found: {jsonl_path}")

    prev_hash = GENESIS_HASH
    count = 0

    with open(jsonl_path, "r", encoding="utf-8") as f:
        for idx, raw_line in enumerate(f):
            raw_line = raw_line.strip()
            if not raw_line:
                continue
            try:
                event = json.loads(raw_line)
            except json.JSONDecodeError as exc:
                return VerifyResult(valid=False, event_count=count, message=f"Invalid JSON at line {idx}: {exc}", failed_seq=idx)

            if event.get("seq") != idx:
                return VerifyResult(valid=False, event_count=count, message=f"Sequence mismatch at {idx}: got {event.get('seq')}", failed_seq=idx)

            if event.get("prev_hash") != prev_hash:
                return VerifyResult(valid=False, event_count=count, message=f"Broken prev_hash link at seq {idx}", failed_seq=idx)

            expected = compute_event_hash(event)
            if event.get("hash") != expected:
                return VerifyResult(valid=False, event_count=count, message=f"Hash mismatch (tampered) at seq {idx}", failed_seq=idx)

            prev_hash = expected
            count += 1

    return VerifyResult(valid=True, event_count=count, message=f"chain intact ({count} events verified)")
