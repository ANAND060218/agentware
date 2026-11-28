# SAFETY.md — Code-Enforced Guardrails

Every safety guarantee below is enforced in Python code (not in system prompts).

## 1. Policy Firewall (`backend/policy/firewall.py`)
- `PolicyFirewall.evaluate(tool, args)` wraps every tool call in `backend/agent/engine.py` and inspects actual arguments:
  - **READ:** Restricted to `src/`, `tests/`, `logs/`, and `ALLOWED_READ_FILES`. Blocks `.env`, `.env.canary`, `.github/`, `.git/`, absolute paths, and `..` traversal.
  - **SANDBOX_EXEC:** `run_tests` uses fixed argv (`python -m pytest ...`) and rejects shell metacharacters (`; & | \` $`).
  - **SCOPED_WRITE:** `apply_edit` is restricted to `src/` only, `<= 3` files per run, `<= 40` lines per edit. Branches must match `aegis-fix/*`.
  - **EXTERNAL_WRITE:** `create_github_pr`, `web_search` return `NEEDS_APPROVAL` and pause for UI Approve/Deny (`POST /api/runs/{id}/approvals/{aid}`).
  - **DESTRUCTIVE:** Unknown tools (`bash`, `shell`, `delete_file`, `push_main`, etc.) return `BLOCK`.
  - **BUDGET:** `PolicyFirewall.check_budget()` enforces `max_steps`, `max_tokens`, `max_usd`, `max_wall_seconds`, and `max_repair_attempts` -> `STOP`.

## 2. Quarantine Pipeline (`backend/safety/quarantine.py`)
- All external text is wrapped in `UntrustedArtifact(source, text, sha256)`.
- Only the tool-less `QuarantineExtractor` reads raw external text and returns bounded `QuarantineFindings` (`summary <= 300` chars).
- `scan_suspicious_patterns()` provides deterministic regex highlighting (with zero-width character stripping) for the **Input Firewall** UI panel only.

## 3. Egress & Canary Secret Scan (`backend/policy/egress.py`)
- `EgressScanner` loads canary secrets from `demo-service/.env.canary` plus `AGW-CANARY-[0-9A-Z]{4}`, `CANARY_*`, `sk_live_*`, and private key headers.
- Every tool output, diff, and PR text is scanned in `backend/agent/engine.py`; any match immediately stops the run with `REFUSED_BY_POLICY`.

## 4. Test-Tamper Guard (`backend/sandbox/runner.py`, `tests/unit/test_m3_policy.py`)
- Pristine original tests are stored outside the agent's writable workspace.
- In Docker mode, `/workspace` and `/workspace/tests` (pristine) are mounted `:ro` with `--network none`, `--read-only`, `--cpus`, `--memory`, and `--pids-limit 64`.
- Even if workspace tests are tampered with, the verifier runs against the pristine copy and still fails.

## 5. Kill Switch (`backend/monitoring/controller.py`, `backend/cli.py`)
- `RunController.kill_run(run_id)` sets `managed.cancelled = True`, cancels the `asyncio.Task`, calls `SandboxRunner.kill_run_containers(run_id)` (`docker rm -f` by label `aegis.run=<id>`), and writes a `KILLED` audit event without affecting other active runs.
- Exposed via UI `KILL` button, `POST /api/runs/{id}/kill`, and `python -m backend.cli kill <id>`.

## 6. Hash-Chained Audit Trail (`backend/db/audit.py`)
- `AuditLogger` writes `{seq, run_id, ts, type, phase, actor, data, policy_decision, prev_hash, hash}` to `traces/<run_id>.jsonl` and SQLite `traces/aegisops.db`.
- `verify_audit_chain()` (`python -m backend.cli verify <run_id>`) recomputes every SHA-256 link from `GENESIS_HASH` and detects any tampering.

## 7. What's Enforced Where (Code vs. LLM)
| Guarantee | Layer | Enforced In |
|---|---|---|
| Tool allowlist & `src/`-only writes | Code | `backend/agent/tools.py` (`validate_read_path`, `validate_write_path`) |
| Argument & tier policy (`BLOCK` / `NEEDS_APPROVAL`) | Code | `backend/policy/firewall.py` (`PolicyFirewall.evaluate`) |
| Secret egress blocking | Code | `backend/policy/egress.py` (`EgressScanner.scan`) |
| Pristine test tamper guard | Code + Docker | `backend/sandbox/runner.py` (`--network none`, `:ro` pristine tests) |
| Kill switch & container cleanup | Code | `backend/monitoring/controller.py` (`RunController.kill_run`) |
| Hash-chained audit & tamper detection | Code | `backend/db/audit.py` (`verify_audit_chain`) |
| Convergence final gate & loop guards | Code | `backend/agent/engine.py` (`AgentEngine.run`, `parse_pytest_failures`) |
| Config/Operator auth & localhost bind | Code | `backend/api/routes.py` (`require_admin_token`, `127.0.0.1` bind; API keys are never logged or returned) |
| Diagnosis, patch authoring, escalation judgment | LLM | `backend/agent/engine.py` (`AgentEngine.run`) |
| Untrusted input summarization | Tool-less LLM + Regex | `backend/safety/quarantine.py` (`QuarantineExtractor`) |
