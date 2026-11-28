"""AegisOps database — SQLite + hash-chained JSONL audit.

Audit event: {seq, run_id, ts, type, phase, actor, data, policy_decision, prev_hash, hash}
Verification: `aegis verify <run>` recomputes the chain.
"""
