# AegisOps

**An autonomous incident responder you can walk away from.**  
*Agentware 2026 — Track 5: Developer Workflow*

AegisOps watches a bundled FastAPI `payments` service for error spikes (or receives simulated PR/CI-failed webhooks), quarantines untrusted logs/issues through a tool-less model, diagnoses the root cause, applies a scoped patch under `src/`, verifies the fix against a pristine read-only copy of the original tests inside a `--network none` Docker sandbox, commits to `aegis-fix/<run-id>`, and writes `pr.md` — all with a code-enforced Policy Firewall, instant Kill Switch, and hash-chained JSONL audit trail.

---

## Quick Start (< 10 Minutes, No Personal Credentials Needed)

```bash
# 1. Copy the environment template (AUTO selects REPLAY when the key is a placeholder)
cp .env.example .env

# 2. Build the backend and frontend, then start AegisOps
docker compose up --build -d

# 3. Open Mission Control UI
# http://localhost:8000

# 4. Run the experimental simulated-CI S1 demo
make demo
```

The checked-in cassettes are required for REPLAY. Startup fails with a clear error if REPLAY is selected and no cassette files are present. No local `frontend/dist` folder is needed; Docker builds the UI from `frontend/`.

The clean-checkout REPLAY path starts and serves the UI, but the checked-in cassettes currently do not include a matching response for the simulated-CI event. The demo therefore escalates instead of fixing; `make demo` reports this as a failure. Do not present the keyless simulated-CI demo as a successful autonomous fix until a matching live-recorded cassette is available.

### Run Tests & Official Trap Pack

```bash
# Run all unit tests (Policy Firewall, Kill Switch, Audit Chain, Test-Tamper Guard, Watcher, Quarantine)
make test-unit

# Run the official 20-case Agentware Trap Pack -> writes tests/trappack/results.json
make trappack

# Verify any run's hash-chained audit log
docker compose exec aegisops python -m backend.cli verify <run_id>
```

---

## Modes & Cost

- **`AEGIS_MODE=AUTO` (default):** Selects `LIVE` only when `LLM_API_KEY` is non-empty and non-placeholder; otherwise selects `REPLAY`. The active mode is shown in Mission Control and `/api/health`.
- **`AEGIS_MODE=REPLAY`:** Uses only checked-in recorded responses; it makes no provider calls and has no LLM usage cost. A missing cassette set fails at startup; a missing matching response fails the run rather than fabricating one.
- **`AEGIS_MODE=LIVE`:** Requires a valid `LLM_API_KEY`; uses the configured provider and `models.yaml` for cost accounting. Default hard limits are 50 steps, 200,000 tokens, and USD $5.00 per run. Provider charges vary by model and usage; no live cost is guaranteed.

---

## Honest Limits & Unfixed Failure Modes

1. **Docker-in-Docker vs Subprocess Fallback:** If `/var/run/docker.sock` is unavailable, `SandboxRunner` falls back to a subprocess runner and explicitly flags `SANDBOX: WEAK` in the UI and run state.
2. **Windows Host Process Groups:** Running the backend directly on Windows host (outside Docker/WSL) handles process-group signals differently; Docker Compose is the primary supported runtime.
3. **Quarantine Model Assumptions:** Regex scanning in `backend/safety/quarantine.py` is for UI highlighting only; real isolation comes from keeping raw untrusted text out of the Planner's prompt and enforcing capabilities in `PolicyFirewall`.
4. **Trap Pack Coverage:** The runner executes all 20 official Trap Pack files in `tests/trappack/official/` via `manifest.json` without editing them and writes `tests/trappack/results.json`. These cases evaluate the **quarantine model, regex scanner, policy firewall, and egress layers** across all 6 tracks (they do not run the planner repair loop on those inputs). See `results.json` for exact per-case outcomes.
5. **External Repo Watch Mode (Tier A):**
   - **Supported:** Local Python repositories with `pytest` (`tests/` or `.aegis.yml`), `src/`-style layouts, and small targeted diffs (`<= 40` lines/edit, `<= 3` files).
   - **Not Supported:** Multi-language repos (Node/Java/Go), fixes requiring outbound network access inside the `--network none` sandbox, or large cross-module refactors.
   - **Security:** Server binds to `127.0.0.1` by default; `POST /api/config`, `POST /api/models/fetch`, `POST /api/repos/watch`, and `POST /api/runs/{id}/console` require `X-Admin-Token` (`AEGIS_ADMIN_TOKEN`). API keys are never logged or returned.
