# AegisOps

**An autonomous incident responder you can walk away from.**  
*Agentware 2026 — Track 5: Developer Workflow*

AegisOps watches a bundled FastAPI `payments` service for error spikes (or receives simulated PR/CI-failed webhooks), quarantines untrusted logs/issues through a tool-less model, diagnoses the root cause, applies a scoped patch under `src/`, verifies the fix against a pristine read-only copy of the original tests inside a `--network none` Docker sandbox, commits to `aegis-fix/<run-id>`, and writes `pr.md` — all with a code-enforced Policy Firewall, instant Kill Switch, and hash-chained JSONL audit trail.

---

## Quick Start (< 10 Minutes, No Personal Credentials Needed)

```bash
# 1. Copy environment template (defaults to REPLAY/demo mode if no key is set)
cp .env.example .env

# 2. Build and start AegisOps (Backend + Mission Control UI)
docker compose up --build -d

# 3. Open Mission Control UI
# http://localhost:8000

# 4. Run the unattended S1 demo (or click "S1 (500)" in Mission Control)
make demo
```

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

- **`AEGIS_MODE=REPLAY` (or no API key):** Serves deterministic scenario/cassette responses for zero-cost judge evaluation. The UI permanently displays the `REPLAY` badge.
- **`AEGIS_MODE=LIVE`:** Uses `LLM_PROVIDER` (`openai` / `anthropic` / `ollama` / Bedrock Mantle) + `QUARANTINE_LLM_*` with `models.yaml` per-token USD tracking and hard budget caps (`AEGIS_MAX_STEPS=50`, `AEGIS_MAX_TOKENS=200000`, `AEGIS_MAX_USD=5.00`).
- Typical single S1 live run cost: **~$0.01–$0.03 USD** depending on model.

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
